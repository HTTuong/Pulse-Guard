"""Sessions and alarms for the central view tests.

Order and visibility are what these tests are about, so alarms with exact priorities and start
times are written to the database here; tests/view/test_overview.py also raises them for real,
from ingested readings and the watchdog."""

import uuid
from datetime import datetime

from sqlalchemy import text

from tests.ward import NURSE_W2, Ward, bed


def admit_w2(ward: Ward, number: int, bed_number: int) -> str:
    """Patient `number` in bed W2-B`bed_number`, admitted by the nurse of W2."""
    patient = ward.client(NURSE_W2).post(
        "/api/v1/patients",
        json={"mrn": f"TEST-{number:04d}", "given_name": "Eino", "family_name": "Example"},
    )
    assert patient.status_code == 201, patient.text
    response = ward.client(NURSE_W2).post(
        "/api/v1/sessions",
        json={"patient_id": patient.json()["id"], "bed_id": str(bed(2, bed_number))},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def insert_alarm(
    ward: Ward,
    session: str,
    code: str,
    priority: str,
    started_at: datetime,
    state: str = "ACTIVE",
    device: str | None = None,
) -> str:
    """A physiological alarm on the parameter its code names (PR_HIGH -> PR), or with `device`
    a technical one (SENSOR_LOST, MONITOR_LOST) of that device."""
    alarm = str(uuid.uuid4())
    acknowledged = state in ("ACKNOWLEDGED", "RESOLVED")
    with ward.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO alarm (id, session_id, kind, code, parameter, device_id, priority, "
                "state, started_at, acknowledged_at, acknowledged_by, resolved_at, resolution) "
                "VALUES "
                "(:id, :session, :kind, :code, :parameter, :device, :priority, :state, "
                ":started, :ack_at, :ack_by, :resolved_at, :resolution)"
            ),
            {
                "id": alarm,
                "session": session,
                "code": code,
                "kind": "TECHNICAL" if device else "PHYSIOLOGICAL",
                "parameter": None if device else code.split("_")[0],
                "device": device,
                "priority": priority,
                "state": state,
                "started": started_at,
                "ack_at": started_at if acknowledged else None,
                "ack_by": "30000000-0000-0000-0000-000000000001" if acknowledged else None,
                "resolved_at": started_at if state == "RESOLVED" else None,
                "resolution": "ACKNOWLEDGED_AFTER_CLEAR" if state == "RESOLVED" else None,
            },
        )
    return alarm
