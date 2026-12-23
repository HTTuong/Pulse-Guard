"""A growing delay after failed logins, per email and per address (F-30, OWASP ASVS 2.2.1).

A script can try passwords as fast as the server hashes them. The answer is a delay that grows
with each failure, not a lock: a lock can be used by a stranger to keep a nurse out in the
middle of a shift, which in a ward is worse than a guessed password on a synthetic account. The
delay is capped (MAX_DELAY), so the worst a stranger can do to a nurse is make her wait a minute.

- Two keys: the email as typed (unknown emails count too, so the answer never tells which
  emails exist) and the client address (one address trying many emails).
- The first FREE tries cost nothing: a person who mistypes is not slowed.
- While a delay runs, every try is refused with 429 and Retry-After, **the right password too**
  and before any password is hashed: otherwise the delay could be tried through, and a flood
  would cost the server a hash for each request.
- A success clears the email's count, not the address's. Without a new failure for FORGET_AFTER
  the count starts again.
- The counts are in the database (migration 0009): every backend process counts the same tries.

The address is the peer of the connection. Behind a reverse proxy it is the proxy's, so the
deployment must pass the real one (uvicorn `--proxy-headers` with a trusted list); until then
the address key is shared by everybody behind the proxy and the email key does the work.
"""

import math
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from pulseguard.errors import ApiError
from pulseguard.models import LoginThrottle

FREE_TRIES_EMAIL = 5
FREE_TRIES_ADDRESS = 30  # a ward's nurses may share one address behind the hospital's NAT
FIRST_DELAY = timedelta(seconds=1)
MAX_DELAY = timedelta(seconds=60)
FORGET_AFTER = timedelta(minutes=15)


def keys(email: str, address: str) -> list[tuple[str, int]]:
    """(key, free tries) for one login attempt."""
    return [
        (f"email:{email.strip().lower()[:254]}", FREE_TRIES_EMAIL),
        (f"address:{address}", FREE_TRIES_ADDRESS),
    ]


def delay_after(failures: int, free: int) -> timedelta:
    """0 for the free tries, then 1 s, 2 s, 4 s ... up to MAX_DELAY."""
    over = failures - free
    if over <= 0:
        return timedelta(0)
    factor: int = 2 ** min(over - 1, 20)
    return min(FIRST_DELAY * factor, MAX_DELAY)


def refuse_if_delayed(db: Session, attempt: list[tuple[str, int]], now: datetime) -> None:
    """429 with Retry-After if any key is still in its delay. Nothing is counted here."""
    rows = db.scalars(select(LoginThrottle).where(LoginThrottle.key.in_([k for k, _ in attempt])))
    waits = [r.blocked_until - now for r in rows if r.blocked_until and r.blocked_until > now]
    if waits:
        seconds = math.ceil(max(waits).total_seconds())
        raise ApiError(
            429,
            "TOO_MANY_ATTEMPTS",
            "Too many failed logins",
            f"Try again in {seconds} s",
            headers={"Retry-After": str(seconds)},
        )


def record_failure(db: Session, attempt: list[tuple[str, int]], now: datetime) -> None:
    for key, free in attempt:
        db.execute(
            insert(LoginThrottle)
            .values(key=key, failures=0, last_failure_at=now)
            .on_conflict_do_nothing()
        )
        row = db.scalars(
            select(LoginThrottle).where(LoginThrottle.key == key).with_for_update()
        ).one()
        if now - row.last_failure_at > FORGET_AFTER:
            row.failures = 0
        row.failures += 1
        row.last_failure_at = now
        wait = delay_after(row.failures, free)
        row.blocked_until = now + wait if wait else None
    db.commit()


def record_success(db: Session, email_key: str) -> None:
    db.execute(delete(LoginThrottle).where(LoginThrottle.key == email_key))
    db.commit()
