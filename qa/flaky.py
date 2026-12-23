"""Flaky tests: the same test, the same code, and not always the same answer (08/02).

Two kinds of evidence, one short and one long:

- **A rerun on the same code.** A test that fails and then passes with nothing changed is flaky;
  one that fails every time is not (it is a defect, or a test that needs fixing).
- **The history of runs.** A test whose answer changes from run to run on the same commit is
  flaky; one that fails from a commit on and stays failing is a regression, not flaky. A test
  that flips often over its last runs is a flaky candidate even when the commits differ.

A rerun costs time and can hide a real intermittent defect: "passes the second time" says the
test is not deterministic, not that the product is fine. So a flaky test is listed, with its
failure's class, and is not silently turned green.
"""

from collections import defaultdict
from dataclasses import dataclass

from qa.classify import Classification, classify
from qa.results import FAILED, PASSED, Result

STABLE_PASS, STABLE_FAIL, FLAKY = "PASS", "FAIL", "FLAKY"


@dataclass(frozen=True)
class Verdict:
    test_id: str
    outcome: str  # STABLE_PASS, STABLE_FAIL or FLAKY
    attempts: int
    failures: int
    classification: Classification | None  # of the first failure; None if it never failed


def verdict(attempts: list[Result]) -> Verdict:
    """One test's attempts on the same code, in order: the run, then its reruns."""
    ran = [a for a in attempts if a.status in (PASSED, FAILED)]
    failures = [a for a in ran if a.status == FAILED]
    first_failure = classify(failures[0]) if failures else None
    if not failures:
        outcome = STABLE_PASS
    elif len(failures) == len(ran):
        outcome = STABLE_FAIL
    else:
        outcome = FLAKY
    return Verdict(attempts[0].test_id, outcome, len(ran), len(failures), first_failure)


def verdicts(results: list[Result]) -> list[Verdict]:
    """Group all attempts by test and judge each. Only tests that failed at least once matter to
    a rerun, but a test that passed is judged too, so a mixed list gives a complete table."""
    by_test: dict[str, list[Result]] = defaultdict(list)
    for r in sorted(results, key=lambda r: r.attempt):
        by_test[r.test_id].append(r)
    return [verdict(v) for v in by_test.values()]


def flip_rate(statuses: list[str]) -> float:
    """How often the answer changes between one run and the next, 0 to 1. A test that always
    passes or always fails has 0; one that alternates has 1. Skipped runs are left out."""
    seen = [s for s in statuses if s in (PASSED, FAILED)]
    if len(seen) < 2:
        return 0.0
    flips = sum(1 for a, b in zip(seen, seen[1:], strict=False) if a != b)
    return flips / (len(seen) - 1)


def mixed_on_one_commit(statuses_by_commit: dict[str, list[str]]) -> bool:
    """True if on at least one commit the test both passed and failed."""
    return any(PASSED in s and FAILED in s for s in statuses_by_commit.values())
