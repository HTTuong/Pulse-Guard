"""A real sensor and a real monitor over a link that is cut into pieces or slow (lessons 14/01
and 15/01).

The rule tests of d258 and d259 put single messages on the wire one by one. Here nobody scripts
the messages: the sensor measures, the monitor stores, and a proxy in the middle changes only how
the bytes travel. What must hold: every reading arrives, once, in the end, and no side ever
answers a frame that was only cut in the wrong place with an ERROR."""

import asyncio
from collections import Counter

import pytest

from tests.sensor.faultproxy import FaultProxy
from tests.sensor.test_sensor_network import go, make_sensor, running, serve, stored, until

TICKS = 10  # two readings a tick


def errors_on_the_wire(proxy: FaultProxy) -> list[tuple[str, str]]:
    return [(d, str(f.get("code"))) for d, f in proxy.timeline if f.get("type") == "ERROR"]


def times_sent(proxy: FaultProxy) -> Counter[int]:
    return Counter(int(f["seq"]) for f in proxy.sent("to_monitor", "MEASUREMENT"))


# ---- 14/01: framing, on the wire -------------------------------------------------------------


@pytest.mark.parametrize("size", [1, 2, 5, 17])
@pytest.mark.parametrize(
    "directions", [("to_monitor",), ("to_sensor",), ("to_monitor", "to_sensor")]
)
@pytest.mark.rule("P-01", "P-03", "REQ-CON-01", "R-PROTO-01")
def test_every_frame_cut_into_pieces_of_any_size_in_any_direction_still_arrives_whole(
    size: int, directions: tuple[str, ...]
) -> None:
    async def test() -> None:
        server, mport = await serve()
        proxy = FaultProxy(mport)
        port = await proxy.start()
        for direction in directions:
            proxy.chop(direction, size)
        try:
            async with running(make_sensor(port, ticks=TICKS)) as sensor:
                await sensor.wait_drained(30)
            assert stored(server) == list(range(1, 2 * TICKS + 1))
            assert dict(sensor.answers) == {"STORED": 2 * TICKS} and sensor.refused == []
            assert errors_on_the_wire(proxy) == []  # nobody took a cut for a broken frame
            assert sensor.connections == 1  # and nobody closed over it
            assert set(times_sent(proxy).values()) == {1}  # no resend: every ACK was understood
        finally:
            await proxy.stop()

    go(test)


@pytest.mark.rule("P-03", "P-16", "REQ-CON-01", "R-PROTO-01")
def test_many_frames_that_arrive_in_one_read_after_a_hold_are_each_answered() -> None:
    """The sensor's frames are held for a while, so the monitor reads a burst: the first sends of
    every reading and the resends of those that got no answer, all in a few reads."""

    async def test() -> None:
        server, mport = await serve()
        proxy = FaultProxy(mport)
        port = await proxy.start()
        try:
            async with running(make_sensor(port, ticks=TICKS)) as sensor:
                await until(lambda: sensor.connections == 1)
                proxy.stall("to_monitor")
                await asyncio.sleep(0.4)  # longer than the ACK wait (0.15 s): resends are queued
                proxy.release("to_monitor")
                await sensor.wait_drained(30)
            assert stored(server) == list(range(1, 2 * TICKS + 1))
            assert sensor.answers["STORED"] == 2 * TICKS  # each reading stored once
            assert errors_on_the_wire(proxy) == []
        finally:
            await proxy.stop()

    go(test)


# ---- 15/01: order and time, on a slow link ----------------------------------------------------


@pytest.mark.rule("P-15", "P-16", "REQ-CON-02", "R-REC-01")
def test_a_link_with_a_round_trip_under_the_ack_wait_causes_no_resend() -> None:
    async def test() -> None:
        server, mport = await serve()
        proxy = FaultProxy(mport)
        port = await proxy.start()
        proxy.delay("to_monitor", 0.03)
        proxy.delay("to_sensor", 0.03)  # 0.06 s there and back; the ACK wait is 0.15 s
        try:
            async with running(make_sensor(port, ticks=TICKS)) as sensor:
                await sensor.wait_drained(30)
            assert stored(server) == list(range(1, 2 * TICKS + 1))
            assert set(times_sent(proxy).values()) == {1}
            assert dict(sensor.answers) == {"STORED": 2 * TICKS}
        finally:
            await proxy.stop()

    go(test)


@pytest.mark.rule("P-15", "P-16", "REQ-CON-02", "REQ-MEA-03", "R-REC-01", "R-ORD-01")
def test_a_link_slower_than_the_ack_wait_resends_and_the_monitor_stores_each_reading_once() -> None:
    async def test() -> None:
        server, mport = await serve()
        proxy = FaultProxy(mport)
        port = await proxy.start()
        proxy.delay("to_sensor", 0.3)  # the answers take twice the ACK wait (0.15 s)
        try:
            async with running(make_sensor(port, ticks=TICKS)) as sensor:
                await sensor.wait_drained(30)
            assert stored(server) == list(range(1, 2 * TICKS + 1))  # all there, none twice
            assert max(times_sent(proxy).values()) >= 2  # the sensor did resend
            assert sensor.answers["STORED"] == 2 * TICKS
            # The sensor counts only the first answer to a seq; the others are on the wire.
            on_the_wire = Counter(
                f.get("status")
                for f in proxy.sent("to_sensor", "ACK")
                if f.get("ack") == "MEASUREMENT"
            )
            assert on_the_wire["STORED"] == 2 * TICKS and on_the_wire["DUPLICATE"] >= 1
            assert sensor.refused == [] and server.buffer.conflicts == 0
            assert errors_on_the_wire(proxy) == []
        finally:
            await proxy.stop()

    go(test)


@pytest.mark.rule("P-14", "P-15", "REQ-MEA-04", "R-ORD-02")
def test_readings_the_monitor_receives_in_a_different_order_are_all_kept() -> None:
    """A cut connection makes the resends overtake the new readings at the monitor. Nothing is
    refused and nothing is lost whatever the order was."""

    async def test() -> None:
        server, mport = await serve()
        proxy = FaultProxy(mport)
        port = await proxy.start()
        try:
            async with running(make_sensor(port, ticks=3 * TICKS)) as sensor:
                for _ in range(3):
                    await until(lambda: len(proxy.sent("to_monitor", "MEASUREMENT")) >= 4)
                    await proxy.sever()
                    await asyncio.sleep(0.1)
                    proxy.timeline.clear()
                await sensor.wait_drained(30)
            assert stored(server) == list(range(1, 6 * TICKS + 1))
            assert sensor.refused == [] and server.buffer.conflicts == 0
            assert server.buffer.gaps == 0
        finally:
            await proxy.stop()

    go(test)
