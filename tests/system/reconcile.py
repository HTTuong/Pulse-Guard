"""What a sensor measured against what the backend stored, reading by reading (lesson 27/01).

A test that counts stored readings can pass while a value is wrong, a time is shifted or a
reading is somebody else's. The sensor writes each reading it measures to a ledger (`--ledger`),
before it can be sent; the backend's database is asked for what it holds for that device. Then
every `seq` is compared: present, once, with the same parameter, value and measured time.

`replay` sends readings from the ledger to the backend again, as a monitor that did not hear the
answer would, and counts how each was answered. That is the experiment behind the claim that a
repeat is harmless (ADR-004, R-ORD-01): the numbers it returns are in `docs/risk-analysis.md`.
"""

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import create_engine, text

from pulseguard.clock import to_wire
from tests.system.harness import parse


@dataclass(frozen=True)
class Entry:
    parameter: str
    value: Decimal
    measured_at: datetime


@dataclass(frozen=True)
class Stored:
    """What the database holds for one device: by seq, and how many rows there are."""

    by_seq: dict[int, Entry]
    rows: int


@dataclass(frozen=True)
class Report:
    serial: str
    sent: int  # distinct readings the sensor measured
    rows: int  # rows of the database for the device
    stored: int  # distinct seq among them
    missing: list[int] = field(default_factory=list)
    extra: list[int] = field(default_factory=list)
    different: list[str] = field(default_factory=list)

    @property
    def exact(self) -> bool:
        return (
            not self.missing and not self.extra and not self.different and self.rows == self.stored
        )

    def says(self) -> str:
        """The numbers in one line, and what is wrong if something is."""
        text_ = f"{self.serial}: measured {self.sent}, stored {self.stored} in {self.rows} rows"
        problems = []
        if self.missing:
            problems.append(f"{len(self.missing)} missing (seq {_few(self.missing)})")
        if self.extra:
            problems.append(f"{len(self.extra)} stored that the sensor never measured "
                            f"(seq {_few(self.extra)})")  # fmt: skip
        if self.different:
            problems.append(f"{len(self.different)} different: {_few(self.different)}")
        if self.rows != self.stored:
            problems.append(f"{self.rows - self.stored} rows are a second copy of a seq")
        return text_ + ("; " + "; ".join(problems) if problems else "; all equal")


def _few(items: list[Any], most: int = 5) -> str:
    shown = ", ".join(str(item) for item in items[:most])
    return shown + (f", and {len(items) - most} more" if len(items) > most else "")


def read_ledger(path: Path) -> dict[int, Entry]:
    """The readings a sensor measured, by seq. A seq twice with other content is the sensor's
    own fault (F-10), and is raised here, not hidden."""
    found: dict[int, Entry] = {}
    if not path.is_file():
        return found
    for line in path.read_text("utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        entry = Entry(item["parameter"], Decimal(str(item["value"])), parse(item["measured_at"]))
        seq = int(item["seq"])
        if seq in found and found[seq] != entry:
            raise AssertionError(f"the sensor measured seq {seq} twice with other content")
        found[seq] = entry
    return found


def read_stored(database_url: str, serial: str) -> Stored:
    """What the database holds for a device, asked of it directly and not through the API."""
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT m.seq, m.parameter, m.value, m.measured_at FROM measurement m "
                    "JOIN device d ON d.id = m.device_id WHERE d.serial = :serial ORDER BY m.seq"
                ),
                {"serial": serial},
            ).all()
    finally:
        engine.dispose()
    by_seq = {
        int(seq): Entry(str(parameter), Decimal(value), measured_at)
        for seq, parameter, value, measured_at in rows
    }
    return Stored(by_seq, len(rows))


def reconcile(serial: str, ledger: dict[int, Entry], stored: Stored) -> Report:
    missing = sorted(set(ledger) - set(stored.by_seq))
    extra = sorted(set(stored.by_seq) - set(ledger))
    different = []
    for seq in sorted(set(ledger) & set(stored.by_seq)):
        sent, held = ledger[seq], stored.by_seq[seq]
        if sent.parameter != held.parameter:
            different.append(f"seq {seq} parameter {sent.parameter} became {held.parameter}")
        elif sent.value != held.value:
            different.append(f"seq {seq} value {sent.value} became {held.value}")
        elif sent.measured_at != held.measured_at:
            different.append(f"seq {seq} time {to_wire(sent.measured_at)} became "
                             f"{to_wire(held.measured_at)}")  # fmt: skip
    return Report(serial, len(ledger), stored.rows, len(stored.by_seq), missing, extra, different)


# ---- the same readings, sent again --------------------------------------------------------------


def changed(entry: Entry) -> Decimal:
    """Another plausible value for the same reading."""
    return entry.value - 1 if entry.value > 1 else entry.value + 1


def replay(
    base_url: str, monitor: str, credential: str, serial: str, ledger: dict[int, Entry],
    unit_of: dict[str, str], times: int = 1, changed_every: int = 0,
) -> Counter[str]:  # fmt: skip
    """Send every reading of the ledger to `POST /ingest/batches` `times` times, as monitor
    `monitor`. With `changed_every` = n, each n-th reading is sent with another value (the same
    seq, other content). Returns how the backend answered: `stored`, `duplicates` and one count
    per refusal code."""
    answers: Counter[str] = Counter()
    seqs = sorted(ledger)
    for _ in range(times):
        for start in range(0, len(seqs), 500):
            readings = []
            for seq in seqs[start : start + 500]:
                entry = ledger[seq]
                other = bool(changed_every) and seq % changed_every == 0
                value = changed(entry) if other else entry.value
                readings.append({
                    "device": serial, "seq": seq, "parameter": entry.parameter,
                    "value": float(value), "unit": unit_of[entry.parameter],
                    "measured_at": to_wire(entry.measured_at),
                })  # fmt: skip
            body = {"monitor": monitor, "sent_at": to_wire(datetime.now(UTC)),
                    "readings": readings}  # fmt: skip
            answer = httpx.post(
                f"{base_url}/api/v1/ingest/batches", json=body, timeout=30,
                headers={"Authorization": f"Bearer {credential}"},
            )  # fmt: skip
            assert answer.status_code == 200, f"{answer.status_code} {answer.text}"
            result = answer.json()
            for kind in ("stored", "duplicates"):
                if result[kind]:
                    answers[kind] += len(result[kind])
            for refused in result["refused"]:
                answers[f"refused:{refused['code']}"] += 1
    return answers
