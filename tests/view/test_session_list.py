"""GET /sessions: the sessions of the caller's units, open ones and those closed less than
6 days ago (REQ-SES-05, REQ-ACC-02, d256)."""

from datetime import timedelta

import pytest

from tests.view.world import admit_w2
from tests.ward import ADMIN, NURSE_W1, NURSE_W2, PHYSICIAN_W1, TECHNICIAN, W1, W2, Ward

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-SES-05", "REQ-ACC-02")]


def listed(ward: Ward, actor: object = NURSE_W1, **params: object) -> list[str]:
    response = ward.client(actor).get("/api/v1/sessions", params=params)  # type: ignore[arg-type]
    assert response.status_code == 200, response.text
    return [s["id"] for s in response.json()["items"]]


def admit_minutes_apart(ward: Ward, count: int) -> list[str]:
    sessions = []
    for n in range(1, count + 1):
        sessions.append(ward.open_session(n, n))
        ward.clock.current += timedelta(minutes=1)
    return sessions


def discharge(ward: Ward, session: str) -> None:
    assert ward.client(NURSE_W1).post(f"/api/v1/sessions/{session}/discharge").status_code == 200


def test_newest_admission_first_open_and_closed(ward: Ward) -> None:
    first, second, third = admit_minutes_apart(ward, 3)
    discharge(ward, second)
    assert listed(ward) == [third, second, first]
    assert listed(ward, PHYSICIAN_W1) == [third, second, first]


def test_the_status_filter(ward: Ward) -> None:
    first, second, third = admit_minutes_apart(ward, 3)
    discharge(ward, second)
    assert listed(ward, status="OPEN") == [third, first]
    assert listed(ward, status="CLOSED") == [second]


def test_a_session_is_shown_as_the_api_shows_it_alone(ward: Ward) -> None:
    (session,) = admit_minutes_apart(ward, 1)
    (item,) = ward.client(NURSE_W1).get("/api/v1/sessions").json()["items"]
    assert item == ward.client(NURSE_W1).get(f"/api/v1/sessions/{session}").json()


def test_a_closed_session_is_listed_until_6_days_after_discharge(ward: Ward) -> None:
    """REQ-SES-05: listed while less than 6 days have passed; at 6 days it is gone."""
    (session,) = admit_minutes_apart(ward, 1)
    discharged_at = ward.clock.now()
    discharge(ward, session)
    ward.clock.current = discharged_at + timedelta(days=6) - timedelta(microseconds=1)
    assert listed(ward) == [session]
    ward.clock.current = discharged_at + timedelta(days=6)
    assert listed(ward) == []
    assert listed(ward, status="CLOSED") == []


def test_an_open_session_is_listed_however_old(ward: Ward) -> None:
    (session,) = admit_minutes_apart(ward, 1)
    ward.clock.current += timedelta(days=30)
    assert listed(ward) == [session]


def test_each_nurse_sees_only_her_units_sessions(ward: Ward) -> None:
    (w1,) = admit_minutes_apart(ward, 1)
    w2 = admit_w2(ward, 2, 1)
    assert listed(ward, NURSE_W1) == [w1]
    assert listed(ward, NURSE_W2) == [w2]
    assert listed(ward, NURSE_W1, unit_id=str(W1)) == [w1]


def test_a_unit_the_caller_does_not_work_on_is_refused(ward: Ward) -> None:
    response = ward.client(NURSE_W1).get("/api/v1/sessions", params={"unit_id": str(W2)})
    assert response.status_code == 403


@pytest.mark.parametrize("actor", [TECHNICIAN, ADMIN])
def test_technicians_and_admins_see_no_sessions(ward: Ward, actor: object) -> None:
    assert ward.client(actor).get("/api/v1/sessions").status_code == 403  # type: ignore[arg-type]


def test_pages_cover_the_list_once_while_new_patients_arrive(ward: Ward) -> None:
    """A cursor holds the last admission time and id, so an admission during paging does not
    push an older session onto the next page twice."""
    sessions = admit_minutes_apart(ward, 5)
    first = ward.client(NURSE_W1).get("/api/v1/sessions", params={"limit": 2}).json()
    ward.open_session(9, 9)  # newer than all: belongs before page 1, never on a later page
    seen = [s["id"] for s in first["items"]]
    cursor = first["next_cursor"]
    while cursor:
        page = (
            ward.client(NURSE_W1)
            .get("/api/v1/sessions", params={"limit": 2, "cursor": cursor})
            .json()
        )
        seen += [s["id"] for s in page["items"]]
        cursor = page["next_cursor"]
    assert seen == sessions[::-1]


def test_admissions_at_the_same_time_are_ordered_by_id(ward: Ward) -> None:
    sessions = [ward.open_session(n, n) for n in (1, 2, 3)]  # the fake clock does not move
    assert listed(ward) == sorted(sessions, reverse=True)
    assert listed(ward, limit=1) == [max(sessions)]


def test_a_cursor_from_another_filter_is_refused(ward: Ward) -> None:
    admit_minutes_apart(ward, 2)
    cursor = ward.client(NURSE_W1).get("/api/v1/sessions", params={"limit": 1}).json()
    response = ward.client(NURSE_W1).get(
        "/api/v1/sessions", params={"limit": 1, "cursor": cursor["next_cursor"], "status": "OPEN"}
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_CURSOR"
