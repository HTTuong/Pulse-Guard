"""The rules of docs/protocol.md as the patient monitor keeps them, rule by rule (d258).

Each test says which rule it checks with `@pytest.mark.rule(...)`; `test_rule_coverage.py` makes
sure no rule is left without a test. Rules about bytes and timers are checked over a real TCP
connection, rules about what a message may contain with a `Session` (no I/O, so hundreds of
variants run in a second). The sensor's side of the protocol (P-15 to P-20) is d259.
"""

import asyncio
import json
import struct
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from pulseguard.clock import to_wire
from pulseguard.monitor.buffer import Entry, MemoryBuffer, ReadingBuffer, StoreResult
from pulseguard.monitor.pairing import StaticPairing
from tests.monitor.helpers import (
    DEVICE,
    NOW,
    Rig,
    at,
    code_of,
    heartbeat,
    hello,
    measurement,
    raw,
    run,
)
from tests.monitor.test_server import FAST, scenario
from tests.monitor.test_server import Rig as TcpRig
from tests.protocol.rulemap import error_codes_in_doc

# ---- P-01, P-02, P-03: frames over TCP -----------------------------------------------------


@pytest.mark.rule("P-01", "REQ-CON-01")
def test_a_frame_is_a_four_byte_big_endian_length_then_exactly_that_many_bytes_of_json() -> None:
    async def go(rig: TcpRig) -> None:
        reader, writer = await asyncio.open_connection("127.0.0.1", rig.port)
        body = raw(hello())
        writer.write(struct.pack(">I", len(body)) + body)
        await writer.drain()
        (length,) = struct.unpack(">I", await asyncio.wait_for(reader.readexactly(4), 2))
        payload = await asyncio.wait_for(reader.readexactly(length), 2)
        assert json.loads(payload.decode("utf-8"))["ack"] == "HELLO"
        writer.close()

    scenario(go)


@pytest.mark.rule("P-01", "P-02", "REQ-CON-01")
def test_a_length_in_little_endian_is_not_a_length_the_monitor_accepts() -> None:
    async def go(rig: TcpRig) -> None:
        async with rig.client() as client:
            body = raw(hello())
            await client.send_bytes(struct.pack("<I", len(body)) + body)  # 140 becomes 0x8c000000
            assert (await client.recv())["code"] == "BAD_LENGTH"
            assert await client.closed_within(1.0) is not None

    scenario(go)


def padded_hello(size: int) -> bytes:
    """A HELLO of exactly `size` bytes: an unknown field is ignored (P-06), so it can be padding."""
    body = raw(hello(pad=""))
    return raw(hello(pad="x" * (size - len(body))))


@pytest.mark.rule("P-02", "REQ-CON-01")
def test_a_frame_of_exactly_4096_bytes_is_read_and_one_of_4097_is_refused() -> None:
    assert len(padded_hello(4096)) == 4096

    async def go(rig: TcpRig) -> None:
        async with rig.client() as client:
            await client.send_bytes(struct.pack(">I", 4096) + padded_hello(4096))
            assert (await client.recv())["ack"] == "HELLO"
        async with rig.client() as client:
            await client.send_bytes(struct.pack(">I", 4097) + b"x" * 4097)
            assert (await client.recv())["code"] == "BAD_LENGTH"
            assert await client.closed_within(1.0) is not None

    scenario(go)


@pytest.mark.rule("P-02", "REQ-CON-01", "R-PROTO-01")
@pytest.mark.parametrize("length", [0, 4097, 65536, 2**31, 2**32 - 1])
def test_a_length_outside_1_to_4096_gets_bad_length_without_waiting_for_the_bytes(
    length: int,
) -> None:
    async def go(rig: TcpRig) -> None:
        async with rig.client() as client:
            await client.send_bytes(struct.pack(">I", length))  # the body never comes
            assert (await client.recv(1.0))["code"] == "BAD_LENGTH"
            assert await client.closed_within(1.0) is not None

    scenario(go)


@pytest.mark.rule("P-02", "REQ-CON-01")
def test_a_frame_that_arrived_whole_before_a_bad_length_is_still_answered() -> None:
    async def go(rig: TcpRig) -> None:
        async with rig.client() as client:
            await client.send_bytes(struct.pack(">I", len(raw(hello()))) + raw(hello()))
            await client.send_bytes(struct.pack(">I", 0))
            assert (await client.recv())["ack"] == "HELLO"
            assert (await client.recv())["code"] == "BAD_LENGTH"

    scenario(go)


@pytest.mark.rule("P-03", "REQ-CON-01")
def test_a_frame_split_inside_its_length_and_again_inside_its_body_is_read() -> None:
    async def go(rig: TcpRig) -> None:
        async with rig.client() as client:
            data = struct.pack(">I", len(raw(hello()))) + raw(hello())
            for part in (data[:2], data[2:4], data[4:50], data[50:]):
                await client.send_bytes(part)
                await asyncio.sleep(0.02)
            assert (await client.recv())["ack"] == "HELLO"

    scenario(go)


@pytest.mark.rule("P-03", "REQ-CON-01")
def test_two_whole_frames_and_half_of_a_third_in_one_write_are_answered_as_they_complete() -> None:
    def frame(seq: int) -> bytes:
        return struct.pack(">I", len(raw(measurement(seq)))) + raw(measurement(seq))

    async def go(rig: TcpRig) -> None:
        async with rig.client() as client:
            await client.connect_and_pair()
            third = frame(3)
            await client.send_bytes(frame(1) + frame(2) + third[:30])
            assert [(await client.recv_type("ACK"))["seq"] for _ in range(2)] == [1, 2]
            await asyncio.sleep(0.15)  # shorter than the 0.4 s a started frame may take
            await client._fill(0.05)  # noqa: SLF001 - read what the monitor sent meanwhile
            assert [m for m in client.queue if m["type"] == "ACK"] == []  # the third is not whole
            await client.send_bytes(third[30:])
            assert (await client.recv_type("ACK"))["seq"] == 3

    scenario(go)


@pytest.mark.rule("P-03", "REQ-CON-01")
def test_a_frame_that_has_started_and_is_not_finished_in_time_closes_the_connection() -> None:
    async def go(rig: TcpRig) -> None:
        async with rig.client() as client:
            await client.send_bytes(struct.pack(">I", 100) + b"{" * 10)
            closed = await client.closed_within(5 * FAST.frame_s)
            assert closed is not None and closed < 5 * FAST.frame_s

    scenario(go)


# ---- P-04: what the JSON may be --------------------------------------------------------------

NOT_JSON_OBJECTS = {
    "invalid utf-8": b"\xff\xfe\xfd",
    "overlong utf-8": b"\xc0\xaf",
    "an encoded surrogate": b'{"a":"\xed\xa0\x80"}',
    "not json": b"not json",
    "cut off": b'{"type":"HELLO"',
    "single quotes": b"{'type':'HELLO'}",
    "trailing comma": b'{"a":1,}',
    "an array": b"[]",
    "a string": b'"HELLO"',
    "a number": b"123",
    "null": b"null",
    "true": b"true",
    "two objects": b'{"a":1}{"b":2}',
    "an object and more": b'{"a":1} x',
    "NaN": b'{"a":NaN}',
    "Infinity": b'{"a":Infinity}',
    "-Infinity": b'{"a":-Infinity}',
    "1e999": b'{"a":1e999}',
    "-1e999": b'{"a":-1e999}',
    "1e999 deep inside": b'{"a":[{"b":1e999}]}',
    "a repeated key": b'{"v":1,"v":2}',
    "a repeated key with the same value": b'{"v":1,"v":1}',
    "a repeated key in an inner object": b'{"a":{"b":1,"b":2}}',
    # Too long to arrive as a frame (P-02), so it is given to the decoder directly: it must hold
    # on its own, because the length limit is not what keeps the parser from recursing.
    "nested 20000 deep": b'{"a":' + b"[" * 20000 + b"]" * 20000 + b"}",
}


@pytest.mark.rule("P-04", "REQ-CON-01", "R-PROTO-01", "R-INPUT-01")
@pytest.mark.parametrize("body", list(NOT_JSON_OBJECTS.values()), ids=list(NOT_JSON_OBJECTS))
def test_a_body_that_is_not_one_strict_json_object_gets_bad_json_and_the_connection_stays(
    body: bytes,
) -> None:
    rig = Rig()
    reply = rig.send(body)
    assert code_of(reply) == "BAD_JSON" and not reply.close
    assert rig.send(hello()).messages[0]["ack"] == "HELLO"  # still usable


@pytest.mark.rule("P-04", "REQ-CON-01")
def test_whitespace_unicode_escapes_and_any_order_of_keys_are_fine() -> None:
    rig = Rig()
    body = json.dumps(hello(), indent=2, ensure_ascii=True).encode("utf-8")
    assert rig.send(body).messages[0]["ack"] == "HELLO"
    shuffled = dict(reversed(list(hello(device="SN-PO-0001").items())))
    assert Rig().send(json.dumps(shuffled).encode()).messages[0]["ack"] == "HELLO"
    escaped = b'{"v":1,"type":"HEARTBEAT","status":"\\u004fK","sent_at":"' + at().encode() + b'"}'
    other = Rig()
    other.connect()
    assert other.send(escaped).messages == []  # "OK" is "OK"


@pytest.mark.rule("P-04", "P-11", "R-INPUT-01")
def test_an_integer_too_large_for_a_double_is_refused_by_the_field_it_is_in_not_by_a_crash() -> (
    None
):
    rig = Rig()
    rig.connect()
    big = 10**400
    assert code_of(rig.send(measurement(1, value=big))) == "OUT_OF_RANGE"
    assert code_of(rig.send(measurement(2, value=-big))) == "OUT_OF_RANGE"
    assert code_of(rig.send(measurement(big))) == "BAD_FIELD"
    assert rig.buffer.readings == {}


# ---- P-05: times -----------------------------------------------------------------------------

BAD_TIMES: list[object] = [
    "2026-11-12T18:52:03Z",  # no milliseconds
    "2026-11-12T18:52:03.0Z",
    "2026-11-12T18:52:03.00Z",
    "2026-11-12T18:52:03.000000Z",  # more than milliseconds
    "2026-11-12T18:52:03.000+00:00",  # an offset, even a zero one
    "2026-11-12T20:52:03.000+02:00",
    "2026-11-12T18:52:03.000",  # no zone
    "2026-11-12 18:52:03.000Z",
    "2026-11-12t18:52:03.000z",
    "2026-11-12T18:52:03.000Z ",
    " 2026-11-12T18:52:03.000Z",
    "2026-11-12T18:52:03.000Z\n",
    "2026-02-30T18:52:03.000Z",  # a day that does not exist
    "2026-13-01T18:52:03.000Z",
    "2026-11-12T24:00:00.000Z",
    "2026-11-12T18:60:03.000Z",
    "2026-11-12T18:52:60.000Z",  # a leap second
    "2026-11-12T١٨:٥٢:٠٣.000Z",  # good date and milliseconds, the time in other digits
    "٢٠٢٦-١١-١٢T١٨:٥٢:٠٣.٠٠٠Z",  # digits of another script
    "20261112T185203.000Z",
    "",
    "now",
    0,
    1731437523,
    None,
    True,
    [],
    {},
]


@pytest.mark.rule("P-05", "REQ-MEA-01", "R-TIME-01")
@pytest.mark.parametrize("bad", BAD_TIMES, ids=[repr(t) for t in BAD_TIMES])
def test_a_time_that_is_not_utc_with_milliseconds_and_z_gets_bad_time(bad: object) -> None:
    hello_rig = Rig()
    assert code_of(hello_rig.send(hello(sent_at=bad))) == "BAD_TIME"
    rig = Rig()
    rig.connect()
    assert code_of(rig.send(heartbeat(sent_at=bad))) == "BAD_TIME"
    reply = rig.send(measurement(7, measured_at=bad))
    assert code_of(reply) == "BAD_TIME" and reply.messages[0]["seq"] == 7
    assert rig.buffer.readings == {}


@pytest.mark.rule("P-05", "REQ-MEA-01")
@pytest.mark.parametrize("good", ["2026-11-12T18:52:03.000Z", "2026-11-12T18:52:03.999Z"])
def test_a_time_in_exactly_the_wire_form_is_accepted(good: str) -> None:
    rig = Rig()
    rig.connect()
    assert rig.send(heartbeat(sent_at=good)).messages == []
    assert (
        rig.send(measurement(1, measured_at=good, sent_at=good)).messages[0]["status"] == "STORED"
    )


@pytest.mark.rule("P-05", "P-11")
@pytest.mark.parametrize("sent_at", ["0001-01-01T00:00:00.000Z", "9999-12-31T23:59:59.999Z"])
def test_sent_at_is_checked_for_its_form_only_the_window_is_for_measured_at(sent_at: str) -> None:
    rig = Rig()
    rig.connect()
    assert rig.send(heartbeat(sent_at=sent_at)).messages == []


# ---- P-06: missing, wrong, unknown, extra ----------------------------------------------------

REQUIRED = {
    "HELLO": ["v", "type", "sent_at", "device", "device_type", "parameters", "versions"],
    "MEASUREMENT": [
        "v",
        "type",
        "sent_at",
        "device",
        "seq",
        "parameter",
        "value",
        "unit",
        "measured_at",
    ],  # fmt: skip
    "HEARTBEAT": ["v", "type", "sent_at", "status"],
}


def a_message(kind: str) -> dict[str, Any]:
    return {"HELLO": hello, "MEASUREMENT": measurement, "HEARTBEAT": heartbeat}[kind]()


def a_connected_rig(kind: str) -> Rig:
    rig = Rig()
    if kind != "HELLO":
        rig.connect()
    return rig


@pytest.mark.rule("P-06", "REQ-CON-01", "R-PROTO-01")
@pytest.mark.parametrize(
    ("kind", "field"), [(k, f) for k, fields in REQUIRED.items() for f in fields]
)
def test_a_missing_required_field_gets_missing_field_naming_it(kind: str, field: str) -> None:
    rig = a_connected_rig(kind)
    message = a_message(kind)
    del message[field]
    reply = rig.send(message)
    assert code_of(reply) == "MISSING_FIELD" and field in reply.messages[0]["detail"]
    assert not reply.close


@pytest.mark.rule("P-06", "REQ-CON-01")
def test_a_missing_field_of_a_measurement_names_the_seq_when_the_seq_is_known() -> None:
    rig = a_connected_rig("MEASUREMENT")
    message = measurement(9)
    del message["unit"]
    assert rig.send(message).messages[0]["seq"] == 9


WRONG_VALUES: list[Any] = [
    None, True, False, 0, -1, 1.5, "", "x", [], [1], {}, {"a": 1}, 10**400, -(10**400), 1e308,
]  # fmt: skip


@pytest.mark.rule("P-06", "REQ-CON-01", "R-PROTO-01", "R-INPUT-01")
@pytest.mark.parametrize("kind", list(REQUIRED))
def test_whatever_one_field_holds_the_monitor_answers_one_ack_or_error_and_does_not_fail(
    kind: str,
) -> None:
    codes = error_codes_in_doc()
    for field in REQUIRED[kind]:
        for wrong in WRONG_VALUES:
            rig = a_connected_rig(kind)
            reply = rig.send({**a_message(kind), field: wrong})  # must not raise
            assert len(reply.messages) <= 1, (field, wrong)
            for message in reply.messages:
                assert message["type"] in ("ACK", "ERROR"), (field, wrong)
                assert message["type"] == "ACK" or message["code"] in codes, (field, wrong)
            assert reply.close is False or (kind, field) == ("HELLO", "versions"), (field, wrong)


@pytest.mark.rule("P-06", "REQ-CON-01")
@pytest.mark.parametrize(
    ("kind", "field", "wrong", "code"),
    [
        ("HELLO", "device", 7, "BAD_FIELD"),
        ("HELLO", "device", "  ", "BAD_FIELD"),
        ("HELLO", "device_type", "THERMOMETER", "BAD_FIELD"),
        ("HELLO", "device_type", ["PULSE_OXIMETER"], "BAD_FIELD"),
        ("HELLO", "parameters", ["RR"], "BAD_FIELD"),  # does not fit a pulse oximeter
        ("HELLO", "parameters", "PR", "BAD_FIELD"),
        ("MEASUREMENT", "parameter", "RR", "BAD_FIELD"),  # not one of the HELLO parameters
        ("MEASUREMENT", "parameter", ["PR"], "BAD_FIELD"),
        ("MEASUREMENT", "value", "72", "BAD_FIELD"),
        ("MEASUREMENT", "value", True, "BAD_FIELD"),
        ("MEASUREMENT", "value", None, "BAD_FIELD"),
        ("MEASUREMENT", "seq", 0, "BAD_FIELD"),
        ("MEASUREMENT", "seq", -3, "BAD_FIELD"),
        ("MEASUREMENT", "seq", 1.5, "BAD_FIELD"),
        ("MEASUREMENT", "seq", "1", "BAD_FIELD"),
        ("MEASUREMENT", "seq", True, "BAD_FIELD"),
        ("MEASUREMENT", "device", "SN-PO-0002", "WRONG_DEVICE"),
        ("MEASUREMENT", "unit", "bpm", "BAD_UNIT"),
        ("MEASUREMENT", "unit", 5, "BAD_UNIT"),
        ("HEARTBEAT", "status", "FINE", "BAD_FIELD"),
        ("HEARTBEAT", "status", ["OK"], "BAD_FIELD"),
        ("HEARTBEAT", "status", 1, "BAD_FIELD"),
        ("HEARTBEAT", "type", ["HEARTBEAT"], "BAD_FIELD"),
        ("HEARTBEAT", "type", {}, "BAD_FIELD"),
    ],
)
def test_a_field_with_a_value_that_is_not_allowed_gets_the_code_the_document_gives(
    kind: str, field: str, wrong: object, code: str
) -> None:
    rig = a_connected_rig(kind)
    assert code_of(rig.send({**a_message(kind), field: wrong})) == code


@pytest.mark.rule("P-06", "REQ-CON-01")
def test_a_second_hello_is_bad_field_and_the_first_one_still_counts() -> None:
    rig = a_connected_rig("MEASUREMENT")
    reply = rig.send(hello(device="SN-PO-0002"))
    assert code_of(reply) == "BAD_FIELD" and not reply.close
    assert rig.send(measurement(1)).messages[0]["status"] == "STORED"  # still SN-PO-0001


@pytest.mark.rule("P-06", "REQ-CON-01")
@pytest.mark.parametrize("kind", ["FOO", "", "hello", "Measurement", "PAIRED", "PING"])
def test_an_unknown_type_gets_unknown_type_and_the_connection_stays(kind: str) -> None:
    rig = a_connected_rig("MEASUREMENT")
    reply = rig.send(heartbeat(type=kind))
    assert code_of(reply) == "UNKNOWN_TYPE" and not reply.close


@pytest.mark.rule("P-06", "P-10", "REQ-CON-01")
def test_a_pair_sent_by_a_sensor_gets_unknown_type_but_an_ack_or_an_error_is_taken() -> None:
    rig = a_connected_rig("MEASUREMENT")
    pair = {"v": 1, "type": "PAIR", "status": "PAIRED", "pairing": "x", "sent_at": at()}
    assert code_of(rig.send(pair)) == "UNKNOWN_TYPE"
    ack = {"v": 1, "type": "ACK", "ack": "PAIR", "sent_at": at()}
    assert rig.send(ack).messages == []  # P-10: the sensor answers a PAIR with ACK
    error = {"v": 1, "type": "ERROR", "code": "BAD_JSON", "detail": "x", "sent_at": at()}
    assert rig.send(error).messages == []  # an ERROR is not answered with an ERROR


@pytest.mark.rule("P-06", "REQ-CON-01")
@pytest.mark.parametrize("kind", list(REQUIRED))
def test_fields_that_are_not_listed_are_ignored_so_a_newer_sender_can_add_some(kind: str) -> None:
    extra = {"future": {"a": [1, None]}, "x_trace": "abc"}
    plain = a_connected_rig(kind).send(a_message(kind))
    with_extra = a_connected_rig(kind).send({**a_message(kind), **extra})
    assert with_extra.messages == plain.messages and not with_extra.close


# ---- P-07: versions --------------------------------------------------------------------------


@pytest.mark.rule("P-07", "REQ-CON-01")
@pytest.mark.parametrize(
    ("offered", "answer"), [([1], 1), ([1, 2, 3], 1), ([0, 1], 1), ([3, 1], 1)]
)
def test_the_monitor_answers_with_the_highest_version_both_speak(
    offered: list[int], answer: int
) -> None:
    reply = Rig().send(hello(versions=offered))
    assert reply.messages[0]["ack"] == "HELLO" and reply.messages[0]["version"] == answer


@pytest.mark.rule("P-07", "REQ-CON-01")
@pytest.mark.parametrize("offered", [[2], [0], [], [2, 3, 4]])
def test_no_common_version_gets_unsupported_version_and_the_connection_closes(
    offered: list[int],
) -> None:
    reply = Rig().send(hello(versions=offered))
    assert code_of(reply) == "UNSUPPORTED_VERSION" and reply.close


@pytest.mark.rule("P-07", "P-06", "REQ-CON-01")
@pytest.mark.parametrize("offered", [["1"], [1.0], [True], [None], "1", 1, {"1": 1}, [[1]]])
def test_versions_that_are_not_a_list_of_integers_are_bad_field(offered: object) -> None:
    reply = Rig().send(hello(versions=offered))
    assert code_of(reply) == "BAD_FIELD" and not reply.close


@pytest.mark.rule("P-07", "P-06", "REQ-CON-01")
@pytest.mark.parametrize("version", [True, 1.0, "1", None, [1], {}])
def test_the_v_of_a_hello_must_be_the_integer_itself_but_is_not_compared_with_versions(
    version: object,
) -> None:
    assert code_of(Rig().send(hello(v=version))) == "BAD_FIELD"


@pytest.mark.rule("P-07", "REQ-CON-01")
@pytest.mark.parametrize("version", [0, 1, 2, 7])
def test_any_integer_v_in_a_hello_is_taken_and_the_version_comes_from_versions(
    version: int,
) -> None:
    (ack,) = Rig().send(hello(v=version, versions=[1])).messages
    assert (ack["ack"], ack["version"], ack["v"]) == ("HELLO", 1, 1)


@pytest.mark.rule("P-07", "REQ-CON-01")
@pytest.mark.parametrize("version", [2, 0, -1, True, 1.0, "1", None, [1], {"v": 1}])
def test_a_later_frame_with_another_v_is_refused_alone_and_the_connection_stays(
    version: object,
) -> None:
    rig = a_connected_rig("MEASUREMENT")
    for message in (measurement(1, v=version), heartbeat(v=version)):
        reply = rig.send(message)
        assert code_of(reply) == "UNSUPPORTED_VERSION" and not reply.close
    assert rig.buffer.readings == {}
    assert rig.send(measurement(1)).messages[0]["status"] == "STORED"


# ---- P-08, P-09: HELLO first, then pairing ---------------------------------------------------


@pytest.mark.rule("P-08", "REQ-CON-01")
def test_the_ack_of_a_valid_hello_carries_the_version_and_the_monitors_serial() -> None:
    (ack,) = Rig().send(hello()).messages
    assert (ack["type"], ack["ack"], ack["version"], ack["monitor"]) == (
        "ACK", "HELLO", 1, "MON-0001"
    )  # fmt: skip


@pytest.mark.rule("P-08", "REQ-CON-01")
@pytest.mark.parametrize("kind", ["MEASUREMENT", "HEARTBEAT", "ACK", "ERROR", "PAIR"])
def test_any_frame_but_hello_before_hello_gets_hello_first_and_a_later_hello_still_works(
    kind: str,
) -> None:
    rig = Rig()
    reply = rig.send(
        {"v": 1, "type": kind, "status": "OK", "sent_at": at(), **measurement(1)} | {"type": kind}
    )
    assert code_of(reply) == "HELLO_FIRST" and not reply.close
    assert rig.send(hello()).messages[0]["ack"] == "HELLO"


@pytest.mark.rule("P-08", "REQ-CON-01")
def test_no_hello_within_five_seconds_of_connecting_closes_the_connection() -> None:
    async def go(rig: TcpRig) -> None:
        async with rig.client() as client:
            closed = await client.closed_within(5 * FAST.hello_s)
            assert closed is not None and FAST.hello_s <= closed < 5 * FAST.hello_s

    scenario(go)


@pytest.mark.rule("P-09", "REQ-DEV-05")
def test_not_paired_is_sent_once_the_connection_stays_and_pair_follows_when_the_backend_pairs() -> (
    None
):
    async def go(rig: TcpRig) -> None:
        async with rig.client() as client:
            await client.send(hello())
            assert (await client.recv())["ack"] == "HELLO"
            assert (await client.recv_type("ERROR"))["code"] == "NOT_PAIRED"
            for _ in range(6):  # six checks of the backend, still no PAIR; heartbeats keep it open
                await client.send(heartbeat())
                await asyncio.sleep(FAST.pair_check_s)
            assert isinstance(rig.server.pairing, StaticPairing)
            rig.server.pairing.pair(DEVICE, "pr-7f3a")
            seen: list[dict[str, Any]] = []
            while not any(m["type"] == "PAIR" for m in seen):
                seen.append(await client.recv())
            assert [m["code"] for m in seen if m["type"] == "ERROR"] == []  # not said again
            assert seen[-1]["status"] == "PAIRED" and seen[-1]["pairing"] == "pr-7f3a"

    scenario(go, pairs={})


@pytest.mark.rule("P-09", "REQ-DEV-05", "R-ISO-01")
def test_a_measurement_before_pair_is_not_paired_with_its_seq_and_nothing_is_kept() -> None:
    rig = Rig(paired=False)
    rig.send(hello())
    reply = rig.send(measurement(4))
    assert code_of(reply) == "NOT_PAIRED" and reply.messages[0]["seq"] == 4
    assert rig.buffer.readings == {}


# ---- P-10: the sensor's answer and the half-open range ---------------------------------------


@pytest.mark.rule("P-10", "REQ-MEA-06", "R-ISO-01")
def test_the_unassignment_time_is_half_open_one_millisecond_before_is_kept_the_time_is_not() -> (
    None
):
    rig = Rig()
    rig.connect()
    when = NOW - timedelta(seconds=10)
    rig.pairing.unpair(DEVICE, when)
    (frame,) = run(rig.session.check_pairing())
    assert (frame["status"], frame["unpaired_at"]) == ("UNPAIRED", to_wire(when))
    before = to_wire(when - timedelta(milliseconds=1))
    assert rig.send(measurement(1, measured_at=before)).messages[0]["status"] == "STORED"
    assert code_of(rig.send(measurement(2, measured_at=to_wire(when)))) == "NOT_PAIRED"


# ---- P-11: the plausible range and the time window -------------------------------------------


@pytest.mark.rule("P-11", "REQ-MEA-02", "R-INPUT-01")
@pytest.mark.parametrize(
    ("parameter", "unit", "value", "stored"),
    [
        ("PR", "beats/min", 0, True), ("PR", "beats/min", 300, True),
        ("PR", "beats/min", 300.04, True), ("PR", "beats/min", 300.05, False),
        ("PR", "beats/min", -0.04, True), ("PR", "beats/min", -0.05, False),
        ("PR", "beats/min", 412, False), ("PR", "beats/min", 1e308, False),
        ("SPO2", "%", 0, True), ("SPO2", "%", 100, True), ("SPO2", "%", 101, False),
        ("SPO2", "%", 97.0, True), ("SPO2", "%", 97.5, False), ("SPO2", "%", 96.96, True),
        ("RR", "breaths/min", 0, True), ("RR", "breaths/min", 120, True),
        ("RR", "breaths/min", 120.1, False), ("RR", "breaths/min", -1, False),
    ],
)  # fmt: skip
def test_the_plausible_range_is_inclusive_and_judged_on_the_value_as_stored(
    parameter: str, unit: str, value: float, stored: bool
) -> None:
    rig = Rig()
    rig.send(hello(device_type="RESPIRATION", parameters=["RR"]) if parameter == "RR" else hello())
    run(rig.session.check_pairing())
    reply = rig.send(measurement(1, parameter=parameter, unit=unit, value=value))
    if stored:
        assert reply.messages[0]["status"] == "STORED"
    else:
        assert code_of(reply) == "OUT_OF_RANGE" and reply.messages[0]["seq"] == 1


@pytest.mark.rule("P-11", "REQ-MEA-02")
@pytest.mark.parametrize(
    ("parameter", "unit"),
    [("PR", "bpm"), ("PR", "%"), ("PR", ""), ("SPO2", "beats/min"), ("PR", "BEATS/MIN")],
)
def test_a_unit_that_is_not_the_one_of_the_parameter_gets_bad_unit(
    parameter: str, unit: str
) -> None:
    rig = a_connected_rig("MEASUREMENT")
    reply = rig.send(measurement(1, parameter=parameter, unit=unit))
    assert code_of(reply) == "BAD_UNIT" and reply.messages[0]["seq"] == 1


@pytest.mark.rule("P-11", "REQ-MEA-05", "R-ORD-03")
@pytest.mark.parametrize(
    ("offset", "accepted"),
    [
        (timedelta(seconds=60), True),
        (timedelta(seconds=60, milliseconds=1), False),
        (timedelta(0), True),
        (-timedelta(hours=24), True),
        (-timedelta(hours=24, milliseconds=1), False),
    ],
)
def test_the_window_is_60_seconds_ahead_and_24_hours_behind_the_monitors_clock(
    offset: timedelta, accepted: bool
) -> None:
    rig = a_connected_rig("MEASUREMENT")
    reply = rig.send(measurement(1, measured_at=to_wire(NOW + offset)))
    assert (reply.messages[0]["type"] == "ACK") is accepted
    if not accepted:
        assert code_of(reply) == "BAD_TIME"


# ---- P-12: an ACK is a promise ---------------------------------------------------------------


@pytest.mark.rule("P-12", "REQ-CON-03", "R-REC-01")
def test_after_an_ack_a_new_buffer_opened_on_the_same_file_has_the_reading(tmp_path: Path) -> None:
    path = str(tmp_path / "monitor.sqlite3")
    rig = Rig()
    rig.session.buffer = ReadingBuffer(path)
    rig.connect()
    assert rig.send(measurement(5, value=72.4)).messages[0]["status"] == "STORED"
    reopened = ReadingBuffer(path)  # as after a restart of the monitor
    assert reopened.readings[DEVICE][5].value == Decimal("72.4")


class BrokenBuffer(MemoryBuffer):
    def store(self, device: str, seq: int, entry: Entry) -> tuple[StoreResult, bool]:
        raise OSError("disk full")


@pytest.mark.rule("P-12", "REQ-CON-03", "R-REC-01")
def test_when_the_reading_cannot_be_kept_no_ack_is_made() -> None:
    rig = Rig()
    rig.connect()
    rig.session.buffer = BrokenBuffer()
    with pytest.raises(OSError):  # the server catches it, and the sensor gets nothing (P-16)
        rig.send(measurement(1))


@pytest.mark.rule("P-12", "P-14", "REQ-CON-03")
def test_stored_for_a_new_reading_and_duplicate_for_one_the_monitor_has() -> None:
    rig = a_connected_rig("MEASUREMENT")
    assert rig.send(measurement(1)).messages[0]["status"] == "STORED"
    ack = rig.send(measurement(1)).messages[0]
    assert (ack["type"], ack["ack"], ack["seq"], ack["status"]) == (
        "ACK",
        "MEASUREMENT",
        1,
        "DUPLICATE",
    )


# ---- P-13: heartbeats ------------------------------------------------------------------------


@pytest.mark.rule("P-13", "REQ-ALM-05")
@pytest.mark.parametrize("status", ["OK", "NO_SIGNAL"])
def test_a_heartbeat_with_ok_or_no_signal_is_taken_without_an_answer(status: str) -> None:
    rig = a_connected_rig("HEARTBEAT")
    assert rig.send(heartbeat(status=status)).messages == []
    assert rig.session.signal == status


@pytest.mark.rule("P-13", "REQ-CON-05")
def test_the_monitor_sends_its_own_heartbeat_with_ok_whatever_the_sensor_does() -> None:
    beat = a_connected_rig("HEARTBEAT").session.heartbeat()
    assert (beat["type"], beat["status"], beat["v"]) == ("HEARTBEAT", "OK", 1)


# ---- P-14: sequence numbers ------------------------------------------------------------------


@pytest.mark.rule("P-14", "REQ-MEA-03", "R-ORD-04")
@pytest.mark.parametrize(
    "change",
    [
        {"value": 73},
        {"parameter": "SPO2", "unit": "%"},
        {"measured_at": at(1)},
        {"value": 72.1},
    ],
)
def test_the_same_seq_with_other_content_is_a_conflict_and_the_first_reading_is_kept(
    change: dict[str, Any],
) -> None:
    rig = a_connected_rig("MEASUREMENT")
    rig.send(measurement(1))
    reply = rig.send(measurement(1, **change))
    assert code_of(reply) == "SEQ_CONFLICT" and reply.messages[0]["seq"] == 1
    assert rig.buffer.conflicts == 1 and len(rig.buffer.readings[DEVICE]) == 1
    assert rig.buffer.readings[DEVICE][1].value == 72


@pytest.mark.rule("P-14", "REQ-MEA-03")
def test_a_resend_is_a_duplicate_stored_once_and_the_value_is_compared_as_stored() -> None:
    rig = a_connected_rig("MEASUREMENT")
    assert rig.send(measurement(1, value=72.04)).messages[0]["status"] == "STORED"
    assert rig.send(measurement(1, value=72.0)).messages[0]["status"] == "DUPLICATE"  # both 72.0
    assert rig.send(measurement(1, value=72.04)).messages[0]["status"] == "DUPLICATE"
    assert len(rig.buffer.readings[DEVICE]) == 1


@pytest.mark.rule("P-14", "REQ-MEA-04", "R-ORD-02")
def test_readings_may_arrive_in_any_order_and_all_are_kept() -> None:
    rig = a_connected_rig("MEASUREMENT")
    for seq in (3, 1, 2):
        assert rig.send(measurement(seq, measured_at=at(seq))).messages[0]["status"] == "STORED"
    assert sorted(rig.buffer.readings[DEVICE]) == [1, 2, 3]
    assert rig.buffer.gaps == 1  # the 3 that came first left a hole at 1 and 2, seen as one jump


@pytest.mark.rule("P-14", "R-ORD-01")
def test_a_gap_in_seq_is_counted_and_not_refused() -> None:
    rig = a_connected_rig("MEASUREMENT")
    assert rig.send(measurement(1)).messages[0]["status"] == "STORED"
    assert rig.buffer.gaps == 0
    assert rig.send(measurement(5)).messages[0]["status"] == "STORED"  # 2, 3 and 4 never came
    assert rig.buffer.gaps == 1


@pytest.mark.rule("P-14", "R-ORD-04")
def test_seq_counts_across_parameters_so_two_parameters_cannot_share_a_number() -> None:
    rig = a_connected_rig("MEASUREMENT")
    assert rig.send(measurement(1, parameter="PR")).messages[0]["status"] == "STORED"
    assert (
        rig.send(measurement(2, parameter="SPO2", unit="%", value=97)).messages[0]["status"]
        == "STORED"
    )
    assert rig.buffer.gaps == 0
    assert code_of(rig.send(measurement(2, parameter="PR"))) == "SEQ_CONFLICT"


@pytest.mark.rule("P-14", "REQ-MEA-03")
def test_seq_belongs_to_a_device_so_two_sensors_may_use_the_same_numbers() -> None:
    first = a_connected_rig("MEASUREMENT")
    assert first.send(measurement(1)).messages[0]["status"] == "STORED"
    second_hello = hello(device="SN-PO-0002")
    other = Rig()
    other.buffer, other.session.buffer = first.buffer, first.buffer
    other.pairing.pairs["SN-PO-0002"] = "pr-2"
    other.send(second_hello)
    run(other.session.check_pairing())
    reply = other.send(measurement(1, device="SN-PO-0002"))
    assert reply.messages[0]["status"] == "STORED"
    assert sorted(first.buffer.readings) == ["SN-PO-0001", "SN-PO-0002"]


@pytest.mark.rule("P-14", "P-06", "R-INPUT-01")
@pytest.mark.parametrize("seq", [2**63, 2**63 + 1, 2**64, 10**400])
def test_a_seq_the_buffer_cannot_hold_gets_bad_field_not_a_dead_connection(seq: int) -> None:
    rig = a_connected_rig("MEASUREMENT")
    reply = rig.send(measurement(seq))
    assert code_of(reply) == "BAD_FIELD" and not reply.close and "seq" not in reply.messages[0]
    assert rig.send(measurement(2**63 - 1)).messages[0]["status"] == "STORED"
