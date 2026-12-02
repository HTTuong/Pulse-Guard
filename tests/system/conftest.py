"""System tests: the real processes, opt in with PULSEGUARD_SYSTEM_TESTS=1 (d252).

They need PULSEGUARD_TEST_ADMIN_URL like the database tests, and take minutes, not seconds,
because the scenarios run in real time. When a test fails, the last lines each process wrote are
added to the report, since the cause is usually in another process than the test.
"""

import os
from collections.abc import Generator, Iterator
from pathlib import Path

import pytest

from tests.system.harness import System

STASH = pytest.StashKey[System]()


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/system/" in item.nodeid:
            item.add_marker(pytest.mark.system)


@pytest.fixture
def system(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[System]:
    if os.environ.get("PULSEGUARD_SYSTEM_TESTS") != "1":
        pytest.skip("system tests run with PULSEGUARD_SYSTEM_TESTS=1")
    admin_url = os.environ.get("PULSEGUARD_TEST_ADMIN_URL")
    if not admin_url:
        pytest.skip("PULSEGUARD_TEST_ADMIN_URL is not set")
    system = System(admin_url, tmp_path)
    request.node.stash[STASH] = system
    try:
        system.up()
        yield system
    finally:
        system.down()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    system = item.stash.get(STASH, None)
    if system is not None and report.failed:
        for process in system.processes.values():
            report.sections.append((f"process {process.name}", process.tail()))
    return report
