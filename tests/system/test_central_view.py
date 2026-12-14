"""The central view through the real processes (d256): what a nurse at the station sees while a
sensor measures, and after it goes silent (REQ-VIEW-01, REQ-VIEW-02, REQ-ALM-05)."""

import time
from datetime import datetime
from typing import Any

import pytest

from tests.system.harness import Bed, System, eventually, parse

pytestmark = pytest.mark.rule("REQ-VIEW-01", "REQ-VIEW-02", "REQ-ALM-05")


def overview(system: System, bed: Bed) -> tuple[datetime, dict[str, Any]]:
    """server_time and this bed's session, from one answer."""
    answer: dict[str, Any] = system.call("nurse", "GET", "/overview").json()
    (mine,) = [s for s in answer["sessions"] if s["session_id"] == bed.session_id]
    return parse(answer["server_time"]), mine


def vitals(system: System, bed: Bed) -> dict[str, dict[str, Any]]:
    return {v["parameter"]: v for v in overview(system, bed)[1]["vitals"]}


def when(system: System, bed: Bed, *, stale: bool, parameters: tuple[str, ...]) -> Any:
    """(server_time, vitals) once each of `parameters` is stale (or current); None until then."""
    at, session = overview(system, bed)
    found = {v["parameter"]: v for v in session["vitals"]}
    return (at, found) if all(found[p]["stale"] is stale for p in parameters) else None


def session_with_alarm(system: System, bed: Bed) -> dict[str, Any] | None:
    session = overview(system, bed)[1]
    return session if session["open_alarms"] else None


def test_a_silent_sensor_turns_stale_then_its_alarm_is_shown_next_to_its_values(
    system: System,
) -> None:
    bed = system.equipped_bed(7, {"SN-PO-0007": "PULSE_OXIMETER"})
    system.monitor(bed).start()
    eventually(lambda: system.connections(bed)[bed.monitor] == "CONNECTED", 15, "monitor shown")
    sensor = system.sensor(bed, "SN-PO-0007", "normal", seconds=12).start()

    # While it measures: pulse and SpO2 current, respiration never measured (no such sensor).
    _, current = eventually(
        lambda: when(system, bed, stale=False, parameters=("PR", "SPO2")), 20, "values current"
    )
    assert (current["RR"]["value"], current["RR"]["stale"]) == (None, True)
    assert 40 <= current["PR"]["value"] <= 140

    # The sensor ends. Its last value is shown until it is 15 s old, then stale, never longer.
    assert sensor.wait(timeout=60) == 0
    # The monitor forwards what it holds about a second later: wait for all 12 before reading
    # the last one (a first draft read it at once and was a second early).
    eventually(lambda: len(system.readings(bed, "PR")) == 12, 10, "all 12 stored")
    last = vitals(system, bed)["PR"]["measured_at"]
    seen_at, stale = eventually(
        lambda: when(system, bed, stale=True, parameters=("PR",)), 30, "PR stale"
    )
    assert stale["PR"]["measured_at"] == last  # the same value, now marked stale
    # Polled every 0.2 s: first seen stale just after 15 s, not later (the API's side of it).
    assert 15 < (seen_at - parse(last)).total_seconds() < 15 + 1

    # Then the watchdog's SENSOR_LOST, next to pulse and SpO2 and not respiration (REQ-VIEW-02).
    alarm = eventually(lambda: system.technical(bed, "SENSOR_LOST", "SN-PO-0007"), 10,
                       "SENSOR_LOST raised")[0]  # fmt: skip
    started = time.monotonic()
    view = eventually(lambda: session_with_alarm(system, bed), 5, "alarm in view")
    assert time.monotonic() - started < 5
    by_parameter = {v["parameter"]: v["alarm_ids"] for v in view["vitals"]}
    assert by_parameter == {"PR": [alarm["id"]], "SPO2": [alarm["id"]], "RR": []}
    listed = system.call("nurse", "GET", "/alarms").json()["items"]
    assert alarm["id"] in [a["id"] for a in listed]
