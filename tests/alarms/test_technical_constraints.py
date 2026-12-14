"""One open technical alarm per device, not per session (migration 0006, d254)."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.ward import Ward

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-ALM-05")]

INSERT = text(
    "INSERT INTO alarm (session_id, kind, code, parameter, device_id, priority, started_at)"
    " VALUES (:s, :kind, :code, :parameter, :device, :priority, now())"
)


def alarm(ward: Ward, session: str, code: str, device: str | None = None) -> None:
    kind = "PHYSIOLOGICAL" if device is None else "TECHNICAL"
    with ward.engine.begin() as connection:
        connection.execute(INSERT, {
            "s": session, "kind": kind, "code": code, "device": device,
            "parameter": "PR" if device is None else None,
            "priority": "HIGH" if device is None else "MEDIUM",
        })  # fmt: skip


def test_two_sensors_of_one_session_can_both_be_lost_at_once(ward: Ward) -> None:
    """Before 0006 the second one was refused: one unresolved alarm per session and code."""
    session = ward.open_session(1, 1)
    oximeter = ward.new_device("SN-PO-0001", "PULSE_OXIMETER")
    breathing = ward.new_device("SN-RR-0001", "RESPIRATION")
    alarm(ward, session, "SENSOR_LOST", oximeter)
    alarm(ward, session, "SENSOR_LOST", breathing)


def test_one_device_has_one_open_alarm_of_a_code(ward: Ward) -> None:
    session = ward.open_session(1, 1)
    oximeter = ward.new_device("SN-PO-0001", "PULSE_OXIMETER")
    alarm(ward, session, "SENSOR_LOST", oximeter)
    with pytest.raises(IntegrityError, match="alarm_one_open_per_condition_uq"):
        alarm(ward, session, "SENSOR_LOST", oximeter)


def test_a_physiological_alarm_without_a_device_is_still_one_per_session_and_code(
    ward: Ward,
) -> None:
    """NULLS NOT DISTINCT: without it, two NULL device ids would not count as the same."""
    session = ward.open_session(1, 1)
    alarm(ward, session, "PR_HIGH")
    with pytest.raises(IntegrityError, match="alarm_one_open_per_condition_uq"):
        alarm(ward, session, "PR_HIGH")
