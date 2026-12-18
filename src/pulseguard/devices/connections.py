"""Whether a device is connected now (REQ-CON-05): CONNECTED, or LOST since a given time.

Two sources:
- A patient monitor is seen whenever it calls /ingest (it asks for pairings every 5 s). It is
  LOST once nothing has come from it for 15 s; that is worked out when the status is read, so no
  job has to run for a monitor that went silent.
- A sensor's state comes from the status events its monitor reports. While that monitor is LOST,
  nothing it said about its sensors can be trusted to be current, so they count as LOST too.

Times: a monitor's are the server's clock; a sensor's are the times in the monitor's events.
"""

import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pulseguard.models import Device, DeviceConnection

LOST_AFTER = timedelta(seconds=15)  # the 15 s of REQ-ALM-05


def _locked_row(
    db: Session, device_id: uuid.UUID, state: str, at: datetime, reported_by: uuid.UUID | None
) -> tuple[DeviceConnection, bool]:
    """The device's row, locked for this transaction; created when missing. True if created now."""
    created = db.execute(
        insert(DeviceConnection)
        .values(
            device_id=device_id, state=state, since=at, last_seen_at=at, reported_by=reported_by
        )
        .on_conflict_do_nothing(index_elements=["device_id"])
        .returning(DeviceConnection.device_id)
    ).first()
    row = db.scalars(
        select(DeviceConnection)
        .where(DeviceConnection.device_id == device_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    return row, created is not None


def monitor_seen(db: Session, monitor: Device, now: datetime) -> None:
    """The monitor called in. It is CONNECTED; `since` starts again if it had been lost."""
    row, created = _locked_row(db, monitor.id, "CONNECTED", now, None)
    if created:
        return
    if row.state != "CONNECTED" or now - row.last_seen_at >= LOST_AFTER:
        row.since = now
    row.state = "CONNECTED"
    row.last_seen_at = max(row.last_seen_at, now)


def apply_event(
    db: Session, sensor_id: uuid.UUID, monitor_id: uuid.UUID, kind: str, at: datetime
) -> None:
    """A stored status event changes the sensor's row, unless a newer one already did."""
    state = "CONNECTED" if kind == "SENSOR_BACK" else "LOST"
    row, created = _locked_row(db, sensor_id, state, at, monitor_id)
    if created or at < row.since:
        return  # new, or older than what is known: kept as history only
    if row.state != state or row.reported_by != monitor_id:
        row.state, row.since = state, at  # a repeated CONNECTED keeps its first time
    row.reported_by = monitor_id
    row.last_seen_at = max(row.last_seen_at, at)


def reported_by_this_monitor(db: Session, sensor_id: uuid.UUID, monitor_id: uuid.UUID) -> bool:
    row = db.get(DeviceConnection, sensor_id)
    return row is not None and row.reported_by == monitor_id


def status(
    db: Session,
    device: Device,
    now: datetime,
    known: Mapping[uuid.UUID, DeviceConnection] | None = None,
) -> tuple[str, datetime | None]:
    """(state, since) as shown to people: CONNECTED, LOST or UNKNOWN (never reported).

    `known` holds the connection rows a caller has loaded for many devices at once (the overview,
    F-21); a device not in it has no row. Without it each row is asked for here."""

    def row_of(device_id: uuid.UUID) -> DeviceConnection | None:
        return known.get(device_id) if known is not None else db.get(DeviceConnection, device_id)

    row = row_of(device.id)
    if row is None:
        return "UNKNOWN", None
    if device.kind == "PATIENT_MONITOR":
        if now - row.last_seen_at >= LOST_AFTER:
            return "LOST", row.last_seen_at
        return row.state, row.since
    if row.state == "CONNECTED" and row.reported_by is not None:
        monitor = row_of(row.reported_by)
        if monitor is not None and now - monitor.last_seen_at >= LOST_AFTER:
            return "LOST", max(row.since, monitor.last_seen_at)
    return row.state, row.since
