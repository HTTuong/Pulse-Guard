"""HTTP routes of the central view: GET /overview and GET /alarms (d256)."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query

from pulseguard.access.actor import Role
from pulseguard.sessions.router import ActorDep, ClockDep, DbDep
from pulseguard.view.alarms import AlarmListPage, list_open_alarms
from pulseguard.view.overview import OverviewOut, overview

router = APIRouter()


@router.get("/overview", response_model=OverviewOut)
def get_overview(
    actor: ActorDep, db: DbDep, clock: ClockDep, unit_id: uuid.UUID | None = None
) -> OverviewOut:
    actor.require_role(Role.NURSE, Role.PHYSICIAN)
    return overview(db, actor.units_to_list(unit_id), clock.now())


@router.get("/alarms", response_model=AlarmListPage)
def get_alarms(
    actor: ActorDep,
    db: DbDep,
    unit_id: uuid.UUID | None = None,
    state: Literal["ACTIVE", "ACKNOWLEDGED"] | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    cursor: str | None = None,
) -> AlarmListPage:
    actor.require_role(Role.NURSE, Role.PHYSICIAN)
    units = actor.units_to_list(unit_id)
    return list_open_alarms(db, units, unit_id, state, limit, cursor)
