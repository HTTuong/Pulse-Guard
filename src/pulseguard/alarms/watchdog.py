"""Find silent devices and raise or end their technical alarms (REQ-ALM-05, d254).

`sweep` looks at every device of every open session, builds what is known of it (a `Watch`) from
the database, and applies the rules of `technical.py`. The app runs it about once a second
(`api/app.py`); tests call it with a fake clock. Silence has to be looked for: no request arrives
to say that nothing arrived.

Only one sweep runs at a time, across processes: a transaction-level advisory lock. A second
backend process finds it taken and skips that round. The unique index of migration 0006 is the
second guard.
"""

import uuid
from dataclasses import replace
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pulseguard.alarms.grace import in_grace
from pulseguard.alarms.service import record
from pulseguard.alarms.technical import RUN_GAP, SILENCE, Change, Open, Watch, decide, lost_at
from pulseguard.models import (
    Alarm,
    Device,
    DeviceAssignment,
    DeviceConnection,
    Measurement,
    MonitoringSession,
)

LOCK_KEY = 254_0005  # any constant; one per kind of job
WINDOW = timedelta(seconds=60)  # how far back a run of readings is followed; longer is enough


def sweep(db: Session, now: datetime, watch_gaps: bool = False) -> int:
    """One round. Returns how many alarm changes it made; the caller commits.

    With `watch_gaps` the round also asks whether the backend itself was away (grace.py) and, if
    so, raises no new silence (F-19). The app sets it; tests of the rules leave it off and use a
    clock that jumps."""
    if not db.scalar(select(func.pg_try_advisory_xact_lock(LOCK_KEY))):
        return 0
    grace = watch_gaps and in_grace(db, now)
    rows = db.execute(
        select(DeviceAssignment, Device)
        .join(Device, Device.id == DeviceAssignment.device_id)
        .join(MonitoringSession, MonitoringSession.id == DeviceAssignment.session_id)
        .where(MonitoringSession.status == "OPEN", DeviceAssignment.unassigned_at.is_(None))
        .order_by(DeviceAssignment.session_id, Device.kind, Device.serial)
    ).all()
    sessions: dict[uuid.UUID, list[tuple[DeviceAssignment, Device]]] = {}
    for assignment, device in rows:
        sessions.setdefault(assignment.session_id, []).append((assignment, device))
    changes = 0
    for session_id, devices in sessions.items():
        monitor_heard: datetime | None = None
        has_monitor = False
        for assignment, device in devices:
            if device.kind == "PATIENT_MONITOR":
                has_monitor = True
                watch = monitor_watch(db, assignment, device)
                watch = replace(watch, held=grace)
                monitor_heard = watch.last_data
                changes += apply(db, session_id, device, watch, now)
        for assignment, device in devices:
            if device.kind != "PATIENT_MONITOR":
                watch = sensor_watch(db, assignment, device, held=False)
                # A sensor's readings come through its monitor. Its silence is its own only if
                # the monitor called after the sensor's 15 s were up; until then it may be the
                # monitor's, whose last call is about a second later than the last reading it
                # carried. Found by the system test of a killed monitor (d254).
                if grace or (
                    has_monitor and (monitor_heard is None or monitor_heard < lost_at(watch))
                ):
                    watch = replace(watch, held=True)
                changes += apply(db, session_id, device, watch, now)
    return changes + end_for_unassigned(db)


def monitor_watch(db: Session, assignment: DeviceAssignment, device: Device) -> Watch:
    """A monitor's data are its calls; devices/connections.py keeps their run (`since`)."""
    row = db.get(DeviceConnection, device.id)
    return Watch(
        "MONITOR_LOST",
        row.last_seen_at if row else None,
        assignment.assigned_at,
        row.since if row else None,
    )


def sensor_watch(db: Session, assignment: DeviceAssignment, device: Device, held: bool) -> Watch:
    """A sensor's data are its readings stored for this session, by measured time."""
    of_this_stay = (
        Measurement.session_id == assignment.session_id,
        Measurement.device_id == device.id,
    )
    newest = db.scalar(select(func.max(Measurement.measured_at)).where(*of_this_stay))
    run_start = None
    if newest is not None:
        times = db.scalars(
            select(Measurement.measured_at)
            .where(*of_this_stay, Measurement.measured_at >= newest - WINDOW)
            .distinct()
            .order_by(Measurement.measured_at.desc())
        ).all()
        run_start = times[0]
        for earlier in times[1:]:
            if run_start - earlier > RUN_GAP:
                break
            run_start = earlier
    return Watch("SENSOR_LOST", newest, assignment.assigned_at, run_start, held)


def open_technical(
    db: Session, session_id: uuid.UUID, code: str, device_id: uuid.UUID
) -> Alarm | None:
    return db.scalars(
        select(Alarm)
        .where(
            Alarm.session_id == session_id,
            Alarm.code == code,
            Alarm.device_id == device_id,
            Alarm.state != "RESOLVED",
        )
        .with_for_update()
    ).first()


def apply(db: Session, session_id: uuid.UUID, device: Device, watch: Watch, now: datetime) -> int:
    alarm = open_technical(db, session_id, watch.code, device.id)
    current = None
    if alarm is not None:
        current = Open(alarm.priority, alarm.state, alarm.condition_cleared, alarm.started_at)  # type: ignore[arg-type]
    made = decide(watch, current, now)
    for change in made:
        alarm = change_alarm(db, session_id, device, watch.code, alarm, change)
    return len(made)


def change_alarm(
    db: Session, session_id: uuid.UUID, device: Device, code: str, alarm: Alarm | None,
    change: Change,
) -> Alarm | None:  # fmt: skip
    silence = int(SILENCE.total_seconds())
    if change.kind == "RAISE":
        if change.priority is None:
            raise RuntimeError("a technical alarm raised without a priority")
        alarm = Alarm(
            id=uuid.uuid4(), session_id=session_id, kind="TECHNICAL", code=code,
            device_id=device.id, priority=change.priority, state="ACTIVE",
            condition_cleared=False, escalated=False, started_at=change.at,
        )  # fmt: skip
        db.add(alarm)
        db.flush()
        record(db, alarm, change.at, None, f"{device.serial}: no data for {silence} s")
        return alarm
    if alarm is None:
        raise RuntimeError(f"{change.kind} of {code} for {device.serial} with no open alarm")
    before = alarm.state
    if change.kind == "CLEARED":
        alarm.condition_cleared = True
        record(
            db, alarm, change.at, before, f"{device.serial}: data back; waits for acknowledgement"
        )
    elif change.kind == "RECURRED":
        alarm.condition_cleared = False
        record(db, alarm, change.at, before, f"{device.serial}: no data again")
    else:
        alarm.state, alarm.resolved_at, alarm.resolution = "RESOLVED", change.at, "DATA_BACK"
        record(db, alarm, change.at, before, f"{device.serial}: data back: resolved")
        return None
    return alarm


def end_for_unassigned(db: Session) -> int:
    """An open technical alarm whose device left the session ends when it left: a silent sensor
    that a nurse took away is not lost any more. Discharge already resolves everything."""
    rows = db.execute(
        select(Alarm, DeviceAssignment.unassigned_at)
        .join(
            DeviceAssignment,
            (DeviceAssignment.session_id == Alarm.session_id)
            & (DeviceAssignment.device_id == Alarm.device_id),
        )
        .where(Alarm.kind == "TECHNICAL", Alarm.state != "RESOLVED")
        .with_for_update(of=Alarm)
    ).all()
    # One row per assignment of that device to that session: still assigned if any is open,
    # else it left when its latest assignment ended.
    left: dict[uuid.UUID, tuple[Alarm, datetime | None]] = {}
    for alarm, ended in rows:
        _, latest = left.get(alarm.id, (alarm, ended))
        if latest is None or ended is None:
            left[alarm.id] = (alarm, None)
        else:
            left[alarm.id] = (alarm, max(latest, ended))
    ended_count = 0
    for alarm, ended in left.values():
        if ended is None:
            continue
        at = max(ended, alarm.started_at)
        before = alarm.state
        alarm.state, alarm.resolved_at, alarm.resolution = "RESOLVED", at, "DEVICE_UNASSIGNED"
        record(db, alarm, at, before, "Device taken out of the session")
        ended_count += 1
    return ended_count
