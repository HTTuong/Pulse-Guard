"""DeviceLibrary: the sensors. It runs the simulator the way a device would run.

`Start Sensor With Scenario desaturation For Anna` starts a real simulator process that measures
for the length of the scenario and sends its readings to Anna's patient monitor.
"""

from robot.api.deco import keyword, library

from acceptance.libraries import state, words


def _kind(patient: str, wanted: str) -> str:
    bed = state.bed_of(patient)
    if wanted not in bed.sensors.values():
        raise AssertionError(f"{patient} has no {words.label(wanted)}")
    return wanted


def _serial(patient: str, kind: str) -> str:
    bed = state.bed_of(patient)
    return next(serial for serial, k in bed.sensors.items() if k == _kind(patient, kind))


@library(scope="GLOBAL", auto_keywords=False)
class DeviceLibrary:
    def _start(self, patient: str, kind: str, scenario: str, seconds: int | str | None) -> None:
        bed = state.bed_of(patient)
        process = state.current().sensor(
            bed, _serial(patient, kind), scenario, words.seconds_for(scenario, seconds)
        )
        process.start()
        state.remember_sensor(patient, kind, process)

    @keyword("Start Sensor With Scenario ${scenario} For ${patient}")
    def start_sensor_with_scenario(
        self, scenario: str, patient: str, seconds: int | str | None = None
    ) -> None:
        """Starts the pulse oximeter of the patient with a scenario: normal, tachycardia,
        desaturation or sensor_off. It runs as long as the scenario needs, or `seconds=`."""
        self._start(patient, words.PULSE_OXIMETER, scenario, seconds)

    @keyword("Start The Respiration Sensor Of ${patient} With Scenario ${scenario}")
    def start_respiration_sensor(
        self, patient: str, scenario: str, seconds: int | str | None = None
    ) -> None:
        """The same for the respiration sensor."""
        self._start(patient, words.RESPIRATION, scenario, seconds)

    def _shown(self, patient: str, kind: str, wanted: str) -> None:
        state_wanted = words.wanted_state(wanted)
        serial = _serial(patient, kind)
        system = state.current()
        what = f"the {words.label(kind)} of {patient} to be shown as {state_wanted}"
        words.wait_for(
            lambda: (
                words.shown_as(system, serial) == state_wanted,
                words.shown_as(system, serial),
            ),
            state.limit("SHOWN_TIMEOUT", 15),
            what,
        )

    @keyword("The Sensor Of ${patient} Should Be Shown As ${state}")
    def the_sensor_should_be_shown_as(self, patient: str, state: str) -> None:
        """What the device list says of the pulse oximeter: CONNECTED, LOST or UNKNOWN (never
        reported). Waits up to SHOWN_TIMEOUT."""
        self._shown(patient, words.PULSE_OXIMETER, state)

    @keyword("The Respiration Sensor Of ${patient} Should Be Shown As ${state}")
    def the_respiration_sensor_should_be_shown_as(self, patient: str, state: str) -> None:
        """The same for the respiration sensor."""
        self._shown(patient, words.RESPIRATION, state)

    @keyword("The Sensor Of ${patient} Should Finish")
    def the_sensor_should_finish(self, patient: str) -> None:
        """Waits until the simulator of the pulse oximeter has ended by itself, with success."""
        process = state.sensor_of(patient, words.PULSE_OXIMETER)
        code = process.wait(timeout=state.limit("ALARM_TIMEOUT", 90) + 60)
        assert code == 0, f"The sensor of {patient} ended with code {code}:\n{process.tail()}"

    @keyword("The Sensor Of ${patient} Loses Power")
    def the_sensor_loses_power(self, patient: str) -> None:
        """Kills the pulse oximeter's process with no cleanup, as when a battery dies."""
        state.sensor_of(patient, words.PULSE_OXIMETER).kill()
