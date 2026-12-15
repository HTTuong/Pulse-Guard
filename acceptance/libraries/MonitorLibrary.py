"""MonitorLibrary: the patient monitor of a bed, a real process that sensors talk to."""

from robot.api.deco import keyword, library

from acceptance.libraries import state, words


@library(scope="GLOBAL", auto_keywords=False)
class MonitorLibrary:
    def _shown(self, patient: str, wanted: str) -> None:
        bed = state.bed_of(patient)
        wanted_state = words.wanted_state(wanted)
        system = state.current()
        words.wait_for(
            lambda: words.is_shown_as(system, bed.monitor, wanted_state),
            state.limit("SHOWN_TIMEOUT", 15),
            f"the patient monitor of {patient} to be shown as {wanted_state}",
        )

    @keyword("The Patient Monitor Of ${patient} Is Switched On")
    def is_switched_on(self, patient: str) -> None:
        """Starts the patient monitor and waits until the ward sees it CONNECTED."""
        state.current().monitor(state.bed_of(patient)).start()
        self._shown(patient, "CONNECTED")

    @keyword("The Patient Monitor Of ${patient} Should Be Shown As ${state}")
    def should_be_shown_as(self, patient: str, state: str) -> None:
        """CONNECTED, LOST or UNKNOWN, as the device list of the ward shows it."""
        self._shown(patient, state)

    @keyword("The Patient Monitor Of ${patient} Is Switched Off")
    def is_switched_off(self, patient: str) -> None:
        """Ends the process the way a service manager would (SIGTERM)."""
        state.current().monitor(state.bed_of(patient)).stop()

    @keyword("The Patient Monitor Of ${patient} Loses Power")
    def loses_power(self, patient: str) -> None:
        """Kills the process with no cleanup (SIGKILL)."""
        state.current().monitor(state.bed_of(patient)).kill()
