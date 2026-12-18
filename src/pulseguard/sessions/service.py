"""Rules of admission and discharge. Checks run in the order of docs/api.md:
existence (404), then permission (403), then state (409)."""

import logging
import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import or_, select, tuple_
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pulseguard.access.actor import Actor, Role
from pulseguard.alarms import service as alarms
from pulseguard.clock import Clock, to_wire
from pulseguard.devices import assignments, connections
from pulseguard.errors import CONSTRAINT_CODES, ApiError, not_found
from pulseguard.models import (
    NEWEST_STAY_FIRST,
    Bed,
    BedStay,
    Device,
    DeviceAssignment,
    DeviceConnection,
    MonitoringSession,
    Patient,
)
from pulseguard.paging import Filters, decode_cursor, encode_cursor
from pulseguard.sessions.schemas import (
    AdmissionInput,
    MoveInput,
    PatientInput,
    PatientOut,
    SessionOut,
)

log = logging.getLogger(__name__)

# REQ-SES-05: a closed session is listed while less than this has passed since discharge.
LISTED_AFTER_DISCHARGE = timedelta(days=6)


class SessionPage(BaseModel):
    items: list[SessionOut]
    next_cursor: str | None


def conflict_from(error: IntegrityError) -> ApiError:
    """Turn a refused write into its 409, by the name of the constraint that refused it."""
    name = getattr(getattr(error.orig, "diag", None), "constraint_name", None)
    if name in CONSTRAINT_CODES:
        status, code, title = CONSTRAINT_CODES[name]
        return ApiError(status, code, title)
    raise error


def patient_out(patient: Patient) -> PatientOut:
    return PatientOut(
        id=patient.id,
        mrn=patient.mrn,
        given_name=patient.given_name,
        family_name=patient.family_name,
        birth_year=patient.birth_year,
    )


def latest_stay(db: Session, session_id: uuid.UUID) -> BedStay:
    stay = db.scalars(
        select(BedStay).where(BedStay.session_id == session_id).order_by(*NEWEST_STAY_FIRST)
    ).first()
    if stay is None:  # every session is created together with its first stay
        raise RuntimeError(f"session {session_id} has no bed stay")
    return stay


def _connection_fields(
    db: Session,
    device: Device,
    now: datetime,
    known: Mapping[uuid.UUID, DeviceConnection] | None = None,
) -> dict[str, str | None]:
    """REQ-CON-05 at the bedside: is each device of the patient connected now, or since when not."""
    state, since = connections.status(db, device, now, known)
    return {"connection": state, "connection_since": to_wire(since) if since else None}


def session_out(
    db: Session,
    session: MonitoringSession,
    now: datetime,
    bed: Bed | None = None,
    assigned: list[tuple[DeviceAssignment, Device]] | None = None,
    known: Mapping[uuid.UUID, DeviceConnection] | None = None,
) -> SessionOut:
    """`bed`, `assigned` and `known` (connection rows by device) are for a caller that has them
    for many sessions already (the overview, F-21): without them each is asked for here, one query
    a session."""
    if bed is None:
        stay = latest_stay(db, session.id)
        bed = db.get_one(Bed, stay.bed_id)
    if assigned is None:
        assigned = assignments.open_assignments(db, session.id)
    patient = db.get_one(Patient, session.patient_id)
    is_open = session.status == "OPEN"
    return SessionOut(
        id=session.id,
        patient=patient_out(patient),
        status="OPEN" if is_open else "CLOSED",
        unit_id=bed.unit_id,
        bed_id=bed.id if is_open else None,
        admitted_at=to_wire(session.admitted_at),
        discharged_at=to_wire(session.discharged_at) if session.discharged_at else None,
        devices=[
            {
                "device_id": str(device.id),
                "serial": device.serial,
                "kind": device.kind,
                "session_id": str(session.id),
                "assigned_at": to_wire(assignment.assigned_at),
                **_connection_fields(db, device, now, known),
            }
            for assignment, device in assigned
        ],
    )


def create_patient(db: Session, actor: Actor, data: PatientInput) -> PatientOut:
    actor.require_role(Role.NURSE)
    patient = Patient(**data.model_dump())
    db.add(patient)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise conflict_from(error) from None
    return patient_out(patient)


def admit(db: Session, actor: Actor, clock: Clock, data: AdmissionInput) -> SessionOut:
    """REQ-SES-01, REQ-SES-02."""
    patient = db.get(Patient, data.patient_id)
    if patient is None:
        raise not_found("patient")
    bed = db.get(Bed, data.bed_id)
    if bed is None:
        raise not_found("bed")
    actor.require_role(Role.NURSE)
    actor.require_unit(bed.unit_id)

    open_session = db.scalars(
        select(MonitoringSession).where(
            MonitoringSession.patient_id == patient.id, MonitoringSession.status == "OPEN"
        )
    ).first()
    if open_session is not None:
        raise ApiError(409, "PATIENT_HAS_OPEN_SESSION", "Patient already has an open session")
    occupied = db.scalars(
        select(BedStay).where(BedStay.bed_id == bed.id, BedStay.to_at.is_(None))
    ).first()
    if occupied is not None:
        raise ApiError(409, "BED_OCCUPIED", "Bed is occupied")

    now = clock.now()
    session = MonitoringSession(
        patient_id=patient.id, status="OPEN", admitted_at=now, admitted_by=actor.user_id
    )
    db.add(session)
    try:
        db.flush()
        db.add(BedStay(session_id=session.id, bed_id=bed.id, from_at=now, started_by=actor.user_id))
        alarms.add_default_limits(db, session.id, now)
        db.commit()
    except IntegrityError as error:
        # A parallel admission got there first; the database refused this one (R-ISO-02).
        db.rollback()
        raise conflict_from(error) from None
    return session_out(db, session, now)


def load_for_staff(
    db: Session, actor: Actor, session_id: uuid.UUID, lock: bool = False
) -> MonitoringSession:
    """With lock=True the session row stays locked until commit, so a move and a discharge of
    one session run one after the other and each sees the bed the other left it in (d257)."""
    session = db.get(MonitoringSession, session_id, with_for_update=lock)
    if session is None:
        raise not_found("session")
    actor.require_role(Role.NURSE, Role.PHYSICIAN)
    bed = db.get_one(Bed, latest_stay(db, session.id).bed_id)
    actor.require_unit(bed.unit_id)
    return session


def get_session(db: Session, actor: Actor, clock: Clock, session_id: uuid.UUID) -> SessionOut:
    return session_out(db, load_for_staff(db, actor, session_id), clock.now())


def discharge(db: Session, actor: Actor, clock: Clock, session_id: uuid.UUID) -> SessionOut:
    """REQ-SES-03: closes the session, frees the bed, unassigns every device and resolves every
    open alarm, in one transaction."""
    session = load_for_staff(db, actor, session_id, lock=True)
    actor.require_role(Role.NURSE)
    if session.status != "OPEN":
        raise ApiError(409, "SESSION_CLOSED", "Session is already closed")
    stay = latest_stay(db, session.id)
    # Never before the current stay began: the wall clock can be set back, and a discharge must
    # still succeed (found in d240, migration 0002).
    now: datetime = clock.now()
    ended = max(now, stay.from_at)
    if ended != now:
        log.warning("clock before the bed stay of session %s; discharge time clamped", session.id)
    session.status = "CLOSED"
    session.discharged_at = ended
    session.discharged_by = actor.user_id
    stay.to_at = ended
    assignments.unassign_all(db, session.id, ended, actor.user_id)
    alarms.resolve_on_discharge(db, session.id, ended, actor.user_id)
    db.commit()
    return session_out(db, session, now)


def move(
    db: Session, actor: Actor, clock: Clock, session_id: uuid.UUID, data: MoveInput
) -> SessionOut:
    """REQ-SES-04: the session keeps its id, readings, alarms and devices; its bed stay ends and a
    new one starts at the same instant, in one transaction. Who may: a nurse of the unit the
    patient is in and of the unit of the new bed. Devices are not touched: they go with the
    patient, and readings belong to the session through the assignment, not the bed."""
    session = db.get(MonitoringSession, session_id, with_for_update=True)
    if session is None:
        raise not_found("session")
    target = db.get(Bed, data.bed_id)
    if target is None:
        raise not_found("bed")
    actor.require_role(Role.NURSE)
    stay = latest_stay(db, session.id)
    actor.require_unit(db.get_one(Bed, stay.bed_id).unit_id)
    actor.require_unit(target.unit_id)
    if session.status != "OPEN":
        raise ApiError(409, "SESSION_CLOSED", "Session is already closed")
    if stay.bed_id == target.id:
        raise ApiError(409, "ALREADY_IN_BED", "Patient is already in this bed")
    occupied = db.scalars(
        select(BedStay).where(BedStay.bed_id == target.id, BedStay.to_at.is_(None))
    ).first()
    if occupied is not None:
        raise ApiError(409, "BED_OCCUPIED", "Bed is occupied")

    now = clock.now()
    moved = max(now, stay.from_at)  # as in discharge: never before the current stay began
    if moved != now:
        log.warning("clock before the bed stay of session %s; move time clamped", session.id)
    stay.to_at = moved
    try:
        db.flush()
        db.add(
            BedStay(session_id=session.id, bed_id=target.id, from_at=moved,
                    started_by=actor.user_id)
        )  # fmt: skip
        db.commit()
    except IntegrityError as error:
        # Another session took the bed between the check and the insert (R-ISO-02).
        db.rollback()
        raise conflict_from(error) from None
    return session_out(db, session, now)


def list_sessions(
    db: Session,
    units: frozenset[uuid.UUID],
    filters: Filters,
    status: str | None,
    limit: int,
    cursor: str | None,
    now: datetime,
) -> SessionPage:
    """Newest admission first, then id. A session belongs to the unit of its newest bed stay:
    its bed now, or its last bed once closed."""
    newest_stay = (
        select(BedStay.session_id, BedStay.bed_id)
        .ext(distinct_on(BedStay.session_id))
        .order_by(BedStay.session_id, *NEWEST_STAY_FIRST)
        .subquery()
    )
    query = (
        select(MonitoringSession)
        .join(newest_stay, newest_stay.c.session_id == MonitoringSession.id)
        .join(Bed, Bed.id == newest_stay.c.bed_id)
        .where(
            Bed.unit_id.in_(units),
            or_(
                MonitoringSession.status == "OPEN",
                MonitoringSession.discharged_at > now - LISTED_AFTER_DISCHARGE,
            ),
        )
        .order_by(MonitoringSession.admitted_at.desc(), MonitoringSession.id.desc())
    )
    if status:
        query = query.where(MonitoringSession.status == status)
    if cursor:
        after = decode_cursor(cursor, filters, ("admitted_at", "id"))
        try:
            key = (datetime.fromisoformat(after["admitted_at"]), uuid.UUID(after["id"]))
        except ValueError:
            raise ApiError(400, "INVALID_CURSOR", "Invalid cursor") from None
        query = query.where(tuple_(MonitoringSession.admitted_at, MonitoringSession.id) < key)
    rows = list(db.scalars(query.limit(limit + 1)))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = encode_cursor(
            {"admitted_at": last.admitted_at.isoformat(), "id": str(last.id)}, filters
        )
    return SessionPage(items=[session_out(db, s, now) for s in rows], next_cursor=next_cursor)
