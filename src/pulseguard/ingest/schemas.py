"""Ingest bodies, matching docs/openapi.yaml (IngestBatch, IngestResult)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from pulseguard.inputs import MAX_LIST, MAX_SEQ, Input

Parameter = Literal["PR", "SPO2", "RR"]

MAX_READINGS = 1000


class ReadingIn(Input):
    # Fields that cannot be read at all make the whole batch 400. Fields that can be read but
    # break a rule (unit, time, range) refuse only that reading, so one bad sensor never loses
    # the readings of the others (docs/api.md, Ingest).
    model_config = ConfigDict(extra="ignore")
    device: str = Field(min_length=1, max_length=40)
    seq: int = Field(ge=1, le=MAX_SEQ)
    parameter: Parameter
    value: float
    unit: str
    measured_at: str


MAX_EVENTS = MAX_LIST


class EventIn(Input):
    """A monitor saw one of its sensors get lost or come back (d250). Same rule as a reading: a
    field that cannot be read refuses the batch, a rule that is broken refuses this event only."""

    model_config = ConfigDict(extra="ignore")
    event_seq: int = Field(ge=1, le=MAX_SEQ)
    type: Literal["SENSOR_LOST", "SENSOR_BACK"]
    device: str = Field(min_length=1, max_length=40)
    at: str
    # Why it was lost: the connection ended, or the sensor says its probe measures nothing (P-13).
    reason: Literal["DISCONNECTED", "NO_SIGNAL"] | None = None

    @model_validator(mode="after")
    def reason_only_when_lost(self) -> "EventIn":
        if self.type == "SENSOR_BACK" and self.reason is not None:
            raise ValueError("reason is only for SENSOR_LOST")
        return self


class BatchIn(Input):
    model_config = ConfigDict(extra="forbid")
    monitor: str
    sent_at: str
    readings: list[ReadingIn]
    events: list[EventIn] = Field(default=[], max_length=MAX_EVENTS)


class ItemRef(BaseModel):
    device: str
    seq: int


class Refused(ItemRef):
    code: str
    detail: str


class RefusedEvent(BaseModel):
    event_seq: int
    code: str
    detail: str


class BatchResult(BaseModel):
    stored: list[ItemRef]
    duplicates: list[ItemRef]
    refused: list[Refused]
    # The monitor drops an event from its buffer once its event_seq is in one of these three.
    events_stored: list[int]
    events_duplicates: list[int] = []
    events_refused: list[RefusedEvent] = []


class PairedSensor(BaseModel):
    serial: str


class UnpairedSensor(BaseModel):
    serial: str
    unpaired_at: str


class PairingsOut(BaseModel):
    monitor: str
    paired: list[PairedSensor]
    unpaired: list[UnpairedSensor]
