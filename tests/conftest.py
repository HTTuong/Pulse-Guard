"""Shared fixtures.

Database tests need PULSEGUARD_TEST_ADMIN_URL, a URL with rights to create databases.
Each test that asks for `fresh_database_url` gets its own empty database, dropped afterwards.
"""

import os
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from hypothesis import settings
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from tests.ordering import reorder

ROOT = Path(__file__).resolve().parent.parent

# Property tests (tests/properties): 100 examples a test; PULSEGUARD_HYPOTHESIS=thorough draws 2000.
# No deadline per example: a slow machine must not fail a test (R-TEST-01). A failure prints the
# blob that runs it again, and Hypothesis keeps it in .hypothesis/ to try first next time.
settings.register_profile("default", max_examples=100, deadline=None, print_blob=True)
settings.register_profile("thorough", settings.get_profile("default"), max_examples=2000)
settings.load_profile(os.environ.get("PULSEGUARD_HYPOTHESIS", "default"))

# Every app built in the tests signs tokens with this fixed, fake secret.
TEST_JWT_SECRET = "test-only-secret-not-for-production-0123456789"
os.environ.setdefault("PULSEGUARD_JWT_SECRET", TEST_JWT_SECRET)


class FakeClock:
    """A clock a test sets and moves by hand."""

    def __init__(self, start: datetime) -> None:
        self.current = start

    def now(self) -> datetime:
        return self.current


def pytest_report_header(config: pytest.Config) -> str | None:
    setting = os.environ.get("PULSEGUARD_TEST_ORDER")
    return f"test order: {setting}" if setting else None


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """With PULSEGUARD_TEST_ORDER set, runs the tests in that order (tests/ordering.py)."""
    try:
        items[:] = reorder(items, os.environ.get("PULSEGUARD_TEST_ORDER"))
    except ValueError as error:
        raise pytest.UsageError(str(error)) from error


@pytest.fixture(autouse=True)
def _requirements_in_the_junit_report(
    request: pytest.FixtureRequest, record_property: Callable[[str, object], None]
) -> None:
    """Writes the ids a test is marked with (`rule`, on the test, its class or its file) into the
    JUnit XML as the property `rules`, so a report says which requirement each result is about."""
    ids = sorted({arg for mark in request.node.iter_markers("rule") for arg in mark.args})
    if ids:
        record_property("rules", ",".join(ids))


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock(datetime(2026, 11, 12, 18, 52, 3, tzinfo=UTC))


def admin_url() -> str:
    url = os.environ.get("PULSEGUARD_TEST_ADMIN_URL")
    if not url:
        pytest.skip("PULSEGUARD_TEST_ADMIN_URL is not set")
    return url


@pytest.fixture
def fresh_database_url() -> Iterator[str]:
    base = make_url(admin_url())
    name = f"pulseguard_test_{uuid.uuid4().hex[:12]}"
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield base.set(database=name).render_as_string(hide_password=False)
    finally:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


def alembic_config(database_url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["database_url"] = database_url
    return config


@pytest.fixture
def migrated_database_url(fresh_database_url: str) -> str:
    command.upgrade(alembic_config(fresh_database_url), "head")
    return fresh_database_url


# Shared fixtures from other files, registered here so every test package sees them.
from tests.ward import ward  # noqa: E402, F401
