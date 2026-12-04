"""Open alarms of a set of units, in the one order the central view shows them (REQ-VIEW-02).

HIGH before MEDIUM, then oldest first, then id, so the order is total and pages never overlap.
The partial index alarm_open_idx (priority DESC, started_at, id) is built for this order.
"""

import uuid
from collections.abc import Collection
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import Select, and_, or_, select, tuple_
from sqlalchemy.orm import Session

from pulseguard.alarms.schemas import AlarmOut
from pulseguard.alarms.service import alarm_out
from pulseguard.errors import ApiError
from pulseguard.models import Alarm, Bed, BedStay, MonitoringSession
from pulseguard.paging import Filters, decode_cursor, encode_cursor

OPEN_STATES = ("ACTIVE", "ACKNOWLEDGED")


class AlarmListPage(BaseModel):
    items: list[AlarmOut]
    next_cursor: str | None


def open_alarms(
    units: Collection[uuid.UUID], states: Collection[str] = OPEN_STATES
) -> Select[Alarm]:
    """Alarms not resolved, of sessions that are open and in a bed of one of the units now.

    REQ-ALM-08 three times over: discharge resolves every alarm, ends the bed stay, and closes
    the session. A closed session has no bed now, so the join alone keeps its alarms out; the
    status is a second check that no test can see on its own (a mutant without it survived,
    d256)."""
    return (
        select(Alarm)
        .join(MonitoringSession, MonitoringSession.id == Alarm.session_id)
        .join(BedStay, and_(BedStay.session_id == Alarm.session_id, BedStay.to_at.is_(None)))
        .join(Bed, Bed.id == BedStay.bed_id)
        .where(
            MonitoringSession.status == "OPEN",
            Bed.unit_id.in_(units),
            Alarm.state.in_(states),
        )
        .order_by(Alarm.priority.desc(), Alarm.started_at, Alarm.id)
    )


def list_open_alarms(
    db: Session,
    units: frozenset[uuid.UUID],
    unit_id: uuid.UUID | None,
    state: str | None,
    limit: int,
    cursor: str | None,
) -> AlarmListPage:
    filters: Filters = {"unit_id": str(unit_id) if unit_id else None, "state": state}
    query = open_alarms(units, (state,) if state else OPEN_STATES)
    if cursor:
        after = decode_cursor(cursor, filters, ("priority", "started_at", "id"))
        try:
            started, last_id = datetime.fromisoformat(after["started_at"]), uuid.UUID(after["id"])
        except ValueError:
            raise ApiError(400, "INVALID_CURSOR", "Invalid cursor") from None
        if after["priority"] not in ("MEDIUM", "HIGH"):
            raise ApiError(400, "INVALID_CURSOR", "Invalid cursor")
        # Priority descending, then (started_at, id) ascending: after the last row means a lower
        # priority, or the same one and a later start.
        query = query.where(
            or_(
                Alarm.priority < after["priority"],
                and_(
                    Alarm.priority == after["priority"],
                    tuple_(Alarm.started_at, Alarm.id) > (started, last_id),
                ),
            )
        )
    rows = list(db.scalars(query.limit(limit + 1)))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        key = {"priority": last.priority, "started_at": last.started_at.isoformat()}
        next_cursor = encode_cursor(key | {"id": str(last.id)}, filters)
    return AlarmListPage(items=[alarm_out(a) for a in rows], next_cursor=next_cursor)
