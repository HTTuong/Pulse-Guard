"""GET /overview: each open session of the caller's units with the newest value of each
parameter, whether it is stale, the open alarms and the devices (REQ-VIEW-01, REQ-VIEW-02,
REQ-CON-05).

One snapshot at the server's time: a client judges age by server_time, not by its own clock,
which may be wrong (REQ-VIEW-04 is the client's part: no answer for 10 s, nothing is current).
"""

import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from pulseguard.alarms.schemas import AlarmOut
from pulseguard.alarms.service import alarm_out
from pulseguard.clock import to_wire
from pulseguard.devices.assignments import open_assignments_many
from pulseguard.measurements.queries import current_values_many
from pulseguard.measurements.rules import PARAMETERS_OF_KIND
from pulseguard.models import (
    PARAMETERS,
    Alarm,
    Bed,
    BedStay,
    Device,
    DeviceAssignment,
    DeviceConnection,
    MonitoringSession,
    Patient,
    Unit,
)
from pulseguard.sessions.schemas import PatientOut
from pulseguard.sessions.service import session_out
from pulseguard.view.alarms import open_alarms

# REQ-VIEW-01: a value older than this at server_time is stale, never current.
CURRENT_FOR = timedelta(seconds=15)


class Vital(BaseModel):
    parameter: Literal["PR", "SPO2", "RR"]
    value: float | None
    measured_at: str | None
    stale: bool
    alarm_ids: list[uuid.UUID]


class OverviewSession(BaseModel):
    session_id: uuid.UUID
    patient: PatientOut
    unit_id: uuid.UUID
    bed_label: str
    vitals: list[Vital]
    open_alarms: list[AlarmOut]
    devices: list[dict[str, str | None]]


class OverviewOut(BaseModel):
    server_time: str
    sessions: list[OverviewSession]


def is_stale(measured_at: datetime | None, now: datetime) -> bool:
    return measured_at is None or now - measured_at > CURRENT_FOR


def affects(alarm: Alarm, parameter: str, device_kind: str | None) -> bool:
    """Which parameter an alarm is shown next to (REQ-VIEW-02). A physiological alarm: its own.
    SENSOR_LOST: what that sensor measures. MONITOR_LOST: all, since every reading passes it."""
    if alarm.kind == "PHYSIOLOGICAL":
        return alarm.parameter == parameter
    if device_kind == "PATIENT_MONITOR":
        return True
    return parameter in PARAMETERS_OF_KIND.get(device_kind or "", set())


def connections_of(
    db: Session, assigned: dict[uuid.UUID, list[tuple[DeviceAssignment, Device]]]
) -> dict[uuid.UUID, DeviceConnection]:
    """The connection rows of the devices, and of the monitors that reported them: two queries."""
    device_ids = {device.id for pairs in assigned.values() for _, device in pairs}
    rows = {
        row.device_id: row
        for row in db.scalars(
            select(DeviceConnection).where(DeviceConnection.device_id.in_(device_ids))
        )
    }
    reporters = {r.reported_by for r in rows.values() if r.reported_by is not None} - set(rows)
    if reporters:
        for row in db.scalars(
            select(DeviceConnection).where(DeviceConnection.device_id.in_(reporters))
        ):
            rows[row.device_id] = row
    return rows


def patients_of(db: Session, patient_ids: set[uuid.UUID]) -> dict[uuid.UUID, Patient]:
    return {p.id: p for p in db.scalars(select(Patient).where(Patient.id.in_(patient_ids)))}


def overview(db: Session, units: frozenset[uuid.UUID], now: datetime) -> OverviewOut:
    rows = db.execute(
        select(MonitoringSession, Bed)
        .join(BedStay, and_(BedStay.session_id == MonitoringSession.id, BedStay.to_at.is_(None)))
        .join(Bed, Bed.id == BedStay.bed_id)
        .join(Unit, Unit.id == Bed.unit_id)
        .where(MonitoringSession.status == "OPEN", Bed.unit_id.in_(units))
        .order_by(Unit.code, func.length(Bed.label), Bed.label)
    ).all()
    by_session: dict[uuid.UUID, list[Alarm]] = defaultdict(list)
    for alarm in db.scalars(open_alarms(units)):
        by_session[alarm.session_id].append(alarm)
    device_ids = {a.device_id for alarms in by_session.values() for a in alarms if a.device_id}
    devices = db.scalars(select(Device).where(Device.id.in_(device_ids)))
    kinds: dict[uuid.UUID, str] = {device.id: device.kind for device in devices}
    # One query for each kind of thing, not one for each patient (F-21).
    session_ids = [session.id for session, _ in rows]
    newest = current_values_many(db, session_ids)
    assigned = open_assignments_many(db, session_ids)
    known = connections_of(db, assigned)
    # Held until the end: the session's identity map is weak, and `session_out` finds each patient
    # there instead of asking for it.
    _keep_alive = patients_of(db, {session.patient_id for session, _ in rows})
    sessions = []
    for session, bed in rows:
        alarms = by_session[session.id]
        values = newest[session.id]
        out = session_out(db, session, now, bed, assigned[session.id], known)
        vitals = []
        for parameter in PARAMETERS:
            reading = values.get(parameter)
            measured_at = reading.measured_at if reading else None
            vitals.append(
                Vital(
                    parameter=parameter,  # type: ignore[arg-type]
                    value=float(reading.value) if reading else None,
                    measured_at=to_wire(measured_at) if measured_at else None,
                    stale=is_stale(measured_at, now),
                    alarm_ids=[
                        a.id
                        for a in alarms
                        if affects(a, parameter, kinds.get(a.device_id) if a.device_id else None)
                    ],
                )
            )
        sessions.append(
            OverviewSession(
                session_id=session.id,
                patient=out.patient,
                unit_id=bed.unit_id,
                bed_label=bed.label,
                vitals=vitals,
                open_alarms=[alarm_out(a) for a in alarms],
                devices=out.devices,
            )
        )
    return OverviewOut(server_time=to_wire(now), sessions=sessions)
