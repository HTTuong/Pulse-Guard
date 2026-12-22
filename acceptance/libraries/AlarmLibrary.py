"""AlarmLibrary: the life of an alarm, and who may act on it.

An alarm is raised by what a sensor measures (`SPO2_LOW`, `PR_HIGH`) or by silence
(`SENSOR_LOST`, `MONITOR_LOST`), is acknowledged by a person, and is resolved by the readings, by
the person, or by the discharge. The keywords find an alarm by its code and the patient's name.
People are named as on the ward: `The Nurse`, `The Physician`, `The Technician`.
"""

from datetime import datetime
from typing import Any

import httpx
from robot.api.deco import keyword, library

from acceptance.libraries import state, words
from tests.system.harness import PASSWORD

# The steps an alarm may take (REQ-ALM-03, docs/api.md), written here on purpose and not read
# from the product: the acceptance test says what the ward is promised.
ALLOWED_STEPS = {
    (None, "ACTIVE"),
    ("ACTIVE", "ACTIVE"),  # the condition cleared or came back, or the priority rose
    ("ACTIVE", "ACKNOWLEDGED"),
    ("ACKNOWLEDGED", "ACTIVE"),
    ("ACTIVE", "RESOLVED"),
    ("ACKNOWLEDGED", "RESOLVED"),
}
ALARM_STATES = ("ACTIVE", "ACKNOWLEDGED", "RESOLVED")
RESOLUTIONS = (
    "ACKNOWLEDGED_AFTER_CLEAR",
    "AUTO_RESOLVED",
    "DATA_BACK",
    "DISCHARGED",
    "DEVICE_UNASSIGNED",
)
NOBODY = words.NOBODY
_person = words.person


def _code(code: str) -> str:
    return code.strip().upper()


def _find(patient: str, code: str) -> list[dict[str, Any]]:
    bed = state.bed_of(patient)
    return [a for a in state.current().alarms(bed) if a["code"] == _code(code)]


def _the_alarm(patient: str, code: str) -> dict[str, Any]:
    found = _find(patient, code)
    assert found, f"{patient} has no {_code(code)} alarm"
    assert len(found) == 1, f"{patient} has {len(found)} {_code(code)} alarms, expected one"
    return found[0]


def _when(wire_time: str) -> datetime:
    return datetime.fromisoformat(wire_time)


SILENCE_SECONDS = 15.0  # REQ-ALM-05: how long a device sends nothing before it is lost, and how
# long it sends again before it is back. Written here on purpose, not read from the product.
EARLY_SECONDS = 0.5  # an alarm is dated by data, so it is exact; this is only rounding


def _reading_times(patient: str) -> list[datetime]:
    """When each stored reading of the patient was measured, all her sensors together."""
    bed = state.bed_of(patient)
    system = state.current()
    return [
        _when(item["measured_at"])
        for parameter in ("PR", "SPO2", "RR")
        for item in system.readings(bed, parameter)
    ]


@library(scope="GLOBAL", auto_keywords=False)
class AlarmLibrary:
    def __init__(self) -> None:
        self._noted: dict[tuple[str, str], tuple[str, str]] = {}  # (patient, code) -> id, start

    # ---- the people of the ward -------------------------------------------------------------

    @keyword("The Ward Has A Physician")
    def the_ward_has_a_physician(self) -> None:
        """An admin makes a physician who works on unit W1, the unit of the patients."""
        system = state.current()
        if "physician" in system.tokens:
            return
        body = {
            "email": "physician@example.com", "display_name": "Physician", "role": "PHYSICIAN",
            "password": PASSWORD, "unit_codes": ["W1"],
        }  # fmt: skip
        system.call("admin", "POST", "/users", body, expect=201)
        system.tokens["physician"] = system.login("physician@example.com")

    @keyword("Another Ward Has A Nurse")
    def another_ward_has_a_nurse(self) -> None:
        """A second unit, W2, with a nurse who works only there."""
        system = state.current()
        if "other_nurse" in system.tokens:
            return
        system.run_cli(["pulseguard.access.cli", "create-unit", "W2", "Ward 2", "--beds", "2"])
        body = {
            "email": "nurse.w2@example.com", "display_name": "Nurse W2", "role": "NURSE",
            "password": PASSWORD, "unit_codes": ["W2"],
        }  # fmt: skip
        system.call("admin", "POST", "/users", body, expect=201)
        system.tokens["other_nurse"] = system.login("nurse.w2@example.com")

    # ---- raising and resolving --------------------------------------------------------------

    @keyword("${patient} Should Have A ${code} Alarm With ${priority} Priority")
    def should_get_an_alarm(self, patient: str, code: str, priority: str) -> None:
        """Waits for the alarm to exist with that priority. A medium alarm may become high, so it
        is the priority that is waited for."""

        def raised() -> tuple[bool, object]:
            found = _find(patient, code)
            seen = [(a["state"], a["priority"]) for a in found] or "no alarm yet"
            return any(a["priority"] == priority.upper() for a in found), seen

        words.wait_for(
            raised,
            state.limit("ALARM_TIMEOUT", 90),
            f"{patient} to get a {_code(code)} alarm with {priority.upper()} priority",
        )

    @keyword("${patient} Should Have Exactly ${count} ${code} Alarms")
    def should_have_alarms(self, patient: str, count: str, code: str) -> None:
        """One condition is one alarm, not one per reading (REQ-ALM-02)."""
        found = _find(patient, code)
        assert len(found) == int(count), (
            f"{patient} has {len(found)} {_code(code)} alarms, expected {count}: "
            f"{[(a['state'], a['priority']) for a in found]}"
        )

    @keyword("The Number Of ${code} Alarms Of ${patient}")
    def number_of_alarms(self, code: str, patient: str) -> int:
        """For a suite that must accept more than one outcome (F-36), with the reason beside it."""
        return len(_find(patient, code))

    @keyword("${patient} Should Have At Most ${count} ${code} Alarms")
    def should_have_at_most(self, patient: str, count: str, code: str) -> None:
        """For an alarm that depends on timing and is not a rule (F-19, F-36): it may be absent."""
        found = _find(patient, code)
        assert len(found) <= int(count), (
            f"{patient} has {len(found)} {_code(code)} alarms, at most {count} expected: "
            f"{[(a['state'], a['priority']) for a in found]}"
        )

    @keyword("The ${code} Alarm Of ${patient} Should Be ${condition}")
    def alarm_should_be(self, code: str, patient: str, condition: str) -> None:
        """ACTIVE, ACKNOWLEDGED or RESOLVED. Waits, as the readings decide when a condition
        clears."""
        wanted = condition.upper()
        assert wanted in ALARM_STATES, f"{condition} is not an alarm state: {ALARM_STATES}"
        words.wait_for(
            lambda: _seen_state(patient, code, wanted),
            state.limit("ALARM_TIMEOUT", 90),
            f"the {_code(code)} alarm of {patient} to be {wanted}",
        )

    @keyword("The ${code} Alarm Of ${patient} Should Have Cleared")
    def alarm_should_have_cleared(self, code: str, patient: str) -> None:
        """The readings are back in range. A high alarm stays ACTIVE until a person says they
        saw it (it latches, REQ-ALM-04); a medium one resolves by itself."""

        def cleared() -> tuple[bool, object]:
            alarm = _the_alarm(patient, code)
            return bool(alarm["condition_cleared"]), (alarm["state"], alarm["condition_cleared"])

        words.wait_for(
            cleared,
            state.limit("ALARM_TIMEOUT", 90),
            f"the condition of the {_code(code)} alarm of {patient} to clear",
        )

    @keyword("The ${code} Alarm Of ${patient} Is Noted")
    def alarm_is_noted(self, code: str, patient: str) -> None:
        """Remembers which alarm it is, so that later `Should Not Be New` can tell
        the same alarm from a new one raised for the same condition."""
        alarm = _the_alarm(patient, code)
        self._noted[(patient.lower(), _code(code))] = (alarm["id"], alarm["started_at"])

    @keyword("The ${code} Alarm Of ${patient} Should Not Be New")
    def alarm_is_the_noted_one(self, code: str, patient: str) -> None:
        """The alarm has the same identity and the same start as when it was noted: it was not
        lost and raised again."""
        noted = self._noted.get((patient.lower(), _code(code)))
        assert noted, f"No {_code(code)} alarm of {patient} was noted: say 'Is Noted' first"
        alarm = _the_alarm(patient, code)
        assert (alarm["id"], alarm["started_at"]) == noted, (
            f"The {_code(code)} alarm of {patient} is not the one noted before: "
            f"it was {noted}, it is {(alarm['id'], alarm['started_at'])}"
        )

    @keyword("The ${code} Alarm Of ${patient} Should Start With The Silence")
    def alarm_starts_with_the_silence(self, code: str, patient: str, late: str = "0.5") -> None:
        """It is dated 15 s after the last reading that came before it (REQ-ALM-05), not when
        someone looked. `late=` is how much later than that the dating may be (a monitor's last
        call is not a reading)."""
        started = _when(_the_alarm(patient, code)["started_at"])
        before = [t for t in _reading_times(patient) if t <= started]
        assert before, f"{patient} has no reading before the {_code(code)} alarm"
        silence = (started - max(before)).total_seconds()
        assert SILENCE_SECONDS - EARLY_SECONDS <= silence <= SILENCE_SECONDS + float(late), (
            f"The {_code(code)} alarm of {patient} starts {silence:.1f} s after her last reading, "
            f"not {SILENCE_SECONDS:g} s"
        )

    @keyword("The ${code} Alarm Of ${patient} Should End With The Return")
    def alarm_ends_with_the_return(self, code: str, patient: str, late: str = "0.5") -> None:
        """It ends 15 s after the first reading that came after the silence (REQ-ALM-05): 15 s
        of continuous data, not 15 s after anyone looked."""
        alarm = _the_alarm(patient, code)
        assert alarm["resolved_at"], f"The {_code(code)} alarm of {patient} has not ended"
        started, ended = _when(alarm["started_at"]), _when(alarm["resolved_at"])
        after = [t for t in _reading_times(patient) if t > started]
        assert after, f"{patient} has no reading after the {_code(code)} alarm started"
        wait = (ended - min(after)).total_seconds()
        assert SILENCE_SECONDS - EARLY_SECONDS <= wait <= SILENCE_SECONDS + float(late), (
            f"The {_code(code)} alarm of {patient} ended {wait:.1f} s after her readings came "
            f"back, not {SILENCE_SECONDS:g} s"
        )

    @keyword("Resolution Of The ${code} Alarm Of ${patient} Should Be ${resolution}")
    def resolution_should_be(self, code: str, patient: str, resolution: str) -> None:
        """Why it ended: ACKNOWLEDGED_AFTER_CLEAR, AUTO_RESOLVED, DATA_BACK, DISCHARGED or
        DEVICE_UNASSIGNED."""
        wanted = resolution.upper()
        assert wanted in RESOLUTIONS, f"{resolution} is not a resolution: {RESOLUTIONS}"
        alarm = _the_alarm(patient, code)
        assert alarm["resolution"] == wanted, (
            f"The {_code(code)} alarm of {patient} was resolved by {alarm['resolution']}, "
            f"expected {wanted} (it is {alarm['state']})"
        )

    @keyword("${patient} Should Have No Open Alarms")
    def should_have_no_open_alarms(self, patient: str) -> None:
        """Alarms of a closed session are never shown as current (REQ-ALM-08)."""
        bed = state.bed_of(patient)
        open_alarms = state.current().call("nurse", "GET", "/alarms").json()["items"]
        mine = [a["code"] for a in open_alarms if a["session_id"] == bed.session_id]
        assert not mine, f"{patient} still has open alarms: {mine}"

    # ---- who may acknowledge ----------------------------------------------------------------

    @keyword("${who} Acknowledges The ${code} Alarm Of ${patient}")
    def acknowledges(self, who: str, code: str, patient: str) -> None:
        """Nurses and physicians of the patient's unit may."""
        answer = self._acknowledge(who, patient, code)
        assert answer.status_code == 200, (
            f"{who} could not acknowledge the {_code(code)} alarm of {patient}: "
            f"{answer.status_code} {answer.text}"
        )

    @keyword("${who} Is Refused Acknowledging The ${code} Alarm Of ${patient}")
    def is_refused(self, who: str, code: str, patient: str) -> None:
        """Nobody logged in gets 401; everybody else who may not (another ward, a technician, an
        admin) gets 403. Nothing changes: the alarm is as it was."""
        before = _the_alarm(patient, code)
        answer = self._acknowledge(who, patient, code)
        expected = 401 if _person(who) == NOBODY else 403
        assert answer.status_code == expected, (
            f"{who} acknowledging the {_code(code)} alarm of {patient}: expected {expected}, "
            f"got {answer.status_code} {answer.text}"
        )
        assert _the_alarm(patient, code) == before, "A refused acknowledgement changed the alarm"

    @keyword("Acknowledging The ${code} Alarm Of ${patient} Again Should Be Refused")
    def again_should_be_refused(self, code: str, patient: str) -> None:
        """A second acknowledgement is 409 ALARM_NOT_ACTIVE, and the first stays the one on
        record."""
        before = _the_alarm(patient, code)
        answer = self._acknowledge("the nurse", patient, code)
        assert answer.status_code == 409, f"{answer.status_code} {answer.text}"
        assert answer.json()["code"] == "ALARM_NOT_ACTIVE", answer.text
        after = _the_alarm(patient, code)
        assert after["acknowledged_by"] == before["acknowledged_by"], "The first one was replaced"

    def _acknowledge(self, who: str, patient: str, code: str) -> httpx.Response:
        system = state.current()
        alarm = _the_alarm(patient, code)
        path = f"/alarms/{alarm['id']}/acknowledge"
        login = _person(who)
        if login == NOBODY:
            return httpx.post(f"{system.base_url}/api/v1{path}", timeout=10)
        return system.call(login, "POST", path, expect=None)

    @keyword("The ${code} Alarm Of ${patient} Was Acknowledged By ${who}")
    def acknowledged_by(self, code: str, patient: str, who: str) -> None:
        """The alarm and its history name the person who acknowledged it."""
        system = state.current()
        login = _person(who)
        person = system.call(login, "GET", "/auth/me").json()["user_id"]
        alarm = _the_alarm(patient, code)
        assert alarm["acknowledged_by"] == person, (
            f"The {_code(code)} alarm of {patient} was acknowledged by {alarm['acknowledged_by']}, "
            f"not by {who} ({person})"
        )
        history = system.call("nurse", "GET", f"/alarms/{alarm['id']}").json()["history"]
        by_person = [e for e in history if e["by_user"] is not None]
        assert [e["by_user"] for e in by_person] == [person], (
            f"The history names {[e['by_user'] for e in by_person]}, expected only {who}"
        )

    # ---- the history ------------------------------------------------------------------------

    @keyword("History Of The ${code} Alarm Of ${patient} Should Be Consistent")
    def history_should_be_consistent(self, code: str, patient: str) -> None:
        """The changes follow one another from the first (ACTIVE) to the alarm's state now; each
        step is an allowed one, has a time that does not go back and a reason, and only an
        acknowledgement by a person names a user."""
        alarm = _the_alarm(patient, code)
        system = state.current()
        shown = system.call("nurse", "GET", f"/alarms/{alarm['id']}").json()
        history = shown["history"]
        problems = history_problems(shown, history)
        assert not problems, "The history of the alarm is not consistent:\n" + "\n".join(problems)


def _seen_state(patient: str, code: str, wanted: str) -> tuple[bool, object]:
    alarm = _the_alarm(patient, code)
    return alarm["state"] == wanted, alarm["state"]


def history_problems(alarm: dict[str, Any], history: list[dict[str, Any]]) -> list[str]:
    """Why a history does not lead to the alarm's state; empty when it does."""
    if not history:
        return ["there is no history"]
    problems: list[str] = []
    previous: str | None = None
    last_time: datetime | None = None
    for number, event in enumerate(history, start=1):
        step = (event["from_state"], event["to_state"])
        if event["from_state"] != previous:
            problems.append(f"change {number} starts from {event['from_state']}, not {previous}")
        if step not in ALLOWED_STEPS:
            problems.append(f"change {number}: {step[0]} to {step[1]} is not allowed")
        at = _when(event["at"])
        if last_time is not None and at < last_time:
            problems.append(f"change {number} is dated before the one before it")
        if not event["reason"]:
            problems.append(f"change {number} has no reason")
        if event["by_user"] is not None and event["to_state"] not in ("ACKNOWLEDGED", "RESOLVED"):
            problems.append(f"change {number} names a person but is not an acknowledgement")
        previous, last_time = event["to_state"], at
    if previous != alarm["state"]:
        problems.append(f"the history ends {previous}, the alarm is {alarm['state']}")
    if history[-1]["priority"] != alarm["priority"]:
        problems.append(
            f"the history ends with {history[-1]['priority']}, the alarm has {alarm['priority']}"
        )
    if history[0]["at"] != alarm["started_at"]:
        problems.append(f"it starts at {history[0]['at']}, the alarm at {alarm['started_at']}")
    if alarm["state"] == "RESOLVED" and history[-1]["at"] != alarm["resolved_at"]:
        problems.append(f"it ends at {history[-1]['at']}, resolved at {alarm['resolved_at']}")
    acknowledging = [e for e in history if e["to_state"] == "ACKNOWLEDGED" and e["by_user"]]
    if alarm["acknowledged_at"] and not any(
        e["at"] == alarm["acknowledged_at"] and e["by_user"] == alarm["acknowledged_by"]
        for e in history
    ):
        problems.append("the acknowledgement time and person are not in the history")
    if alarm["acknowledged_at"] is None and acknowledging:
        problems.append("the history has an acknowledgement the alarm does not")
    return problems
