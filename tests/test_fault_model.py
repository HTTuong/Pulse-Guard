"""The fault model and the retry ADR say what the code does (lesson 22/01).

A document that gives numbers and names rots the day one of them changes. These checks read both
files and compare every number and name that can be compared: the toxics with the wrapper's
constants, the rule ids with the documents that define them, the retry numbers with the code, the
suites with the files that exist.
"""

import re
from pathlib import Path

import pytest

from pulseguard.monitor.backend import BATCH_LIMIT
from pulseguard.simulator.backoff import JITTER, STEPS
from pulseguard.simulator.outbox import MAX_WAIT_FACTOR, Outbox
from tests.system import toxiproxy

pytestmark = pytest.mark.meta

DOCS = Path(__file__).resolve().parents[1] / "docs"
ROOT = DOCS.parent
MODEL = (DOCS / "fault-injection.md").read_text("utf-8")
ADR = (DOCS / "adr" / "ADR-004-retry-strategy.md").read_text("utf-8")


def rows() -> list[list[str]]:
    section = MODEL.split("## The failure model", 1)[1].split("\n## ", 1)[0]
    found = [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in section.splitlines()
        if line.startswith("| FI-")
    ]
    assert found, "the failure model table is empty"
    return found


def test_the_ids_are_in_order_without_gaps() -> None:
    ids = [row[0] for row in rows()]
    assert ids == [f"FI-{n:02d}" for n in range(1, len(ids) + 1)]


def test_every_row_has_all_its_columns_filled() -> None:
    for row in rows():
        assert len(row) == 7, row
        assert all(row), row


def test_every_toxic_the_document_names_exists_in_the_wrapper() -> None:
    table = MODEL.split("| Toxic |", 1)[1].split("\n\n", 1)[0]
    named = re.findall(r"^\| `([a-z_]+)(?:\(\))?`", table, flags=re.M)
    constants = {
        value for key, value in vars(toxiproxy).items() if key.isupper() and isinstance(value, str)
    }
    assert named
    for toxic in named:
        assert toxic in constants | {"cut", "restore"}, toxic
    # and the wrapper has a constant for each toxic type the document names in a row
    used = set(re.findall(r"`(latency|timeout|reset_peer|limit_data|slicer|bandwidth)`", MODEL))
    assert used <= constants, used - constants


def test_every_rule_and_risk_a_row_names_is_defined_in_the_documents() -> None:
    protocol = (DOCS / "protocol.md").read_text("utf-8")
    prd = (DOCS / "prd.md").read_text("utf-8")
    risks = (DOCS / "risk-analysis.md").read_text("utf-8")
    for row in rows():
        for name in re.findall(r"\b(P-\d\d|REQ-[A-Z]+-\d\d|R-[A-Z]+-\d\d)\b", row[5]):
            where = protocol if name.startswith("P-") else prd if name.startswith("REQ") else risks
            assert f"**{name}" in where or f"| {name} |" in where, (row[0], name)


def test_a_row_says_planned_exactly_while_its_suite_does_not_exist() -> None:
    for row in rows():
        suite = row[6]
        named = re.search(r"`(\d\d_[a-z_]+)`", suite)
        path = re.search(r"`(tests/[^`]+)`", suite)
        if named:
            exists = (ROOT / "acceptance" / "suites" / f"{named.group(1)}.robot").is_file()
        else:
            assert path, (row[0], suite)
            exists = (ROOT / path.group(1)).is_file()
        assert ("(planned)" in suite) is (not exists), (row[0], suite, exists)


def test_the_retry_numbers_in_the_adr_are_the_ones_in_the_code() -> None:
    assert Outbox().limit == 1200 and "**1200**" in ADR
    assert BATCH_LIMIT == 1000 and "batches of 1000" in ADR
    assert STEPS == (1.0, 2.0, 4.0, 8.0, 16.0, 30.0)
    assert "1, 2, 4, 8, 16, then 30 s" in ADR
    assert JITTER == 0.10 and "10 %" in ADR
    protocol = (DOCS / "protocol.md").read_text("utf-8")
    assert "| ACK wait | 3 s, then 6 s, then 12 s per MEASUREMENT" in protocol
    assert "**3 s** (P-16), then 6 s and 12 s" in ADR
    assert MAX_WAIT_FACTOR == 4  # 3 s, 6 s, 12 s: the cap of the doubling (F-31)
    assert "At most 50 readings may be waiting" in protocol and "50 readings waiting" in ADR


def test_the_adr_has_the_parts_of_a_decision_record() -> None:
    for heading in ("## Context", "## Options", "## Decision", "## Consequences"):
        assert heading in ADR, heading
    assert ADR.startswith("# ADR-004")
    assert "Status: Accepted" in ADR


def test_the_document_does_not_promise_what_the_tool_cannot_do() -> None:
    assert "cannot drop" in MODEL and "single packets" in MODEL
    assert "netem" in MODEL  # says why packet loss below TCP is not injected


def test_every_row_with_a_suite_is_named_in_a_test_case_of_that_suite() -> None:
    """The row says FI-03 is tested by suite 06; the test case must say it is FI-03."""
    for row in rows():
        named = re.search(r"`(\d\d_[a-z_]+)`", row[6])
        if not named or "(planned)" in row[6]:
            continue
        suite = (ROOT / "acceptance" / "suites" / f"{named.group(1)}.robot").read_text("utf-8")
        assert f"{row[0]}." in suite, (row[0], named.group(1))
