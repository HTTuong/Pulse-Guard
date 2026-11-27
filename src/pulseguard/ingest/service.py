"""One batch from one patient monitor. Every reading gets exactly one outcome: stored, duplicate
or refused with a code. The batch is one transaction."""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pulseguard.alarms import service as alarms
from pulseguard.clock import Clock, to_wire
from pulseguard.devices import connections
from pulseguard.devices.assignments import pairings_for_monitor, session_of_device_at
from pulseguard.errors import forbidden
from pulseguard.ingest.schemas import (
    BatchIn,
    BatchResult,
    EventIn,
    ItemRef,
    PairedSensor,
    PairingsOut,
    ReadingIn,
    Refused,
    RefusedEvent,
    UnpairedSensor,
)
from pulseguard.measurements import rules
from pulseguard.models import Device, DeviceStatusEvent, Measurement, ReadingRejection

# How far back a monitor is told about unpaired sensors: as far back as a reading may be measured.
UNPAIRED_LOOKBACK = timedelta(hours=24)


@dataclass(frozen=True)
class Candidate:
    position: int
    reading: ReadingIn
    device_id: uuid.UUID
    session_id: uuid.UUID
    value: Decimal
    measured_at: datetime

    def content(self) -> tuple[str, Decimal, datetime]:
        return (self.reading.parameter, self.value, self.measured_at)


def judge(
    db: Session,
    monitor: Device,
    reading: ReadingIn,
    now: datetime,
    devices: dict[str, Device | None],
) -> rules.Refusal | tuple[uuid.UUID, uuid.UUID, Decimal, datetime]:
    """All checks of one reading, cheapest first. Returns a refusal or what to store."""
    if reading.device not in devices:
        devices[reading.device] = db.scalars(
            select(Device).where(Device.serial == reading.device)
        ).first()
    device = devices[reading.device]
    if device is None:
        return rules.Refusal("UNKNOWN_DEVICE", "No device with this serial")
    if device.status == "RETIRED":
        return rules.Refusal("DEVICE_RETIRED", "Device is retired")
    measured_at = rules.parse_time(reading.measured_at)
    value = rules.stored_value(reading.value)
    refusal = (
        rules.check_kind(device.kind, reading.parameter)
        or rules.check_unit(reading.parameter, reading.unit)
        or rules.check_time(measured_at, now)
        or rules.check_value(reading.parameter, value)
    )
    if refusal:
        return refusal
    if measured_at is None or value is None:  # unreachable: the checks above refuse both
        raise RuntimeError("reading passed the checks without a time or value")
    # REQ-MEA-06: the session is the one the sensor had when the value was measured, and the
    # monitor sending it must have been in that same session at that moment (REQ-DEV-05).
    session_id = session_of_device_at(db, device.id, measured_at)
    if session_id is None:
        return rules.Refusal("NO_SESSION", "Sensor was not assigned when this was measured")
    if session_of_device_at(db, monitor.id, measured_at) != session_id:
        return rules.Refusal("NOT_PAIRED", "Sensor was not paired with this monitor then")
    return (device.id, session_id, value, measured_at)


def ingest(db: Session, monitor: Device, clock: Clock, batch: BatchIn) -> BatchResult:
    if batch.monitor != monitor.serial:
        raise forbidden("The batch names another monitor than the credential")
    now = clock.now()
    connections.monitor_seen(db, monitor, now)
    devices: dict[str, Device | None] = {}
    outcome: dict[int, ItemRef | Refused] = {}
    kinds: dict[int, str] = {}
    candidates: list[Candidate] = []
    seen: dict[tuple[uuid.UUID, int], Candidate] = {}

    for position, reading in enumerate(batch.readings):
        ref = ItemRef(device=reading.device, seq=reading.seq)
        verdict = judge(db, monitor, reading, now, devices)
        if isinstance(verdict, rules.Refusal):
            outcome[position] = Refused(
                **ref.model_dump(), code=verdict.code, detail=verdict.detail
            )
            kinds[position] = "refused"
            continue
        device_id, session_id, value, measured_at = verdict
        candidate = Candidate(position, reading, device_id, session_id, value, measured_at)
        earlier = seen.get((device_id, reading.seq))
        if earlier is not None:  # the same seq twice in one batch
            if earlier.content() == candidate.content():
                outcome[position], kinds[position] = ref, "duplicate"
            else:
                outcome[position] = Refused(
                    **ref.model_dump(), code="SEQ_CONFLICT", detail="Same seq with other content"
                )
                kinds[position] = "refused"
            continue
        seen[(device_id, reading.seq)] = candidate
        candidates.append(candidate)

    inserted: set[tuple[uuid.UUID, int]] = set()
    if candidates:
        statement = (
            insert(Measurement)
            .values(
                [
                    {
                        "session_id": c.session_id,
                        "device_id": c.device_id,
                        "seq": c.reading.seq,
                        "parameter": c.reading.parameter,
                        "value": c.value,
                        "measured_at": c.measured_at,
                        "received_at": now,
                    }
                    for c in candidates
                ]
            )
            .on_conflict_do_nothing(index_elements=["device_id", "seq"])
            .returning(Measurement.device_id, Measurement.seq)
        )
        inserted = {(row[0], row[1]) for row in db.execute(statement)}
    # Readings already stored, by an earlier batch or by a parallel resend of this one.
    existing_keys = [
        (c.device_id, c.reading.seq)
        for c in candidates
        if (c.device_id, c.reading.seq) not in inserted
    ]
    existing = {}
    if existing_keys:
        rows = db.scalars(
            select(Measurement).where(
                tuple_(Measurement.device_id, Measurement.seq).in_(existing_keys)
            )
        )
        existing = {(m.device_id, m.seq): (m.parameter, m.value, m.measured_at) for m in rows}
    for c in candidates:
        ref = ItemRef(device=c.reading.device, seq=c.reading.seq)
        key = (c.device_id, c.reading.seq)
        if key in inserted:
            outcome[c.position], kinds[c.position] = ref, "stored"
        elif existing.get(key) == c.content():
            outcome[c.position], kinds[c.position] = ref, "duplicate"
        else:
            # R-ORD-04: a sensor that restarted its numbering. Refused and counted, never dropped
            # in silence as a duplicate.
            outcome[c.position] = Refused(
                **ref.model_dump(), code="SEQ_CONFLICT", detail="Same seq with other content"
            )
            kinds[c.position] = "refused"

    # Only readings stored now go through the alarm engine: a duplicate was seen the first time.
    by_parameter: dict[tuple[uuid.UUID, str], list[tuple[datetime, Decimal]]] = {}
    for c in candidates:
        if (c.device_id, c.reading.seq) in inserted:
            group = (c.session_id, str(c.reading.parameter))
            by_parameter.setdefault(group, []).append((c.measured_at, c.value))
    for (session_id, parameter), readings in sorted(by_parameter.items()):
        alarms.process_readings(db, session_id, parameter, readings)

    for position in sorted(outcome):
        item = outcome[position]
        if isinstance(item, Refused):
            db.add(
                ReadingRejection(
                    device_serial=item.device,
                    seq=item.seq,
                    code=item.code,
                    detail=item.detail,
                    received_at=now,
                )
            )
    events_stored, events_duplicates, events_refused = ingest_events(
        db, monitor, now, batch.events, devices
    )
    db.commit()

    ordered = [(kinds[p], outcome[p]) for p in sorted(outcome)]
    return BatchResult(
        stored=[i for k, i in ordered if k == "stored"],
        duplicates=[i for k, i in ordered if k == "duplicate"],
        refused=[i for k, i in ordered if isinstance(i, Refused)],
        events_stored=events_stored,
        events_duplicates=events_duplicates,
        events_refused=events_refused,
    )


def judge_event(
    db: Session, monitor: Device, event: EventIn, now: datetime, devices: dict[str, Device | None]
) -> rules.Refusal | tuple[Device, datetime]:
    if event.device not in devices:
        devices[event.device] = db.scalars(
            select(Device).where(Device.serial == event.device)
        ).first()
    device = devices[event.device]
    if device is None:
        return rules.Refusal("UNKNOWN_DEVICE", "No device with this serial")
    if device.status == "RETIRED":
        return rules.Refusal("DEVICE_RETIRED", "Device is retired")
    if device.kind == "PATIENT_MONITOR":
        return rules.Refusal("NOT_A_SENSOR", "Status events are about sensors")
    at = rules.parse_time(event.at)
    if refusal := rules.check_time(at, now):
        return refusal
    if at is None:  # unreachable: check_time refuses it
        raise RuntimeError("event passed the time check without a time")
    # A LOST from the monitor that last reported the sensor is always taken: it can only make
    # the status more careful, and a sensor that was unpaired meanwhile must not stay CONNECTED.
    if event.type == "SENSOR_LOST" and connections.reported_by_this_monitor(
        db, device.id, monitor.id
    ):
        return (device, at)
    session_id = session_of_device_at(db, device.id, at)
    if session_id is None:
        return rules.Refusal("NO_SESSION", "Sensor was not assigned at that time")
    if session_of_device_at(db, monitor.id, at) != session_id:
        return rules.Refusal("NOT_PAIRED", "Sensor was not paired with this monitor then")
    return (device, at)


def ingest_events(
    db: Session,
    monitor: Device,
    now: datetime,
    events: list[EventIn],
    devices: dict[str, Device | None],
) -> tuple[list[int], list[int], list[RefusedEvent]]:
    """Each event is stored, a duplicate (same event_seq, same content) or refused with a code.
    Stored events are applied in event_seq order, which is the order the monitor saw them."""
    stored: list[int] = []
    duplicates: list[int] = []
    refused: list[RefusedEvent] = []
    seen: dict[int, tuple[str, str | None, str, datetime]] = {}
    for event in sorted(events, key=lambda e: e.event_seq):
        verdict = judge_event(db, monitor, event, now, devices)
        if isinstance(verdict, rules.Refusal):
            refused.append(
                RefusedEvent(event_seq=event.event_seq, code=verdict.code, detail=verdict.detail)
            )
            continue
        device, at = verdict
        content = (event.type, event.reason, device.serial, at)
        known = seen.get(event.event_seq)
        if known is None:
            # Insert first: of two parallel batches with this event, the second waits for the
            # first to commit and then finds the row (R-ISO-01), instead of failing on the key.
            inserted = db.execute(
                insert(DeviceStatusEvent)
                .values(
                    monitor_id=monitor.id,
                    event_seq=event.event_seq,
                    device_id=device.id,
                    type=event.type,
                    reason=event.reason,
                    at=at,
                    received_at=now,
                )
                .on_conflict_do_nothing(index_elements=["monitor_id", "event_seq"])
                .returning(DeviceStatusEvent.event_seq)
            ).first()
            if inserted is None:
                row = db.get_one(
                    DeviceStatusEvent, (monitor.id, event.event_seq), populate_existing=True
                )
                known = (row.type, row.reason, db.get_one(Device, row.device_id).serial, row.at)
        if known is not None:
            if known == content:
                duplicates.append(event.event_seq)
            else:
                refused.append(
                    RefusedEvent(
                        event_seq=event.event_seq,
                        code="EVENT_SEQ_CONFLICT",
                        detail="Same event_seq with other content",
                    )
                )
            continue
        seen[event.event_seq] = content
        connections.apply_event(db, device.id, monitor.id, event.type, at)
        stored.append(event.event_seq)
    return stored, duplicates, refused


def pairings(db: Session, monitor: Device, clock: Clock) -> PairingsOut:
    connections.monitor_seen(db, monitor, clock.now())  # the poll every 5 s is its heartbeat
    db.commit()
    result = pairings_for_monitor(db, monitor.id, since=clock.now() - UNPAIRED_LOOKBACK)
    return PairingsOut(
        monitor=result.monitor_serial,
        paired=[PairedSensor(serial=s) for s in result.paired],
        unpaired=[UnpairedSensor(serial=s, unpaired_at=to_wire(t)) for s, t in result.unpaired],
    )
