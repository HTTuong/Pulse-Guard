"""The rules a sensor keeps (d259): P-15 to P-17, P-19, P-20, and the sensor's side of P-18.

The old tests of `tests/sensor` check the outbox and the backoff as plain functions and the sensor
against the real monitor; they carry rule marks now. What they could not do is keep the monitor
alive and silent at once, so the sensor's resend timer, its window and its limit were only checked
on the outbox, never on the wire. These tests use `ScriptedMonitor`, which answers only what the
test tells it to, and read the wire with the monotonic clock.

All timers are small (`SENSOR`: answer wait 0.15 s); each bound leaves a wide margin.
"""

import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from pulseguard.simulator.backoff import STEPS
from pulseguard.simulator.sensor import SensorConfig
from tests.conftest import FakeClock
from tests.monitor.helpers import NOW
from tests.protocol.fakemonitor import ScriptedMonitor, ack, ack_all, error
from tests.sensor.test_sensor_messages import feed, sensor_with
from tests.sensor.test_sensor_network import SENSOR, free_port, go, make_sensor, running, until

REC = ("REQ-CON-02", "REQ-CON-03", "R-REC-01")
BACKOFF = ("REQ-CON-04", "REQ-NFR-03", "R-REC-02", "R-TEST-01")


def without_send_time(frame: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in frame.items() if k != "sent_at"}


# ---- P-16: answer wait, window, content ------------------------------------------------------


@pytest.mark.rule("P-16", *REC)
def test_a_reading_with_no_answer_is_sent_again_after_longer_and_longer_waits() -> None:
    async def test() -> None:
        monitor = ScriptedMonitor()  # pairs it, keeps the connection alive, answers nothing
        port = await monitor.start()
        try:
            async with running(make_sensor(port, ticks=2)):
                await until(lambda: len(monitor.times_of(1)) >= 4)
            times = monitor.times_of(1)
            gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
            wait = SENSOR.ack_s
            # The first wait is the 3 s of P-16; each next one doubles (F-31), up to 4 times, with
            # a jitter of 10 %. Not before the wait is over, and not much after.
            for gap, factor in zip(gaps, (1, 2, 4), strict=False):
                low, high = (wait - 0.01, wait + 0.35) if factor == 1 else (0.89, 1.11)
                low, high = (
                    (low, high)
                    if factor == 1
                    else (low * wait * factor, high * wait * factor + 0.35)
                )
                assert low <= gap <= high, gaps
            sends = [s.frame for s in monitor.measurements() if s.frame["seq"] == 1]
            assert len({str(without_send_time(f)) for f in sends}) == 1  # same content every time
        finally:
            await monitor.stop()

    go(test)


@pytest.mark.rule("P-16", *REC)
def test_no_more_than_50_readings_wait_for_an_answer_and_each_answer_lets_the_next_one_go() -> None:
    async def test() -> None:
        monitor = ScriptedMonitor()
        port = await monitor.start()
        try:
            async with running(make_sensor(port, ticks=40)) as sensor:  # 80 readings
                await until(lambda: sensor.finished)
                await asyncio.sleep(0.5)  # several answer waits: only resends of the same 50
                assert monitor.first_seqs() == list(range(1, 51))
                assert max(monitor.seqs()) == 50
                await monitor.send(1, ack(1), ack(2), ack(3))
                await until(lambda: 53 in monitor.seqs())
                await asyncio.sleep(0.3)
                # Three places freed, three readings sent, in seq order, and no more than that.
                assert monitor.first_seqs() == list(range(1, 54))
                assert max(monitor.seqs()) == 53
        finally:
            await monitor.stop()

    go(test)


@pytest.mark.rule("P-13", "P-16", "P-17")
def test_the_sensor_is_built_with_the_values_of_the_protocol() -> None:
    config = SensorConfig()
    assert (config.ack_s, config.window, config.limit) == (3.0, 50, 1200)
    assert (config.heartbeat_s, config.silent_s) == (5.0, 15.0)
    sensor = make_sensor(1, ticks=0, config=config)
    outbox = sensor.outbox
    assert (outbox.ack_s, outbox.window, outbox.limit) == (3.0, 50, 1200)


# ---- P-15: kept until ACK or ERROR -----------------------------------------------------------


@pytest.mark.rule("P-15", "P-16", *REC)
def test_an_error_ends_the_resend_of_its_reading_and_so_does_a_duplicate_ack() -> None:
    def answer(connection: int, frame: dict[str, Any]) -> list[dict[str, Any]]:
        return {1: [error("OUT_OF_RANGE", seq=1)], 2: [ack(2, "DUPLICATE")]}.get(frame["seq"], [])

    async def test() -> None:
        monitor = ScriptedMonitor(answer)
        port = await monitor.start()
        try:
            async with running(make_sensor(port, ticks=2)) as sensor:  # seqs 1 to 4
                await until(lambda: len(monitor.times_of(3)) >= 4)  # unanswered: sent again
                assert monitor.seqs().count(1) == 1 and monitor.seqs().count(2) == 1
                assert sensor.refused == [(1, "OUT_OF_RANGE")]
                assert sensor.answers["DUPLICATE"] == 1
                assert sensor.outbox.seqs() == [3, 4]  # the two unanswered ones are still held
        finally:
            await monitor.stop()

    go(test)


@pytest.mark.rule("P-15", *REC)
def test_a_reading_nobody_answers_is_kept_and_sent_for_as_long_as_it_takes() -> None:
    async def test() -> None:
        monitor = ScriptedMonitor()
        port = await monitor.start()
        try:
            async with running(make_sensor(port, ticks=1)) as sensor:
                await until(lambda: len(monitor.times_of(1)) >= 8)  # 7 answer waits
                assert sensor.outbox.seqs() == [1, 2] and sensor.connections == 1
                await monitor.send(1, ack(1), ack(2))  # a late answer ends it
                await sensor.wait_drained(5)
        finally:
            await monitor.stop()

    go(test)


# ---- P-17: the limit counts all the time -----------------------------------------------------


@pytest.mark.rule("P-17", *REC)
def test_a_monitor_that_sends_heartbeats_but_never_answers_cannot_make_the_queue_grow() -> None:
    async def test() -> None:
        monitor = ScriptedMonitor()
        port = await monitor.start()
        config = replace(SENSOR, limit=30)
        try:
            async with running(make_sensor(port, ticks=40, config=config)) as sensor:  # 80
                await until(lambda: sensor.finished)
                assert sensor.connected and sensor.connections == 1  # it never was "offline"
                assert len(sensor.outbox) == 30 and sensor.outbox.dropped == 50
                assert sensor.outbox.seqs() == list(range(51, 81))  # the newest are the ones kept
        finally:
            await monitor.stop()

    go(test)


# ---- P-19: reconnecting ----------------------------------------------------------------------


async def instant(_delay: float) -> None:
    await asyncio.sleep(0)


@pytest.mark.rule("P-19", *BACKOFF)
def test_the_sensor_never_stops_trying_and_the_wait_stays_at_30_s() -> None:
    async def test() -> None:
        config = replace(SENSOR, backoff_scale=1.0)
        sensor = make_sensor(free_port(), ticks=5, config=config, sleep=instant)
        async with running(sensor):
            await until(lambda: sensor.finished and len(sensor.delays) >= 40)
        steps = (*STEPS, *[STEPS[-1]] * 34)
        for number, (got, base) in enumerate(zip(sensor.delays, steps, strict=False), start=1):
            assert 0.9 * base <= got <= 1.1 * base, (number, got)
        assert len(sensor.outbox) == 10  # and it still holds what it measured

    go(test)


@pytest.mark.rule("P-19", *BACKOFF)
def test_a_connection_that_never_got_its_hello_acknowledged_does_not_start_the_waits_again() -> (
    None
):
    async def test() -> None:
        monitor = ScriptedMonitor(ack_hello=False)  # accepts, reads HELLO, hangs up
        port = await monitor.start()
        config = replace(SENSOR, backoff_scale=1.0)
        try:
            async with running(make_sensor(port, ticks=0, config=config, sleep=instant)) as sensor:
                await until(lambda: len(sensor.delays) >= 8)
            assert monitor.connections >= 8  # each of them was accepted
            for got, base in zip(sensor.delays, STEPS, strict=False):
                assert 0.9 * base <= got <= 1.1 * base, sensor.delays[:8]
        finally:
            await monitor.stop()

    go(test)


# ---- P-20: HELLO, PAIR, then the held readings oldest first -----------------------------------


@pytest.mark.rule("P-20", "P-09", *REC)
def test_after_reconnecting_hello_then_pair_then_the_held_readings_oldest_first() -> None:
    async def test() -> None:
        # The first connection answers nothing; the second answers everything, 0.3 s after HELLO.
        monitor = ScriptedMonitor(
            lambda connection, frame: ack_all(connection, frame) if connection > 1 else [],
            pair_delay=lambda connection: 0.3 if connection > 1 else 0.0,
        )
        port = await monitor.start()
        try:
            async with running(make_sensor(port, ticks=40)) as sensor:  # 80 readings
                await until(lambda: sensor.finished and len(monitor.first_seqs(1)) == 50)
                monitor.close(1)  # 1 to 50 are held and sent, 51 to 80 never left the sensor
                await sensor.wait_drained(20)
            assert monitor.connections == 2
            second = [
                s for s in monitor.seen if s.connection == 2 and s.frame["type"] != "HEARTBEAT"
            ]
            assert second[0].frame["type"] == "HELLO"
            assert min(s.t for s in monitor.measurements(2)) >= monitor.pair_sent_at[2]
            # The 50 held readings first, oldest first, and only then the 30 that had been waiting.
            assert monitor.first_seqs(2) == list(range(1, 81))
            assert monitor.seqs(2)[:50] == list(range(1, 51))
        finally:
            await monitor.stop()

    go(test)


# ---- P-18: the wall clock does not move the timers -------------------------------------------


@pytest.mark.rule("P-18", "P-16", "R-ORD-03")
def test_a_jump_of_the_wall_clock_neither_fires_nor_stops_the_answer_timer() -> None:
    async def test() -> None:
        clock = FakeClock(NOW)
        monitor = ScriptedMonitor()
        port = await monitor.start()
        try:
            async with running(make_sensor(port, ticks=1, clock=clock)):
                await until(lambda: len(monitor.times_of(1)) >= 1)
                clock.current = NOW + timedelta(days=1)  # a day forward: nothing is overdue
                await until(lambda: len(monitor.times_of(1)) >= 2)
                clock.current = NOW - timedelta(hours=1)  # an hour back: the timer goes on
                await until(lambda: len(monitor.times_of(1)) >= 3)
            times = monitor.times_of(1)
            gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
            assert all(SENSOR.ack_s - 0.01 <= gap <= SENSOR.ack_s + 0.35 for gap in gaps), gaps
            assert monitor.connections == 1  # nor did it close the connection as "silent"
        finally:
            await monitor.stop()

    go(test)


# ---- what the monitor can say: every wrong value of every field ------------------------------

STAMP = "2026-11-12T18:52:03.000Z"


def _from_the_monitor(**fields: Any) -> dict[str, Any]:
    return {"v": 1, "sent_at": STAMP, **fields}


FROM_THE_MONITOR: dict[str, dict[str, Any]] = {
    "ACK HELLO": _from_the_monitor(type="ACK", ack="HELLO", version=1, monitor="M"),
    "ACK MEASUREMENT": _from_the_monitor(type="ACK", ack="MEASUREMENT", seq=2, status="STORED"),
    "ERROR": _from_the_monitor(type="ERROR", code="OUT_OF_RANGE", detail="x", seq=2),
    "PAIR PAIRED": _from_the_monitor(type="PAIR", status="PAIRED", pairing="P"),
    "PAIR UNPAIRED": _from_the_monitor(type="PAIR", status="UNPAIRED", unpaired_at=STAMP),
    "HEARTBEAT": _from_the_monitor(type="HEARTBEAT", status="OK"),
}
WRONG_VALUES: list[Any] = [
    None, True, False, 0, -1, 1, 2, 2**63, 10**400, 1.5, 2.0, "", "2", "x", [], [2], {}, {"a": 2},
]  # fmt: skip
CASES = [
    (name, field, index)
    for name, message in FROM_THE_MONITOR.items()
    for field in message
    for index in range(len(WRONG_VALUES))
]


def _removed_by(name: str, field: str, value: Any) -> set[int] | None:
    """The held readings (1 to 3) a message with this one field wrong must end; None: either."""
    needed = {"ACK MEASUREMENT": {"type", "ack", "seq"}, "ERROR": {"type", "seq"}}
    if name not in needed:
        return set()  # nothing but ACK and ERROR answer a reading
    if field in ("v", "sent_at"):
        return None  # the sensor may or may not look at these; it must not crash
    if field == "seq":
        return {value} if type(value) is int and value in (1, 2, 3) else set()
    if field in needed[name]:
        return set()  # another type, or another kind of ACK
    return {2}  # a wrong `status`, `code` or `detail` does not make the answer a different one


@pytest.mark.rule("P-06", "P-15", "R-PROTO-01")
@pytest.mark.parametrize(
    ("name", "field", "index"),
    CASES,
    ids=[f"{name}/{field}={WRONG_VALUES[i]!r:.14}" for name, field, i in CASES],
)
def test_whatever_one_field_of_a_monitor_message_holds_the_sensor_does_not_crash_or_lose_a_reading(
    name: str, field: str, index: int
) -> None:
    value = WRONG_VALUES[index]
    client = sensor_with(3)
    sent = feed(client, {**FROM_THE_MONITOR[name], field: value})  # no exception, whatever it is
    removed = {1, 2, 3} - set(client.outbox.seqs())
    expected = _removed_by(name, field, value)
    if name == "PAIR UNPAIRED":
        pass  # it may end readings measured after its time; the next test looks at that
    elif expected is None:
        assert removed <= {2}
    else:
        assert removed == expected, (name, field, value)
    # Only a PAIR with a known status is acknowledged.
    acknowledged = name.startswith("PAIR") and field not in ("type", "status")
    assert (len(sent.frames) == 1) == acknowledged


@pytest.mark.rule("P-10", "P-05", "R-REC-01")
@pytest.mark.parametrize("bad", [None, True, 0, "", "yesterday", "2026-11-12 18:52:03", [], {}])
def test_an_unpaired_with_a_time_the_sensor_cannot_read_means_unpaired_now(bad: Any) -> None:
    client = sensor_with(0)
    feed(client, {"v": 1, "type": "PAIR", "status": "UNPAIRED", "unpaired_at": bad})
    assert client.unpaired_at == client.clock.now() and not client.measuring


# ---- what the monitor can send that is no message at all ------------------------------------


def _frame(body: bytes) -> bytes:
    return len(body).to_bytes(4, "big") + body


def _errors(monitor: ScriptedMonitor, connection: int) -> list[str]:
    return [
        s.frame["code"]
        for s in monitor.seen
        if s.connection == connection and s.frame.get("type") == "ERROR"
    ]


@pytest.mark.rule("P-04", "R-PROTO-01")
def test_rubbish_frames_from_the_monitor_are_answered_with_bad_json_and_the_connection_stays() -> (
    None
):
    rubbish = (b"not json", b"[1, 2]", b'{"a":NaN}', b"\xff\xfe", b'{"a":1,"a":2}', b"1e999")

    async def test() -> None:
        monitor = ScriptedMonitor(ack_all)
        port = await monitor.start()
        try:
            async with running(make_sensor(port, ticks=60)) as sensor:
                await until(lambda: sensor.paired and len(monitor.seqs()) >= 4)
                for body in rubbish:
                    await monitor.send_raw(1, _frame(body))
                await until(lambda: len(_errors(monitor, 1)) >= len(rubbish))
                assert _errors(monitor, 1) == ["BAD_JSON"] * len(rubbish)
                assert sensor.connections == 1 and sensor.connected  # and it went on
                await sensor.wait_drained(20)
            assert monitor.first_seqs() == list(range(1, 121))  # nothing lost on the way
        finally:
            await monitor.stop()

    go(test)


@pytest.mark.rule("P-02", "R-PROTO-01")
@pytest.mark.parametrize("length", [0, 4097, 2**32 - 1])
def test_a_bad_length_from_the_monitor_is_answered_with_bad_length_and_ends_the_connection(
    length: int,
) -> None:
    async def test() -> None:
        monitor = ScriptedMonitor(ack_all)
        port = await monitor.start()
        try:
            async with running(make_sensor(port, ticks=60)) as sensor:
                await until(lambda: sensor.paired and len(monitor.seqs()) >= 4)
                await monitor.send_raw(1, length.to_bytes(4, "big"))
                await until(lambda: sensor.connections >= 2)
                assert _errors(monitor, 1) == ["BAD_LENGTH"]
                await sensor.wait_drained(20)  # it came back and finished
            assert monitor.first_seqs() == list(range(1, 121))
        finally:
            await monitor.stop()

    go(test)


@pytest.mark.rule("P-02", "P-15", "R-REC-01")
def test_answers_that_arrive_in_the_same_read_before_a_bad_length_still_count() -> None:
    """The decoder returns the frames that were whole before the bad length: they are valid."""

    async def test() -> None:
        monitor = ScriptedMonitor()  # answers nothing by itself
        port = await monitor.start()
        try:
            async with running(make_sensor(port, ticks=2)) as sensor:  # seqs 1 to 4
                await until(lambda: sensor.paired and len(monitor.first_seqs()) == 4)
                frames = b"".join(_frame(json.dumps(ack(s)).encode()) for s in (1, 2))
                await monitor.send_raw(1, frames + (0).to_bytes(4, "big"))
                await until(lambda: sensor.connections >= 2)
                assert sensor.answers["STORED"] == 2  # read, then the connection was ended
                assert sensor.outbox.seqs() == [3, 4]
        finally:
            await monitor.stop()

    go(test)


@pytest.mark.rule("P-18", "P-19", "R-ORD-03")
def test_a_monitor_that_accepts_and_says_nothing_is_left_after_the_silent_time_by_the_timer() -> (
    None
):
    async def test() -> None:
        monitor = ScriptedMonitor(mute=True)
        port = await monitor.start()
        try:
            async with running(make_sensor(port, ticks=0)) as sensor:
                await until(lambda: sensor.connections >= 2, limit=5)
            hellos = [s.t for s in monitor.seen if s.frame["type"] == "HELLO"]
            assert SENSOR.silent_s - 0.05 <= hellos[1] - hellos[0] <= SENSOR.silent_s + 0.6
        finally:
            await monitor.stop()

    go(test)
