"""Queries on assignment history, shared with the sessions and ingest modules.
This file imports no other module, so any module may call it."""

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from pulseguard.models import Device, DeviceAssignment


def open_assignments(db: Session, session_id: uuid.UUID) -> list[tuple[DeviceAssignment, Device]]:
    rows = db.execute(
        select(DeviceAssignment, Device)
        .join(Device, Device.id == DeviceAssignment.device_id)
        .where(DeviceAssignment.session_id == session_id, DeviceAssignment.unassigned_at.is_(None))
        .order_by(Device.kind, Device.serial)
    ).all()
    return [(row[0], row[1]) for row in rows]


def open_assignments_many(
    db: Session, session_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[tuple[DeviceAssignment, Device]]]:
    """`open_assignments` of many sessions in one query, in the same order for each."""
    result: dict[uuid.UUID, list[tuple[DeviceAssignment, Device]]] = {
        sid: [] for sid in session_ids
    }
    rows = db.execute(
        select(DeviceAssignment, Device)
        .join(Device, Device.id == DeviceAssignment.device_id)
        .where(
            DeviceAssignment.session_id.in_(list(result)), DeviceAssignment.unassigned_at.is_(None)
        )
        .order_by(Device.kind, Device.serial)
    ).all()
    for assignment, device in rows:
        result[assignment.session_id].append((assignment, device))
    return result


def end_assignment(
    assignment: DeviceAssignment, device: Device, at: datetime, by: uuid.UUID
) -> None:
    """Close an assignment; never before it began, because the wall clock can be set back
    (F-02 in docs/findings.md, migration 0003)."""
    assignment.unassigned_at = max(at, assignment.assigned_at)
    assignment.unassigned_by = by
    device.status = "AVAILABLE"


def unassign_all(db: Session, session_id: uuid.UUID, at: datetime, by: uuid.UUID) -> int:
    """Used by discharge, in its transaction (REQ-SES-03, REQ-DEV-03)."""
    rows = open_assignments(db, session_id)
    for assignment, device in rows:
        end_assignment(assignment, device, at, by)
    return len(rows)


def session_of_device_at(db: Session, device_id: uuid.UUID, at: datetime) -> uuid.UUID | None:
    """The session a device was assigned to at a moment, or None (REQ-MEA-06, R-ISO-01).
    Ranges are half open: at the moment of a handover the device belongs to the new session."""
    return db.scalars(
        select(DeviceAssignment.session_id).where(
            DeviceAssignment.device_id == device_id,
            DeviceAssignment.assigned_at <= at,
            or_(DeviceAssignment.unassigned_at.is_(None), DeviceAssignment.unassigned_at > at),
        )
    ).first()


@dataclass(frozen=True)
class Pairings:
    """What a patient monitor may accept (protocol.md, P-09 and P-10)."""

    monitor_serial: str
    paired: list[str]
    unpaired: list[tuple[str, datetime]]


def pairings_for_monitor(db: Session, monitor_id: uuid.UUID, since: datetime) -> Pairings:
    """Which sensors the monitor may accept readings from, and until when (P-09, P-10).

    A sensor is paired with the monitor while both are assigned to the same session: the overlap
    of their two assignments. An overlap still open is `paired`; one that ended at or after
    `since` is `unpaired` with its end, so the monitor still accepts readings measured before it.

    Before d253 only the monitor's open session was looked at. Discharge also ends the monitor's
    own assignment, so after a discharge the answer was empty, and a sensor that came back with
    readings measured before the discharge was told NOT_PAIRED (F-11).
    """
    monitor = db.get_one(Device, monitor_id)
    stays = db.execute(
        select(
            DeviceAssignment.session_id,
            DeviceAssignment.assigned_at,
            DeviceAssignment.unassigned_at,
        ).where(
            DeviceAssignment.device_id == monitor_id,
            or_(DeviceAssignment.unassigned_at.is_(None), DeviceAssignment.unassigned_at >= since),
        )
    ).all()
    paired: list[str] = []
    unpaired: list[tuple[str, datetime]] = []
    for session_id, monitor_from, monitor_until in stays:
        sensors = db.execute(
            select(Device.serial, DeviceAssignment.assigned_at, DeviceAssignment.unassigned_at)
            .join(Device, Device.id == DeviceAssignment.device_id)
            .where(DeviceAssignment.session_id == session_id, Device.kind != "PATIENT_MONITOR")
            .order_by(Device.serial, DeviceAssignment.assigned_at)
        ).all()
        for serial, sensor_from, sensor_until in sensors:
            begins = max(monitor_from, sensor_from)
            ends = min((t for t in (monitor_until, sensor_until) if t is not None), default=None)
            if ends is None:
                paired.append(serial)
            elif ends > begins and ends >= since:  # an empty overlap was never a pairing
                unpaired.append((serial, ends))
    return Pairings(monitor.serial, sorted(paired), sorted(unpaired))
