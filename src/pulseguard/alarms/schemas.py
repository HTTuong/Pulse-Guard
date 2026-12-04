"""Alarm bodies, matching docs/openapi.yaml (Alarm, AlarmEvent, Limits).

Closed sets are Literal, so tests/test_openapi_contract.py compares them with the spec's enums.
`resolution` was a plain str until d255, and DEVICE_UNASSIGNED (d254) was missing from the spec
without that check noticing.
"""

import uuid
from typing import Literal

from pydantic import BaseModel

AlarmState = Literal["ACTIVE", "ACKNOWLEDGED", "RESOLVED"]
Priority = Literal["MEDIUM", "HIGH"]


class AlarmEventOut(BaseModel):
    at: str
    from_state: AlarmState | None
    to_state: AlarmState
    priority: Priority
    by_user: uuid.UUID | None
    reason: str


class AlarmOut(BaseModel):
    id: uuid.UUID
    session_id: uuid.UUID
    kind: Literal["PHYSIOLOGICAL", "TECHNICAL"]
    code: Literal[
        "PR_HIGH", "PR_LOW", "SPO2_LOW", "RR_HIGH", "RR_LOW", "SENSOR_LOST", "MONITOR_LOST"
    ]
    parameter: str | None
    device_id: uuid.UUID | None
    priority: Priority
    state: AlarmState
    condition_cleared: bool
    escalated: bool
    started_at: str
    acknowledged_at: str | None
    acknowledged_by: uuid.UUID | None
    resolved_at: str | None
    resolution: (
        Literal[
            "ACKNOWLEDGED_AFTER_CLEAR", "AUTO_RESOLVED", "DATA_BACK", "DISCHARGED",
            "DEVICE_UNASSIGNED",
        ]
        | None
    )  # fmt: skip


class AlarmWithHistory(AlarmOut):
    history: list[AlarmEventOut]


class LimitsOut(BaseModel):
    parameter: str
    high_low: float | None
    medium_low: float | None
    medium_high: float | None
    high_high: float | None
    changed_at: str
    changed_by: uuid.UUID | None
