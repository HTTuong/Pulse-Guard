"""Load for PulseGuard (lessons 31/01 and 32/01). Start a world first:

    python -m perf.world --beds 50 --out /tmp/pulseguard-perf/world.json

and then, for the 100 simulated devices of lesson 31/01:

    PULSEGUARD_PERF_WORLD=/tmp/pulseguard-perf/world.json \\
    locust -f perf/locustfile.py --headless -u 105 -r 20 -t 120s --csv reports/perf/run100 \\
           SensorUser DashboardUser

User classes (each is one thing that exists in a ward):

  SensorUser     one sensor: TCP to its patient monitor, one frame per reading, one reading a
                 second, waits for the monitor's ACK. Measures the TCP ingestion link.
  DashboardUser  one open central view: signs in, then GET /overview every 2 s (ADR-005) and now
                 and then a history. Measures the API; also the age of the newest reading it was
                 shown, which is the time from a sensor to a screen.
  IngestUser     one patient monitor talking to the backend directly: a POST /ingest/batches of
                 the bed's readings every second. For finding the backend's limit without a
                 process for every monitor (32/01).

All data is synthetic (the simulator's own generator).
"""

import json
import os
import random
import socket
import tempfile
import time
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path
from typing import Any

import gevent
import gevent.lock
from locust import FastHttpUser, User, constant, events, task

from pulseguard.clock import to_wire
from pulseguard.protocol.codec import decode_object
from pulseguard.protocol.framing import FrameDecoder, encode_frame
from pulseguard.simulator import wire
from pulseguard.simulator.generator import SensorSimulator
from pulseguard.simulator.scenarios import scenario_named

WORLD = json.loads(
    Path(
        os.environ.get(
            "PULSEGUARD_PERF_WORLD",
            str(Path(tempfile.gettempdir()) / "pulseguard-perf" / "world.json"),
        )
    ).read_text("utf-8")
)
BEDS: list[dict[str, Any]] = WORLD["beds"]
DEVICES = [{"bed": bed, **sensor} for bed in BEDS if bed["monitored"] for sensor in bed["sensors"]]
# An ingest user is a monitor without the process, so its sensors' sequence numbers are its own
# business. A run starts them at 4 times the second it began: a device makes at most 2 readings a
# second, so that is above whatever an earlier run, started at least a second before, got to. One
# world then serves many runs (perf/limits.py).
FIRST_SEQ = (int(time.time()) - 1_700_000_000) * 4  # well inside the 32 bits of a seq
SIGN_IN = gevent.lock.Semaphore()
ACK_LIMIT_S = 5.0  # a reading with no ACK after this long counts as a failure


def fire(
    kind: str, name: str, seconds: float, error: Exception | None = None, size: int = 0
) -> None:
    events.request.fire(
        request_type=kind,
        name=name,
        response_time=seconds * 1000,
        response_length=size,
        exception=error,
        context={},
    )


_next_device = count()
_next_bed = count()


class SensorUser(User):
    """One sensor of 100 (50 beds, each with a pulse oximeter and a respiration sensor)."""

    fixed_count = int(os.environ.get("PULSEGUARD_PERF_SENSORS", len(DEVICES)))
    wait_time = constant(0)

    def on_start(self) -> None:
        self.device = DEVICES[next(_next_device) % len(DEVICES)]
        self.sock = socket.create_connection(("127.0.0.1", self.device["bed"]["monitor_port"]), 10)
        self.sock.settimeout(None)
        self.decoder = FrameDecoder()
        self.sent_at: dict[int, float] = {}
        self.sim = SensorSimulator(
            self.device["serial"], self.device["type"], scenario_named("normal"),
            seed=random.randrange(10**6), start=datetime.now(UTC),
        )  # fmt: skip
        self.paired = gevent.event.Event()
        self.reader = gevent.spawn(self._listen)
        self.sock.sendall(
            encode_frame(
                wire.hello(
                    self.sim.device, self.sim.device_type, self.sim.parameters, datetime.now(UTC)
                )
            )
        )
        if not self.paired.wait(10):
            fire("TCP", "pairing", 10, TimeoutError("no PAIR within 10 s"))
            raise gevent.GreenletExit

    def on_stop(self) -> None:
        self.reader.kill()
        self.sock.close()

    def _listen(self) -> None:
        while True:
            data = self.sock.recv(4096)
            if not data:
                return
            frames, _ = self.decoder.feed(data)
            for frame in frames:
                message = decode_object(frame)
                if message["type"] == "PAIR":
                    self.paired.set()
                elif message["type"] == "ACK" and message.get("ack") == "MEASUREMENT":
                    started = self.sent_at.pop(message["seq"], None)
                    if started is not None:
                        fire("TCP", "MEASUREMENT to ACK", time.perf_counter() - started)

    @task
    def one_second(self) -> None:
        tick = self.sim.tick()
        for reading in tick.readings:
            self.sent_at[reading.seq] = time.perf_counter()
            self.sock.sendall(
                encode_frame(wire.measurement(self.sim.device, reading, datetime.now(UTC)))
            )
        gevent.sleep(1.0)
        # a reading nobody answered within the limit is a failure, not a slow answer
        now = time.perf_counter()
        for seq, started in list(self.sent_at.items()):
            if now - started > ACK_LIMIT_S:
                del self.sent_at[seq]
                fire(
                    "TCP",
                    "MEASUREMENT to ACK",
                    now - started,
                    TimeoutError(f"no ACK for seq {seq}"),
                )


class DashboardUser(FastHttpUser):
    """One open central view of the ward."""

    host = WORLD["base_url"]
    wait_time = constant(2)  # ADR-005: poll every 2 s

    token: str | None = (
        None  # one sign-in for all the views of a run, as a nurse signs in once a shift
    )

    def on_start(self) -> None:
        with SIGN_IN:  # the first view signs in, the others wait for its token
            if DashboardUser.token is None:
                answer = self.client.post(
                    "/api/v1/auth/login", json=WORLD["nurse"], name="POST /auth/login"
                ).json()
                DashboardUser.token = str(answer["access_token"])
        self.headers = {"Authorization": f"Bearer {DashboardUser.token}"}
        self.sessions: list[str] = []

    @task(10)
    def poll(self) -> None:
        with self.client.get(
            "/api/v1/overview", headers=self.headers, name="GET /overview", catch_response=True
        ) as r:
            if r.status_code != 200:
                r.failure(f"HTTP {r.status_code}")
                return
            body = r.json()
            self.sessions = [s["session_id"] for s in body["sessions"]]
            newest = [
                v["measured_at"] for s in body["sessions"] for v in s["vitals"] if v["measured_at"]
            ]
            if newest:
                server = datetime.fromisoformat(body["server_time"])
                ages = [(server - datetime.fromisoformat(t)).total_seconds() for t in newest]
                fire("AGE", "age of readings on screen", sum(ages) / len(ages))

    @task(1)
    def trend(self) -> None:
        if not self.sessions:
            return
        session = random.choice(self.sessions)
        now = datetime.now(UTC)
        since = to_wire(now - timedelta(minutes=10))
        query = f"parameter=PR&from={since}&to={to_wire(now)}&max_points=150"
        self.client.get(
            f"/api/v1/sessions/{session}/measurements?{query}",
            headers=self.headers,
            name="GET /measurements (trend)",
        )


class IngestUser(FastHttpUser):
    """One patient monitor, without the process: a batch to the backend every second."""

    host = WORLD["base_url"]
    fixed_count = int(os.environ.get("PULSEGUARD_PERF_MONITORS", 0))
    wait_time = constant(1)

    def on_start(self) -> None:
        self.bed = BEDS[next(_next_bed) % len(BEDS)]
        self.headers = {"Authorization": f"Bearer {self.bed['credential']}"}
        self.sims = [
            SensorSimulator(
                s["serial"],
                s["type"],
                scenario_named("normal"),
                random.randrange(10**6),
                datetime.now(UTC),
                first_seq=FIRST_SEQ,
            )
            for s in self.bed["sensors"]
        ]

    @task
    def batch(self) -> None:
        now = datetime.now(UTC)
        readings = [
            {"device": sim.device, "seq": r.seq, "parameter": r.parameter, "value": r.value,
             "unit": r.unit, "measured_at": to_wire(r.measured_at)}
            for sim in self.sims for r in sim.tick().readings
        ]  # fmt: skip
        body = {"monitor": self.bed["monitor"], "sent_at": to_wire(now), "readings": readings}
        with self.client.post(
            "/api/v1/ingest/batches",
            json=body,
            headers=self.headers,
            name="POST /ingest/batches",
            catch_response=True,
        ) as r:
            if r.status_code != 200:
                r.failure(f"HTTP {r.status_code}")
            elif r.json()["refused"]:
                r.failure(f"refused {r.json()['refused'][0]['code']}")
