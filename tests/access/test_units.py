"""GET /units: the units a caller works on, with their beds (F-09, d253).

Before d253 no route gave a bed id, so a nurse could not admit a patient without the database.
"""

import pytest

from tests.ward import ADMIN, NURSE_W1, NURSE_W2, PHYSICIAN_W1, TECHNICIAN, Ward, bed

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-SES-01", "REQ-ACC-02")]


def units(ward: Ward, actor: object) -> list[dict[str, object]]:
    response = ward.client(actor).get("/api/v1/units")  # type: ignore[arg-type]
    assert response.status_code == 200, response.text
    result: list[dict[str, object]] = response.json()
    return result


def test_a_nurse_sees_her_own_unit_with_its_beds_in_order(ward: Ward) -> None:
    (unit,) = units(ward, NURSE_W1)
    assert (unit["code"], unit["name"]) == ("W1", "Ward 1")
    beds = unit["beds"]
    assert [b["label"] for b in beds] == [f"B{n}" for n in range(1, 13)]  # type: ignore[attr-defined]
    assert beds[0]["id"] == str(bed(1, 1))  # type: ignore[index]
    assert not any(b["occupied"] for b in beds)  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("actor", "codes"),
    [(NURSE_W2, ["W2"]), (PHYSICIAN_W1, ["W1"]), (TECHNICIAN, ["W1", "W2"]), (ADMIN, ["W1", "W2"])],
)
def test_each_caller_sees_the_units_they_work_on_and_an_admin_all(
    ward: Ward, actor: object, codes: list[str]
) -> None:
    assert [u["code"] for u in units(ward, actor)] == codes


def test_a_bed_is_occupied_while_its_session_is_open(ward: Ward) -> None:
    session = ward.open_session(1, 3)

    def occupied() -> list[str]:
        (unit,) = units(ward, NURSE_W1)
        return [b["label"] for b in unit["beds"] if b["occupied"]]  # type: ignore[attr-defined]

    assert occupied() == ["B3"]
    assert ward.client(NURSE_W1).post(f"/api/v1/sessions/{session}/discharge").status_code == 200
    assert occupied() == []


def test_a_bed_id_from_units_is_enough_to_admit_a_patient(ward: Ward) -> None:
    """The whole point of F-09: admission with nothing but the API."""
    (unit,) = units(ward, NURSE_W1)
    free = next(b for b in unit["beds"] if not b["occupied"])  # type: ignore[attr-defined]
    patient = ward.new_patient(7)
    response = ward.client(NURSE_W1).post(
        "/api/v1/sessions", json={"patient_id": patient, "bed_id": free["id"]}
    )
    assert response.status_code == 201, response.text
