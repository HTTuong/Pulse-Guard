"""DeviceLibrary: the sensors. It runs the simulator the way a device would run.

`Start Sensor With Scenario desaturation For Anna` starts a real simulator process that measures
for the length of the scenario and sends its readings to Anna's patient monitor.
"""

import contextlib
import subprocess
from dataclasses import replace

from robot.api.deco import keyword, library

from acceptance.libraries import state, words

_HOLD_SECONDS = 12  # as long as the paired sensor of the same test measures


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

    # ---- pairing: only a sensor assigned to the patient is taken ----------------------------

    @keyword("The Sensor Of ${patient} Should Be Paired With Her Monitor")
    def the_sensor_should_be_paired(self, patient: str) -> None:
        """The monitor told the sensor it is paired (the simulator logs `paired`)."""
        process = state.sensor_of(patient, words.PULSE_OXIMETER)
        words.wait_for(
            lambda: (bool(process.logged("paired")), "no pairing yet"),
            state.limit("SHOWN_TIMEOUT", 15),
            f"the sensor of {patient} to be paired",
        )

    @keyword("An Unassigned Sensor Measures Next To ${patient}")
    def an_unassigned_sensor_measures(
        self, patient: str, scenario: str = "normal", seconds: int | str | None = None
    ) -> None:
        """A technician registers a pulse oximeter that is assigned to nobody, and it connects to
        the patient's monitor and measures, as a sensor from the next bed would."""
        bed = state.bed_of(patient)
        system = state.current()
        serial = f"SN-PO-9{len(bed.sensors):03d}"
        system.register(serial, words.PULSE_OXIMETER)
        stray = replace(bed, sensors={**bed.sensors, serial: words.PULSE_OXIMETER})
        process = system.sensor(stray, serial, scenario, words.seconds_for(scenario, seconds))
        process.start()
        state.remember_sensor(patient, words.UNASSIGNED, process)
        state.remember_unassigned(patient, serial)

    @keyword("The Unassigned Sensor Next To ${patient} Should Not Be Paired")
    def the_unassigned_sensor_should_not_be_paired(self, patient: str) -> None:
        """It reached the monitor (its HELLO was answered), the monitor told it NOT_PAIRED, and it
        was given the time a paired sensor needs for its readings without being paired. Such a
        sensor does not measure, so it never ends by itself: it is watched, not awaited."""
        process = state.sensor_of(patient, words.UNASSIGNED)
        words.wait_for(
            lambda: (bool(process.logged("hello_acked")), "the monitor has not answered yet"),
            state.limit("SHOWN_TIMEOUT", 15),
            f"the monitor of {patient} to answer the unassigned sensor",
        )
        with contextlib.suppress(subprocess.TimeoutExpired):  # still waiting for a PAIR: expected
            process.wait(timeout=_HOLD_SECONDS)
        assert process.logged("error_from_monitor", code="NOT_PAIRED"), (
            f"The monitor did not say NOT_PAIRED to it:\n{process.tail()}"
        )
        assert not process.logged("paired"), (
            f"The monitor paired an unassigned sensor:\n{process.tail()}"
        )

    @keyword("The Unassigned Sensor Next To ${patient} Should Be ${connection}")
    def the_unassigned_sensor_should_be_shown_as(self, patient: str, connection: str) -> None:
        """What the device list says of it: never reported (UNKNOWN), since nothing it sent was
        taken."""
        wanted = words.wanted_state(connection)
        serial = state.unassigned_serial(patient)
        system = state.current()
        words.wait_for(
            lambda: words.is_shown_as(system, serial, wanted),
            state.limit("SHOWN_TIMEOUT", 15),
            f"the unassigned sensor next to {patient} to be shown as {wanted}",
        )
