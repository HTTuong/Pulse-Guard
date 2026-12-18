"""Insecure direct object references: a caller who knows (or guesses) an id of another unit's
patient, session, alarm or device gets nothing and changes nothing (REQ-ACC-02).

The matrix of `tests/access/test_matrix.py` asks "may this role call this route". These tests ask
the harder question: the caller has the right role, the route is the right route, and the id is
someone else's. Two wards, each with a patient whose name and record number are unmistakable, so
that a leak anywhere in a body can be found by looking for the text."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta

import pytest
from sqlalchemy import text

from tests.ingest.bed import equipped_bed
from tests.ward import NURSE_W1, NURSE_W2, PHYSICIAN_W1, TECHNICIAN, W1, W2, Ward, bed

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-ACC-02")]

RANGE = "from=2026-01-01T00:00:00.000Z&to=2026-01-02T00:00:00.000Z"
SECRET_W1 = ("TEST-1111", "Wilhelmiina", "Virtanen")  # the patient of W1
SECRET_W2 = ("TEST-2222", "Eetu", "Korhonen")  # the patient of W2


@dataclass
class Wards:
    ward: Ward
    session_w1: str
    session_w2: str
    alarm_w1: str
    alarm_w2: str
    device_w1: str
    free_device: str


def admit(ward: Ward, actor, unit: int, bed_number: int, secret: tuple[str, str, str]) -> str:  # type: ignore[no-untyped-def]
    mrn, given, family = secret
    made = ward.client(actor).post(
        "/api/v1/patients", json={"mrn": mrn, "given_name": given, "family_name": family}
    )
    assert made.status_code == 201, made.text
    opened = ward.client(actor).post(
        "/api/v1/sessions",
        json={"patient_id": made.json()["id"], "bed_id": str(bed(unit, bed_number))},
    )
    assert opened.status_code == 201, opened.text
    return str(opened.json()["id"])


def add_alarm(ward: Ward, session: str, number: int) -> str:
    alarm = f"7000000{number}-0000-0000-0000-000000000001"
    with ward.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO alarm (id, session_id, kind, code, parameter, priority, state,"
                " started_at) VALUES (:id, :s, 'PHYSIOLOGICAL', 'PR_HIGH', 'PR', 'HIGH',"
                " 'ACTIVE', now())"
            ),
            {"id": alarm, "s": session},
        )
    return alarm


@pytest.fixture
def wards(ward: Ward) -> Iterator[Wards]:
    equipped = equipped_bed(ward, 1)  # takes bed W1-B1 with its own patient
    session_w1 = admit(ward, NURSE_W1, 1, 2, SECRET_W1)
    session_w2 = admit(ward, NURSE_W2, 2, 1, SECRET_W2)
    ward.clock.current += timedelta(minutes=1)
    yield Wards(
        ward,
        session_w1,
        session_w2,
        add_alarm(ward, session_w1, 1),
        add_alarm(ward, session_w2, 2),
        equipped.device_ids["SN-PO-0001"],
        ward.new_device("SN-RR-0099", "RESPIRATION"),
    )


def no_secret(body: str, secret: tuple[str, str, str]) -> bool:
    return not any(word in body for word in secret)


def reads(w: Wards, session: str, alarm: str) -> list[str]:
    return [
        f"/sessions/{session}",
        f"/sessions/{session}/limits",
        f"/sessions/{session}/measurements?parameter=PR&{RANGE}",
        f"/sessions/{session}/alarms?{RANGE}",
        f"/alarms/{alarm}",
    ]


@pytest.mark.parametrize("actor", [NURSE_W2, TECHNICIAN], ids=["nurse of W2", "technician"])
def test_nobody_outside_ward_1_reads_what_belongs_to_ward_1(wards: Wards, actor) -> None:  # type: ignore[no-untyped-def]
    """Nurse of W2: wrong unit. Technician: both units, but no vital signs at all."""
    client = ward_client(wards, actor)
    for path in reads(wards, wards.session_w1, wards.alarm_w1):
        response = client.get(f"/api/v1{path}")
        assert response.status_code == 403, (path, response.status_code)
        assert no_secret(response.text, SECRET_W1), path


def ward_client(w: Wards, actor):  # type: ignore[no-untyped-def]
    return w.ward.as_token(w.ward.token(actor))


@pytest.mark.parametrize("actor", [NURSE_W1, PHYSICIAN_W1], ids=["nurse of W1", "physician of W1"])
def test_nobody_of_ward_1_reads_what_belongs_to_ward_2(wards: Wards, actor) -> None:  # type: ignore[no-untyped-def]
    client = ward_client(wards, actor)
    for path in reads(wards, wards.session_w2, wards.alarm_w2):
        response = client.get(f"/api/v1{path}")
        assert response.status_code == 403, (path, response.status_code)
        assert no_secret(response.text, SECRET_W2), path


def database_state(ward: Ward) -> tuple[object, ...]:
    return tuple(
        ward.scalar(sql)
        for sql in (
            "SELECT string_agg(status::text || ':' || coalesce(discharged_at::text, '-'), ','"
            " ORDER BY id) FROM monitoring_session",
            "SELECT string_agg(bed_id || ':' || coalesce(to_at::text, '-'), ',' ORDER BY id)"
            " FROM bed_stay",
            "SELECT count(*) FROM device_assignment WHERE unassigned_at IS NULL",
            "SELECT string_agg(state::text, ',' ORDER BY id) FROM alarm",
            "SELECT count(*) FROM alarm_event",
        )
    )


def test_nothing_of_another_ward_can_be_changed(wards: Wards) -> None:
    """Every write route, aimed at W1 by the nurse of W2 (and the other way round): 403, and the
    database is exactly as it was."""
    w = wards
    before = database_state(w.ward)
    n2, n1 = ward_client(w, NURSE_W2), ward_client(w, NURSE_W1)
    attempts = [
        (n2, "POST", f"/sessions/{w.session_w1}/discharge", None),
        (n2, "POST", f"/sessions/{w.session_w1}/move", {"bed_id": str(bed(2, 2))}),
        (n2, "POST", f"/sessions/{w.session_w1}/devices", {"device_id": w.free_device}),
        (n2, "DELETE", f"/sessions/{w.session_w1}/devices/{w.device_w1}", None),
        (n2, "POST", f"/alarms/{w.alarm_w1}/acknowledge", None),
        (n1, "POST", f"/sessions/{w.session_w2}/discharge", None),
        (n1, "POST", f"/sessions/{w.session_w2}/move", {"bed_id": str(bed(1, 3))}),
        (n1, "POST", f"/sessions/{w.session_w2}/devices", {"device_id": w.free_device}),
        (n1, "POST", f"/alarms/{w.alarm_w2}/acknowledge", None),
    ]
    wrong = []
    for client, method, path, body in attempts:
        response = client.request(method, f"/api/v1{path}", json=body)
        if response.status_code != 403:
            wrong.append(f"{method} {path}: {response.status_code} {response.text[:100]}")
    assert wrong == []
    assert database_state(w.ward) == before


def test_a_nurse_cannot_put_a_patient_into_a_bed_of_another_ward(wards: Wards) -> None:
    """The id that is attacked here is the bed's, in the body: admission and move."""
    w = wards
    n1 = ward_client(w, NURSE_W1)
    patient = w.ward.new_patient(7)
    before = database_state(w.ward)
    admit_there = n1.post(
        "/api/v1/sessions", json={"patient_id": patient, "bed_id": str(bed(2, 5))}
    )
    move_there = n1.post(f"/api/v1/sessions/{w.session_w1}/move", json={"bed_id": str(bed(2, 5))})
    assert (admit_there.status_code, move_there.status_code) == (403, 403)
    assert database_state(w.ward) == before


def test_the_lists_of_a_ward_hold_nothing_of_another_ward(wards: Wards) -> None:
    n2 = ward_client(wards, NURSE_W2)
    for path in ("/sessions", "/overview", "/alarms"):
        body = n2.get(f"/api/v1{path}").text
        assert no_secret(body, SECRET_W1), path
        assert wards.session_w1 not in body, path
        assert wards.alarm_w1 not in body, path
    # asking for the other ward by name is 403, not an empty list
    for path in (f"/overview?unit_id={W1}", f"/sessions?unit_id={W1}", f"/alarms?unit_id={W1}"):
        assert n2.get(f"/api/v1{path}").status_code == 403, path
    assert W2 != W1


def test_a_cursor_made_for_one_ward_does_not_open_another(wards: Wards) -> None:
    """Page 2 of the nurse of W1, given to the nurse of W2 (and a cursor written by hand)."""
    w = wards
    n1, n2 = ward_client(w, NURSE_W1), ward_client(w, NURSE_W2)
    first = n1.get("/api/v1/sessions?limit=1")
    cursor = first.json()["next_cursor"]
    assert cursor, "W1 has two sessions, so there is a second page"
    from_other = n2.get("/api/v1/sessions", params={"cursor": cursor, "limit": 50})
    assert from_other.status_code in (200, 400)
    assert no_secret(from_other.text, SECRET_W1) and w.session_w1 not in from_other.text
    for forged in ("e30", "eyJhZnRlciI6e30sImZpbHRlcnMiOnt9fQ", "!!", "A" * 400):
        response = n2.get("/api/v1/sessions", params={"cursor": forged})
        assert response.status_code == 400, forged


def test_a_device_list_shows_a_nurse_no_patient(wards: Wards) -> None:
    """Nurses see every device, to find a free one. What they get about a device in another ward is
    its state and the id of its session, and no name, record number or bed (see F-28)."""
    body = ward_client(wards, NURSE_W2).get("/api/v1/devices").text
    assert no_secret(body, SECRET_W1) and no_secret(body, ("TEST-0001",))


def test_an_unknown_id_and_another_wards_id_differ_only_in_status(wards: Wards) -> None:
    """Accepted and written down (docs/security-testing.md): 404 for an id that does not exist and
    403 for one that does, so someone who holds a valid token can learn that an id exists. Ids are
    random 128-bit values, so this does not help to find one, and no body names a patient."""
    n2 = ward_client(wards, NURSE_W2)
    unknown = n2.get("/api/v1/sessions/00000000-0000-4000-8000-000000000000")
    other = n2.get(f"/api/v1/sessions/{wards.session_w1}")
    assert (unknown.status_code, other.status_code) == (404, 403)
    assert no_secret(other.text, SECRET_W1)
