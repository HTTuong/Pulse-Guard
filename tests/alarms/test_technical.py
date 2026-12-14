"""Technical alarms SENSOR_LOST and MONITOR_LOST, the pure rules (REQ-ALM-05, REQ-ALM-04, d254).

"Sends nothing" is measured on stored data, not on frames or connections: in d251 a restarted
sensor sent frames every second and had every one refused, so nothing was stored (F-10).
"""

from datetime import UTC, datetime, timedelta

import pytest

from pulseguard.alarms.technical import BACK_FOR, SILENCE, Change, Open, Watch, decide

pytestmark = pytest.mark.rule("REQ-ALM-05", "REQ-ALM-04")

T0 = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


def s(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def sensor(last: float | None, run_from: float | None = None, held: bool = False) -> Watch:
    return Watch("SENSOR_LOST", None if last is None else s(last), s(0),
                 None if run_from is None else s(run_from), held)  # fmt: skip


def monitor(last: float | None, run_from: float | None = None) -> Watch:
    return Watch("MONITOR_LOST", None if last is None else s(last), s(0),
                 None if run_from is None else s(run_from))  # fmt: skip


def opened(
    code_priority: str, started: float, state: str = "ACTIVE", cleared: bool = False
) -> Open:
    return Open(code_priority, state, cleared, s(started))  # type: ignore[arg-type]


def test_the_two_durations_are_those_of_req_alm_05() -> None:
    assert (timedelta(seconds=15), timedelta(seconds=15)) == (SILENCE, BACK_FOR)


# ---- raising ----------------------------------------------------------------------------------


def test_a_sensor_silent_for_15_s_raises_a_medium_alarm_dated_when_the_15_s_ended() -> None:
    """Dated at the end of the silence, not when the check ran: a late check gives the same time."""
    for now in (115, 140):
        assert decide(sensor(last=100), None, s(now)) == [Change("RAISE", s(115), "MEDIUM")]


def test_one_millisecond_short_of_15_s_raises_nothing() -> None:
    assert decide(sensor(last=100), None, s(115) - timedelta(milliseconds=1)) == []


def test_a_monitor_silent_for_15_s_raises_a_high_alarm() -> None:
    assert decide(monitor(last=100), None, s(120)) == [Change("RAISE", s(115), "HIGH")]


def test_a_device_that_never_sent_counts_from_when_it_joined_the_session() -> None:
    assert decide(sensor(last=None), None, s(14)) == []
    assert decide(sensor(last=None), None, s(15)) == [Change("RAISE", s(15), "MEDIUM")]


def test_a_sensor_whose_monitor_is_silent_raises_nothing_of_its_own() -> None:
    """One cause, one alarm: when the monitor is gone every sensor goes quiet with it."""
    assert decide(sensor(last=100, held=True), None, s(200)) == []


def test_an_open_alarm_is_not_raised_again() -> None:
    assert decide(sensor(last=100), opened("MEDIUM", 115), s(300)) == []


# ---- resolving: 15 s of continuous data --------------------------------------------------------


@pytest.mark.parametrize("state", ["ACTIVE", "ACKNOWLEDGED"])
def test_a_medium_alarm_resolves_once_data_has_run_for_15_s(state: str) -> None:
    alarm = opened("MEDIUM", 115, state)
    assert decide(sensor(last=214, run_from=200), alarm, s(214)) == []
    assert decide(sensor(last=215, run_from=200), alarm, s(215)) == [Change("RESOLVE", s(215))]


def test_a_high_alarm_latches_when_data_is_back_and_resolves_only_when_acknowledged() -> None:
    """REQ-ALM-04: the same latching as a HIGH physiological alarm."""
    active = opened("HIGH", 115)
    assert decide(monitor(last=215, run_from=200), active, s(215)) == [Change("CLEARED", s(215))]
    cleared = opened("HIGH", 115, cleared=True)
    assert decide(monitor(last=230, run_from=200), cleared, s(230)) == []
    acknowledged = opened("HIGH", 115, "ACKNOWLEDGED")
    assert decide(monitor(last=215, run_from=200), acknowledged, s(215)) == [
        Change("RESOLVE", s(215))
    ]


def test_a_latched_alarm_whose_device_goes_silent_again_is_the_same_alarm_again() -> None:
    cleared = opened("HIGH", 115, cleared=True)
    assert decide(monitor(last=230, run_from=200), cleared, s(246)) == [Change("RECURRED", s(245))]


def test_data_that_arrives_late_resolves_no_earlier_than_the_alarm_began() -> None:
    """A monitor's backlog after an outage: the sensor measured all along, the station saw
    nothing. By measured time the run began before the alarm; the alarm still cannot end before
    it began."""
    alarm = opened("MEDIUM", 115)
    assert decide(sensor(last=150, run_from=95), alarm, s(151)) == [Change("RESOLVE", s(115))]


def test_data_too_new_to_be_a_run_of_15_s_while_still_flowing_keeps_the_alarm() -> None:
    assert decide(sensor(last=210, run_from=200), opened("MEDIUM", 115), s(211)) == []


def test_data_from_before_the_device_joined_the_session_does_not_count_against_it() -> None:
    """A monitor last seen in the previous patient's stay: its silence counts from joining."""
    old = Watch("MONITOR_LOST", s(-600), s(0), s(-700))
    assert decide(old, None, s(14)) == []
    assert decide(old, None, s(15)) == [Change("RAISE", s(15), "HIGH")]
