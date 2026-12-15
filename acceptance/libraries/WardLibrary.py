"""WardLibrary: what the staff of a ward do and see, in the words of the ward.

The keywords here are the nurse's: admit a patient with devices, discharge, look at the session,
the devices and the stored readings. Nothing in a keyword name is a URL or an HTTP verb.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from robot.api.deco import keyword, library

from acceptance.libraries import state, words
from tests.system.harness import wire


@library(scope="GLOBAL", auto_keywords=False)
class WardLibrary:
    @keyword("${patient} Is Admitted With ${sensors}")
    def is_admitted_with(self, patient: str, sensors: str) -> None:
        """A nurse admits the patient to a free bed, with a patient monitor and the sensors named,
        for example `Anna Is Admitted With A Pulse Oximeter And A Respiration Sensor`, or `With No
        Sensors` for a patient monitor alone. The devices
        are registered by a technician and assigned to the session, as on the ward."""
        number = state.next_number()
        kinds = words.sensor_kinds(sensors)
        serials = {words.serial_for(number, kind): kind for kind in kinds.values()}
        system = state.current()
        bed = system.equipped_bed(number, serials, given_name=patient)
        bed_id = system.call("nurse", "GET", f"/sessions/{bed.session_id}").json()["bed_id"]
        state.remember(patient, bed, bed_id)

    @keyword("The Nurse Discharges ${patient}")
    def the_nurse_discharges(self, patient: str) -> None:
        """Closes the session; its devices are unassigned and its open alarms resolved."""
        bed = state.bed_of(patient)
        answer = state.current().call("nurse", "POST", f"/sessions/{bed.session_id}/discharge")
        assert answer.json()["status"] == "CLOSED", answer.text

    @keyword("The Session Of ${patient} Should Be ${status}")
    def the_session_should_be(self, patient: str, status: str) -> None:
        """OPEN or CLOSED."""
        bed = state.bed_of(patient)
        got = state.current().call("nurse", "GET", f"/sessions/{bed.session_id}").json()["status"]
        assert got == status.upper(), (
            f"The session of {patient} is {got}, expected {status.upper()}"
        )

    @keyword("The Devices Of ${patient} Should Be ${status}")
    def the_devices_should_be(self, patient: str, status: str) -> None:
        """ASSIGNED while the session is open, AVAILABLE after the discharge. Every device of the
        patient (patient monitor and sensors) must have the status."""
        bed = state.bed_of(patient)
        listed = state.current().call("technician", "GET", "/devices?limit=100").json()["items"]
        got = {d["serial"]: d["status"] for d in listed if d["id"] in bed.device_ids.values()}
        assert set(got) == set(bed.device_ids), f"Devices of {patient} not listed: {got}"
        wrong = {serial: s for serial, s in got.items() if s != status.upper()}
        assert not wrong, f"The devices of {patient} should be {status.upper()}, but: {wrong}"

    @keyword("${patient} Should Have ${count} Stored Readings Of ${parameter}")
    def should_have_stored_readings(self, patient: str, count: str, parameter: str) -> None:
        """Waits for the monitor to forward them; the count must be exact, not at least."""
        bed = state.bed_of(patient)
        system = state.current()

        def exact() -> tuple[bool, object]:
            found = len(system.readings(bed, parameter.upper()))
            return found == int(count), found

        words.wait_for(
            exact,
            state.limit("STORED_TIMEOUT", 20),
            f"{count} stored readings of {parameter.upper()} for {patient}",
        )

    @keyword("No Reading Of ${patient} Should Be Lost")
    def no_reading_should_be_lost(self, patient: str) -> None:
        """Every sensor of the patient: its readings are stored once each and its numbers run
        from 1 to the last one with no gap."""
        bed = state.bed_of(patient)
        system = state.current()
        stored: dict[str, list[int]] = {}
        for parameter in ("PR", "SPO2", "RR"):
            for item in system.readings(bed, parameter):
                stored.setdefault(item["serial"], []).append(int(item["seq"]))
        for serial in bed.sensors:
            numbers = sorted(stored.get(serial, []))
            assert numbers, f"{serial} of {patient}: nothing stored"
            assert numbers == list(range(1, len(numbers) + 1)), (
                f"{serial} of {patient}: the stored numbers have a gap or a repeat: {numbers[:20]}"
            )

    @keyword("At Most ${count} Readings Of ${patient} Should Be Missing")
    def at_most_readings_missing(self, count: str, patient: str) -> None:
        """For a sensor that lost power: the readings it had not yet had answered may be gone,
        and no number is ever used twice (P-14). For every sensor of the patient, the numbers
        stored are all different and at most `count` of those up to the last are missing."""
        bed = state.bed_of(patient)
        system = state.current()
        stored: dict[str, list[int]] = {}
        for parameter in ("PR", "SPO2", "RR"):
            for item in system.readings(bed, parameter):
                stored.setdefault(item["serial"], []).append(int(item["seq"]))
        for serial in bed.sensors:
            numbers = stored.get(serial, [])
            assert numbers, f"{serial} of {patient}: nothing stored"
            assert len(numbers) == len(set(numbers)), f"{serial} of {patient}: a number twice"
            missing = max(numbers) - len(numbers)
            assert missing <= int(count), (
                f"{serial} of {patient}: {missing} numbers missing up to {max(numbers)}, "
                f"at most {count} allowed"
            )

    # ---- the beds, and who may be admitted --------------------------------------------------

    @keyword("The Bed Of ${patient} Should Be ${occupancy}")
    def the_bed_should_be(self, patient: str, occupancy: str) -> None:
        """FREE or OCCUPIED, as the nurse sees it when she looks for a bed in the unit."""
        wanted = occupancy.strip().upper()
        if wanted not in ("FREE", "OCCUPIED"):
            raise AssertionError(f"'{occupancy}': write FREE or OCCUPIED")
        bed_id = state.bed_id_of(patient)
        units = state.current().call("nurse", "GET", "/units").json()
        beds = {b["id"]: b for unit in units for b in unit["beds"]}
        got = "OCCUPIED" if beds[bed_id]["occupied"] else "FREE"
        label = beds[bed_id]["label"]
        assert got == wanted, f"The bed of {patient} ({label}) is {got}, not {wanted}"

    def _refused(self, body: dict[str, str], code: str, what: str) -> None:
        answer = state.current().call("nurse", "POST", "/sessions", body, expect=None)
        assert answer.status_code == 409, f"{what} should be refused, but: {answer.status_code}"
        got = answer.json()["code"]
        assert got == code, f"{what}: refused as {got}, not {code}"

    @keyword("Admitting ${patient} Again Should Be Refused")
    def admitting_again_should_be_refused(self, patient: str) -> None:
        """A patient has one open session at a time (REQ-SES-02), even if a free bed is offered."""
        system = state.current()
        session = system.call("nurse", "GET", f"/sessions/{state.bed_of(patient).session_id}")
        self._refused(
            {"patient_id": session.json()["patient"]["id"], "bed_id": system.free_bed()},
            "PATIENT_HAS_OPEN_SESSION",
            f"Admitting {patient} again",
        )

    @keyword("Another Patient Should Be Refused The Bed Of ${patient}")
    def admitting_to_an_occupied_bed_should_be_refused(self, patient: str) -> None:
        """One bed holds one session (REQ-SES-01)."""
        newcomer = state.current().call("nurse", "POST", "/patients", {
            "mrn": "TEST-9001", "given_name": "Newcomer", "family_name": "Patient 9001",
        }, 201).json()  # fmt: skip
        self._refused(
            {"patient_id": newcomer["id"], "bed_id": state.bed_id_of(patient)},
            "BED_OCCUPIED",
            f"Admitting another patient to the bed of {patient}",
        )

    # ---- the central view -------------------------------------------------------------------

    def _on_view(self, patient: str) -> dict[str, Any] | None:
        bed = state.bed_of(patient)
        sessions = state.current().call("nurse", "GET", "/overview").json()["sessions"]
        return next((s for s in sessions if s["session_id"] == bed.session_id), None)

    def _vital(self, patient: str, parameter: str) -> dict[str, Any]:
        session = self._on_view(patient)
        vitals: dict[str, dict[str, Any]] = {
            v["parameter"]: v for v in (session["vitals"] if session else [])
        }
        return vitals.get(parameter, {})

    @keyword("${patient} Should Be On The Central View")
    def should_be_on_the_central_view(self, patient: str) -> None:
        """The central view lists the open sessions of the nurse's unit (REQ-VIEW-01)."""
        assert self._on_view(patient) is not None, f"{patient} is not on the central view"

    @keyword("${patient} Should Not Be On The Central View")
    def should_not_be_on_the_central_view(self, patient: str) -> None:
        """A closed session is not shown as current (REQ-SES-03)."""
        assert self._on_view(patient) is None, f"{patient} is still on the central view"

    @keyword("The View Shows ${parameter} Of ${patient} Between ${low} And ${high}")
    def the_central_view_should_show(
        self, parameter: str, patient: str, low: str, high: str
    ) -> None:
        """Waits for a current value (not stale) of PR, SPO2 or RR, then checks its range."""
        wanted = parameter.upper()

        def current() -> tuple[bool, object]:
            shown = self._vital(patient, wanted)
            return shown.get("value") is not None and not shown.get("stale", True), shown

        what = f"a current {wanted} of {patient} on the central view"
        words.wait_for(current, state.limit("SHOWN_TIMEOUT", 15), what)
        value = float(self._vital(patient, wanted)["value"])
        assert float(low) <= value <= float(high), (
            f"{wanted} of {patient}: {value}, not {low}-{high}"
        )

    @keyword("Every Reading Of ${patient} Should Come From Her Sensors")
    def every_reading_should_come_from_her_own_sensors(self, patient: str) -> None:
        """Nothing in her session was measured by a device that is not hers (REQ-DEV-05)."""
        bed = state.bed_of(patient)
        system = state.current()
        senders = {
            item["serial"]
            for parameter in ("PR", "SPO2", "RR")
            for item in system.readings(bed, parameter)
        }
        assert senders, f"Nothing is stored for {patient}"
        others = sorted(senders - set(bed.sensors))
        assert not others, f"Readings of {patient} from sensors that are not hers: {others}"

    # ---- isolation: each patient has her own data, each ward its own patients ---------------

    @keyword("The ${extreme} ${parameter} Reading Of ${patient} Should Be ${comparison} ${limit}")
    def an_extreme_should_be(
        self, extreme: str, parameter: str, patient: str, comparison: str, limit: str
    ) -> None:
        """The highest or the lowest stored value of a parameter of the patient is above or below
        the limit: `The Highest PR Reading Of Ben Should Be Above 130`. Readings of another
        patient cannot pass for hers, because her session holds only hers."""
        assert extreme.lower() in ("highest", "lowest"), f"{extreme}: say Highest or Lowest"
        assert comparison.lower() in ("above", "below"), f"{comparison}: say Above or Below"
        values = [
            float(item["value"])
            for item in state.current().readings(state.bed_of(patient), parameter.upper())
        ]
        assert values, f"Nothing is stored of {parameter.upper()} for {patient}"
        value = max(values) if extreme.lower() == "highest" else min(values)
        ok = value > float(limit) if comparison.lower() == "above" else value < float(limit)
        assert ok, (
            f"The {extreme.lower()} {parameter.upper()} of {patient} is {value}, "
            f"not {comparison.lower()} {limit}"
        )

    @keyword("${patient} Takes Over The Devices Of ${other}")
    def takes_over_the_devices(self, patient: str, other: str) -> None:
        """The other patient has been discharged, and her devices are free again. A nurse admits
        the new patient to a free bed and a technician assigns the same devices to the new
        session: the same patient monitor and the same sensors, a different patient."""
        system = state.current()
        old = state.bed_of(other)
        listed = system.call("technician", "GET", "/devices?limit=100").json()["items"]
        busy = [d["serial"] for d in listed if d["id"] in old.device_ids.values()
                and d["status"] != "AVAILABLE"]  # fmt: skip
        assert not busy, f"The devices of {other} are not free yet (discharge her first): {busy}"
        number = state.next_number()
        created = system.call("nurse", "POST", "/patients", {
            "mrn": f"TEST-{number:04d}", "given_name": patient, "family_name": f"Patient {number}",
        }, 201).json()  # fmt: skip
        session = system.call("nurse", "POST", "/sessions", {
            "patient_id": created["id"], "bed_id": system.free_bed(),
        }, 201).json()  # fmt: skip
        for device_id in old.device_ids.values():
            system.call("technician", "POST", f"/sessions/{session['id']}/devices",
                        {"device_id": device_id}, 201)  # fmt: skip
        state.remember(patient, replace(old, session_id=session["id"]), session["bed_id"])

    @keyword("Every Reading Of ${patient} Should Be Measured During The Stay")
    def every_reading_should_be_from_the_stay(self, patient: str) -> None:
        """No reading dated before the admission or after the discharge is in the session: a
        reading belongs to the session its sensor was assigned to when it was measured, never to
        the next patient (REQ-MEA-06)."""
        bed = state.bed_of(patient)
        system = state.current()
        stay = system.call("nurse", "GET", f"/sessions/{bed.session_id}").json()
        start = datetime.fromisoformat(stay["admitted_at"])
        end = (
            datetime.fromisoformat(stay["discharged_at"]) if stay["discharged_at"] else None
        ) or datetime.now(UTC) + timedelta(seconds=5)
        outside = [
            (parameter, item["seq"], item["measured_at"])
            for parameter in ("PR", "SPO2", "RR")
            for item in system.readings(bed, parameter)
            if not start <= datetime.fromisoformat(item["measured_at"]) <= end
        ]
        assert not outside, (
            f"Readings of {patient} outside her stay ({stay['admitted_at']} to "
            f"{stay['discharged_at']}): {outside[:5]}"
        )

    @keyword("${who} Should Not See ${patient}")
    def should_not_see(self, who: str, patient: str) -> None:
        """Her session and her readings are refused (403) and she is in none of the lists."""
        login = words.person(who)
        assert login != words.NOBODY, "Nobody has no login to see with; say which person"
        system = state.current()
        bed = state.bed_of(patient)
        now = datetime.now(UTC)
        window = f"from={wire(now - timedelta(hours=1))}&to={wire(now + timedelta(minutes=1))}"
        for path in (
            f"/sessions/{bed.session_id}",
            f"/sessions/{bed.session_id}/measurements?parameter=PR&{window}",
            f"/sessions/{bed.session_id}/alarms?{window}",
        ):
            answer = system.call(login, "GET", path, expect=None)
            assert answer.status_code == 403, (
                f"{who} reading {path.split('?')[0]}: expected 403, got {answer.status_code}"
            )
        for path in ("/sessions", "/overview", "/alarms"):
            answer = system.call(login, "GET", path, expect=None)
            assert answer.status_code in (200, 403), f"{who} listing {path}: {answer.status_code}"
            assert bed.session_id not in answer.text, f"{who} sees {patient} in the list {path}"

    # ---- a device changes patient -----------------------------------------------------------

    @keyword("The ${kind} Of ${patient} Is Moved To ${other}")
    def a_sensor_is_moved(self, kind: str, patient: str, other: str) -> None:
        """A nurse takes a sensor out of one open session and assigns it to another, while both
        patients stay admitted: `The Pulse Oximeter Of Anna Is Moved To Ben`."""
        wanted = next(iter(words.sensor_kinds(kind).values()))
        system = state.current()
        old, new = state.bed_of(patient), state.bed_of(other)
        serial = next((s for s, k in old.sensors.items() if k == wanted), None)
        assert serial is not None, f"{patient} has no {kind.lower()} to move"
        device_id = old.device_ids[serial]
        system.call("nurse", "DELETE", f"/sessions/{old.session_id}/devices/{device_id}", None, 204)
        system.call(
            "nurse", "POST", f"/sessions/{new.session_id}/devices", {"device_id": device_id}, 201
        )
        state.replace_bed(
            patient,
            replace(
                old,
                sensors={s: k for s, k in old.sensors.items() if s != serial},
                device_ids={s: i for s, i in old.device_ids.items() if s != serial},
            ),
        )
        state.replace_bed(
            other,
            replace(
                new,
                sensors={**new.sensors, serial: wanted},
                device_ids={**new.device_ids, serial: device_id},
            ),
        )

    @keyword("The Central View Should Show No ${parameter} Of ${patient}")
    def the_view_shows_no_value(self, parameter: str, patient: str) -> None:
        """Never measured, or not current: what the view shows before a new patient's sensor has
        measured anything. A value of the patient before would be a stale reading (REQ-VIEW-01)."""
        vital = self._vital(patient, parameter.upper())
        assert vital.get("value") is None or vital.get("stale"), (
            f"The central view shows {vital.get('value')} for {parameter.upper()} of {patient}"
        )

    @keyword("The Central View Should Show No Alarm For ${patient}")
    def the_view_shows_no_alarm(self, patient: str) -> None:
        """No open alarm on the patient, nor beside any of her values."""
        session = self._on_view(patient)
        assert session is not None, f"{patient} is not on the central view"
        beside = [a for v in session["vitals"] for a in v.get("alarm_ids", [])]
        assert not session["open_alarms"] and not beside, (
            f"The central view shows alarms for {patient}: {session['open_alarms']} {beside}"
        )
