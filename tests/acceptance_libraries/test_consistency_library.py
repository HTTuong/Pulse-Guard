"""ConsistencyLibrary without a process (lesson 27/01): what each keyword asks of the data.

A fake system, a ledger on disk and a fake database stand in. The real thing runs in
acceptance/suites/10_data_consistency.robot.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from acceptance.libraries import state
from acceptance.libraries.ConsistencyLibrary import ConsistencyLibrary
from tests.acceptance_libraries.test_libraries import FakeProcess, FakeSystem
from tests.system import reconcile
from tests.system.harness import parse
from tests.system.reconcile import Entry, Stored

pytestmark = pytest.mark.meta

SENSOR = "SN-PO-0001"


@dataclass
class Ward(FakeSystem):
    workdir: Path = Path(".")
    database_url: str = "postgresql://unused"

    def ledger_of(self, serial: str) -> Path:
        return self.workdir / f"{serial}.ledger.jsonl"


def write_ledger(ward: Ward, count: int, serial: str = SENSOR) -> dict[int, Entry]:
    lines, made = [], {}
    for seq in range(1, count + 1):
        parameter = "PR" if seq % 2 else "SPO2"
        at = f"2026-12-17T22:00:{seq:02d}.000Z"
        lines.append(json.dumps({"device": serial, "seq": seq, "parameter": parameter,
                                 "value": 90 + seq, "measured_at": at}))  # fmt: skip
        made[seq] = Entry(parameter, Decimal(90 + seq), parse(at))
    ward.ledger_of(serial).write_text("\n".join(lines) + "\n", "utf-8")
    return made


@pytest.fixture
def ward(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Ward]:
    fake = Ward(workdir=tmp_path)
    state.start(fake)  # type: ignore[arg-type]
    monkeypatch.setattr(state, "limit", lambda name, default: 0.3)
    bed = fake.equipped_bed(1, {SENSOR: "PULSE_OXIMETER"})
    state.remember("Anna", bed, "bed-1")
    fake.processes[f"monitor-{bed.monitor}"] = FakeProcess("monitor")
    yield fake
    state.stop()


def database_holds(monkeypatch: pytest.MonkeyPatch, held: dict[int, Entry], rows: int) -> None:
    monkeypatch.setattr(reconcile, "read_stored", lambda url, serial: Stored(held, rows))


def test_readings_that_match_pass(ward: Ward, monkeypatch: pytest.MonkeyPatch) -> None:
    sent = write_ledger(ward, 6)
    database_holds(monkeypatch, sent, 6)
    ConsistencyLibrary().stored_readings_match("Anna")


def test_a_reading_that_is_still_on_its_way_is_waited_for_and_then_reported(
    ward: Ward, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = write_ledger(ward, 6)
    held = {seq: entry for seq, entry in sent.items() if seq != 4}
    database_holds(monkeypatch, held, 5)
    with pytest.raises(AssertionError, match=r"Waited 0.3 s.*1 missing \(seq 4\)"):
        ConsistencyLibrary().stored_readings_match("Anna")


def test_missing_readings_are_allowed_only_up_to_the_number_given(
    ward: Ward, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = write_ledger(ward, 6)
    held = {seq: entry for seq, entry in sent.items() if seq < 5}
    database_holds(monkeypatch, held, 4)
    ConsistencyLibrary().stored_readings_match("Anna", "2")
    with pytest.raises(AssertionError, match="2 missing"):
        ConsistencyLibrary().stored_readings_match("Anna", "1")


def test_a_changed_value_is_never_allowed_whatever_may_be_missing(
    ward: Ward, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = write_ledger(ward, 4)
    held = dict(sent) | {2: Entry("SPO2", Decimal(1), sent[2].measured_at)}
    database_holds(monkeypatch, held, 4)
    with pytest.raises(AssertionError, match="value 92 became 1"):
        ConsistencyLibrary().stored_readings_match("Anna", "10")


def test_a_sensor_that_measured_nothing_is_not_taken_for_a_match(ward: Ward) -> None:
    with pytest.raises(AssertionError, match="nothing to compare"):
        ConsistencyLibrary().stored_readings_match("Anna")


def test_a_replay_is_sent_for_each_sensor_with_the_monitors_own_credential(
    ward: Ward, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_ledger(ward, 4)
    calls: list[tuple[Any, ...]] = []

    def fake_replay(*args: Any) -> dict[str, int]:
        calls.append(args)
        return {"duplicates": 4 * int(args[-2])}

    monkeypatch.setattr(reconcile, "replay", fake_replay)
    library = ConsistencyLibrary()
    library.everything_is_sent_again("Anna", "3")
    base_url, monitor, credential, serial, ledger = calls[0][:5]
    assert (base_url, monitor, credential, serial) == (
        ward.base_url, "SN-PM-0001", "credential", SENSOR,
    )  # fmt: skip
    assert len(ledger) == 4 and calls[0][-2:] == (3, 0)
    library.every_replayed_is_duplicate()


def test_a_replay_with_anything_but_duplicates_is_a_failure(
    ward: Ward, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_ledger(ward, 4)
    library = ConsistencyLibrary()
    for answers in ({"duplicates": 3, "stored": 1}, {"duplicates": 3, "refused:X": 1}, {}):
        monkeypatch.setattr(reconcile, "replay", lambda *a, answers=answers, **k: answers)
        library.everything_is_sent_again("Anna", "1")
        with pytest.raises(AssertionError):
            library.every_replayed_is_duplicate()


def test_changed_copies_must_be_refused_as_conflicts_and_nothing_else(
    ward: Ward, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_ledger(ward, 4)
    library = ConsistencyLibrary()
    cases = [({"duplicates": 3, "refused:SEQ_CONFLICT": 1}, True), ({"duplicates": 4}, False),
             ({"stored": 1, "refused:SEQ_CONFLICT": 1}, False)]  # fmt: skip
    for answers, fine in cases:
        monkeypatch.setattr(reconcile, "replay", lambda *a, answers=answers, **k: answers)
        library.every_nth_is_sent_changed("10", "Anna")
        if fine:
            library.every_changed_is_refused()
        else:
            with pytest.raises(AssertionError):
                library.every_changed_is_refused()


def test_a_replay_keyword_before_any_replay_says_so() -> None:
    with pytest.raises(AssertionError, match="nothing was sent again"):
        ConsistencyLibrary().every_replayed_is_duplicate()


def numbers_run(
    ward: Ward, monkeypatch: pytest.MonkeyPatch, rows: int, stored: int, duplicates: int
) -> None:
    sent = write_ledger(ward, 6)
    database_holds(monkeypatch, sent | {n: sent[1] for n in range(7, rows + 1)}, rows)
    monitor = ward.processes["monitor-SN-PM-0001"]
    monitor.events.clear()
    monitor.events.append(("forwarded", {"readings": stored, "duplicates": duplicates}))
    ConsistencyLibrary().the_numbers_are_logged("Anna")


def test_numbers_that_add_up_are_accepted(ward: Ward, monkeypatch: pytest.MonkeyPatch) -> None:
    numbers_run(ward, monkeypatch, rows=6, stored=4, duplicates=2)  # 2 stored, answer lost
    numbers_run(ward, monkeypatch, rows=6, stored=6, duplicates=0)


def test_numbers_that_do_not_add_up_are_a_failure(
    ward: Ward, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(AssertionError, match="never named"):
        numbers_run(ward, monkeypatch, rows=6, stored=3, duplicates=2)
    with pytest.raises(AssertionError, match="more often than there are readings"):
        numbers_run(ward, monkeypatch, rows=6, stored=7, duplicates=0)
    with pytest.raises(AssertionError, match="measured"):
        numbers_run(ward, monkeypatch, rows=8, stored=8, duplicates=0)
