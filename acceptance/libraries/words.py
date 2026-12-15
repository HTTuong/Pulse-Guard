"""The few words the keywords share, so that the three libraries mean the same thing."""

import time
from collections.abc import Callable

from tests.system.harness import System

PULSE_OXIMETER = "PULSE_OXIMETER"
RESPIRATION = "RESPIRATION"
UNASSIGNED = "UNASSIGNED"  # a sensor registered for nobody: not a device kind, a role in a test
STATES = ("CONNECTED", "LOST", "UNKNOWN")
_LABELS = {
    PULSE_OXIMETER: "pulse oximeter",
    RESPIRATION: "respiration sensor",
    UNASSIGNED: "unassigned sensor",
}


def label(kind: str) -> str:
    """How a person says a device kind."""
    return _LABELS[kind]


# How long a scenario runs when a test does not say: the length that shows what it is about.
SCENARIO_SECONDS = {"normal": 20, "tachycardia": 70, "desaturation": 70, "sensor_off": 70}


def sensor_kinds(words: str) -> dict[str, str]:
    """'a pulse oximeter and a respiration sensor' -> {'pulse oximeter': 'PULSE_OXIMETER', ...}"""
    text = words.lower()
    if text.strip() in ("no sensors", "no sensor"):
        return {}  # a patient monitor alone: a sensor may be given to her later
    found = {}
    if "pulse oximeter" in text:
        found["pulse oximeter"] = PULSE_OXIMETER
    if "respiration sensor" in text:
        found["respiration sensor"] = RESPIRATION
    if not found:
        raise AssertionError(
            f"'{words}': say which sensors, for example 'a pulse oximeter' or "
            "'a pulse oximeter and a respiration sensor'"
        )
    return found


def serial_for(number: int, kind: str) -> str:
    return f"SN-{'PO' if kind == PULSE_OXIMETER else 'RR'}-{number:04d}"


def wanted_state(word: str) -> str:
    state = word.strip().upper()
    if state not in STATES:
        raise AssertionError(f"'{word}' is not a connection state; use one of {', '.join(STATES)}")
    return state


def seconds_for(scenario: str, seconds: int | str | None) -> int:
    if seconds is not None:
        return int(seconds)
    if scenario not in SCENARIO_SECONDS:
        known = ", ".join(sorted(SCENARIO_SECONDS))
        raise AssertionError(f"There is no scenario called {scenario}. Known: {known}.")
    return SCENARIO_SECONDS[scenario]


def shown_as(system: System, serial: str) -> str:
    """The state a nurse's list of devices gives for this serial."""
    devices = system.call("technician", "GET", "/devices?limit=100").json()["items"]
    for device in devices:
        if device["serial"] == serial:
            return str(device["connection"]["state"])
    return "NOT LISTED"


def is_shown_as(system: System, serial: str, wanted: str) -> tuple[bool, object]:
    """For `wait_for`: whether the device is shown with that state, and the state seen."""
    seen = shown_as(system, serial)
    return seen == wanted, seen


def wait_for(check: Callable[[], tuple[bool, object]], seconds: float, what: str) -> None:
    """Polls `check` until it says yes. It returns (done, what it saw), and the failure says both
    what was waited for and the last thing seen, in words a test author can act on."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            done, seen = check()
        except AssertionError as problem:
            done, seen = False, str(problem)
        if done:
            return
        if time.monotonic() > deadline:
            raise AssertionError(f"Waited {seconds:g} s for {what}, but found {seen}")
        time.sleep(0.2)


# People, as the harness knows them: the key is the login of `System.call`. Said as on a ward.
PEOPLE = {
    "the nurse": "nurse",
    "the physician": "physician",
    "the nurse of another ward": "other_nurse",
    "the technician": "technician",
    "the admin": "admin",
}
NOBODY = "nobody"  # a call with no login at all


def person(who: str) -> str:
    """The login of a person said as on the ward: `The Nurse Of Another Ward` -> other_nurse."""
    said = " ".join(who.lower().split())
    if said == NOBODY:
        return NOBODY
    if said not in PEOPLE:
        known = ", ".join([*PEOPLE, NOBODY])
        raise AssertionError(f"There is nobody called {who}. Known: {known}.")
    return PEOPLE[said]
