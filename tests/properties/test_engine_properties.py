"""Properties of the alarm engine (REQ-ALM-01, -02, -04, -05): for any run of readings, with gaps,
repeats, late readings and nurses acknowledging in between, the engine keeps its rules.

The example tests of tests/alarms/test_engine.py say what happens in the cases somebody thought
of. Here Hypothesis draws the runs, and each check is made against a second, simpler way of
telling the same thing (`lasted_in`, written from the rules in prd.md, not from the engine)."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from hypothesis import find, given, settings
from hypothesis import strategies as st

from pulseguard.alarms.engine import Limits, OpenAlarm, Priority, Side, SideState, band, step

pytestmark = pytest.mark.rule("REQ-ALM-01", "REQ-ALM-02", "REQ-ALM-04", "REQ-ALM-05")

# The numbers of prd.md, written here again and not imported: a changed constant in the engine
# must make these tests fail, not move the oracle along with it.
HIGH_S, MEDIUM_S, CLEAR_S, GAP_S = 5, 10, 10, 15

T0 = datetime(2026, 11, 19, 8, 0, tzinfo=UTC)
RANK = {None: 0, "MEDIUM": 1, "HIGH": 2}
Band = Priority | None
Reading = tuple[int, Band, bool]

# A run is made of stretches in one band (so long stretches, the rare and interesting case, are
# common): each stretch starts after a gap, then goes on one second at a time. Now and then a late
# or repeated reading, and a nurse acknowledging after a reading.
stretches = st.tuples(
    st.sampled_from([1, 1, 2, 5, 9, 10, 14, 15, 15, 16, 16, 40]),
    st.sampled_from([None, "MEDIUM", "HIGH"]),
    st.integers(min_value=1, max_value=14),
    st.booleans(),
    st.sampled_from([None, None, 0, -3]),  # a late or repeated reading ...
    st.sampled_from([None, "MEDIUM", "HIGH"]),  # ... falling in this band ...
    st.sampled_from([1, 2, 3, 100]),  # ... after every this many readings of the stretch
)


@st.composite
def runs(draw: st.DrawFn) -> list[Reading]:
    run: list[Reading] = []
    for gap, value_band, length, acknowledge, late, late_band, every in draw(
        st.lists(stretches, max_size=8)
    ):
        for i in range(length):
            run.append((gap if i == 0 else 1, value_band, acknowledge and i == length - 1))
            if late is not None and (i + 1) % every == 0:
                run.append((late, late_band, False))
    return run


@dataclass
class Seen:
    at: datetime
    value_band: Band
    before: OpenAlarm | None
    after: OpenAlarm | None
    kinds: list[str]
    priorities: list[Priority | None]
    skipped: bool  # by the rule: not newer than the newest reading taken so far
    engine_skipped: bool  # what the engine says about it


def play(run: list[Reading]) -> list[Seen]:
    state, alarm, at = SideState(), None, T0
    newest: datetime | None = None
    seen = []
    for gap, value_band, acknowledge in run:
        at += timedelta(seconds=gap)
        late = newest is not None and at <= newest
        newest = at if newest is None else max(newest, at)
        before: OpenAlarm | None = alarm
        outcome = step(state, alarm, value_band, at)
        state, alarm = outcome.state, outcome.alarm
        seen.append(
            Seen(
                at,
                value_band,
                before,
                alarm,
                [c.kind for c in outcome.changes],
                [c.priority for c in outcome.changes],
                late,
                outcome.skipped,
            )
        )
        if acknowledge and alarm is not None:
            alarm = replace(alarm, state="ACKNOWLEDGED")  # what the service does for a nurse
    return seen


def lasted_in(history: list[Seen], accepted: set[Band]) -> float:
    """Seconds the readings that end the history have all been in `accepted` bands, with no gap
    over 15 s and not counting late readings: written from the rule, not from the engine."""
    counted = [s for s in history if not s.skipped]
    if not counted or counted[-1].value_band not in accepted:
        return 0.0
    start = counted[-1].at
    for later, earlier in zip(reversed(counted), reversed(counted[:-1]), strict=False):
        if earlier.value_band not in accepted or (later.at - earlier.at).total_seconds() > GAP_S:
            break
        start = earlier.at
    return (counted[-1].at - start).total_seconds()


def expected_change(history: list[Seen]) -> tuple[str, Priority | None] | None:
    """The one change the rules ask for at the last reading of `history`, or None."""
    now = history[-1]
    before = now.before
    if now.skipped:
        return None
    if before is None:
        if lasted_in(history, {"HIGH"}) >= HIGH_S:
            return ("RAISE", "HIGH")
        if lasted_in(history, {"MEDIUM", "HIGH"}) >= MEDIUM_S:
            return ("RAISE", "MEDIUM")
        return None
    if now.value_band is not None:
        if before.priority == "MEDIUM" and lasted_in(history, {"HIGH"}) >= HIGH_S:
            return ("ESCALATE", "HIGH")
        return ("RECURRED", None) if before.condition_cleared else None
    if lasted_in(history, {None}) >= CLEAR_S:
        if before.state == "ACTIVE" and before.priority == "HIGH":
            return None if before.condition_cleared else ("CLEARED", None)
        return ("RESOLVE", None)
    return None


@given(runs())
def test_at_every_reading_the_engine_does_what_the_rules_ask_and_nothing_else(
    run: list[Reading],
) -> None:
    played = play(run)
    for i, s in enumerate(played):
        assert s.engine_skipped == s.skipped, f"reading {i}: late or repeated is not taken"
        expected = expected_change(played[: i + 1])
        got = list(zip(s.kinds, s.priorities, strict=True))
        assert got == ([expected] if expected else []), f"reading {i} at {s.at - T0}"


@given(runs())
def test_every_change_leaves_the_alarm_as_the_rules_say(run: list[Reading]) -> None:
    for s in play(run):
        before, after = s.before, s.after
        match s.kinds:
            case []:
                assert after == before
            case ["RAISE"]:
                assert before is None
                assert after == OpenAlarm(s.priorities[0] or "MEDIUM", "ACTIVE", False)
            case ["ESCALATE"]:
                assert before is not None and before.priority == "MEDIUM"
                assert after == OpenAlarm("HIGH", "ACTIVE", False)
            case ["CLEARED"]:
                assert before is not None
                assert after == replace(before, condition_cleared=True)
            case ["RECURRED"]:
                assert before is not None
                assert after == replace(before, condition_cleared=False)
            case ["RESOLVE"]:
                assert before is not None and after is None
            case other:
                raise AssertionError(f"unknown change {other}")


@given(runs())
def test_the_same_readings_always_give_the_same_alarms(run: list[Reading]) -> None:
    assert play(run) == play(run)


@given(runs())
def test_an_open_alarm_is_never_lowered(run: list[Reading]) -> None:
    for s in play(run):
        if s.before is not None and s.after is not None:
            assert RANK[s.after.priority] >= RANK[s.before.priority]


@given(runs())
def test_a_late_or_repeated_reading_changes_nothing(run: list[Reading]) -> None:
    for s in play(run):
        if s.skipped:
            assert s.kinds == [] and s.after == s.before


@given(runs())
def test_a_run_with_nothing_abnormal_raises_nothing(run: list[Reading]) -> None:
    normal: list[Reading] = [(gap, None, ack) for gap, _, ack in run]
    assert all(s.after is None and s.kinds == [] for s in play(normal))


@given(runs())
def test_a_latched_alarm_that_is_not_acknowledged_is_never_resolved_by_the_engine(
    run: list[Reading],
) -> None:
    """An active HIGH alarm leaves only when a nurse acknowledges it (REQ-ALM-04)."""
    never_acknowledged: list[Reading] = [(gap, value_band, False) for gap, value_band, _ in run]
    for s in play(never_acknowledged):
        if s.before is not None and s.before.priority == "HIGH" and s.before.state == "ACTIVE":
            assert "RESOLVE" not in s.kinds


@pytest.mark.parametrize("kind", ["RAISE", "ESCALATE", "CLEARED", "RECURRED", "RESOLVE"])
def test_the_runs_drawn_reach_every_kind_of_change(kind: str) -> None:
    """A guard on the strategy, not on the engine: the properties above would be true for any
    engine if the runs never got as far as an escalation. This fails when no run reaches one."""
    find(
        runs(),
        lambda run: any(kind in s.kinds for s in play(run)),
        settings=settings(max_examples=3000, database=None, deadline=None),
    )


# The bands of a set of limits


def ordered_limits(numbers: list[int]) -> Limits:
    a, b, c, d = sorted(numbers)
    return Limits(Decimal(a), Decimal(b), Decimal(c), Decimal(d))


limits_strategy = st.lists(st.integers(-50, 400), min_size=4, max_size=4).map(ordered_limits)
values = st.integers(-600, 4500).map(lambda tenths: Decimal(tenths) / 10)


@given(limits_strategy, values, values)
def test_a_higher_value_is_never_in_a_lower_band_on_the_high_side(
    limits: Limits, a: Decimal, b: Decimal
) -> None:
    low, high = sorted((a, b))
    assert RANK[band(limits, "HIGH", low)] <= RANK[band(limits, "HIGH", high)]


@given(limits_strategy, values, values)
def test_a_lower_value_is_never_in_a_lower_band_on_the_low_side(
    limits: Limits, a: Decimal, b: Decimal
) -> None:
    low, high = sorted((a, b))
    assert RANK[band(limits, "LOW", high)] <= RANK[band(limits, "LOW", low)]


@given(limits_strategy)
def test_a_value_at_a_limit_is_in_the_band_of_that_limit(limits: Limits) -> None:
    """The limits are inclusive: at or below, at or above."""
    assert limits.high_low is not None and limits.medium_low is not None
    assert limits.medium_high is not None and limits.high_high is not None
    assert band(limits, "LOW", limits.high_low) == "HIGH"
    assert RANK[band(limits, "LOW", limits.medium_low)] >= 1
    assert band(limits, "HIGH", limits.high_high) == "HIGH"
    assert RANK[band(limits, "HIGH", limits.medium_high)] >= 1


@given(limits_strategy, values, st.sampled_from(["LOW", "HIGH"]))
def test_a_side_with_no_limit_never_alarms(limits: Limits, value: Decimal, side: Side) -> None:
    off = (
        Limits(None, None, limits.medium_high, limits.high_high)
        if side == "LOW"
        else Limits(limits.high_low, limits.medium_low, None, None)
    )
    assert band(off, side, value) is None
