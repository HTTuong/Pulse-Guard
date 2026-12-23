"""Numbers for the quality dashboard (09/02): one row per run, and what the history says about
slow and flaky tests. No drawing here, so every number can be tested without looking at a page.

Rules that decide a number, written down so the dashboard does not have to explain them:

* A *run* is one line of the history. Runs recorded by `qa rerun` (event "rerun") hold only the
  tests that were run again, so they give no totals; they are used only as extra evidence that a
  test is flaky on one commit.
* One test can appear twice in a run (the unit stage runs on two Python versions). It counts once:
  failed if either failed, with the longer duration.
* The *flaky rate* of a run is the share of its tests that look flaky in the last `window` runs
  up to it: they passed and failed on one commit, or their flip rate reached `threshold`.
"""

from collections import defaultdict
from dataclasses import dataclass, field

from qa import flaky
from qa.classify import (
    AUTOMATION_DEFECT,
    INFRASTRUCTURE,
    PRODUCT_DEFECT,
    TEST_DATA,
    TIMING,
    UNCLASSIFIED,
    classify,
)
from qa.history import Run
from qa.results import FAILED, PASSED, SKIPPED, Result

CLASSES = (PRODUCT_DEFECT, AUTOMATION_DEFECT, INFRASTRUCTURE, TIMING, TEST_DATA, UNCLASSIFIED)
RERUN = "rerun"


@dataclass(frozen=True)
class RunRow:
    run_id: str
    commit: str
    at: str
    event: str
    tests: int
    passed: int
    failed: int
    skipped: int
    duration: float  # seconds, the sum of the tests (not the wall clock of the job)
    by_class: dict[str, int]
    flaky_tests: int
    flaky_rate: float  # flaky_tests / tests, 0 to 1

    @property
    def pass_rate(self) -> float:
        ran = self.passed + self.failed
        return self.passed / ran if ran else 1.0


@dataclass(frozen=True)
class SlowTest:
    test_id: str
    duration: float


@dataclass(frozen=True)
class FlakyTest:
    test_id: str
    flip_rate: float
    runs: int
    failures: int
    category: str  # class of the latest failure, "" if it never failed in the window


@dataclass(frozen=True)
class Summary:
    rows: list[RunRow]
    slowest: list[SlowTest]  # of the latest run
    flaky: list[FlakyTest]  # in the window ending at the latest run
    stages: dict[str, float] = field(default_factory=dict)  # file or suite -> seconds, latest run


def merge(results: tuple[Result, ...]) -> dict[str, Result]:
    """One result per test id: failed beats passed beats skipped; the longer duration is kept."""
    order = {SKIPPED: 0, PASSED: 1, FAILED: 2}
    merged: dict[str, Result] = {}
    for r in results:
        old = merged.get(r.test_id)
        if old is None:
            merged[r.test_id] = r
            continue
        keep = r if order[r.status] > order[old.status] else old
        longest = max(r.duration, old.duration)
        merged[r.test_id] = Result(**{**keep.__dict__, "duration": longest})
    return merged


def flaky_in_window(
    runs: list[Run], upto: int, window: int, threshold: float
) -> list[tuple[str, float, int, int]]:
    """(test id, flip rate, runs seen, failures) for the tests that look flaky in `runs[:upto+1]`.

    Only the last `window` runs with totals count for the flip rate. Reruns of the same commits
    count for the "passed and failed on one commit" test."""
    seen = runs[: upto + 1]
    counted = [run for run in seen if run.event != RERUN][-window:]
    commits = {run.commit for run in counted}
    in_scope = [run for run in seen if run.commit in commits]
    sequence: dict[str, list[str]] = defaultdict(list)
    for run in counted:
        for test_id, r in merge(run.results).items():
            sequence[test_id].append(r.status)
    by_commit: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for run in in_scope:
        for r in run.results:
            by_commit[r.test_id][run.commit].append(r.status)
    found = []
    for test_id in sorted(set(sequence) | set(by_commit)):
        statuses = sequence.get(test_id, [])
        rate = flaky.flip_rate(statuses)
        if rate >= threshold or flaky.mixed_on_one_commit(by_commit.get(test_id, {})):
            found.append((test_id, rate, len(statuses), statuses.count(FAILED)))
    return found


def summarize(
    runs: list[Run], window: int = 5, threshold: float = 0.3, top: int = 10, last: int = 30
) -> Summary:
    ordered = sorted(runs, key=lambda run: run.at)
    counted_index = [n for n, run in enumerate(ordered) if run.event != RERUN]
    rows = []
    for position, n in enumerate(counted_index):
        if position < len(counted_index) - last:
            continue
        run = ordered[n]
        # Reruns recorded after a run (same commit) are evidence about it, so they count too.
        after = (
            counted_index[position + 1] - 1
            if position + 1 < len(counted_index)
            else len(ordered) - 1
        )
        merged = merge(run.results)
        statuses = [r.status for r in merged.values()]
        by_class = dict.fromkeys(CLASSES, 0)
        for r in merged.values():
            category = classify(r)
            if category is not None:
                by_class[category.category] += 1
        found = flaky_in_window(ordered, after, window, threshold)
        in_run = {test_id for test_id, *_ in found} & set(merged)
        rows.append(
            RunRow(
                run.run_id,
                run.commit,
                run.at,
                run.event,
                len(merged),
                statuses.count(PASSED),
                statuses.count(FAILED),
                statuses.count(SKIPPED),
                round(sum(r.duration for r in merged.values()), 2),
                by_class,
                len(in_run),
                len(in_run) / len(merged) if merged else 0.0,
            )
        )
    if not counted_index:
        return Summary([], [], [])
    latest_at = len(ordered) - 1  # a rerun after the latest run is evidence about it
    latest = merge(ordered[counted_index[-1]].results)
    slowest = sorted(latest.values(), key=lambda r: r.duration, reverse=True)[:top]
    flaky_now = []
    for test_id, rate, seen, failures in flaky_in_window(ordered, latest_at, window, threshold):
        failed_results = [
            r
            for run in ordered[: latest_at + 1]
            for r in run.results
            if r.test_id == test_id and r.status == FAILED
        ]
        category = classify(failed_results[-1]) if failed_results else None
        flaky_now.append(
            FlakyTest(test_id, rate, seen, failures, category.category if category else "")
        )
    flaky_now.sort(key=lambda f: (-f.flip_rate, f.test_id))
    stages: dict[str, float] = defaultdict(float)
    for r in latest.values():
        stages[r.test_id.split("::")[0]] += r.duration
    return Summary(
        rows,
        [SlowTest(r.test_id, r.duration) for r in slowest],
        flaky_now,
        dict(sorted(stages.items(), key=lambda kv: -kv[1])),
    )
