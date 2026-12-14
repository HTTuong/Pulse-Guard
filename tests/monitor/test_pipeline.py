"""Sensor to monitor to backend, with the real API and database (d250, REQ-CON-03, REQ-CON-05).

The monitor reaches the app in this process through httpx's ASGI transport, wrapped so a test can
take the backend down, make it answer 503, or lose an answer after the backend has stored the batch.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from pulseguard.monitor.backend import BackendPairing, Forwarder, make_client
from pulseguard.monitor.buffer import ReadingBuffer
from pulseguard.monitor.server import MonitorConfig, MonitorServer
from pulseguard.simulator.generator import SensorSimulator
from pulseguard.simulator.scenarios import scenario_named
from pulseguard.simulator.sensor import SensorClient, SensorConfig
from tests.ingest.bed import Bed, assign, equipped_bed
from tests.ward import NURSE_W1, TECHNICIAN, Ward

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-CON-03", "REQ-CON-05")]

MONITOR_TIMERS = dict(hello_s=0.4, frame_s=0.4, heartbeat_s=0.1, silent_s=0.6, pair_check_s=0.1)
SENSOR = SensorConfig(
    tick_s=0.02, heartbeat_s=0.1, silent_s=0.6, ack_s=0.15, connect_s=1.0, backoff_scale=0.02
)


class Flaky(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner
        self.down = False
        self.answer_503 = 0
        self.lose_answers = 0
        self.batches: list[dict[str, Any]] = []  # every batch the backend actually received
        self.lost = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("backend down", request=request)
        if self.answer_503:
            self.answer_503 -= 1
            return httpx.Response(503, json={"code": "UNAVAILABLE"})
        response = await self.inner.handle_async_request(request)
        if request.url.path.endswith("/ingest/batches"):
            self.batches.append(json.loads(request.content))
            if self.lose_answers:
                self.lose_answers -= 1
                self.lost += 1
                await response.aread()
                raise httpx.ReadError("answer lost after the backend stored it", request=request)
        return response


@dataclass
class Pipeline:
    server: MonitorServer
    port: int
    buffer: ReadingBuffer
    transport: Flaky
    forwarder: Forwarder
    pairing: BackendPairing


@asynccontextmanager
async def pipeline(
    ward: Ward, bed: Bed, buffer: ReadingBuffer | None = None, transport: Flaky | None = None
) -> AsyncIterator[Pipeline]:
    transport = transport or Flaky(httpx.ASGITransport(app=ward.app))
    client = make_client("http://backend.example.com", bed.credential, transport=transport)
    buffer = buffer or ReadingBuffer()
    pairing = BackendPairing(client, bed.monitor_serial, interval_s=0.1)
    server = MonitorServer(
        ward.clock, pairing, buffer, MonitorConfig(serial=bed.monitor_serial, **MONITOR_TIMERS)
    )
    port = await server.start()
    forwarder = Forwarder(
        client, bed.monitor_serial, buffer, ward.clock, interval_s=0.05, backoff_scale=0.01
    )
    tasks = [asyncio.create_task(pairing.run()), asyncio.create_task(forwarder.run())]
    try:
        yield Pipeline(server, port, buffer, transport, forwarder, pairing)
    finally:
        await server.stop()  # first: a connection that ends adds its SENSOR_LOST to the buffer
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await client.aclose()


def sensor(ward: Ward, port: int, ticks: int, serial: str = "SN-PO-0001") -> SensorClient:
    sim = SensorSimulator(
        serial, "PULSE_OXIMETER", scenario_named("normal"), 1, ward.clock.now(),
        interval=timedelta(milliseconds=20),
    )  # fmt: skip
    return SensorClient("127.0.0.1", port, sim, ward.clock, 1, SENSOR, ticks)


@asynccontextmanager
async def running(client: SensorClient) -> AsyncIterator[SensorClient]:
    task = asyncio.create_task(client.run())
    try:
        yield client
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def until(condition: Any, limit: float = 15.0) -> None:
    async with asyncio.timeout(limit):
        while not condition():
            await asyncio.sleep(0.01)


def go(test: Any) -> None:
    asyncio.run(asyncio.wait_for(test(), timeout=90))


def stored_at_backend(ward: Ward) -> int:
    count = ward.scalar("SELECT count(*) FROM measurement")
    assert isinstance(count, int)
    return count


def connection(ward: Ward, serial: str) -> str:
    response = ward.client(TECHNICIAN).get("/api/v1/devices", params={"limit": 500})
    (device,) = [d for d in response.json()["items"] if d["serial"] == serial]
    return str(device["connection"]["state"])


@pytest.fixture
def bed(ward: Ward) -> Bed:
    equipped = equipped_bed(ward, 1)
    ward.clock.current += timedelta(minutes=1)
    return equipped


# ---- the whole path ------------------------------------------------------------------------


def test_readings_go_from_the_sensor_to_the_backend_in_measured_order(ward: Ward, bed: Bed) -> None:
    async def test() -> None:
        async with pipeline(ward, bed) as p, running(sensor(ward, p.port, ticks=50)) as s:
            await s.wait_drained(20)
            await until(lambda: p.buffer.pending_count() == 0 and stored_at_backend(ward) == 100)
            assert dict(s.answers) == {"STORED": 100}
            sent = [r["measured_at"] for b in p.transport.batches for r in b["readings"]]
            assert sent == sorted(sent) and len(sent) == 100  # each once, oldest first
            assert p.forwarder.stats.readings_refused == []

    go(test)


def test_connection_status_follows_the_sensor_and_the_monitor(ward: Ward, bed: Bed) -> None:
    async def test() -> None:
        async with pipeline(ward, bed) as p:
            await until(lambda: connection(ward, bed.monitor_serial) == "CONNECTED")
            assert connection(ward, "SN-PO-0001") == "UNKNOWN"
            async with running(sensor(ward, p.port, ticks=10)) as s:
                await s.wait_drained(20)
                await until(lambda: connection(ward, "SN-PO-0001") == "CONNECTED")
            # The sensor's connection ended: the monitor reports it, the backend shows it.
            await until(lambda: connection(ward, "SN-PO-0001") == "LOST")
            session = ward.client(NURSE_W1).get(f"/api/v1/sessions/{bed.session}").json()
            states = {d["serial"]: d["connection"] for d in session["devices"]}
            assert states == {
                "SN-PM-0001": "CONNECTED",
                "SN-PO-0001": "LOST",
                "SN-RR-0001": "UNKNOWN",
            }

    go(test)


def test_a_probe_without_signal_shows_the_sensor_lost_and_back_again(ward: Ward, bed: Bed) -> None:
    async def test() -> None:
        async with pipeline(ward, bed) as p, running(sensor(ward, p.port, ticks=200)) as s:
            await until(lambda: connection(ward, "SN-PO-0001") == "CONNECTED")
            s.signal = False  # the probe comes off: the next heartbeats say NO_SIGNAL (P-13)
            s.measuring = False
            await until(lambda: connection(ward, "SN-PO-0001") == "LOST")
            s.signal, s.measuring = True, True
            await until(lambda: connection(ward, "SN-PO-0001") == "CONNECTED")
            reasons = (
                ward.engine.connect()
                .exec_driver_sql("SELECT type, reason FROM device_status_event ORDER BY event_seq")
                .fetchall()
            )
            assert [tuple(r) for r in reasons] == [
                ("SENSOR_BACK", None), ("SENSOR_LOST", "NO_SIGNAL"), ("SENSOR_BACK", None),
            ]  # fmt: skip

    go(test)


# ---- the backend away (REQ-CON-03) ---------------------------------------------------------


def test_while_the_backend_is_down_readings_are_acknowledged_and_kept_then_all_forwarded(
    ward: Ward, bed: Bed
) -> None:
    async def test() -> None:
        async with pipeline(ward, bed) as p, running(sensor(ward, p.port, ticks=60)) as s:
            await until(lambda: stored_at_backend(ward) >= 10)
            p.transport.down = True
            await asyncio.sleep(0.2)  # a batch already on its way still lands: count after it
            before = stored_at_backend(ward)
            await s.wait_drained(20)  # the sensor got its ACKs from the monitor all the same
            assert stored_at_backend(ward) == before and p.buffer.pending_count() == 120 - before
            await asyncio.sleep(0.3)  # several tries, all failing
            assert p.forwarder.stats.failures >= 2
            p.transport.down = False
            await until(lambda: p.buffer.pending_count() == 0)
            assert stored_at_backend(ward) == 120
            sent = [r["measured_at"] for b in p.transport.batches for r in b["readings"]]
            assert sent == sorted(sent)

    go(test)


def test_answers_lost_after_the_backend_stored_a_batch_do_not_store_anything_twice(
    ward: Ward, bed: Bed
) -> None:
    async def test() -> None:
        flaky = Flaky(httpx.ASGITransport(app=ward.app))
        flaky.lose_answers = 3
        async with (
            pipeline(ward, bed, transport=flaky) as p,
            running(sensor(ward, p.port, ticks=40)) as s,
        ):
            await s.wait_drained(20)
            await until(lambda: p.buffer.pending_count() == 0)
            assert flaky.lost == 3 and p.forwarder.stats.failures >= 3
            assert stored_at_backend(ward) == 80  # the resent batches came back as duplicates
            assert ward.scalar("SELECT count(*) FROM reading_rejection") == 0

    go(test)


def test_a_backend_answering_503_is_tried_again_until_it_takes_the_batch(
    ward: Ward, bed: Bed
) -> None:
    async def test() -> None:
        flaky = Flaky(httpx.ASGITransport(app=ward.app))
        async with pipeline(ward, bed, transport=flaky) as p:
            await until(lambda: p.pairing.loaded)
            flaky.answer_503 = 5
            async with running(sensor(ward, p.port, ticks=20)) as s:
                await s.wait_drained(20)
            await until(lambda: p.buffer.pending_count() == 0)
            assert stored_at_backend(ward) == 40 and flaky.answer_503 == 0

    go(test)


def test_acknowledged_readings_survive_a_monitor_restart_and_reach_the_backend(
    ward: Ward, bed: Bed, tmp_path: Path
) -> None:
    # The fix for the limitation pinned in d249: an ACK now follows a commit to disk.
    path = str(tmp_path / "monitor.sqlite3")

    async def test() -> None:
        first = ReadingBuffer(path)
        async with pipeline(ward, bed, buffer=first) as p:
            await until(lambda: p.pairing.loaded)
            p.transport.down = True  # nothing reaches the backend in this life of the monitor
            async with running(sensor(ward, p.port, ticks=40)) as s:
                await s.wait_drained(20)
                assert dict(s.answers) == {"STORED": 80}  # the sensor is done with them
        first.close()
        assert stored_at_backend(ward) == 0
        again = ReadingBuffer(path)  # the monitor starts again on the same file
        async with pipeline(ward, bed, buffer=again) as p:
            await until(lambda: again.pending_count() == 0 and not again.pending_events(10))
        assert stored_at_backend(ward) == 80
        assert connection(ward, "SN-PO-0001") == "LOST"  # its CONNECTED and LOST were kept too
        again.close()

    go(test)


# ---- pairings from the backend (REQ-DEV-05, P-09, P-10) ------------------------------------


def test_assigning_and_unassigning_a_sensor_through_the_api_pairs_and_unpairs_it(
    ward: Ward,
) -> None:
    bare = equipped_bed(ward, 2, sensors=False)  # a monitor and no sensor yet
    spare = ward.new_device("SN-PO-0002", "PULSE_OXIMETER")

    async def test() -> None:
        async with (
            pipeline(ward, bare) as p,
            running(sensor(ward, p.port, ticks=200, serial="SN-PO-0002")) as s,
        ):
            await asyncio.sleep(0.4)
            assert not s.paired and stored_at_backend(ward) == 0  # not assigned: not paired
            assign(ward, bare.session, spare)
            await until(lambda: s.paired)
            await until(lambda: stored_at_backend(ward) >= 20)
            # The ward clock stands still while the simulated sensor's time runs on (20 ms a
            # tick). Unassigning at the frozen time would put every later reading after the
            # unassignment, where NO_SESSION is the right answer. Move past all of them first.
            ward.clock.current += timedelta(seconds=10)
            gone = ward.client(NURSE_W1).delete(f"/api/v1/sessions/{bare.session}/devices/{spare}")
            assert gone.status_code == 204, gone.text
            await until(lambda: not s.measuring)  # P-10: UNPAIRED stops the sensor
            await until(lambda: p.buffer.pending_count() == 0)
            assert p.forwarder.stats.readings_refused == []

    go(test)
