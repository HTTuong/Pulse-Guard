"""Application factory. Tests build the app with their own engine and clock."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from fastapi import FastAPI
from sqlalchemy import Engine

from pulseguard import errors
from pulseguard.access.router import router as access_router
from pulseguard.access.tokens import MIN_SECRET_LENGTH
from pulseguard.alarms.router import router as alarms_router
from pulseguard.alarms.watchdog import sweep
from pulseguard.api import health
from pulseguard.api.body_limit import BodyLimit
from pulseguard.api.load_shed import Limits, LoadShed
from pulseguard.clock import Clock, SystemClock
from pulseguard.config import Settings
from pulseguard.db import make_engine, make_sessionmaker
from pulseguard.devices.router import router as devices_router
from pulseguard.ingest.router import router as ingest_router
from pulseguard.measurements.router import router as history_router
from pulseguard.sessions.router import router as sessions_router
from pulseguard.view.router import router as view_router

API_PREFIX = "/api/v1"
log = logging.getLogger("pulseguard.watchdog")


def watchdog_round(app: FastAPI) -> int:
    with app.state.sessionmaker() as db:
        changed = sweep(db, app.state.clock.now(), watch_gaps=True)
        db.commit()
    return changed


async def run_watchdog(app: FastAPI, every: float) -> None:
    """Silence has no request of its own, so it is looked for on a timer (REQ-ALM-05). A round
    that fails is logged and the next one runs: one bad round must not end alarm detection."""
    while True:
        try:
            changed = await asyncio.to_thread(watchdog_round, app)
            if changed:
                log.info("technical alarms changed: %s", changed)
        except Exception:
            log.exception("watchdog round failed")
        await asyncio.sleep(every)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    every = app.state.settings.watchdog_seconds
    task = asyncio.create_task(run_watchdog(app, every)) if every > 0 else None
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def create_app(
    settings: Settings | None = None,
    engine: Engine | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    settings = settings or Settings()
    if not settings.jwt_secret or len(settings.jwt_secret) < MIN_SECRET_LENGTH:
        raise RuntimeError(
            f"PULSEGUARD_JWT_SECRET must be set to at least {MIN_SECRET_LENGTH} characters"
        )
    app = FastAPI(
        title="PulseGuard API",
        version="0.1.0",
        summary="Simulated ward monitoring system for practising testing. Not a medical device.",
        lifespan=lifespan,
        redirect_slashes=False,  # `/x/` is not in the spec: 404 as a problem, not a 307
    )
    app.state.settings = settings
    app.state.engine = engine or make_engine(settings.database_url, settings.db_check_timeout)
    app.state.sessionmaker = make_sessionmaker(app.state.engine)
    app.state.clock = clock or SystemClock()
    errors.install(app)
    app.add_middleware(BodyLimit)
    app.add_middleware(
        LoadShed,
        limits=Limits(
            settings.max_in_flight_ingest,
            settings.max_in_flight_reads,
            settings.max_in_flight_writes,
        ),
    )
    app.include_router(health.router, prefix=API_PREFIX)
    app.include_router(access_router, prefix=API_PREFIX)
    app.include_router(sessions_router, prefix=API_PREFIX)
    app.include_router(devices_router, prefix=API_PREFIX)
    app.include_router(ingest_router, prefix=API_PREFIX)
    app.include_router(alarms_router, prefix=API_PREFIX)
    app.include_router(history_router, prefix=API_PREFIX)
    app.include_router(view_router, prefix=API_PREFIX)
    return app
