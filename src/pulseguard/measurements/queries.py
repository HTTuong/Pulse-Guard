"""Reading stored measurements (REQ-MEA-04): order is by measured time, never by arrival."""

import uuid
from collections.abc import Collection
from datetime import datetime

from sqlalchemy import Text, Uuid, cast, column, select, true, values
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session, aliased

from pulseguard.models import PARAMETERS, Measurement


def current_values(db: Session, session_id: uuid.UUID) -> dict[str, Measurement]:
    """The latest measured reading of each parameter. Ties on measured time go to the higher id,
    so the answer is the same on every call."""
    rows = db.scalars(
        select(Measurement)
        .where(Measurement.session_id == session_id)
        .order_by(Measurement.parameter, Measurement.measured_at.desc(), Measurement.id.desc())
        .ext(distinct_on(Measurement.parameter))
    )
    return {row.parameter: row for row in rows}


def current_values_many(
    db: Session, session_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Measurement]]:
    """`current_values` of many sessions in one query (F-21: the overview asked for each one).

    For each (session, parameter) pair the newest reading is taken by a LATERAL subquery with
    LIMIT 1, which follows the index `(session_id, parameter, measured_at DESC, id DESC)` straight
    to it. A DISTINCT ON over all the sessions would read every stored reading of them instead, and
    a ward holds hours of readings. The order is the same as in `current_values`.
    """
    result: dict[uuid.UUID, dict[str, Measurement]] = {sid: {} for sid in session_ids}
    if not result:
        return result
    pairs = values(column("sid", Uuid), column("parameter", Text), name="pairs").data(
        [(sid, parameter) for sid in result for parameter in PARAMETERS]
    )
    newest = (
        select(Measurement)
        .where(
            Measurement.session_id == pairs.c.sid,
            Measurement.parameter == cast(pairs.c.parameter, Measurement.parameter.type),
        )
        .order_by(Measurement.measured_at.desc(), Measurement.id.desc())
        .limit(1)
        .lateral("newest")
    )
    reading = aliased(Measurement, newest)
    for row in db.scalars(select(reading).select_from(pairs).join(newest, true())):
        result[row.session_id][row.parameter] = row
    return result


def history(
    db: Session, session_id: uuid.UUID, parameter: str, start: datetime, end: datetime
) -> list[Measurement]:
    """Readings of one parameter in [start, end), oldest first."""
    return list(
        db.scalars(
            select(Measurement)
            .where(
                Measurement.session_id == session_id,
                Measurement.parameter == parameter,
                Measurement.measured_at >= start,
                Measurement.measured_at < end,
            )
            .order_by(Measurement.measured_at, Measurement.id)
        )
    )
