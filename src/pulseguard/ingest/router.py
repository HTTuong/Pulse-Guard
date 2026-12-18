"""HTTP routes for patient monitors. They never accept a user token (docs/api.md)."""

from typing import Annotated

from fastapi import APIRouter, Depends

from pulseguard.errors import ApiError
from pulseguard.ingest import service
from pulseguard.ingest.auth import current_monitor
from pulseguard.ingest.schemas import (
    MAX_READINGS,
    BatchIn,
    BatchResult,
    PairingsOut,
)
from pulseguard.models import Device
from pulseguard.sessions.router import ClockDep, DbDep

router = APIRouter(prefix="/ingest")
MonitorDep = Annotated[Device, Depends(current_monitor)]


@router.post("/batches", response_model=BatchResult)
def post_batch(monitor: MonitorDep, db: DbDep, clock: ClockDep, body: BatchIn) -> BatchResult:
    if len(body.readings) > MAX_READINGS:
        raise ApiError(413, "BATCH_TOO_LARGE", f"Batch over {MAX_READINGS} readings")
    return service.ingest(db, monitor, clock, body)


@router.get("/pairings", response_model=PairingsOut)
def get_pairings(monitor: MonitorDep, db: DbDep, clock: ClockDep) -> PairingsOut:
    return service.pairings(db, monitor, clock)
