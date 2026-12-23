"""A grace period after a gap of the backend's own (F-19, F-36).

A silence is the device's only if the backend was there to hear it. When the database is away or
the backend was stopped, no reading is stored, and when it is back the devices look silent for
up to a monitor's retry wait (30 s, ADR-004) although nothing is wrong with them. Raising a
latched HIGH alarm on every monitor of the ward at that moment is alarm fatigue (R-ALM-04).

The watchdog writes `last_sweep_at` at every round. A round that finds it older than GAP knows
that it was away, and for GRACE does not raise new silence alarms. Alarms that are already open
are not touched. A device that is really silent is raised when the grace ends, dated when its
silence reached SILENCE, so the only price is that a real loss shows up GRACE later.
"""

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pulseguard.models import WatchdogState

# The sweep runs every second; a round later than this after the last one was away.
GAP = timedelta(seconds=5)
# Longer than the longest wait between two tries of a monitor (30 s), so that every monitor has
# had one try at the backend before silence counts again.
GRACE = timedelta(seconds=35)


def in_grace(db: Session, now: datetime) -> bool:
    """Record this round and tell whether silence is not to be raised in it. The caller holds the
    watchdog's advisory lock, so there is one writer at a time."""
    state = db.scalar(select(WatchdogState).where(WatchdogState.id == 1).with_for_update())
    if state is None:
        db.execute(
            insert(WatchdogState)
            .values(id=1, last_sweep_at=now, grace_until=None)
            .on_conflict_do_nothing()
        )
        return False
    if now - state.last_sweep_at > GAP:
        state.grace_until = now + GRACE
    state.last_sweep_at = now
    return state.grace_until is not None and now < state.grace_until
