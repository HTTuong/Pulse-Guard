"""The check of the database against the sensor's ledger (lesson 27/01) is itself checked: every
way the two can differ is found, and two that are equal are not reported."""

import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.system import reconcile
from tests.system.reconcile import Entry, Stored

pytestmark = pytest.mark.meta

T0 = datetime(2026, 12, 17, 22, 0, 0, tzinfo=UTC)


def entry(seq: int, value: str = "70", parameter: str = "PR") -> Entry:
    return Entry(parameter, Decimal(value), T0 + timedelta(seconds=seq))


def ledger(count: int = 5) -> dict[int, Entry]:
    return {seq: entry(seq) for seq in range(1, count + 1)}


def stored(of: dict[int, Entry], rows: int | None = None) -> Stored:
    return Stored(dict(of), len(of) if rows is None else rows)


def test_equal_ledger_and_database_are_exact() -> None:
    sent = ledger()
    report = reconcile.reconcile("S1", sent, stored(sent))
    assert report.exact and (report.sent, report.stored, report.rows) == (5, 5, 5)
    assert report.says().endswith("all equal")


def test_a_missing_reading_is_found_and_named() -> None:
    sent = ledger()
    held = dict(sent)
    del held[3]
    report = reconcile.reconcile("S1", sent, stored(held))
    assert not report.exact and report.missing == [3] and not report.extra
    assert "1 missing (seq 3)" in report.says()


def test_a_stored_reading_the_sensor_never_measured_is_found() -> None:
    sent = ledger()
    held = dict(sent) | {99: entry(99)}
    report = reconcile.reconcile("S1", sent, stored(held))
    assert not report.exact and report.extra == [99]


@pytest.mark.parametrize(
    ("changed", "word"),
    [
        (Entry("PR", Decimal("71"), T0 + timedelta(seconds=2)), "value 70 became 71"),
        (Entry("SPO2", Decimal("70"), T0 + timedelta(seconds=2)), "parameter PR became SPO2"),
        (Entry("PR", Decimal("70"), T0 + timedelta(seconds=2, milliseconds=1)), "time"),
    ],
)
def test_a_value_a_parameter_or_a_time_that_changed_is_found(changed: Entry, word: str) -> None:
    sent = ledger()
    held = dict(sent) | {2: changed}
    report = reconcile.reconcile("S1", sent, stored(held))
    assert not report.exact and len(report.different) == 1 and word in report.different[0]


def test_a_second_row_of_the_same_seq_is_found_even_if_every_seq_is_present() -> None:
    sent = ledger()
    report = reconcile.reconcile("S1", sent, stored(sent, rows=6))
    assert not report.exact and "second copy" in report.says()


def test_a_long_list_of_missing_readings_is_shortened_in_the_message() -> None:
    sent = ledger(20)
    report = reconcile.reconcile("S1", sent, stored({}))
    assert "and 15 more" in report.says() and len(report.missing) == 20


def test_the_ledger_is_read_line_by_line_and_a_seq_with_other_content_is_refused(
    tmp_path: Path,
) -> None:
    path = tmp_path / "S1.ledger.jsonl"
    line = {"device": "S1", "seq": 1, "parameter": "PR", "value": 70,
            "measured_at": "2026-12-17T22:00:01.000Z"}  # fmt: skip
    path.write_text(json.dumps(line) + "\n\n" + json.dumps(line) + "\n", "utf-8")
    assert reconcile.read_ledger(path) == {1: entry(1)}  # the same line twice is the same reading
    path.write_text(json.dumps(line) + "\n" + json.dumps(line | {"value": 71}) + "\n", "utf-8")
    with pytest.raises(AssertionError, match="seq 1 twice"):
        reconcile.read_ledger(path)
    assert reconcile.read_ledger(tmp_path / "none.jsonl") == {}


def test_another_value_for_a_reading_is_always_a_different_plausible_one() -> None:
    assert reconcile.changed(entry(1, "70")) == Decimal("69")
    assert reconcile.changed(entry(1, "1")) == Decimal("2")
    assert reconcile.changed(entry(1, "0")) == Decimal("1")


class Answer:
    status_code = 200

    def __init__(self, body: dict[str, Any]) -> None:
        self._body = body

    def json(self) -> dict[str, Any]:
        return self._body


def test_a_replay_sends_every_reading_times_over_changes_every_nth_and_counts_the_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent_bodies: list[dict[str, Any]] = []

    def post(url: str, json: dict[str, Any], **_: Any) -> Answer:
        sent_bodies.append(json)
        refs = [{"device": r["device"], "seq": r["seq"]} for r in json["readings"]]
        odd = [r for r in refs if r["seq"] % 2]
        even = [r for r in refs if not r["seq"] % 2]
        refused = [{**r, "code": "SEQ_CONFLICT", "detail": "x"} for r in odd[:1]]
        return Answer({"stored": [], "duplicates": even + odd[1:], "refused": refused})

    monkeypatch.setattr(httpx, "post", post)
    answers = reconcile.replay(
        "http://x", "MON", "cred", "S1", ledger(6), {"PR": "beats/min"}, times=2, changed_every=3
    )
    assert len(sent_bodies) == 2 and all(len(b["readings"]) == 6 for b in sent_bodies)
    values = [r["value"] for r in sent_bodies[0]["readings"]]
    assert values == [70.0, 70.0, 69.0, 70.0, 70.0, 69.0]  # seq 3 and 6 changed
    assert sent_bodies[0]["monitor"] == "MON" and sent_bodies[0]["readings"][0]["unit"]
    assert answers == Counter({"duplicates": 10, "refused:SEQ_CONFLICT": 2})
    assert "stored" not in answers  # nothing stored is not counted as zero
