"""Run the failed tests again, to tell flaky from broken (08/02).

The runner is passed in, so the logic is tested without starting pytest. `pytest_runner` is the
real one: the failed tests by their node id, with a report of their own for each attempt.
"""

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from qa.results import FAILED, Result, parse

# (test ids, attempt number, where to write the JUnit file) -> the file written
Runner = Callable[[list[str], int, Path], Path]


def pytest_runner(test_ids: list[str], attempt: int, out: Path, cwd: Path | None = None) -> Path:
    """The tests again, each under the same marks and fixtures, with no result cache. `cwd` is the
    directory the ids are relative to (the repository, unless a test says otherwise)."""
    out = (out if out.is_absolute() else (cwd or Path.cwd()) / out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    report = out / f"rerun-{attempt}.xml"
    subprocess.run(  # noqa: S603 - our own interpreter and the ids of our own tests
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}",
         *test_ids],
        check=False, capture_output=True, cwd=cwd,
    )  # fmt: skip
    return report


def rerun(
    first: list[Result], times: int, out: Path, runner: Runner = pytest_runner
) -> list[Result]:
    """The first run's results plus `times` reruns of every test that failed in it.

    Only pytest results are rerun here: Robot has its own `--rerunfailed` (docs/quality-tools.md).
    A test that fails is run again even if an earlier rerun passed, so `times` attempts are always
    there to judge by: stopping at the first pass would hide a test that fails two times in three.
    """
    failed = [r.test_id for r in first if r.status == FAILED and r.source == "pytest"]
    attempts = list(first)
    if not failed:
        return attempts
    for n in range(1, times + 1):
        report = runner(failed, n + 1, out)
        attempts += [r for r in parse(report, attempt=n + 1) if r.test_id in failed]
    return attempts
