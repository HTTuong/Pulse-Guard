"""WardLibrary: what the staff of a ward do and see, in the words of the ward.

The keywords here are the nurse's: admit a patient with devices, discharge, look at the session,
the devices and the stored readings. Nothing in a keyword name is a URL or an HTTP verb.
"""

from robot.api.deco import keyword, library

from acceptance.libraries import state, words


@library(scope="GLOBAL", auto_keywords=False)
class WardLibrary:
    @keyword("${patient} Is Admitted With ${sensors}")
    def is_admitted_with(self, patient: str, sensors: str) -> None:
        """A nurse admits the patient to a free bed, with a patient monitor and the sensors named,
        for example `Anna Is Admitted With A Pulse Oximeter And A Respiration Sensor`. The devices
        are registered by a technician and assigned to the session, as on the ward."""
        number = state.next_number()
        kinds = words.sensor_kinds(sensors)
        serials = {words.serial_for(number, kind): kind for kind in kinds.values()}
        bed = state.current().equipped_bed(number, serials, given_name=patient)
        state.remember(patient, bed)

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
