"""The pure checks of one reading, with no database and no clock (d263): every edge of every rule,
on both sides of it. `measurements/rules.py` is what the backend and the monitor both apply, so
these tests are the first place a change of a rule shows up (REQ-MEA-01, REQ-MEA-02, REQ-MEA-05)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from pulseguard.alarms.limits import DEFAULT_LIMITS
from pulseguard.measurements import rules
from tests.factories import reading

pytestmark = pytest.mark.rule("REQ-MEA-01", "REQ-MEA-02", "REQ-MEA-05")

NOW = datetime(2026, 11, 12, 18, 52, 3, tzinfo=UTC)
D = Decimal


def code(refusal: rules.Refusal | None) -> str | None:
    return refusal.code if refusal else None


# The value as it is stored: one decimal, half away from zero, never NaN or infinity


@pytest.mark.parametrize(
    ("sent", "stored"),
    [
        (72, "72.0"), (72.04, "72.0"), (72.05, "72.1"), (72.15, "72.2"), (72.25, "72.3"),
        (-0.05, "-0.1"), (-0.04, "-0.0"), (0.0, "0.0"), (300.04, "300.0"), (300.05, "300.1"),
        (99999.9, "99999.9"),
    ],
)  # fmt: skip
def test_a_value_is_stored_with_one_decimal_rounded_half_away_from_zero(
    sent: float, stored: str
) -> None:
    assert rules.stored_value(sent) == D(stored)


@pytest.mark.parametrize("sent", [float("nan"), float("inf"), float("-inf"), 1e30, 1e300])
def test_a_value_that_can_never_be_a_measurement_has_no_stored_value(sent: float) -> None:
    assert rules.stored_value(sent) is None


def test_two_values_that_store_the_same_are_the_same_reading() -> None:
    assert rules.stored_value(72.04) == rules.stored_value(72.0) == rules.stored_value(71.96)
    assert rules.stored_value(72.04) != rules.stored_value(72.06)


# A time needs an offset: never read as local time


@pytest.mark.parametrize(
    "text",
    [
        "2026-11-12T18:52:03.000Z", "2026-11-12T18:52:03Z", "2026-11-12T20:52:03.000+02:00",
        "2026-11-12T18:52:03.123456+00:00",
    ],
)  # fmt: skip
def test_a_time_with_an_offset_is_read(text: str) -> None:
    parsed = rules.parse_time(text)
    assert parsed is not None and parsed.tzinfo is not None


@pytest.mark.parametrize(
    "text",
    [
        "2026-11-12T18:52:03", "2026-11-12", "2026-02-30T10:00:00Z", "2026-13-01T10:00:00Z",
        "2026-11-12T25:00:00Z", "yesterday", "", " ", "1731437523",
    ],
)  # fmt: skip
def test_a_time_without_an_offset_or_that_does_not_exist_is_not_read(text: str) -> None:
    assert rules.parse_time(text) is None


def test_the_same_instant_in_two_offsets_is_the_same_time() -> None:
    assert rules.parse_time("2026-11-12T20:52:03.000+02:00") == rules.parse_time(
        "2026-11-12T18:52:03.000Z"
    )


# Which parameter a device measures, and in what unit


@pytest.mark.parametrize(
    ("kind", "parameter", "passes"),
    [
        ("PULSE_OXIMETER", "PR", True), ("PULSE_OXIMETER", "SPO2", True),
        ("PULSE_OXIMETER", "RR", False), ("RESPIRATION", "RR", True),
        ("RESPIRATION", "PR", False), ("RESPIRATION", "SPO2", False),
        ("PATIENT_MONITOR", "PR", False), ("PATIENT_MONITOR", "RR", False),
        ("THERMOMETER", "PR", False), ("", "PR", False),
    ],
)  # fmt: skip
def test_a_device_measures_only_the_parameters_of_its_kind(
    kind: str, parameter: str, passes: bool
) -> None:
    assert code(rules.check_kind(kind, parameter)) == (None if passes else "WRONG_PARAMETER")


@pytest.mark.parametrize(
    ("parameter", "unit"), [("PR", "beats/min"), ("SPO2", "%"), ("RR", "breaths/min")]
)
def test_the_right_unit_passes(parameter: str, unit: str) -> None:
    assert rules.check_unit(parameter, unit) is None


@pytest.mark.parametrize(
    ("parameter", "unit"),
    [
        ("PR", "bpm"), ("PR", "%"), ("PR", "Beats/min"), ("PR", ""), ("PR", "beats/min "),
        ("SPO2", "percent"), ("SPO2", "beats/min"), ("RR", "beats/min"), ("RR", "breaths/s"),
    ],
)  # fmt: skip
def test_any_other_unit_is_refused(parameter: str, unit: str) -> None:
    assert code(rules.check_unit(parameter, unit)) == "BAD_UNIT"


# The time window: 60 s ahead and 24 h behind the server's clock, both edges inclusive


@pytest.mark.parametrize(
    ("offset", "passes"),
    [
        (timedelta(0), True), (timedelta(seconds=60), True),
        (timedelta(seconds=60, microseconds=1), False), (timedelta(seconds=61), False),
        (timedelta(seconds=-1), True), (-timedelta(hours=24), True),
        (-timedelta(hours=24, microseconds=1), False), (-timedelta(hours=25), False),
    ],
)  # fmt: skip
def test_the_edges_of_the_time_window(offset: timedelta, passes: bool) -> None:
    assert code(rules.check_time(NOW + offset, NOW)) == (None if passes else "BAD_TIME")


def test_an_unreadable_time_is_bad_time() -> None:
    assert code(rules.check_time(None, NOW)) == "BAD_TIME"


def test_the_window_follows_the_clock_it_is_given() -> None:
    later = NOW + timedelta(days=3)
    assert rules.check_time(later, later) is None
    assert code(rules.check_time(NOW, later)) == "BAD_TIME"


# The plausible range of each parameter, inclusive, judged on the value as stored


@pytest.mark.parametrize(
    ("parameter", "low", "high"), [("PR", 0, 300), ("SPO2", 0, 100), ("RR", 0, 120)]
)
def test_the_edges_of_the_plausible_range(parameter: str, low: int, high: int) -> None:
    assert rules.check_value(parameter, D(low)) is None
    assert rules.check_value(parameter, D(high)) is None
    assert code(rules.check_value(parameter, D(low) - D("0.1"))) == "OUT_OF_RANGE"
    assert code(rules.check_value(parameter, D(high) + D("0.1"))) == "OUT_OF_RANGE"


@pytest.mark.parametrize(("parameter", "high"), [("PR", 300), ("SPO2", 100), ("RR", 120)])
def test_a_whole_number_just_above_the_range_is_out_of_range(parameter: str, high: int) -> None:
    """Whole, so it is the range that refuses it and not the whole-number rule of SPO2."""
    assert code(rules.check_value(parameter, D(high + 1))) == "OUT_OF_RANGE"


def test_a_value_is_judged_as_stored_not_as_sent() -> None:
    """300.04 is stored as 300.0 and passes; 300.05 is stored as 300.1 and does not."""
    assert rules.check_value("PR", rules.stored_value(300.04)) is None
    assert code(rules.check_value("PR", rules.stored_value(300.05))) == "OUT_OF_RANGE"


@pytest.mark.parametrize("parameter", ["PR", "SPO2", "RR"])
def test_no_value_at_all_is_out_of_range(parameter: str) -> None:
    assert code(rules.check_value(parameter, None)) == "OUT_OF_RANGE"


@pytest.mark.parametrize(("value", "passes"), [("95", True), ("95.0", True), ("95.5", False)])
def test_spo2_is_a_whole_number(value: str, passes: bool) -> None:
    assert code(rules.check_value("SPO2", D(value))) == (None if passes else "OUT_OF_RANGE")


@pytest.mark.parametrize("parameter", ["PR", "RR"])
def test_pulse_and_respiration_may_have_a_decimal(parameter: str) -> None:
    assert rules.check_value(parameter, D("16.5")) is None


# The tables agree with each other, and with what the tests and the alarms use


def test_every_parameter_has_a_unit_a_range_and_a_kind_that_measures_it() -> None:
    measured = set().union(*rules.PARAMETERS_OF_KIND.values())
    assert set(rules.UNITS) == set(rules.PLAUSIBLE) == measured


def test_the_range_has_its_low_below_its_high() -> None:
    assert all(low < high for low, high in rules.PLAUSIBLE.values())


@pytest.mark.parametrize("parameter", ["PR", "SPO2", "RR"])
def test_every_alarm_limit_can_be_reached_by_a_plausible_value(parameter: str) -> None:
    """A limit outside the plausible range would be an alarm that no accepted reading can raise."""
    low, high = rules.PLAUSIBLE[parameter]
    limits = DEFAULT_LIMITS[parameter]
    for limit in (limits.high_low, limits.medium_low, limits.medium_high, limits.high_high):
        assert limit is None or low <= limit <= high


@pytest.mark.parametrize("parameter", ["PR", "SPO2", "RR"])
def test_a_reading_the_factory_builds_passes_every_check(parameter: str) -> None:
    """The factory's unit comes from the rules, so what it builds is accepted by them."""
    kind = next(k for k, ps in rules.PARAMETERS_OF_KIND.items() if parameter in ps)
    built = reading("SN-0001", 1, NOW, parameter, 72 if parameter != "RR" else 16)
    assert rules.check_kind(kind, str(built["parameter"])) is None
    assert rules.check_unit(str(built["parameter"]), str(built["unit"])) is None
    time = rules.parse_time(str(built["measured_at"]))
    assert rules.check_time(time, NOW) is None
