"""After a gap of the backend's own, silence is not raised for a while (F-19, F-36)."""

import pytest

from pulseguard.alarms.grace import GRACE
from pulseguard.alarms.watchdog import sweep
from tests.alarms.test_watchdog import Stay
from tests.ward import Ward

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-ALM-05")]


class WatchedStay(Stay):
    """The same stay, with the sweeps of the running app: they watch for the backend's own gaps."""

    def sweep(self) -> int:
        with self.ward.sessions() as db:
            changed = sweep(db, self.ward.clock.now(), watch_gaps=True)
            db.commit()
        return changed

    def seconds_of_sweeps(self, seconds: int) -> None:
        for _ in range(seconds):
            self.sweep()
            self.wait(1)


@pytest.fixture
def watched(ward: Ward) -> WatchedStay:
    return WatchedStay(ward)


def test_a_device_that_is_really_silent_is_raised_at_once_when_the_backend_was_not_away(
    watched: WatchedStay,
) -> None:
    for _ in range(4):  # the backend runs a sweep every second from the start
        watched.live(1)
        watched.sweep()
    watched.live(5)
    watched.seconds_of_sweeps(16)  # then every device goes silent
    assert {watched.device(a) for a in watched.alarms()} >= {"SN-PM-0001"}


def test_after_a_gap_of_the_backend_the_silence_it_saw_is_not_raised(watched: WatchedStay) -> None:
    watched.live(10)
    watched.sweep()
    watched.wait(20)  # the database is away: no call stored, no sweep ran
    watched.seconds_of_sweeps(int(GRACE.total_seconds()) - 2)  # still nothing arrives
    assert watched.alarms() == []


def test_a_device_that_is_back_after_the_gap_never_raises(watched: WatchedStay) -> None:
    watched.live(10)
    watched.sweep()
    watched.wait(20)
    watched.sweep()  # the first round after the gap
    watched.live(int(GRACE.total_seconds()) + 10)  # the devices send again; sweeps keep running
    for _ in range(3):
        watched.sweep()
    assert watched.alarms() == []


def test_a_device_still_silent_when_the_grace_ends_is_raised_and_dated_by_its_own_silence(
    watched: WatchedStay,
) -> None:
    watched.live(10)
    last_data = watched.ward.clock.now()
    watched.sweep()
    watched.wait(20)
    watched.seconds_of_sweeps(int(GRACE.total_seconds()) + 3)
    raised = watched.alarms()
    assert {watched.device(a) for a in raised} >= {"SN-PM-0001"}
    monitor = next(a for a in raised if watched.device(a) == "SN-PM-0001")
    assert str(monitor["started_at"]) < str(watched.ward.clock.now().isoformat())
    assert monitor["priority"] == "HIGH" and last_data < watched.ward.clock.now()
