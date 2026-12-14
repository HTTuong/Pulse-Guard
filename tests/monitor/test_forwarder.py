"""The forwarder and the backend pairing source against a scripted HTTP backend (no database)."""

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest

from pulseguard.monitor.backend import BackendPairing, Forwarder, make_client
from pulseguard.monitor.buffer import Entry, ReadingBuffer
from pulseguard.monitor.pairing import Pairing
from tests.conftest import FakeClock

pytestmark = pytest.mark.rule("REQ-CON-03", "REQ-DEV-05")

T0 = datetime(2026, 11, 12, 18, 52, 0, tzinfo=UTC)
MONITOR = "SN-PM-0001"


def all_answered(body: dict[str, Any]) -> dict[str, Any]:
    """A backend that stores everything it is sent."""
    return {
        "stored": [{"device": r["device"], "seq": r["seq"]} for r in body["readings"]],
        "duplicates": [],
        "refused": [],
        "events_stored": [e["event_seq"] for e in body["events"]],
    }


class Backend:
    """Answers each request with the next scripted reply; records every body it got."""

    def __init__(self, *replies: Callable[[dict[str, Any]], httpx.Response] | Exception) -> None:
        self.replies = list(replies)
        self.bodies: list[dict[str, Any]] = []
        self.paths: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.paths.append(request.url.path)
        body = json.loads(request.content) if request.content else {}
        self.bodies.append(body)
        reply = (
            self.replies.pop(0)
            if self.replies
            else (lambda b: httpx.Response(200, json=all_answered(b)))
        )
        if isinstance(reply, Exception):
            raise reply
        return reply(body)


def ok(
    answer: Callable[[dict[str, Any]], dict[str, Any]] = all_answered,
) -> Callable[[dict[str, Any]], httpx.Response]:
    return lambda body: httpx.Response(200, json=answer(body))


def status(code: int) -> Callable[[dict[str, Any]], httpx.Response]:
    return lambda body: httpx.Response(code, json={"code": "X", "title": "x"})


def filled(count: int, start_seq: int = 1) -> ReadingBuffer:
    buffer = ReadingBuffer()
    for n in range(count):
        buffer.store(
            "SN-PO-0001", start_seq + n, Entry("PR", Decimal(72), T0 + timedelta(seconds=n))
        )
    return buffer


def forwarder(backend: Backend, buffer: ReadingBuffer, **kwargs: Any) -> Forwarder:
    client = make_client(
        "http://backend.example.com", "secret", transport=httpx.MockTransport(backend.handler)
    )
    return Forwarder(client, MONITOR, buffer, FakeClock(T0 + timedelta(minutes=1)), **kwargs)


def once(f: Forwarder) -> str:
    return asyncio.run(f.forward_once())


# ---- the batch -----------------------------------------------------------------------------


def test_a_batch_has_the_monitor_the_readings_with_units_and_the_events() -> None:
    buffer = filled(2)
    buffer.add_event("SENSOR_BACK", "SN-PO-0001", T0)
    backend = Backend()
    assert once(forwarder(backend, buffer)) == "sent"
    (body,) = backend.bodies
    assert backend.paths == ["/api/v1/ingest/batches"]
    assert body["monitor"] == MONITOR and body["sent_at"] == "2026-11-12T18:53:00.000Z"
    assert body["readings"][0] == {
        "device": "SN-PO-0001", "seq": 1, "parameter": "PR", "value": 72.0, "unit": "beats/min",
        "measured_at": "2026-11-12T18:52:00.000Z",
    }  # fmt: skip
    assert body["events"] == [
        {
            "event_seq": 1,
            "type": "SENSOR_BACK",
            "device": "SN-PO-0001",
            "at": "2026-11-12T18:52:00.000Z",
        }
    ]


def test_the_credential_is_sent_as_a_bearer_token() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["Authorization"])
        return httpx.Response(200, json=all_answered(json.loads(request.content)))

    client = make_client(
        "http://backend.example.com", "s3cret", transport=httpx.MockTransport(handler)
    )
    asyncio.run(Forwarder(client, MONITOR, filled(1), FakeClock(T0)).forward_once())
    assert seen == ["Bearer s3cret"]


def test_nothing_pending_sends_nothing() -> None:
    backend = Backend()
    assert once(forwarder(backend, ReadingBuffer())) == "idle" and backend.bodies == []


def test_at_most_1000_items_go_in_one_batch_oldest_first() -> None:
    buffer = filled(2500)
    backend = Backend()
    f = forwarder(backend, buffer)
    while once(f) == "sent":
        pass
    sizes = [len(b["readings"]) for b in backend.bodies]
    assert sizes == [1000, 1000, 500]
    seqs = [r["seq"] for b in backend.bodies for r in b["readings"]]
    assert seqs == list(range(1, 2501)) and buffer.pending_count() == 0


def test_at_most_100_events_go_in_one_batch_next_to_1000_readings() -> None:
    buffer = filled(1000)
    for _ in range(150):
        buffer.add_event("SENSOR_BACK", "SN-PO-0001", T0)
    backend = Backend()
    once(forwarder(backend, buffer))
    assert len(backend.bodies[0]["events"]) == 100 and len(backend.bodies[0]["readings"]) == 1000


def test_a_reason_is_sent_for_a_lost_event_and_left_out_otherwise() -> None:
    buffer = ReadingBuffer()
    buffer.add_event("SENSOR_LOST", "SN-PO-0001", T0, "NO_SIGNAL")
    buffer.add_event("SENSOR_BACK", "SN-PO-0001", T0)
    backend = Backend()
    once(forwarder(backend, buffer))
    lost, back = backend.bodies[0]["events"]
    assert lost["reason"] == "NO_SIGNAL" and "reason" not in back


# ---- what leaves the buffer ----------------------------------------------------------------


def test_only_what_the_answer_names_leaves_the_buffer() -> None:
    buffer = filled(3)
    buffer.add_event("SENSOR_LOST", "SN-PO-0001", T0)
    buffer.add_event("SENSOR_LOST", "SN-PO-0001", T0)

    def partial(body: dict[str, Any]) -> dict[str, Any]:
        return {
            "stored": [{"device": "SN-PO-0001", "seq": 1}],
            "duplicates": [{"device": "SN-PO-0001", "seq": 2}],
            "refused": [],
            "events_stored": [],
            "events_duplicates": [1],
        }

    once(forwarder(Backend(ok(partial)), buffer))
    assert [seq for _, seq, _ in buffer.pending(10)] == [3]  # not named: it goes again
    assert [e.event_seq for e in buffer.pending_events(10)] == [2]


def test_a_refused_reading_leaves_the_buffer_and_is_recorded() -> None:
    buffer = filled(2)

    def refuse_first(body: dict[str, Any]) -> dict[str, Any]:
        answer = all_answered(body)
        answer["stored"] = answer["stored"][1:]
        answer["refused"] = [
            {"device": "SN-PO-0001", "seq": 1, "code": "NO_SESSION", "detail": "x"}
        ]
        answer["events_refused"] = []
        return answer

    f = forwarder(Backend(ok(refuse_first)), buffer)
    once(f)
    assert buffer.pending_count() == 0  # refused for good: sending it again would not help
    assert [r["code"] for r in f.stats.readings_refused] == ["NO_SESSION"]


def test_a_refused_event_leaves_the_buffer_and_is_recorded() -> None:
    buffer = ReadingBuffer()
    buffer.add_event("SENSOR_LOST", "SN-PO-0001", T0)

    def refuse(body: dict[str, Any]) -> dict[str, Any]:
        refused = [{"event_seq": 1, "code": "NOT_PAIRED", "detail": "x"}]
        return {"stored": [], "duplicates": [], "refused": [], "events_stored": [],
                "events_refused": refused}  # fmt: skip

    f = forwarder(Backend(ok(refuse)), buffer)
    once(f)
    assert buffer.pending_events(10) == [] and f.stats.events_refused[0]["code"] == "NOT_PAIRED"


@pytest.mark.parametrize(
    "reply",
    [
        httpx.ConnectError("refused"),
        httpx.ReadTimeout("slow"),
        httpx.ReadError("reset after the backend stored it"),
        status(500),
        status(503),
        status(400),
        status(401),
    ],
    ids=["connect", "timeout", "lost-answer", "500", "503", "400", "401"],
)
def test_on_any_failure_everything_stays_in_the_buffer(reply: Any) -> None:
    buffer = filled(5)
    buffer.add_event("SENSOR_LOST", "SN-PO-0001", T0)
    f = forwarder(Backend(reply), buffer)
    assert once(f) == "failed" and f.stats.failures == 1
    assert buffer.pending_count() == 5 and len(buffer.pending_events(10)) == 1
    assert once(f) == "sent" and buffer.pending_count() == 0  # the next try sends the same again


def test_a_lost_answer_means_the_same_readings_are_sent_again() -> None:
    backend = Backend(httpx.ReadError("lost"))
    f = forwarder(backend, filled(3))
    once(f)
    once(f)
    assert backend.bodies[0]["readings"] == backend.bodies[1]["readings"]


def test_413_halves_the_batch_until_it_fits() -> None:
    backend = Backend(status(413), status(413))
    f = forwarder(backend, filled(1200))
    assert [once(f), once(f), once(f)] == ["shrunk", "shrunk", "sent"]
    assert [len(b["readings"]) for b in backend.bodies] == [1000, 500, 250]


# ---- retrying ------------------------------------------------------------------------------


def test_run_waits_longer_after_each_failure_and_starts_again_after_a_success() -> None:
    async def test() -> list[float]:
        waits: list[float] = []

        async def recording_sleep(delay: float) -> None:
            waits.append(delay)
            await asyncio.sleep(0)

        backend = Backend(*([httpx.ConnectError("down")] * 4))
        f = forwarder(backend, filled(1), interval_s=0.5, sleep=recording_sleep)
        task = asyncio.create_task(f.run())
        while len(waits) < 6:
            await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return waits

    waits = asyncio.run(test())
    for got, step in zip(waits[:4], (1, 2, 4, 8), strict=True):
        assert 0.9 * step <= got <= 1.1 * step
    assert waits[4:6] == [0.5, 0.5]  # sent, then idle: the plain interval, no backoff


# ---- pairings from the backend -------------------------------------------------------------


def pairing_source(*replies: Any) -> tuple[BackendPairing, Backend]:
    backend = Backend(*replies)
    client = make_client(
        "http://backend.example.com", "secret", transport=httpx.MockTransport(backend.handler)
    )
    return BackendPairing(client, MONITOR), backend


def pairings(
    paired: list[str], unpaired: dict[str, str] | None = None, monitor: str = MONITOR
) -> Any:
    body = {
        "monitor": monitor,
        "paired": [{"serial": s} for s in paired],
        "unpaired": [{"serial": s, "unpaired_at": t} for s, t in (unpaired or {}).items()],
    }
    return lambda _: httpx.Response(200, json=body)


def test_paired_and_unpaired_sensors_come_from_the_backend() -> None:
    source, backend = pairing_source(
        pairings(["SN-PO-0001"], {"SN-RR-0001": "2026-11-12T18:50:00.000Z"})
    )
    assert asyncio.run(source.pairing_of("SN-PO-0001", MONITOR)) == Pairing("SN-PO-0001@SN-PM-0001")
    assert asyncio.run(source.pairing_of("SN-RR-0001", MONITOR)) == Pairing(
        "SN-RR-0001@SN-PM-0001", datetime(2026, 11, 12, 18, 50, tzinfo=UTC)
    )
    assert asyncio.run(source.pairing_of("SN-PO-0009", MONITOR)) is None
    assert backend.paths == ["/api/v1/ingest/pairings"]  # asked once, then the answer is kept


def test_paired_again_after_an_unpairing_counts_as_paired() -> None:
    source, _ = pairing_source(pairings(["SN-PO-0001"], {"SN-PO-0001": "2026-11-12T18:50:00.000Z"}))
    assert asyncio.run(source.pairing_of("SN-PO-0001", MONITOR)) == Pairing("SN-PO-0001@SN-PM-0001")


@pytest.mark.parametrize("failure", [httpx.ConnectError("down"), status(503)], ids=["down", "503"])
def test_while_the_backend_cannot_be_reached_the_last_answer_stands(failure: Any) -> None:
    source, _ = pairing_source(pairings(["SN-PO-0001"]), failure)
    assert asyncio.run(source.refresh()) is True
    assert asyncio.run(source.refresh()) is False and source.failures == 1
    assert asyncio.run(source.pairing_of("SN-PO-0001", MONITOR)) is not None


def test_with_no_answer_ever_nothing_is_paired() -> None:
    source, _ = pairing_source(httpx.ConnectError("down"), httpx.ConnectError("down"))
    assert asyncio.run(source.pairing_of("SN-PO-0001", MONITOR)) is None


def test_an_answer_for_another_monitor_is_ignored() -> None:
    wrong = pairings(["SN-PO-0001"], monitor="SN-PM-0002")
    source, _ = pairing_source(wrong, wrong)
    assert asyncio.run(source.refresh()) is False
    assert asyncio.run(source.pairing_of("SN-PO-0001", MONITOR)) is None


def test_after_a_success_the_next_failure_waits_the_first_step_again() -> None:
    async def test() -> list[float]:
        waits: list[float] = []

        async def recording_sleep(delay: float) -> None:
            waits.append(delay)
            await asyncio.sleep(0)

        buffer = filled(1)
        down = httpx.ConnectError("down")
        backend = Backend(down, down, down)  # three failures, then it takes the batch
        f = forwarder(backend, buffer, interval_s=0.5, sleep=recording_sleep)
        task = asyncio.create_task(f.run())
        while len(waits) < 4:
            await asyncio.sleep(0)
        backend.replies = [down]  # it fails again on the next batch
        buffer.store("SN-PO-0001", 99, Entry("PR", Decimal(72), T0))
        while len(waits) < 6:
            await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return waits

    waits = asyncio.run(test())
    for got, step in zip(waits[:3], (1, 2, 4), strict=True):
        assert 0.9 * step <= got <= 1.1 * step
    failure_after_success = next(w for w in waits[3:] if w != 0.5)
    assert 0.9 <= failure_after_success <= 1.1  # not 8 s: the backoff started again
