"""The one running system the libraries share, and the names of its patients.

Robot makes one instance of each library, and a keyword of one library has to see what another
started (the sensor of a bed that the ward library admitted). They meet here. The system itself
is the `System` of the pytest system tests: how the processes are started and stopped is written
once, in tests/system/harness.py (ADR-003).

A test case names a patient ("Anna"); here the name is the key to her bed, her devices and her
processes, so no keyword needs a serial number or an id.
"""

from robot.libraries.BuiltIn import BuiltIn

from acceptance.libraries import words
from tests.system.harness import Bed, Process, System

_current: System | None = None
_beds: dict[str, Bed] = {}
_names: dict[str, str] = {}  # normalised name -> name as written
_sensors: dict[tuple[str, str], Process] = {}  # (patient, kind) -> the running simulator


def normalize(name: str) -> str:
    """Anna, anna and ' ANNA ' are one patient."""
    return " ".join(name.lower().split())


def current() -> System:
    if _current is None:
        raise AssertionError("PulseGuard is not running: the suite setup is 'Start PulseGuard'")
    return _current


def start(system: System) -> None:
    global _current  # noqa: PLW0603 - one system per Robot run, by design
    _current = system
    _beds.clear()
    _names.clear()
    _sensors.clear()


def stop() -> None:
    global _current  # noqa: PLW0603
    _current = None
    _beds.clear()
    _names.clear()
    _sensors.clear()


def remember(patient: str, bed: Bed) -> None:
    key = normalize(patient)
    if key in _names:
        raise AssertionError(f"{patient} is already in this test; a name is used once")
    _names[key] = patient
    _beds[key] = bed


def bed_of(patient: str) -> Bed:
    key = normalize(patient)
    if key not in _beds:
        known = ", ".join(sorted(_names.values())) or "nobody yet"
        raise AssertionError(f"There is no patient called {patient}. Admitted so far: {known}.")
    return _beds[key]


def patients() -> list[str]:
    return list(_names.values())


def next_number() -> int:
    """The number of the next bed set: 1, 2, 3... one patient monitor and one MRN each."""
    return len(_beds) + 1


def remember_sensor(patient: str, kind: str, process: Process) -> None:
    _sensors[(normalize(patient), kind)] = process


def sensor_of(patient: str, kind: str) -> Process:
    process = _sensors.get((normalize(patient), kind))
    if process is None:
        raise AssertionError(f"No {words.label(kind)} of {patient} was started in this test")
    return process


def limit(name: str, default: float) -> float:
    """A waiting limit of the environment (acceptance/variables/*.py), in seconds."""
    try:
        value = BuiltIn().get_variable_value("${" + name + "}")
    except Exception:  # noqa: BLE001 - not under Robot, as in the unit tests of the libraries
        value = None
    return float(value) if value is not None else default
