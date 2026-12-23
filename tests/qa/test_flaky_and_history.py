"""Flaky detection by rerun and by history, and the record of runs (08/02)."""

import textwrap
from functools import partial
from pathlib import Path

import pytest

from qa import classify as c
from qa import flaky, history
from qa.rerun import pytest_runner, rerun
from qa.results import FAILED, PASSED, SKIPPED, Result
from tests.qa.samples import junit, robot

pytestmark = pytest.mark.meta
ID = "tests/t.py::test_x"


def attempt(status: str, n: int = 1, message: str = "", test_id: str = ID) -> Result:
    return Result(test_id, "pytest", status, 1.0, message, "", (), n)


def test_a_test_that_fails_and_then_passes_on_the_same_code_is_flaky_with_its_failures_class() -> (
    None
):
    got = flaky.verdict(
        [
            attempt(FAILED, 1, "TimeoutError: Timeout 5000ms exceeded"),
            attempt(PASSED, 2),
            attempt(PASSED, 3),
        ]
    )
    assert (got.outcome, got.attempts, got.failures) == (flaky.FLAKY, 3, 1)
    assert got.classification is not None and got.classification.category == c.TIMING


def test_a_test_that_fails_every_time_is_not_flaky_it_is_broken() -> None:
    got = flaky.verdict([attempt(FAILED, n, "assert 500 == 200") for n in (1, 2, 3)])
    assert (got.outcome, got.failures) == (flaky.STABLE_FAIL, 3)


def test_a_test_that_passes_every_time_and_a_skipped_one_never_count_as_failing() -> None:
    assert flaky.verdict([attempt(PASSED)]).outcome == flaky.STABLE_PASS
    assert flaky.verdict([attempt(SKIPPED), attempt(PASSED, 2)]).attempts == 1


def test_verdicts_group_the_attempts_by_test() -> None:
    other = "tests/t.py::test_y"
    got = flaky.verdicts(
        [
            attempt(PASSED, 2),
            attempt(FAILED, 1),
            attempt(FAILED, 1, test_id=other),
            attempt(FAILED, 2, test_id=other),
        ]
    )
    by = {v.test_id: v.outcome for v in got}
    assert by == {ID: flaky.FLAKY, other: flaky.STABLE_FAIL}


def test_the_flip_rate_is_how_often_the_answer_changes_between_runs() -> None:
    assert flaky.flip_rate([PASSED] * 6) == 0.0
    assert (
        flaky.flip_rate([PASSED, PASSED, FAILED, FAILED, FAILED]) == 0.25
    )  # a regression: one flip
    assert flaky.flip_rate([PASSED, FAILED, PASSED, FAILED, PASSED]) == 1.0
    assert flaky.flip_rate([PASSED]) == 0.0 and flaky.flip_rate([SKIPPED, PASSED]) == 0.0


def test_a_test_with_both_answers_on_one_commit_is_flaky_and_a_regression_is_not() -> None:
    assert flaky.mixed_on_one_commit({"abc": [PASSED, FAILED], "def": [PASSED]})
    assert not flaky.mixed_on_one_commit({"abc": [PASSED], "def": [FAILED, FAILED]})


# ---- the rerun ------------------------------------------------------------------------------


def test_only_the_failed_pytest_tests_are_run_again_and_each_attempt_is_numbered(
    tmp_path: Path,
) -> None:
    first = [attempt(PASSED, test_id="tests/t.py::test_ok"), attempt(FAILED, 1, "assert 1 == 2")]
    asked: list[tuple[list[str], int]] = []

    def runner(ids: list[str], n: int, out: Path) -> Path:
        asked.append((ids, n))
        outcome = "fail" if n == 2 else "pass"
        return junit(out / f"{n}.xml", [("tests/t.py", "test_x", outcome, "assert 1 == 2")])

    got = rerun(first, 3, tmp_path, runner)
    assert asked == [([ID], 2), ([ID], 3), ([ID], 4)]  # the passing test was not run again
    assert [(r.attempt, r.status) for r in got if r.test_id == ID] == [
        (1, FAILED), (2, FAILED), (3, PASSED), (4, PASSED),
    ]  # fmt: skip
    assert flaky.verdicts(got)[1].outcome == flaky.FLAKY


def test_nothing_is_run_when_nothing_failed(tmp_path: Path) -> None:
    def never(ids: list[str], n: int, out: Path) -> Path:
        raise AssertionError("no rerun was wanted")

    assert rerun([attempt(PASSED)], 3, tmp_path, never) == [attempt(PASSED)]


def test_a_real_flaky_test_is_found_by_really_running_it_again(tmp_path: Path) -> None:
    """A test that fails on its first run and passes after, in a directory of its own."""
    (tmp_path / "test_sometimes.py").write_text(
        textwrap.dedent(
            """
            import pathlib

            def test_sometimes():
                mark = pathlib.Path("seen")
                first = not mark.exists()
                mark.write_text("x")
                assert not first, "assert the first try failed"

            def test_never():
                assert False, "assert 500 == 200"
            """
        )
    )
    first = [
        Result(
            "test_sometimes.py::test_sometimes",
            "pytest",
            FAILED,
            0.1,
            "assert the first try failed",
        ),
        Result("test_sometimes.py::test_never", "pytest", FAILED, 0.1, "assert 500 == 200"),
    ]
    got = rerun(first, 2, Path("out"), partial(pytest_runner, cwd=tmp_path))
    by = {v.test_id: v for v in flaky.verdicts(got)}
    # test_sometimes: the file "seen" did not exist, so the first rerun fails too, then passes.
    assert (
        by["test_sometimes.py::test_never"].outcome == flaky.STABLE_FAIL
        and by["test_sometimes.py::test_never"].attempts == 3
    )
    assert by["test_sometimes.py::test_sometimes"].outcome == flaky.FLAKY
    assert (tmp_path / "out" / "rerun-2.xml").exists()


# ---- the record -------------------------------------------------------------------------------


def run_of(run_id: str, commit: str, status: str, at: str) -> history.Run:
    result = Result(
        ID, "pytest", status, 2.0, "assert 1 == 2" if status == FAILED else "", "", ("REQ-ALM-01",)
    )
    return history.Run(run_id, commit, at, "schedule", (result,))


def test_runs_are_appended_one_line_each_and_read_back_in_time_order(tmp_path: Path) -> None:
    path = tmp_path / "qa" / "history.jsonl"
    history.append(path, run_of("2", "bbb", FAILED, "2026-12-22T10:00:00+00:00"))
    history.append(path, run_of("1", "aaa", PASSED, "2026-12-21T10:00:00+00:00"))
    assert len(path.read_text().splitlines()) == 2
    runs = history.load(path)
    assert [r.run_id for r in runs] == ["1", "2"]  # by time, not by order of writing
    assert runs[1].results[0].status == FAILED and runs[1].results[0].rules == ("REQ-ALM-01",)
    assert history.load(tmp_path / "missing.jsonl") == []


def test_the_command_line_records_classifies_and_lists_flaky_candidates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from qa.__main__ import main

    store = tmp_path / "h.jsonl"
    for number, outcome in enumerate(["pass", "fail", "pass", "fail"], start=1):
        report = junit(
            tmp_path / f"{number}.xml",
            [("tests/t.py", "test_x", outcome, "TimeoutError: Timeout 5000ms exceeded")],
        )
        main(
            [
                "record",
                str(report),
                "--run-id",
                str(number),
                "--commit",
                "same",
                "--history",
                str(store),
            ]
        )
    assert main(["flaky", "--history", str(store)]) == 0
    out = capsys.readouterr().out
    assert "tests/t.py::test_x" in out and "1 flaky candidate" in out
    failing = junit(
        tmp_path / "f.xml",
        [("tests/t.py", "test_x", "fail", "TimeoutError: Timeout 5000ms exceeded")],
    )
    assert main(["classify", str(failing)]) == 1
    assert "TIMING" in capsys.readouterr().out


def test_judge_tells_a_flaky_test_from_one_that_fails_every_time_and_exits_red_only_for_the_latter(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from qa.__main__ import main

    first = robot(
        tmp_path / "first.xml",
        [
            ("Flaky", "FAIL", "Timeout 5000ms exceeded", ["REQ-ALM-01"]),
            ("Broken", "FAIL", "1 != 2", ["REQ-ALM-02"]),
            ("Fine", "PASS", "", []),
        ],
    )
    again = robot(
        tmp_path / "again.xml",
        [("Flaky", "PASS", "", ["REQ-ALM-01"]), ("Broken", "FAIL", "1 != 2", ["REQ-ALM-02"])],
    )
    assert main(["judge", str(first), str(again)]) == 1
    out = capsys.readouterr().out
    assert "FLAKY 1/2 failed  TIMING" in out and "Flaky" in out
    assert "FAIL  2/2 failed" in out and "Broken" in out
    assert "Fine" not in out  # a test that never failed is not interesting here
    assert "1 flaky, 1 failing every time" in out

    only_flaky = robot(tmp_path / "only.xml", [("Flaky", "PASS", "", [])])
    assert main(["judge", str(first), str(only_flaky)]) == 1  # Broken was not rerun: still red
    capsys.readouterr()
    assert main(["judge", str(again), str(again)]) == 1
    capsys.readouterr()
    assert main(["judge", str(only_flaky)]) == 0
