"""Refuse work the backend cannot do, instead of slowing everybody down (F-24, ADR-006).

A request that gets a thread of the pool and a database connection is served in milliseconds. A
request that has to wait for them is not, and when more work arrives than the box can do the wait
only grows: at 160 open views the median answer took 5.5 s, the 95th percentile hit the client's
35 s limit, and the monitors' posts waited in the same queue (F-24).

Three bulkheads, one count of requests in flight each, and no queue:

- ingest: the monitors' posts and pairing calls. The data of a patient. Never slowed by views.
- reads: every other GET, the central views that poll. The first to be refused.
- writes: everything else, a nurse's acknowledge, an admission, a login. Small, and kept apart so
  a crowd of views can not stop a nurse from acknowledging an alarm.

Over its limit a request is answered at once with 503 OVERLOADED and a Retry-After of one to
three seconds, chosen at random so that the refused views do not come back in the same second.
The health check is never refused: a probe that answers "slow" is the signal, a refused probe
gets the instance killed. The limits add up to the 40 threads of the pool (db.py), so no admitted
request waits for a thread or a connection. They are per process: with N processes the box takes
N times as much, which is what scaling out is.
"""

import random
from dataclasses import dataclass

from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from pulseguard.errors import ApiError, problem

INGEST_PREFIX = "/ingest/"
HEALTH_SUFFIX = "/health"
RETRY_AFTER_SECONDS = (1, 3)


@dataclass(frozen=True)
class Limits:
    """Requests in flight, per class. 0 turns the class's limit off."""

    ingest: int = 30
    reads: int = 6
    writes: int = 4  # 30 + 6 + 4 = the 40 threads of db.REQUEST_THREADS


def classify(method: str, path: str) -> str | None:
    """None for what is never refused."""
    if path.endswith(HEALTH_SUFFIX):
        return None
    if INGEST_PREFIX in path:
        return "ingest"
    if method in ("GET", "HEAD"):
        return "reads"
    return "writes"


def overloaded() -> Response:
    wait = random.randint(*RETRY_AFTER_SECONDS)  # noqa: S311 (jitter, not a secret)
    return problem(
        ApiError(503, "OVERLOADED", "The backend is busy", "Try again shortly"),
        {"Retry-After": str(wait)},
    )


class LoadShed:
    def __init__(self, app: ASGIApp, limits: Limits | None = None) -> None:
        self.app = app
        self.limits = limits or Limits()
        self.in_flight = {"ingest": 0, "reads": 0, "writes": 0}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        kind = classify(str(scope["method"]), str(scope["path"]))
        limit = getattr(self.limits, kind) if kind else 0
        if kind is None or limit <= 0:
            await self.app(scope, receive, send)
            return
        if self.in_flight[kind] >= limit:
            await overloaded()(scope, receive, send)
            return
        self.in_flight[kind] += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.in_flight[kind] -= 1
