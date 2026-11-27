"""Where the monitor keeps readings and status events until the backend has them.

A SQLite file (REQ-CON-03, d250): `store` returns only after the row is committed with
`synchronous=FULL`, so the ACK that follows it survives a crash or a restart of the monitor (P-12).
`:memory:` gives the same rules without a file, for tests that do not restart anything.

Readings stay after they are forwarded, marked as such, so a sensor that sends one again is still
told DUPLICATE; `prune` removes forwarded ones once they are old.

The connection is used from one thread only: the monitor's event loop. A store is one indexed
lookup and one insert, a millisecond or two with the fsync, so it is done inline (labs/README.md:
do not block the loop for long). If it ever is too slow, the place to change is here.
"""

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

SCHEMA = """
CREATE TABLE IF NOT EXISTS reading (
  device       TEXT NOT NULL,
  seq          INTEGER NOT NULL,
  parameter    TEXT NOT NULL,
  value        TEXT NOT NULL,      -- a Decimal as text: never a float
  measured_at  TEXT NOT NULL,      -- ISO 8601 with offset
  measured_us  INTEGER NOT NULL,   -- microseconds since 1970, for ordering
  forwarded    INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (device, seq)
);
CREATE INDEX IF NOT EXISTS reading_pending_idx ON reading (forwarded, measured_us, device, seq);
CREATE TABLE IF NOT EXISTS status_event (
  event_seq  INTEGER PRIMARY KEY AUTOINCREMENT,  -- AUTOINCREMENT: a number is never reused
  type       TEXT NOT NULL,      -- SENSOR_LOST or SENSOR_BACK
  reason     TEXT,               -- DISCONNECTED or NO_SIGNAL, for SENSOR_LOST
  device     TEXT NOT NULL,
  at         TEXT NOT NULL,
  forwarded  INTEGER NOT NULL DEFAULT 0
);
"""


class StoreResult(StrEnum):
    STORED = "STORED"
    DUPLICATE = "DUPLICATE"
    CONFLICT = "CONFLICT"


@dataclass(frozen=True)
class Entry:
    parameter: str
    value: Decimal
    measured_at: datetime


@dataclass(frozen=True)
class StatusEvent:
    event_seq: int
    type: str  # SENSOR_LOST or SENSOR_BACK
    device: str
    at: datetime
    reason: str | None = None  # DISCONNECTED or NO_SIGNAL, for SENSOR_LOST


def _us(moment: datetime) -> int:
    return (moment - EPOCH) // timedelta(microseconds=1)


class ReadingBuffer:
    def __init__(self, path: str = ":memory:") -> None:
        self.path = path
        self._db = sqlite3.connect(path, isolation_level=None)  # each statement commits itself
        if path != ":memory:":
            self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.executescript(SCHEMA)
        self.gaps = 0  # times a seq jumped ahead: readings were lost before the monitor (P-14)
        self.conflicts = 0
        self.highest_seq: dict[str, int] = dict(
            self._db.execute("SELECT device, max(seq) FROM reading GROUP BY device").fetchall()
        )

    def close(self) -> None:
        self._db.close()

    # ---- readings from sensors --------------------------------------------------------------

    def store(self, device: str, seq: int, entry: Entry) -> tuple[StoreResult, bool]:
        """Keep a reading. Also says whether it left a gap in the sequence."""
        row = self._db.execute(
            "SELECT parameter, value, measured_at FROM reading WHERE device = ? AND seq = ?",
            (device, seq),
        ).fetchone()
        if row is not None:
            if _entry(row) == entry:
                return StoreResult.DUPLICATE, False
            self.conflicts += 1
            return StoreResult.CONFLICT, False
        previous = self.highest_seq.get(device, 0)
        gap = seq > previous + 1
        if gap:
            self.gaps += 1
        self._db.execute(
            "INSERT INTO reading (device, seq, parameter, value, measured_at, measured_us)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                device,
                seq,
                entry.parameter,
                str(entry.value),
                entry.measured_at.isoformat(),
                _us(entry.measured_at),
            ),  # fmt: skip
        )
        self.highest_seq[device] = max(previous, seq)
        return StoreResult.STORED, gap

    @property
    def readings(self) -> dict[str, dict[int, Entry]]:
        """Every reading held, forwarded or not, by device and seq. For tests and inspection."""
        held: dict[str, dict[int, Entry]] = {}
        for device, seq, *rest in self._db.execute(
            "SELECT device, seq, parameter, value, measured_at FROM reading ORDER BY device, seq"
        ):
            held.setdefault(device, {})[seq] = _entry(rest)
        return held

    def pending(self, limit: int) -> list[tuple[str, int, Entry]]:
        """Readings the backend does not have yet, oldest measured first (REQ-CON-03)."""
        rows = self._db.execute(
            "SELECT device, seq, parameter, value, measured_at FROM reading WHERE forwarded = 0"
            " ORDER BY measured_us, device, seq LIMIT ?",
            (limit,),
        )
        return [(device, seq, _entry(rest)) for device, seq, *rest in rows]

    def pending_count(self) -> int:
        count: int = self._db.execute(
            "SELECT count(*) FROM reading WHERE forwarded = 0"
        ).fetchone()[0]
        return count

    def mark_forwarded(self, keys: list[tuple[str, int]]) -> None:
        self._db.executemany("UPDATE reading SET forwarded = 1 WHERE device = ? AND seq = ?", keys)

    def prune(self, measured_before: datetime) -> int:
        """Forget forwarded readings measured before a time. Pending ones are never removed."""
        cursor = self._db.execute(
            "DELETE FROM reading WHERE forwarded = 1 AND measured_us < ?", (_us(measured_before),)
        )
        return cursor.rowcount

    # ---- status events about sensors --------------------------------------------------------

    def add_event(self, kind: str, device: str, at: datetime, reason: str | None = None) -> int:
        cursor = self._db.execute(
            "INSERT INTO status_event (type, reason, device, at) VALUES (?, ?, ?, ?)",
            (kind, reason, device, at.isoformat()),
        )
        if cursor.lastrowid is None:
            raise RuntimeError("SQLite gave no event_seq")
        return cursor.lastrowid

    def pending_events(self, limit: int) -> list[StatusEvent]:
        rows = self._db.execute(
            "SELECT event_seq, type, device, at, reason FROM status_event WHERE forwarded = 0"
            " ORDER BY event_seq LIMIT ?",
            (limit,),
        )
        return [StatusEvent(s, t, d, datetime.fromisoformat(a), r) for s, t, d, a, r in rows]

    def mark_events_forwarded(self, seqs: list[int]) -> None:
        self._db.executemany(
            "UPDATE status_event SET forwarded = 1 WHERE event_seq = ?", [(s,) for s in seqs]
        )


def _entry(row: tuple[str, str, str] | list[str]) -> Entry:
    parameter, value, measured_at = row
    return Entry(parameter, Decimal(value), datetime.fromisoformat(measured_at))


class MemoryBuffer(ReadingBuffer):
    """The same buffer without a file: what d248 and d249 used, kept for tests."""

    def __init__(self) -> None:
        super().__init__(":memory:")
