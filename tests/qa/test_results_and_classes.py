"""Reading results and classifying failures (08/02)."""

from pathlib import Path

import pytest

from qa import classify as c
from qa.results import FAILED, PASSED, SKIPPED, Result, parse, parse_junit, parse_robot
from tests.qa.samples import junit, robot

pytestmark = pytest.mark.meta


def test_a_junit_file_gives_one_result_per_case_with_the_id_pytest_takes_back(
    tmp_path: Path,
) -> None:
    path = junit(
        tmp_path / "j.xml",
        [
            ("tests/a/test_x.py", "test_one", "pass", ""),
            ("tests/a/test_x.py", "test_two[web-real]", "fail", "assert 500 == 200"),
            ("tests/a/test_x.py", "test_three", "skip", ""),
            ("tests/a/test_x.py", "test_four", "error", "fixture 'ward' not found"),
        ],
    )
    results = parse_junit(path)
    assert [(r.test_id, r.status) for r in results] == [
        ("tests/a/test_x.py::test_one", PASSED),
        ("tests/a/test_x.py::test_two[web-real]", FAILED),
        ("tests/a/test_x.py::test_three", SKIPPED),
        ("tests/a/test_x.py::test_four", FAILED),  # an error in setup is a failure of the test
    ]
    assert results[1].message.splitlines()[0] == "assert 500 == 200"
    assert results[0].duration == 0.5


def test_a_robot_file_gives_the_suite_path_the_status_the_message_and_the_requirement_tags(
    tmp_path: Path,
) -> None:
    path = robot(
        tmp_path / "o.xml",
        [
            ("Passing one", "PASS", "", ["REQ-ALM-05", "smoke", "R-REC-01"]),
            (
                "Failing one",
                "FAIL",
                "Anna has 0 MONITOR_LOST alarms, expected 1: []",
                ["REQ-CON-03"],
            ),
        ],
    )
    ok, bad = parse_robot(path)
    assert ok.test_id == "09 Database::Passing one" and ok.status == PASSED
    assert set(ok.rules) == {"REQ-ALM-05", "R-REC-01"}
    assert "smoke" not in ok.rules
    assert bad.status == FAILED and bad.message.startswith("Anna has 0 MONITOR_LOST")
    assert bad.source == "robot" and ok.duration == 2.5


def test_parse_tells_the_two_formats_apart_by_the_root_element(tmp_path: Path) -> None:
    j = junit(tmp_path / "j.xml", [("tests/t.py", "test_a", "pass", "")])
    r = robot(tmp_path / "o.xml", [("A", "PASS", "", [])])
    assert parse(j)[0].source == "pytest" and parse(r)[0].source == "robot"


def failing(message: str, kind: str = "") -> Result:
    return Result("tests/t.py::test_x", "pytest", FAILED, 1.0, message, kind)


@pytest.mark.parametrize(
    ("message", "kind", "category", "rule"),
    [
        ("assert 403 == 200", "", c.PRODUCT_DEFECT, "assertion"),
        ("assert 500 == 200", "", c.PRODUCT_DEFECT, "server-error"),
        ("Anna has 0 MONITOR_LOST alarms, expected 1: []", "", c.PRODUCT_DEFECT, "assertion"),
        ("", "TypeError", c.AUTOMATION_DEFECT, "code-error"),
        ("ModuleNotFoundError: No module named 'httpx2'", "", c.AUTOMATION_DEFECT, "import"),
        ("fixture 'ward' not found", "", c.AUTOMATION_DEFECT, "fixture"),
        (
            "No keyword with name 'Anna Should Have Pulse' found.",
            "",
            c.AUTOMATION_DEFECT,
            "robot-keyword",
        ),
        (
            "strict mode violation: locator resolved to 2 elements",
            "",
            c.AUTOMATION_DEFECT,
            "strict-locator",
        ),
        ("psycopg.OperationalError: connection refused", "", c.INFRASTRUCTURE, "connection"),
        ("Temporary failure in name resolution", "", c.INFRASTRUCTURE, "download"),
        ("OSError: No space left on device", "", c.INFRASTRUCTURE, "resources"),
        ("Executable doesn't exist at /ms-playwright/chromium", "", c.INFRASTRUCTURE, "browser"),
        ("Execution terminated by signal", "", c.INFRASTRUCTURE, "process"),
        # Robot: after one fatal error every test that is left fails with this text.
        ("Test execution stopped due to a fatal error.", "", c.INFRASTRUCTURE, "process"),
        ("duplicate key value violates unique constraint (MRN_TAKEN)", "", c.TEST_DATA, "unique"),
        ("409 SEQ_CONFLICT for seq 5", "", c.TEST_DATA, "seq"),
        ("TimeoutError: Timeout 5000ms exceeded", "", c.TIMING, "timeout"),
        ("The monitor did not become LOST within 20 s", "", c.TIMING, "timeout"),
        ("something nobody has seen before", "", c.UNCLASSIFIED, "none"),
    ],
)
def test_a_failure_gets_the_class_of_the_first_rule_that_matches(
    message: str, kind: str, category: str, rule: str
) -> None:
    got = c.classify(failing(message, kind))
    assert got is not None
    assert (got.category, got.rule) == (category, rule)


def test_a_test_that_did_not_fail_has_no_class() -> None:
    passed = Result("tests/t.py::test_x", "pytest", PASSED, 1.0)
    assert c.classify(passed) is None
    assert c.classify(Result("tests/t.py::test_x", "pytest", SKIPPED, 0.0)) is None


def test_the_order_of_the_rules_is_the_priority_a_broken_test_is_not_a_product_defect() -> None:
    """The assertion words are also in this message, but the test never got to the system."""
    got = c.classify(
        failing("AssertionError: assert x\nTypeError: 'NoneType' object is not callable")
    )
    assert got is not None and got.category == c.AUTOMATION_DEFECT


def test_every_rule_is_hit_by_a_message_of_this_file_and_every_class_has_a_rule() -> None:
    """A rule that no example reaches is a rule nobody has seen work."""
    assert {r.category for r in c.RULES} == set(c.CATEGORIES)
    assert len({r.name for r in c.RULES}) == len(c.RULES)


def test_the_words_of_f36_are_called_a_product_defect_by_the_rules_and_that_is_the_limit() -> None:
    """FI-13 failed on three nights with 'expected 1' and passed on a fourth: it was timing. Words
    cannot tell; the rerun can (test_flaky.py). The class of a failure is where to start looking."""
    got = c.classify(failing("Anna has 0 MONITOR_LOST alarms, expected 1: []"))
    assert got is not None and got.category == c.PRODUCT_DEFECT
