"""GET /alarms: the open alarms of the caller's units for the central view (REQ-VIEW-02,
REQ-ALM-08, d256)."""

from datetime import timedelta
from typing import Any

import pytest

from pulseguard.access.actor import Actor
from tests.view.world import admit_w2, insert_alarm
from tests.ward import ADMIN, NURSE_W1, NURSE_W2, PHYSICIAN_W1, TECHNICIAN, W2, Ward

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-VIEW-02", "REQ-ALM-08")]


def listed(ward: Ward, actor: Actor = NURSE_W1, **params: Any) -> list[str]:
    response = ward.client(actor).get("/api/v1/alarms", params=params)
    assert response.status_code == 200, response.text
    return [a["id"] for a in response.json()["items"]]


def test_high_before_medium_then_oldest_first(ward: Ward) -> None:
    one, two = ward.open_session(1, 1), ward.open_session(2, 2)
    t = ward.clock.now() - timedelta(minutes=10)
    medium_old = insert_alarm(ward, one, "RR_HIGH", "MEDIUM", t)
    high_new = insert_alarm(ward, two, "PR_HIGH", "HIGH", t + timedelta(minutes=5))
    high_old = insert_alarm(ward, one, "PR_HIGH", "HIGH", t + timedelta(minutes=1))
    medium_new = insert_alarm(ward, two, "SPO2_LOW", "MEDIUM", t + timedelta(minutes=2))
    assert listed(ward) == [high_old, high_new, medium_old, medium_new]


def test_the_same_start_time_is_ordered_by_id(ward: Ward) -> None:
    """A fixed order, so that pages never overlap (api.md, Pagination)."""
    at = ward.clock.now()
    ids = [insert_alarm(ward, ward.open_session(n, n), "PR_HIGH", "HIGH", at) for n in (1, 2, 3)]
    assert listed(ward) == sorted(ids)


def test_acknowledged_alarms_are_open_and_resolved_ones_are_not(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    at = ward.clock.now()
    active = insert_alarm(ward, session, "PR_HIGH", "HIGH", at)
    acknowledged = insert_alarm(ward, session, "RR_HIGH", "MEDIUM", at, "ACKNOWLEDGED")
    insert_alarm(ward, session, "SPO2_LOW", "HIGH", at, state="RESOLVED")
    assert listed(ward) == [active, acknowledged]
    assert listed(ward, state="ACKNOWLEDGED") == [acknowledged]
    assert listed(ward, state="ACTIVE") == [active]


def test_resolved_is_not_a_state_this_list_can_be_filtered_by(ward: Ward) -> None:
    response = ward.client(NURSE_W1).get("/api/v1/alarms", params={"state": "RESOLVED"})
    assert response.status_code == 400


def test_alarms_of_a_discharged_patient_are_never_listed(ward: Ward) -> None:
    """REQ-ALM-08. Discharge resolves its alarms; the list also takes only sessions in a bed
    now, so an alarm left unresolved by a bug still does not appear as current."""
    session = ward.open_session(1, 1)
    insert_alarm(ward, session, "PR_HIGH", "HIGH", ward.clock.now())
    assert ward.client(NURSE_W1).post(f"/api/v1/sessions/{session}/discharge").status_code == 200
    assert listed(ward) == []
    with ward.engine.begin() as connection:  # the bug: an alarm of a closed session left open
        from sqlalchemy import text

        connection.execute(
            text(
                "UPDATE alarm SET state = 'ACTIVE', resolved_at = NULL, resolution = NULL, "
                "acknowledged_at = NULL, acknowledged_by = NULL"
            )
        )
    assert listed(ward) == []


def test_each_nurse_sees_only_her_units_alarms(ward: Ward) -> None:
    at = ward.clock.now()
    w1 = insert_alarm(ward, ward.open_session(1, 1), "PR_HIGH", "HIGH", at)
    w2 = insert_alarm(ward, admit_w2(ward, 2, 1), "PR_HIGH", "HIGH", at)
    assert listed(ward, NURSE_W1) == [w1]
    assert listed(ward, PHYSICIAN_W1) == [w1]
    assert listed(ward, NURSE_W2) == [w2]
    assert listed(ward, NURSE_W2, unit_id=str(W2)) == [w2]


def test_a_unit_the_caller_does_not_work_on_is_refused(ward: Ward) -> None:
    response = ward.client(NURSE_W1).get("/api/v1/alarms", params={"unit_id": str(W2)})
    assert response.status_code == 403


@pytest.mark.parametrize("actor", [TECHNICIAN, ADMIN])
def test_technicians_and_admins_see_no_alarms(ward: Ward, actor: object) -> None:
    """REQ-ACC-02: an alarm carries a vital sign's state."""
    assert ward.client(actor).get("/api/v1/alarms").status_code == 403  # type: ignore[arg-type]


def test_pages_follow_the_order_without_gaps_or_repeats(ward: Ward) -> None:
    sessions = [ward.open_session(n, n) for n in range(1, 6)]
    t = ward.clock.now() - timedelta(minutes=10)
    for n, session in enumerate(sessions):
        insert_alarm(ward, session, "PR_HIGH", "HIGH", t + timedelta(minutes=n % 2))
        insert_alarm(ward, session, "RR_HIGH", "MEDIUM", t + timedelta(minutes=n % 3))
    everything = listed(ward, limit=500)
    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 3}
        if cursor:
            params["cursor"] = cursor
        page = ward.client(NURSE_W1).get("/api/v1/alarms", params=params).json()
        seen += [a["id"] for a in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(everything) == 10
    assert seen == everything


def test_a_cursor_from_another_filter_is_refused(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    at = ward.clock.now()
    insert_alarm(ward, session, "PR_HIGH", "HIGH", at)
    insert_alarm(ward, session, "RR_HIGH", "HIGH", at)
    cursor = ward.client(NURSE_W1).get("/api/v1/alarms", params={"limit": 1}).json()["next_cursor"]
    response = ward.client(NURSE_W1).get(
        "/api/v1/alarms", params={"limit": 1, "cursor": cursor, "state": "ACTIVE"}
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_CURSOR"
