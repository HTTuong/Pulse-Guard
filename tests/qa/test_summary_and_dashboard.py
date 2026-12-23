"""The numbers behind the quality dashboard and the page that shows them (09/02)."""

from pathlib import Path

import pytest

from qa import dashboard, history
from qa.history import Run
from qa.results import FAILED, PASSED, SKIPPED, Result
from qa.summary import RERUN, flaky_in_window, merge, summarize
from tests.qa.samples import junit

pytestmark = pytest.mark.meta

TIMEOUT = "TimeoutError: Timeout 5000ms exceeded"


def res(test: str, status: str = PASSED, seconds: float = 1.0, message: str = "") -> Result:
    return Result(f"tests/t.py::{test}", "pytest", status, seconds, message, "", (), 1)


def run(n: int, results: list[Result], event: str = "push", commit: str = "") -> Run:
    return Run(str(n), commit or f"c{n:06d}", f"2026-12-{n:02d}T02:00:00", event, tuple(results))


def stable(n: int, **kw: object) -> Run:
    return run(n, [res("a"), res("b"), res("c")], **kw)  # type: ignore[arg-type]


def test_one_test_seen_twice_in_a_run_counts_once_and_failed_if_either_failed() -> None:
    merged = merge(
        (res("a", PASSED, 1.0), res("a", FAILED, 3.0, TIMEOUT), res("b", SKIPPED), res("b", PASSED))
    )
    assert len(merged) == 2
    assert merged["tests/t.py::a"].status == FAILED
    assert merged["tests/t.py::a"].duration == 3.0
    assert merged["tests/t.py::a"].message == TIMEOUT
    assert merged["tests/t.py::b"].status == PASSED


def test_a_row_per_run_has_the_totals_the_classes_and_the_summed_time() -> None:
    data = summarize(
        [
            run(
                1,
                [
                    res("a", seconds=2.0),
                    res("b", FAILED, 1.5, TIMEOUT),
                    res("c", FAILED, 0.5, "assert 0 == 1"),
                    res("d", SKIPPED, 0.0),
                ],
            )
        ]
    )
    (row,) = data.rows
    assert (row.tests, row.passed, row.failed, row.skipped) == (4, 1, 2, 1)
    assert row.duration == 4.0
    assert row.by_class["TIMING"] == 1 and row.by_class["PRODUCT_DEFECT"] == 1
    assert row.pass_rate == pytest.approx(1 / 3)  # the skipped test is not a pass or a fail


def test_a_run_without_tests_run_has_a_full_pass_rate_not_a_division_by_zero() -> None:
    (row,) = summarize([run(1, [res("a", SKIPPED)])]).rows
    assert row.pass_rate == 1.0


def test_runs_come_in_time_order_and_only_the_last_n_are_drawn() -> None:
    data = summarize([stable(n) for n in (5, 3, 4, 1, 2)], last=3)
    assert [r.run_id for r in data.rows] == ["3", "4", "5"]


def test_a_rerun_adds_no_row_because_it_holds_only_the_tests_that_were_run_again() -> None:
    again = run(2, [res("b", PASSED)], event=RERUN, commit="c000001")
    data = summarize([stable(1), again, stable(3)])
    assert [r.run_id for r in data.rows] == ["1", "3"]
    assert [r.tests for r in data.rows] == [3, 3]


def test_a_test_that_passes_fails_and_passes_again_is_flaky_and_one_that_always_fails_is_not() -> (
    None
):
    runs = [
        run(1, [res("a"), res("flip"), res("broken", FAILED, 1, "assert 0 == 1")]),
        run(2, [res("a"), res("flip", FAILED, 1, TIMEOUT), res("broken", FAILED, 1, "assert")]),
        run(3, [res("a"), res("flip"), res("broken", FAILED, 1, "assert")]),
    ]
    data = summarize(runs)
    assert [f.test_id for f in data.flaky] == ["tests/t.py::flip"]
    only = data.flaky[0]
    assert (only.flip_rate, only.runs, only.failures, only.category) == (1.0, 3, 1, "TIMING")
    assert [r.flaky_tests for r in data.rows] == [0, 1, 1]  # from the first change of result
    assert data.rows[1].flaky_rate == pytest.approx(1 / 3)
    assert data.rows[2].flaky_rate == pytest.approx(1 / 3)


def test_a_failure_and_a_pass_on_one_commit_make_it_flaky_even_when_the_flip_rate_is_low() -> None:
    runs = [
        stable(1),
        stable(2),
        run(3, [res("a"), res("b", FAILED, 1, TIMEOUT), res("c")]),
        run(4, [res("b")], event=RERUN, commit="c000003"),  # the rerun on the same commit
    ]
    found = flaky_in_window(runs, upto=3, window=5, threshold=0.9)
    assert [f[0] for f in found] == ["tests/t.py::b"]
    assert summarize(runs, threshold=0.9).flaky[0].test_id == "tests/t.py::b"


def test_only_the_last_window_of_runs_counts_for_the_flip_rate() -> None:
    old_flip = [run(1, [res("a")]), run(2, [res("a", FAILED, 1, TIMEOUT)]), run(3, [res("a")])]
    later = [run(n, [res("a")]) for n in range(4, 7)]
    assert summarize(old_flip + later, window=3).flaky == []
    assert [f.test_id for f in summarize(old_flip + later, window=6).flaky] == ["tests/t.py::a"]


def test_the_slowest_tests_are_the_longest_ones_of_the_latest_run_longest_first() -> None:
    old = run(1, [res("old_slow", seconds=99.0)])
    latest = run(2, [res("x", seconds=1.0), res("y", seconds=7.0), res("z", seconds=3.0)])
    data = summarize([old, latest], top=2)
    assert [(s.test_id, s.duration) for s in data.slowest] == [
        ("tests/t.py::y", 7.0),
        ("tests/t.py::z", 3.0),
    ]


def test_no_runs_give_an_empty_summary_and_a_page_that_says_where_to_start() -> None:
    data = summarize([])
    assert data.rows == [] and data.slowest == [] and data.flaky == []
    assert "python -m qa record" in dashboard.render(data)


def history_of(n: int) -> list[Run]:
    runs = []
    for i in range(1, n + 1):
        fail = i % 2 == 0
        runs.append(
            run(
                i,
                [
                    res("a", seconds=1.0 * i),
                    res("<b>", FAILED if fail else PASSED, 2.0, TIMEOUT if fail else ""),
                ],
            )
        )
    return runs


def test_the_page_has_the_four_charts_each_with_a_label_and_the_tables_under_them() -> None:
    page = dashboard.render(summarize(history_of(6)))
    for label in (
        "Failed tests per run, split by failure class",
        "Flaky rate per run",
        "Test time per run",
        "The slowest tests of the latest run",
    ):
        assert f'aria-label="{label}"' in page
    assert page.count("<table") == 3  # failures by class, flaky candidates, all runs
    assert "Table of the runs" in page and "Table of the failures by class" in page
    assert page.count('class="hit"') == 18  # one hover band per run in each of the 3 run charts


def test_every_class_is_in_the_legend_and_has_a_color() -> None:
    page = dashboard.render(summarize(history_of(3)))
    for label in dashboard.LABEL.values():
        assert label in page
    assert set(dashboard.CLASS_VAR) == set(dashboard.LABEL)
    assert len(set(dashboard.CLASS_VAR.values())) == len(
        dashboard.CLASS_VAR
    )  # never one color twice


def test_the_tooltip_of_a_run_names_the_run_the_failures_and_their_classes() -> None:
    page = dashboard.render(summarize(history_of(4)))
    assert "run 4 · c000004 · 2026-12-04 02:00 · push\n1 failed of 2\n  Timing: 1" in page.replace(
        "&#10;", "\n"
    ).replace("&#x27;", "'")


def test_a_test_name_cannot_inject_markup_into_the_page() -> None:
    evil = Run("1", "c1", "2026-12-01T00:00:00", "push", (res('x"><script>alert(1)</script>'),))
    bad = 'x"><script>alert(1)</script>'
    flips = [
        Run(str(n), f"c{n}", f"2026-12-0{n}T00:00:00", "push", (res(bad, status, 1.0, TIMEOUT),))
        for n, status in ((1, PASSED), (2, FAILED), (3, PASSED))
    ]
    page = dashboard.render(summarize([evil, evil, *flips]))
    assert "<script>alert(1)" not in page
    assert "Flaky candidates" in page and "&lt;script&gt;alert(1)" in page  # shown, as text
    assert page.count("<script>") == 1  # only our own tooltip script


def test_one_run_is_drawn_without_a_line_and_the_page_says_that_a_trend_needs_two() -> None:
    page = dashboard.render(summarize(history_of(1)))
    assert "at least two" in page and "<polyline" not in page


def test_the_page_is_one_file_with_no_address_to_load_anything_from() -> None:
    page = dashboard.render(summarize(history_of(5)))
    assert "http" not in page and "src=" not in page and "<link" not in page
    assert "prefers-color-scheme:dark" in page and 'data-theme="dark"' in page


def test_the_time_axis_uses_seconds_below_two_minutes_and_minutes_from_two_up() -> None:
    top, fmt = dashboard.time_axis(90)
    assert (top, fmt(50)) == (100.0, "50 s")
    top, fmt = dashboard.time_axis(500)
    assert (top, fmt(150)) == (600.0, "2.5 min")
    assert dashboard.short(5.25) == "5.2 s" or dashboard.short(5.25) == "5.3 s"
    assert dashboard.short(125) == "2 min 05 s"


def test_the_command_writes_the_page_from_the_history_and_shows_unrecorded_reports_as_now(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from qa.__main__ import main

    store = tmp_path / "h.jsonl"
    for r in history_of(3):
        history.append(store, r)
    report = junit(tmp_path / "now.xml", [("tests/t.py", "test_new", "pass", "")])
    out = tmp_path / "out" / "d.html"
    assert main(["dashboard", str(report), "--history", str(store), "--out", str(out)]) == 0
    page = out.read_text(encoding="utf-8")
    assert "4 run(s)" in page and "now" in page
    assert "4 run(s)" in capsys.readouterr().out


def test_record_can_give_the_time_of_an_old_run_so_a_history_can_be_filled_in_after_the_fact(
    tmp_path: Path,
) -> None:
    from qa.__main__ import main

    report = junit(tmp_path / "r.xml", [("tests/t.py", "test_a", "pass", "")])
    store = tmp_path / "h.jsonl"
    at = "2026-12-01T02:00:00+00:00"
    main(
        [
            "record",
            str(report),
            "--run-id",
            "7",
            "--commit",
            "abc",
            "--at",
            at,
            "--history",
            str(store),
        ]
    )
    (loaded,) = history.load(store)
    assert loaded.at == at and loaded.run_id == "7"


def test_the_quality_tools_use_only_the_standard_library_because_the_ci_job_installs_nothing() -> (
    None
):
    import ast
    import sys

    root = Path(__file__).resolve().parents[2] / "qa"
    for file in root.glob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom) and node.level == 0
                else []
            )
            for name in names:
                top = name.split(".")[0]
                assert top == "qa" or top in sys.stdlib_module_names, f"{file.name}: {name}"
