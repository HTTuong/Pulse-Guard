"""The watchdog runs by itself inside the app, and one failed round does not stop it (d254)."""

import time
from collections.abc import Callable
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from pulseguard.alarms import watchdog
from pulseguard.api import app as app_module
from pulseguard.api.app import create_app
from pulseguard.config import Settings
from tests.conftest import TEST_JWT_SECRET
from tests.ingest.bed import equipped_bed
from tests.ward import Ward

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-ALM-05")]


def technical_alarms(ward: Ward) -> int:
    count = ward.scalar("SELECT count(*) FROM alarm WHERE kind = 'TECHNICAL'")
    assert isinstance(count, int)
    return count


def started(ward: Ward) -> TestClient:
    settings = Settings(jwt_secret=TEST_JWT_SECRET, watchdog_seconds=0.05)
    return TestClient(create_app(settings, ward.engine, ward.clock))


def wait_for(check: Callable[[], bool], seconds: float = 5) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return False


def test_the_app_raises_technical_alarms_without_being_asked(ward: Ward) -> None:
    equipped_bed(ward, 1)
    ward.clock.current += timedelta(seconds=20)  # nothing came from monitor or sensors
    with started(ward):
        assert wait_for(lambda: technical_alarms(ward) == 1)  # MONITOR_LOST; sensors held
    assert technical_alarms(ward) == 1


def test_a_failed_round_is_logged_and_the_next_round_runs(
    ward: Ward, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    calls = {"n": 0}
    real = watchdog.sweep

    def flaky(db: object, now: object, watch_gaps: bool = False) -> int:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database went away for a moment")
        return real(db, now, watch_gaps)  # type: ignore[arg-type]

    monkeypatch.setattr(app_module, "sweep", flaky)
    equipped_bed(ward, 1)
    ward.clock.current += timedelta(seconds=20)
    with started(ward):
        assert wait_for(lambda: technical_alarms(ward) == 1)
    assert "watchdog round failed" in caplog.text


def test_watchdog_seconds_0_turns_it_off(ward: Ward) -> None:
    equipped_bed(ward, 1)
    ward.clock.current += timedelta(seconds=20)
    settings = Settings(jwt_secret=TEST_JWT_SECRET, watchdog_seconds=0)
    with TestClient(create_app(settings, ward.engine, ward.clock)):
        time.sleep(0.3)
    assert technical_alarms(ward) == 0
