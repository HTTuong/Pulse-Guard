"""The document and the tests agree (d258): every rule has a test, every test names a real rule,
the examples in the document are what the monitor accepts and sends, and the table in
`docs/protocol-tests.md` is the one the marks give."""

import json
import re

import pytest

from tests.monitor.helpers import PAIRING, Rig, raw, run
from tests.protocol.rulemap import DOC, ROOT, marked_tests, render_matrix, rules_in_doc

# Rules that have no test yet. It was five long (the sensor's side) until d259 and may only
# shrink: the second test fails when a rule in it gets a test, so it cannot be forgotten.
PENDING: set[str] = set()
MATRIX_DOC = ROOT / "docs" / "protocol-tests.md"
MATRIX_START, MATRIX_END = "<!-- matrix:start -->", "<!-- matrix:end -->"


@pytest.mark.meta
def test_the_document_has_twenty_rules_numbered_without_gaps() -> None:
    assert list(rules_in_doc()) == [f"P-{n:02d}" for n in range(1, 21)]


@pytest.mark.meta
def test_every_rule_except_the_pending_ones_has_a_test() -> None:
    tests = marked_tests()
    missing = [rule for rule in rules_in_doc() if rule not in tests and rule not in PENDING]
    assert not missing, f"rules with no test: {missing}"


@pytest.mark.meta
def test_a_pending_rule_that_got_a_test_is_taken_off_the_list() -> None:
    tests = marked_tests()
    assert [rule for rule in sorted(PENDING) if rule in tests] == []


@pytest.mark.meta
def test_no_test_names_a_rule_the_document_does_not_have() -> None:
    unknown = sorted(set(marked_tests()) - set(rules_in_doc()))
    assert not unknown, f"tests mark rules that do not exist: {unknown}"


def _examples() -> dict[tuple[str, str | None], dict[str, object]]:
    """The JSON examples of protocol.md by (type, ack-or-status), as written."""
    found: dict[tuple[str, str | None], dict[str, object]] = {}
    for block in re.findall(r"```json\n(.+?)\n```", DOC.read_text(encoding="utf-8"), re.DOTALL):
        message = json.loads(block)
        key = (message["type"], message.get("ack") or message.get("status"))
        found[key] = message
    return found


@pytest.mark.meta
def test_the_document_has_an_example_of_every_message_type() -> None:
    assert sorted(_examples()) == [
        ("ACK", "MEASUREMENT"),
        ("ERROR", None),
        ("HEARTBEAT", "OK"),
        ("HELLO", None),
        ("MEASUREMENT", None),
        ("PAIR", "PAIRED"),
    ]


@pytest.mark.rule("P-01", "P-04", "REQ-CON-01")
def test_the_examples_a_sensor_sends_are_accepted_by_the_monitor_as_written() -> None:
    examples = _examples()
    rig = Rig()
    assert rig.send(examples[("HELLO", None)]).messages[0]["ack"] == "HELLO"
    run(rig.session.check_pairing())
    # The example clock is the one of the examples: 2026-11-12T18:52:03 (NOW in the helpers).
    reply = rig.send(examples[("MEASUREMENT", None)])
    assert reply.messages[0]["status"] == "STORED"
    assert rig.send(examples[("HEARTBEAT", "OK")]).messages == []


@pytest.mark.rule("P-01")
def test_the_example_measurement_is_the_184_bytes_the_document_says() -> None:
    body = raw(_examples()[("MEASUREMENT", None)])
    assert len(body) == 184
    assert (184).to_bytes(4, "big").hex(" ") == "00 00 00 b8"


def _keys(message: dict[str, object]) -> set[str]:
    return set(message)


@pytest.mark.rule("P-09", "P-12", "REQ-CON-01")
def test_the_examples_the_monitor_sends_have_the_fields_the_monitor_really_sends() -> None:
    examples = _examples()
    rig = Rig()
    rig.send(examples[("HELLO", None)])
    (pair,) = run(rig.session.check_pairing())
    assert _keys(pair) == _keys(examples[("PAIR", "PAIRED")]) and pair["pairing"] == PAIRING
    rig.send(examples[("MEASUREMENT", None)])
    ack = rig.send(examples[("MEASUREMENT", None)]).messages[0]  # a duplicate: same fields
    assert _keys(ack) == _keys(examples[("ACK", "MEASUREMENT")])
    refused = rig.send({**examples[("MEASUREMENT", None)], "seq": 42, "value": 412}).messages[0]
    assert _keys(refused) == _keys(examples[("ERROR", None)])
    assert (refused["code"], refused["seq"]) == ("OUT_OF_RANGE", 42)


@pytest.mark.meta
def test_the_table_in_the_protocol_test_document_is_the_one_the_marks_give() -> None:
    text = MATRIX_DOC.read_text(encoding="utf-8")
    shown = text.split(MATRIX_START)[1].split(MATRIX_END)[0].strip()
    assert shown == render_matrix(), "update the table: python -m tests.protocol.rulemap"
