"""Moving a patient to another bed or unit (REQ-SES-04, d257).

The session keeps its id, readings and alarms; the move is recorded; staff of the new unit see the
session and staff of the old unit no longer do."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from httpx2 import Response

from pulseguard.access.actor import Actor, Role
from pulseguard.clock import to_wire
from tests.ingest.bed import Pulse, equipped_bed
from tests.view.world import insert_alarm
from tests.ward import NURSE_W1, NURSE_W2, PHYSICIAN_W1, TECHNICIAN, W1, W2, Ward, bed

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-SES-04")]

# A nurse who works on both wards: a move between units needs both (docs/api.md, Move).
NURSE_BOTH = Actor(NURSE_W1.user_id, Role.NURSE, frozenset({W1, W2}))
# Another person than the one who admitted, so the record shows who moved (Nurse Two's user).
OTHER_NURSE = Actor(NURSE_W2.user_id, Role.NURSE, frozenset({W1, W2}))


def move(ward: Ward, session: str, bed_id: uuid.UUID, actor: Actor = NURSE_W1) -> Response:
    response: Response = ward.client(actor).post(
        f"/api/v1/sessions/{session}/move", json={"bed_id": str(bed_id)}
    )
    return response


def stays(ward: Ward, session: str) -> list[tuple[object, ...]]:
    """(bed, from, to, started_by) of each bed stay of the session, oldest first."""
    with ward.engine.connect() as connection:
        rows = connection.exec_driver_sql(
            "SELECT bed_id, from_at, to_at, started_by FROM bed_stay WHERE session_id = %(s)s"
            " ORDER BY from_at, to_at NULLS LAST",
            {"s": session},
        )
        return [tuple(row) for row in rows]


def listed(ward: Ward, actor: Actor, **params: str | uuid.UUID) -> list[str]:
    query = {key: str(value) for key, value in params.items()}
    response = ward.client(actor).get("/api/v1/sessions", params=query)
    assert response.status_code == 200, response.text
    return [s["id"] for s in response.json()["items"]]


# The move itself


def test_a_nurse_moves_a_patient_to_a_free_bed_of_the_unit(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    admitted = ward.clock.now()
    ward.clock.current += timedelta(hours=2)
    response = move(ward, session, bed(1, 5))
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["id"], body["status"]) == (session, "OPEN")
    assert (body["bed_id"], body["unit_id"]) == (str(bed(1, 5)), str(W1))
    assert body["admitted_at"] == to_wire(admitted)
    assert ward.client(NURSE_W1).get(f"/api/v1/sessions/{session}").json() == body


def test_the_move_is_recorded_with_who_and_when(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    admitted = ward.clock.now()
    ward.clock.current += timedelta(hours=2)
    moved = ward.clock.now()
    assert move(ward, session, bed(1, 5), OTHER_NURSE).status_code == 200
    assert stays(ward, session) == [
        (bed(1, 1), admitted, moved, NURSE_W1.user_id),
        (bed(1, 5), moved, None, OTHER_NURSE.user_id),
    ]


def test_the_old_bed_is_free_and_the_new_one_occupied(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    ward.clock.current += timedelta(minutes=10)
    assert move(ward, session, bed(1, 5)).status_code == 200
    (unit,) = [u for u in ward.client(NURSE_W1).get("/api/v1/units").json() if u["id"] == str(W1)]
    occupied = {b["id"] for b in unit["beds"] if b["occupied"]}
    assert occupied == {str(bed(1, 5))}
    # Another patient can be admitted to the bed that was left.
    other = ward.new_patient(2)
    response = ward.client(NURSE_W1).post(
        "/api/v1/sessions", json={"patient_id": other, "bed_id": str(bed(1, 1))}
    )
    assert response.status_code == 201, response.text


def test_a_patient_can_move_more_than_once_and_back(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    for target in (5, 7, 1):
        ward.clock.current += timedelta(minutes=10)
        assert move(ward, session, bed(1, target)).json()["bed_id"] == str(bed(1, target))
    assert [row[0] for row in stays(ward, session)] == [bed(1, n) for n in (1, 5, 7, 1)]


def test_discharge_after_a_move_frees_the_new_bed(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    ward.clock.current += timedelta(minutes=10)
    assert move(ward, session, bed(1, 5)).status_code == 200
    ward.clock.current += timedelta(minutes=10)
    assert ward.client(NURSE_W1).post(f"/api/v1/sessions/{session}/discharge").status_code == 200
    assert ward.scalar("SELECT count(*) FROM bed_stay WHERE to_at IS NULL") == 0
    assert [row[2] is not None for row in stays(ward, session)] == [True, True]


# Nothing of the session is lost


def test_readings_alarms_and_devices_stay_with_the_session(ward: Ward) -> None:
    equipped = equipped_bed(ward, 1)
    ward.clock.current += timedelta(minutes=1)
    pulse = Pulse(equipped)  # one reading a second, from 40 s ago: after the assignment
    pulse.send([70, 71, 72])
    alarm = insert_alarm(ward, equipped.session, "PR_HIGH", "HIGH", ward.clock.now())
    devices_before = ward.client(NURSE_W1).get(f"/api/v1/sessions/{equipped.session}").json()
    moved = ward.clock.now()
    body = move(ward, equipped.session, bed(1, 5)).json()
    assert body["devices"] == devices_before["devices"]

    # The sensor keeps measuring after the move; its readings go to the same session.
    ward.clock.current += timedelta(seconds=5)
    pulse.start = moved + timedelta(seconds=1) - timedelta(seconds=pulse.second)
    pulse.send([73, 74])
    trend = ward.client(NURSE_W1).get(
        f"/api/v1/sessions/{equipped.session}/measurements",
        params={"parameter": "PR", "from": to_wire(ward.clock.now() - timedelta(minutes=5)),
                "to": to_wire(ward.clock.now() + timedelta(minutes=1))},
    )  # fmt: skip
    assert [float(r["value"]) for r in trend.json()["items"]] == [70, 71, 72, 73, 74]
    open_alarms = ward.client(NURSE_W1).get("/api/v1/alarms").json()["items"]
    assert [a["id"] for a in open_alarms] == [alarm]
    (shown,) = ward.client(NURSE_W1).get("/api/v1/overview").json()["sessions"]
    assert (shown["bed_label"], shown["open_alarms"][0]["id"]) == ("B5", alarm)


# Another unit


def test_after_a_move_to_another_unit_its_staff_see_it_and_the_old_unit_does_not(
    ward: Ward,
) -> None:
    equipped = equipped_bed(ward, 1)
    session = equipped.session
    alarm = insert_alarm(ward, session, "PR_HIGH", "HIGH", ward.clock.now())
    ward.clock.current += timedelta(minutes=10)
    response = move(ward, session, bed(2, 3), NURSE_BOTH)
    assert response.status_code == 200, response.text
    assert response.json()["unit_id"] == str(W2)

    w2 = ward.client(NURSE_W2)
    assert w2.get(f"/api/v1/sessions/{session}").status_code == 200
    assert w2.get(f"/api/v1/alarms/{alarm}").status_code == 200
    assert [s["session_id"] for s in w2.get("/api/v1/overview").json()["sessions"]] == [session]
    assert [a["id"] for a in w2.get("/api/v1/alarms").json()["items"]] == [alarm]
    assert listed(ward, NURSE_W2) == [session]
    assert listed(ward, NURSE_BOTH, unit_id=W2) == [session]

    for actor in (NURSE_W1, PHYSICIAN_W1):
        w1 = ward.client(actor)
        assert w1.get(f"/api/v1/sessions/{session}").status_code == 403
        assert w1.get(f"/api/v1/alarms/{alarm}").status_code == 403
        assert w1.get(f"/api/v1/sessions/{session}/limits").status_code == 403
        assert w1.get("/api/v1/overview").json()["sessions"] == []
        assert w1.get("/api/v1/alarms").json()["items"] == []
        assert listed(ward, actor) == []
    # d256's survivor: the list must place the session by its newest stay, not its first.
    assert listed(ward, NURSE_BOTH, unit_id=W1) == []


def test_a_session_closed_in_the_new_unit_is_listed_there_only(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    ward.clock.current += timedelta(minutes=10)
    assert move(ward, session, bed(2, 3), NURSE_BOTH).status_code == 200
    ward.clock.current += timedelta(minutes=10)
    assert ward.client(NURSE_W2).post(f"/api/v1/sessions/{session}/discharge").status_code == 200
    assert listed(ward, NURSE_W2, status="CLOSED") == [session]
    assert listed(ward, NURSE_W1) == []


# Refused moves: 400, 404, 403, 409 in that order, and nothing changes


def test_bad_bodies_are_400(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    client = ward.client(NURSE_W1)
    for body in ({}, {"bed_id": "B5"}, {"bed_id": str(bed(1, 5)), "unit_id": str(W1)}):
        response = client.post(f"/api/v1/sessions/{session}/move", json=body)
        assert response.status_code == 400, body
        assert response.json()["code"] == "VALIDATION_FAILED"


def test_unknown_session_or_bed_is_404(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    assert move(ward, str(uuid.uuid4()), bed(1, 5)).status_code == 404
    assert move(ward, session, uuid.uuid4()).status_code == 404
    # 404 before 403: the nurse of W2 learns that the bed does not exist, nothing more.
    assert move(ward, session, uuid.uuid4(), NURSE_W2).status_code == 404


@pytest.mark.parametrize(
    "actor, target",
    [
        (PHYSICIAN_W1, bed(1, 5)),  # not a nurse
        (TECHNICIAN, bed(1, 5)),  # not a nurse
        (NURSE_W2, bed(2, 5)),  # the patient is not in her unit
        (NURSE_W1, bed(2, 5)),  # the new bed is not in her unit
    ],
)
def test_who_may_not_move_gets_403_and_nothing_changes(
    ward: Ward, actor: Actor, target: uuid.UUID
) -> None:
    session = ward.open_session(1, 1)
    before = stays(ward, session)
    response = move(ward, session, target, actor)
    assert response.status_code == 403
    assert stays(ward, session) == before


def test_a_closed_session_is_not_moved(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    ward.clock.current += timedelta(minutes=10)
    assert ward.client(NURSE_W1).post(f"/api/v1/sessions/{session}/discharge").status_code == 200
    before = stays(ward, session)
    response = move(ward, session, bed(1, 5))
    assert (response.status_code, response.json()["code"]) == (409, "SESSION_CLOSED")
    assert stays(ward, session) == before


def test_an_occupied_bed_is_409(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    ward.open_session(2, 5)
    ward.clock.current += timedelta(minutes=10)
    before = stays(ward, session)
    response = move(ward, session, bed(1, 5))
    assert (response.status_code, response.json()["code"]) == (409, "BED_OCCUPIED")
    assert stays(ward, session) == before


def test_the_bed_the_patient_is_in_is_409(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    ward.clock.current += timedelta(minutes=10)
    before = stays(ward, session)
    response = move(ward, session, bed(1, 1))
    assert (response.status_code, response.json()["code"]) == (409, "ALREADY_IN_BED")
    assert stays(ward, session) == before


# Time


def test_a_move_at_the_instant_of_admission(ward: Ward) -> None:
    """The clock has not moved: the first stay lasts no time at all. The session is in the new
    bed, everywhere: the answer, the list, the overview, and who may read it."""
    session = ward.open_session(1, 1)
    assert move(ward, session, bed(2, 3), NURSE_BOTH).status_code == 200
    assert ward.client(NURSE_W2).get(f"/api/v1/sessions/{session}").json()["bed_id"] == str(
        bed(2, 3)
    )
    assert listed(ward, NURSE_W2) == [session]
    assert listed(ward, NURSE_W1) == []
    window = {"from": to_wire(ward.clock.now() - timedelta(hours=1)),
              "to": to_wire(ward.clock.now() + timedelta(hours=1))}  # fmt: skip
    for path, params in [
        (f"/sessions/{session}", {}),
        (f"/sessions/{session}/limits", {}),
        (f"/sessions/{session}/alarms", window),
        (f"/sessions/{session}/measurements", window | {"parameter": "PR"}),
    ]:
        assert ward.client(NURSE_W2).get(f"/api/v1{path}", params=params).status_code == 200, path
        assert ward.client(NURSE_W1).get(f"/api/v1{path}", params=params).status_code == 403, path


def test_a_move_after_the_clock_was_set_back(ward: Ward) -> None:
    """As in discharge (d240): the old stay ends no earlier than it began."""
    session = ward.open_session(1, 1)
    admitted = ward.clock.now()
    ward.clock.current -= timedelta(minutes=5)
    assert move(ward, session, bed(1, 5)).status_code == 200
    assert stays(ward, session) == [
        (bed(1, 1), admitted, admitted, NURSE_W1.user_id),
        (bed(1, 5), admitted, None, NURSE_W1.user_id),
    ]
    assert ward.client(NURSE_W1).get(f"/api/v1/sessions/{session}").json()["bed_id"] == str(
        bed(1, 5)
    )


# At the same moment (R-ISO-01, R-ISO-02)


def test_parallel_moves_of_one_patient_leave_one_open_stay(ward: Ward) -> None:
    """10 nurses move the same patient to 10 beds at once. Each move is right for the state it
    finds, so all succeed one after another; the patient ends in exactly one bed."""
    session = ward.open_session(1, 1)
    ward.clock.current += timedelta(minutes=10)
    with ThreadPoolExecutor(max_workers=10) as pool:
        responses = list(pool.map(lambda n: move(ward, session, bed(1, n)), range(2, 12)))
    assert [r.status_code for r in responses] == [200] * 10, [r.status_code for r in responses]
    open_stays = [row for row in stays(ward, session) if row[2] is None]
    assert len(open_stays) == 1
    shown = ward.client(NURSE_W1).get(f"/api/v1/sessions/{session}").json()["bed_id"]
    assert shown == str(open_stays[0][0])
    assert ward.scalar("SELECT count(*) FROM bed_stay WHERE to_at IS NULL") == 1


def test_parallel_moves_of_two_patients_into_one_bed(ward: Ward) -> None:
    first, second = ward.open_session(1, 1), ward.open_session(2, 2)
    ward.clock.current += timedelta(minutes=10)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda s: move(ward, s, bed(1, 5)), [first, second]))
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert {r.json()["code"] for r in responses if r.status_code == 409} == {"BED_OCCUPIED"}
    assert ward.scalar("SELECT count(*) FROM bed_stay WHERE to_at IS NULL") == 2


def test_a_move_and_a_discharge_at_once_never_leave_a_closed_session_in_a_bed(
    ward: Ward,
) -> None:
    """Either order is fine; a closed session with an open bed stay is not."""
    sessions = [ward.open_session(n, n) for n in range(1, 6)]
    ward.clock.current += timedelta(minutes=10)

    def discharge(session: str) -> int:
        url = f"/api/v1/sessions/{session}/discharge"
        status: int = ward.client(NURSE_W1).post(url).status_code
        return status

    for n, session in enumerate(sessions, start=1):
        with ThreadPoolExecutor(max_workers=2) as pool:
            moved = pool.submit(move, ward, session, bed(1, n + 6))
            discharged = pool.submit(discharge, session)
            outcome = (moved.result().status_code, discharged.result())
        assert outcome in {(200, 200), (409, 200)}, outcome
    assert (
        ward.scalar(
            "SELECT count(*) FROM bed_stay b JOIN monitoring_session s ON s.id = b.session_id"
            " WHERE s.status = 'CLOSED' AND b.to_at IS NULL"
        )
        == 0
    )
