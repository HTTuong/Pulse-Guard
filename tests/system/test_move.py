"""A patient moved to another bed while a sensor measures, through the real processes (d257,
REQ-SES-04): nothing is lost on the way, and the station sees the patient in the new bed."""

from datetime import UTC, datetime
from typing import Any

import pytest

from tests.system.harness import System, eventually, parse
from tests.system.test_stay import assert_no_reading_lost, started

pytestmark = pytest.mark.rule("REQ-SES-04")

OXIMETER = {"SN-PO-0008": "PULSE_OXIMETER"}


def beds(system: System) -> dict[str, dict[str, Any]]:
    (unit,) = system.call("nurse", "GET", "/units").json()
    return {b["id"]: b for b in unit["beds"]}


def test_a_patient_moved_while_measured_keeps_every_reading_in_one_session(
    system: System,
) -> None:
    bed = system.equipped_bed(8, OXIMETER)
    old_bed = system.call("nurse", "GET", f"/sessions/{bed.session_id}").json()["bed_id"]
    sensor = started(system, bed).sensor(bed, "SN-PO-0008", "normal", seconds=16).start()
    eventually(lambda: len(system.readings(bed, "PR")) >= 5, 20, "5 readings before the move")

    new_bed = system.free_bed()
    moved_before = datetime.now(UTC)
    answer = system.call("nurse", "POST", f"/sessions/{bed.session_id}/move", {"bed_id": new_bed})
    assert (answer.json()["id"], answer.json()["bed_id"]) == (bed.session_id, new_bed)
    # The devices are not touched: still assigned and connected while the sensor measures.
    assert {d["serial"]: d["connection"] for d in answer.json()["devices"]} == {
        "SN-PM-0008": "CONNECTED", "SN-PO-0008": "CONNECTED"}  # fmt: skip

    assert sensor.wait(timeout=60) == 0
    eventually(lambda: len(system.readings(bed, "PR")) == 16, 10, "all 16 stored")
    assert_no_reading_lost(system, bed, 16)  # one session, every seq once, none refused
    after = [r for r in system.readings(bed, "PR") if parse(r["measured_at"]) > moved_before]
    assert len(after) >= 5, "the sensor measured on after the move, into the same session"

    now = beds(system)
    assert (now[old_bed]["occupied"], now[new_bed]["occupied"]) == (False, True)
    station = system.call("nurse", "GET", "/overview").json()["sessions"]
    (mine,) = [s for s in station if s["session_id"] == bed.session_id]
    assert mine["bed_label"] == now[new_bed]["label"]
