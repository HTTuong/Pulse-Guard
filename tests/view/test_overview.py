"""GET /overview: the central view of the open sessions of the caller's units, with the newest
value of each parameter, whether it is stale, and the open alarms (REQ-VIEW-01, REQ-VIEW-02,
REQ-CON-05, d256)."""

from datetime import timedelta
from typing import Any

import pytest

from pulseguard.clock import to_wire
from tests.alarms.test_watchdog import Stay
from tests.factories import reading
from tests.ingest.bed import equipped_bed
from tests.view.world import admit_w2, insert_alarm
from tests.ward import ADMIN, NURSE_W1, NURSE_W2, PHYSICIAN_W1, TECHNICIAN, W1, W2, Ward

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-VIEW-01", "REQ-VIEW-02", "REQ-CON-05")]


def overview(ward: Ward, actor: object = NURSE_W1, **params: object) -> dict[str, Any]:
    response = ward.client(actor).get("/api/v1/overview", params=params)  # type: ignore[arg-type]
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def vitals(ward: Ward) -> dict[str, dict[str, Any]]:
    (session,) = overview(ward)["sessions"]
    return {v["parameter"]: v for v in session["vitals"]}


# ---- which sessions, in which order -----------------------------------------------------------


def test_open_sessions_of_my_unit_by_bed_in_reading_order(ward: Ward) -> None:
    b10, b2, b1 = ward.open_session(1, 10), ward.open_session(2, 2), ward.open_session(3, 1)
    closed = ward.open_session(4, 4)
    assert ward.client(NURSE_W1).post(f"/api/v1/sessions/{closed}/discharge").status_code == 200
    admit_w2(ward, 5, 1)
    sessions = overview(ward)["sessions"]
    assert [(s["session_id"], s["bed_label"]) for s in sessions] == [
        (b1, "B1"), (b2, "B2"), (b10, "B10"),
    ]  # fmt: skip
    assert {s["unit_id"] for s in sessions} == {str(W1)}
    assert sessions[0]["patient"]["mrn"] == "TEST-0003"
    assert overview(ward, PHYSICIAN_W1)["sessions"] == sessions


def test_server_time_is_the_backends_clock(ward: Ward) -> None:
    assert overview(ward)["server_time"] == to_wire(ward.clock.now())


def test_a_nurse_of_two_units_gets_them_by_unit_code_or_one_by_filter(ward: Ward) -> None:
    w1 = ward.open_session(1, 1)
    w2 = admit_w2(ward, 2, 1)
    assert [s["session_id"] for s in overview(ward, NURSE_W2)["sessions"]] == [w2]
    both = type(NURSE_W1)(NURSE_W1.user_id, NURSE_W1.role, frozenset({W1, W2}))
    assert [s["session_id"] for s in overview(ward, both)["sessions"]] == [w1, w2]
    assert [s["session_id"] for s in overview(ward, both, unit_id=str(W2))["sessions"]] == [w2]


def test_a_unit_the_caller_does_not_work_on_is_refused(ward: Ward) -> None:
    response = ward.client(NURSE_W1).get("/api/v1/overview", params={"unit_id": str(W2)})
    assert response.status_code == 403


@pytest.mark.parametrize("actor", [TECHNICIAN, ADMIN])
def test_technicians_and_admins_see_no_vital_signs(ward: Ward, actor: object) -> None:
    """REQ-ACC-02."""
    assert ward.client(actor).get("/api/v1/overview").status_code == 403  # type: ignore[arg-type]


# ---- values and their age (REQ-VIEW-01) -------------------------------------------------------


def test_the_newest_value_by_measured_time_not_by_arrival(ward: Ward) -> None:
    bed = equipped_bed(ward, 1)
    ward.clock.current += timedelta(minutes=1)  # readings from before the assignment are refused
    now = ward.clock.now()
    newer = reading("SN-PO-0001", 2, now - timedelta(seconds=2), "PR", 80)
    older = reading("SN-PO-0001", 1, now - timedelta(seconds=4), "PR", 70)
    assert bed.send([newer]).json()["stored"]
    assert bed.send([older]).json()["stored"]  # arrives last, measured first
    pr = vitals(ward)["PR"]
    assert (pr["value"], pr["measured_at"], pr["stale"]) == (80, newer["measured_at"], False)


def test_every_parameter_is_listed_and_one_never_measured_is_stale(ward: Ward) -> None:
    bed = equipped_bed(ward, 1)
    assert bed.send([reading("SN-PO-0001", 1, ward.clock.now(), "SPO2", 97)]).status_code == 200
    (session,) = overview(ward)["sessions"]
    assert [v["parameter"] for v in session["vitals"]] == ["PR", "SPO2", "RR"]
    rr = session["vitals"][2]
    assert (rr["value"], rr["measured_at"], rr["stale"]) == (None, None, True)
    assert session["vitals"][1]["value"] == 97


@pytest.mark.parametrize(
    ("age", "stale"),
    [
        (timedelta(seconds=15), False),
        (timedelta(seconds=15, microseconds=1), True),
        (timedelta(minutes=10), True),
    ],
)
def test_a_value_older_than_15_s_is_stale(ward: Ward, age: timedelta, stale: bool) -> None:
    """REQ-VIEW-01: older than 15 s at server_time is stale, never shown as current."""
    bed = equipped_bed(ward, 1)
    measured = ward.clock.now()
    assert bed.send([reading("SN-PO-0001", 1, measured, "PR", 72)]).status_code == 200
    ward.clock.current = measured + age
    assert vitals(ward)["PR"]["stale"] is stale


def test_the_devices_with_their_connection(ward: Ward) -> None:
    """REQ-CON-05, the same fields as GET /sessions/{id}."""
    bed = equipped_bed(ward, 1)
    (session,) = overview(ward)["sessions"]
    alone = ward.client(NURSE_W1).get(f"/api/v1/sessions/{bed.session}").json()
    assert session["devices"] == alone["devices"]
    assert len(session["devices"]) == 3


# ---- open alarms, and which parameter each one affects (REQ-VIEW-02) ------------------------


def test_open_alarms_in_the_order_of_the_alarm_list(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    t = ward.clock.now() - timedelta(minutes=5)
    medium = insert_alarm(ward, session, "RR_HIGH", "MEDIUM", t)
    high = insert_alarm(ward, session, "PR_HIGH", "HIGH", t + timedelta(minutes=1))
    insert_alarm(ward, session, "SPO2_LOW", "HIGH", t, state="RESOLVED")
    (item,) = overview(ward)["sessions"]
    assert [a["id"] for a in item["open_alarms"]] == [high, medium]
    listed = ward.client(NURSE_W1).get("/api/v1/alarms").json()["items"]
    assert item["open_alarms"] == listed


def test_a_physiological_alarm_is_shown_next_to_its_own_parameter(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    alarm = insert_alarm(ward, session, "PR_HIGH", "HIGH", ward.clock.now())
    by_parameter = {p: v["alarm_ids"] for p, v in vitals(ward).items()}
    assert by_parameter == {"PR": [alarm], "SPO2": [], "RR": []}


def test_a_lost_sensor_is_shown_next_to_what_it_measures(ward: Ward) -> None:
    """Raised for real: the respiration sensor never sends, the watchdog finds it."""
    stay = Stay(ward)
    stay.live(16, sensors=("SN-PO-0001",))
    assert stay.sweep() == 1
    (alarm,) = stay.alarms()
    by_parameter = {p: v["alarm_ids"] for p, v in vitals(ward).items()}
    assert by_parameter == {"PR": [], "SPO2": [], "RR": [alarm["id"]]}


def test_a_lost_pulse_oximeter_affects_pulse_and_spo2(ward: Ward) -> None:
    bed = equipped_bed(ward, 1)
    alarm = insert_alarm(ward, bed.session, "SENSOR_LOST", "MEDIUM", ward.clock.now(),
                         device=bed.device_ids["SN-PO-0001"])  # fmt: skip
    by_parameter = {p: v["alarm_ids"] for p, v in vitals(ward).items()}
    assert by_parameter == {"PR": [alarm], "SPO2": [alarm], "RR": []}


def test_a_lost_monitor_affects_every_parameter(ward: Ward) -> None:
    bed = equipped_bed(ward, 1)
    now = ward.clock.now()
    lost = insert_alarm(ward, bed.session, "MONITOR_LOST", "HIGH", now,
                        device=bed.device_ids["SN-PM-0001"])  # fmt: skip
    pulse = insert_alarm(ward, bed.session, "PR_HIGH", "HIGH", now + timedelta(seconds=1))
    by_parameter = {p: v["alarm_ids"] for p, v in vitals(ward).items()}
    assert by_parameter == {"PR": [lost, pulse], "SPO2": [lost], "RR": [lost]}


def test_a_resolved_alarm_is_next_to_nothing(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    insert_alarm(ward, session, "PR_HIGH", "HIGH", ward.clock.now(), state="RESOLVED")
    assert all(v["alarm_ids"] == [] for v in vitals(ward).values())
