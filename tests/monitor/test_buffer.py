"""The monitor's SQLite buffer: what an ACK promises (P-12, REQ-CON-03)."""

import sqlite3
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from pulseguard.monitor.buffer import Entry, ReadingBuffer, StoreResult

pytestmark = pytest.mark.rule("REQ-CON-03")

T0 = datetime(2026, 11, 12, 18, 52, 0, tzinfo=UTC)


def entry(seconds: float = 0, value: str = "72", parameter: str = "PR") -> Entry:
    return Entry(parameter, Decimal(value), T0 + timedelta(seconds=seconds))


@pytest.fixture
def path(tmp_path: Path) -> str:
    return str(tmp_path / "monitor.sqlite3")


# ---- an ACK survives a restart -------------------------------------------------------------


def test_a_stored_reading_is_on_disk_when_store_returns(path: str) -> None:
    buffer = ReadingBuffer(path)
    buffer.store("SN-PO-0001", 1, entry())
    # Another connection, as a new process would open it: the row is committed already.
    with sqlite3.connect(path) as other:
        assert other.execute("SELECT count(*) FROM reading").fetchone()[0] == 1


def test_everything_held_is_still_there_after_reopening(path: str) -> None:
    first = ReadingBuffer(path)
    for seq in (1, 2, 3):
        first.store("SN-PO-0001", seq, entry(seq))
    first.mark_forwarded([("SN-PO-0001", 1)])
    first.close()
    again = ReadingBuffer(path)
    assert sorted(again.readings["SN-PO-0001"]) == [1, 2, 3]
    assert [seq for _, seq, _ in again.pending(10)] == [2, 3]  # forwarded stays forwarded


def test_after_a_restart_a_resend_is_still_a_duplicate_and_a_change_still_a_conflict(
    path: str,
) -> None:
    ReadingBuffer(path).store("SN-PO-0001", 5, entry(5))
    again = ReadingBuffer(path)
    assert again.store("SN-PO-0001", 5, entry(5)) == (StoreResult.DUPLICATE, False)
    assert again.store("SN-PO-0001", 5, entry(5, "99")) == (StoreResult.CONFLICT, False)


def test_the_highest_seq_survives_so_gaps_are_judged_across_a_restart(path: str) -> None:
    ReadingBuffer(path).store("SN-PO-0001", 7, entry(7))
    again = ReadingBuffer(path)
    assert again.store("SN-PO-0001", 8, entry(8)) == (StoreResult.STORED, False)
    assert again.store("SN-PO-0001", 10, entry(10)) == (StoreResult.STORED, True)


def test_a_value_comes_back_as_the_same_decimal_never_through_a_float(path: str) -> None:
    buffer = ReadingBuffer(path)
    buffer.store("SN-PO-0001", 1, entry(value="72.1"))
    stored = ReadingBuffer(path).readings["SN-PO-0001"][1]
    assert stored.value == Decimal("72.1") and str(stored.value) == "72.1"


# ---- what forwarding needs -----------------------------------------------------------------


def test_pending_is_oldest_measured_first_across_sensors() -> None:
    buffer = ReadingBuffer()
    buffer.store("SN-RR-0001", 1, entry(3, "16", "RR"))
    buffer.store("SN-PO-0001", 9, entry(1))
    buffer.store("SN-PO-0001", 10, entry(2))
    buffer.store("SN-PO-0002", 4, entry(1))  # same moment as SN-PO-0001 seq 9: device, then seq
    assert [(d, s) for d, s, _ in buffer.pending(10)] == [
        ("SN-PO-0001", 9), ("SN-PO-0002", 4), ("SN-PO-0001", 10), ("SN-RR-0001", 1),
    ]  # fmt: skip


def test_order_is_by_instant_whatever_the_offset_it_was_written_with() -> None:
    buffer = ReadingBuffer()
    helsinki = timezone(timedelta(hours=2))
    buffer.store(
        "A", 1, Entry("PR", Decimal(72), datetime(2026, 11, 12, 20, 0, 1, tzinfo=helsinki))
    )
    buffer.store("B", 1, Entry("PR", Decimal(72), datetime(2026, 11, 12, 18, 0, 0, tzinfo=UTC)))
    assert [d for d, _, _ in buffer.pending(10)] == ["B", "A"]  # 18:00:00 UTC before 18:00:01 UTC


def test_pending_respects_the_limit_and_counts_everything() -> None:
    buffer = ReadingBuffer()
    for seq in range(1, 31):
        buffer.store("SN-PO-0001", seq, entry(seq))
    assert len(buffer.pending(10)) == 10 and buffer.pending_count() == 30


def test_forwarded_readings_leave_pending_but_are_still_known_for_duplicates() -> None:
    buffer = ReadingBuffer()
    buffer.store("SN-PO-0001", 1, entry(1))
    buffer.mark_forwarded([("SN-PO-0001", 1)])
    assert buffer.pending(10) == [] and buffer.pending_count() == 0
    assert buffer.store("SN-PO-0001", 1, entry(1)) == (StoreResult.DUPLICATE, False)


def test_prune_forgets_only_forwarded_readings_measured_before_the_time() -> None:
    buffer = ReadingBuffer()
    for seq in (1, 2, 3):
        buffer.store("SN-PO-0001", seq, entry(seq * 100))
    buffer.mark_forwarded([("SN-PO-0001", 1), ("SN-PO-0001", 3)])
    assert buffer.prune(T0 + timedelta(seconds=250)) == 1  # seq 1; seq 2 is pending, seq 3 newer
    assert sorted(buffer.readings["SN-PO-0001"]) == [2, 3]


# ---- status events -------------------------------------------------------------------------


def test_event_seq_starts_at_1_and_is_never_reused_across_a_restart(path: str) -> None:
    first = ReadingBuffer(path)
    assert [first.add_event("SENSOR_BACK", "SN-PO-0001", T0) for _ in range(3)] == [1, 2, 3]
    first.mark_events_forwarded([1, 2, 3])
    first.close()
    assert ReadingBuffer(path).add_event("SENSOR_LOST", "SN-PO-0001", T0) == 4


def test_a_reason_is_kept_with_its_event(path: str) -> None:
    ReadingBuffer(path).add_event("SENSOR_LOST", "A", T0, "DISCONNECTED")
    (event,) = ReadingBuffer(path).pending_events(10)
    assert (event.type, event.reason) == ("SENSOR_LOST", "DISCONNECTED")


def test_pending_events_are_in_event_seq_order_until_forwarded(path: str) -> None:
    buffer = ReadingBuffer(path)
    buffer.add_event("SENSOR_BACK", "A", T0 + timedelta(seconds=5))
    buffer.add_event("SENSOR_LOST", "A", T0)
    events = buffer.pending_events(10)
    assert [(e.event_seq, e.type, e.at) for e in events] == [
        (1, "SENSOR_BACK", T0 + timedelta(seconds=5)),
        (2, "SENSOR_LOST", T0),
    ]
    buffer.mark_events_forwarded([1])
    assert [e.event_seq for e in ReadingBuffer(path).pending_events(10)] == [2]


# ---- added after mutation testing (d250) ---------------------------------------------------


def test_the_file_is_opened_for_durability(path: str) -> None:
    # A configuration check, not a behaviour test: what synchronous=FULL buys shows only when
    # the machine loses power, which a test here cannot do. Without it a mutant that turns the
    # sync off survives every other test (docs/findings.md, d250).
    buffer = ReadingBuffer(path)
    assert buffer._db.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
    assert buffer._db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_an_event_seq_is_not_reused_even_when_the_newest_event_is_gone(path: str) -> None:
    buffer = ReadingBuffer(path)
    for _ in range(3):
        buffer.add_event("SENSOR_BACK", "A", T0)
    with sqlite3.connect(path) as other:
        other.execute("DELETE FROM status_event WHERE event_seq = 3")
    assert ReadingBuffer(path).add_event("SENSOR_LOST", "A", T0) == 4  # not 3 again
