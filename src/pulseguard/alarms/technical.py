"""Technical alarms: the rules, without I/O or a clock (REQ-ALM-05, REQ-ALM-04, d254).

A device of an open session that sends nothing for SILENCE raises an alarm: SENSOR_LOST
(MEDIUM) for a sensor, MONITOR_LOST (HIGH) for a patient monitor. It ends after BACK_FOR of
continuous data from that device. A HIGH one latches like a HIGH physiological alarm: back to
normal, it stays ACTIVE and marked cleared until someone acknowledges it.

"Sends nothing" is measured on what the backend stored: for a sensor its newest reading in this
session, for a monitor its newest call. Not on frames or connections: in d251 a sensor sent a
frame every second and had each refused, so the ward saw a connected sensor and no data (F-10).

Times are the device's measured times for sensors and the server's for monitors, so an alarm is
dated when the silence reached SILENCE, whenever the check that found it ran.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

SILENCE = timedelta(seconds=15)
BACK_FOR = timedelta(seconds=15)
# Sensors send every second; readings further apart than this are not "continuous" data. A
# monitor calls every 5 s, and its run is kept by devices/connections.py, which breaks it only
# after SILENCE without a call.
RUN_GAP = timedelta(seconds=3)

Code = Literal["SENSOR_LOST", "MONITOR_LOST"]
PRIORITY: dict[str, Literal["MEDIUM", "HIGH"]] = {"SENSOR_LOST": "MEDIUM", "MONITOR_LOST": "HIGH"}


@dataclass(frozen=True)
class Watch:
    """What is known of one device in one session."""

    code: Code
    last_data: datetime | None  # newest stored data; None if it never sent any
    watched_since: datetime  # when it joined the session
    run_start: datetime | None  # where the unbroken run that ends at last_data began
    held: bool = False  # a sensor whose monitor has not called since: maybe the monitor's silence


@dataclass(frozen=True)
class Open:
    priority: Literal["MEDIUM", "HIGH"]
    state: Literal["ACTIVE", "ACKNOWLEDGED"]
    condition_cleared: bool
    started_at: datetime


@dataclass(frozen=True)
class Change:
    kind: Literal["RAISE", "CLEARED", "RECURRED", "RESOLVE"]
    at: datetime
    priority: Literal["MEDIUM", "HIGH"] | None = None


def lost_at(watch: Watch) -> datetime:
    """When the device's silence reaches SILENCE. Data from before it joined this session (a
    monitor's previous patient) does not count."""
    return max(watch.last_data or watch.watched_since, watch.watched_since) + SILENCE


def decide(watch: Watch, alarm: Open | None, now: datetime) -> list[Change]:
    silent_at = lost_at(watch)
    if now >= silent_at:
        if alarm is None:
            return [] if watch.held else [Change("RAISE", silent_at, PRIORITY[watch.code])]
        if alarm.condition_cleared:
            return [Change("RECURRED", silent_at)]
        return []
    if alarm is None or watch.run_start is None or watch.last_data is None:
        return []
    back_at = watch.run_start + BACK_FOR
    if watch.last_data < back_at:
        return []
    at = max(back_at, alarm.started_at)
    if alarm.priority == "HIGH" and alarm.state == "ACTIVE":
        return [] if alarm.condition_cleared else [Change("CLEARED", at)]
    return [Change("RESOLVE", at)]
