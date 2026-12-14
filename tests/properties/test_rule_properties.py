"""Properties of the reading rules (d264): what must hold for any input, not for the ones somebody
thought of. Hypothesis draws the inputs and shrinks a failing one to the smallest that still fails.
Each property is checked against a second, simpler statement of the rule (an oracle) or against a
law (idempotent, monotone, round trip), never against the code it tests."""

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from pulseguard.clock import to_wire
from pulseguard.measurements import rules

pytestmark = pytest.mark.rule("REQ-MEA-01", "REQ-MEA-02", "REQ-MEA-05")

NOW = datetime(2026, 11, 12, 18, 52, 3, tzinfo=UTC)
D = Decimal
# 1e6 is far beyond any plausible value and still keeps the float's shortest text exact
sent_values = st.floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False)


# The value as stored


@given(sent_values)
def test_a_stored_value_has_one_decimal_and_is_within_half_a_step_of_what_was_sent(
    sent: float,
) -> None:
    stored = rules.stored_value(sent)
    assert stored is not None
    assert stored.as_tuple().exponent == -1
    assert abs(stored - D(str(sent))) <= D("0.05")


@given(sent_values)
def test_storing_a_stored_value_changes_nothing(sent: float) -> None:
    stored = rules.stored_value(sent)
    assert stored is not None
    assert rules.stored_value(float(stored)) == stored


@given(sent_values, sent_values)
def test_a_larger_value_never_stores_smaller(a: float, b: float) -> None:
    low, high = sorted((a, b))
    stored_low, stored_high = rules.stored_value(low), rules.stored_value(high)
    assert stored_low is not None and stored_high is not None
    assert stored_low <= stored_high


@given(st.integers(min_value=-10_000_000, max_value=10_000_000))
def test_a_value_with_one_decimal_is_stored_as_it_is(tenths: int) -> None:
    assert rules.stored_value(tenths / 10) == D(tenths) / 10


@given(st.sampled_from([float("nan"), float("inf"), float("-inf")]))
def test_what_is_not_a_number_has_no_stored_value(sent: float) -> None:
    assert rules.stored_value(sent) is None


# Times


aware_times = st.datetimes(
    min_value=datetime(1970, 1, 1),  # noqa: DTZ001 (the bounds of a draw; the draws carry a zone)
    max_value=datetime(2200, 1, 1),  # noqa: DTZ001
    timezones=st.timezones(),
)


@given(aware_times)
def test_a_time_written_for_the_wire_reads_back_to_the_same_instant_to_the_millisecond(
    instant: datetime,
) -> None:
    text = to_wire(instant)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", text)
    read = rules.parse_time(text)
    assert read is not None
    assert read == instant.astimezone(UTC).replace(microsecond=instant.microsecond // 1000 * 1000)


# The edges of the time window, in microseconds, and a few either side, among the wider draws
EDGES = [60 * 10**6, -24 * 3600 * 10**6]
near_the_edges = st.builds(lambda edge, d: edge + d, st.sampled_from(EDGES), st.integers(-3, 3))
offsets = st.one_of(
    st.integers(min_value=-48 * 3600 * 10**6, max_value=3600 * 10**6), near_the_edges
)


@given(aware_times)
def test_a_time_without_an_offset_is_never_read(instant: datetime) -> None:
    assert rules.parse_time(instant.replace(tzinfo=None).isoformat()) is None


@given(offsets)
def test_a_time_passes_exactly_when_it_is_within_24_h_behind_and_60_s_ahead(micros: int) -> None:
    refusal = rules.check_time(NOW + timedelta(microseconds=micros), NOW)
    assert (refusal is None) == (-24 * 3600 * 10**6 <= micros <= 60 * 10**6)


# The plausible range


# A parameter and a value in tenths (-50.0 to 400.0), the edges of that parameter's range and the
# values either side of them drawn more often than the wide draw would reach them
HIGH_TENTHS = {"PR": 3000, "SPO2": 1000, "RR": 1200}


@st.composite
def parameter_and_tenths(draw: st.DrawFn) -> tuple[str, int]:
    parameter = draw(st.sampled_from(sorted(HIGH_TENTHS)))
    edge = draw(st.sampled_from([0, HIGH_TENTHS[parameter]]))
    tenths = draw(
        st.one_of(
            st.integers(min_value=-500, max_value=4000),
            st.sampled_from([-10, -1, 0, 1, 9, 10, 11]).map(lambda d: edge + d),
            st.sampled_from([-10, -1, 0, 1, 9, 10, 11]).map(lambda d: edge + d),
        )
    )
    return parameter, tenths


@given(parameter_and_tenths())
def test_a_value_passes_exactly_when_in_range_and_for_spo2_whole(
    drawn: tuple[str, int],
) -> None:
    parameter, tenths = drawn
    high = {"PR": 3000, "SPO2": 1000, "RR": 1200}[parameter]
    expected = 0 <= tenths <= high and (parameter != "SPO2" or tenths % 10 == 0)
    refusal = rules.check_value(parameter, D(tenths) / 10)
    assert (refusal is None) == expected
    assert refusal is None or refusal.code == "OUT_OF_RANGE"
