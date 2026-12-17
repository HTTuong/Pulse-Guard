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
_bed_ids: dict[str, str] = {}  # the bed of a patient: a closed session no longer says which
_unassigned: dict[str, str] = {}  # patient -> serial of the sensor registered for nobody
_names: dict[str, str] = {}  # normalised name -> name as written
_sensors: dict[tuple[str, str], Process] = {}  # (patient, kind) -> the running simulator
_numbered = 0  # the bed sets made in this suite: the database lives as long as the suite does
_running_before_test: set[str] = set()


def normalize(name: str) -> str:
    """Anna, anna and ' ANNA ' are one patient."""
    return " ".join(name.lower().split())


def current() -> System:
    if _current is None:
        raise AssertionError("PulseGuard is not running: the suite setup is 'Start PulseGuard'")
    return _current


def _forget_patients() -> None:
    _beds.clear()
    _bed_ids.clear()
    _names.clear()
    _sensors.clear()
    _unassigned.clear()


def start(system: System) -> None:
    global _current, _numbered  # noqa: PLW0603 - one system per Robot run, by design
    _current = system
    _numbered = 0
    _forget_patients()


def stop() -> None:
    global _current  # noqa: PLW0603
    _current = None
    _forget_patients()


def begin_test() -> None:
    """A test case starts: "Anna" is a new patient. The database is the suite's, so the numbers
    of serials, MRNs and monitors go on counting."""
    _forget_patients()
    _running_before_test.clear()
    if _current is not None:
        _running_before_test.update(_current.processes)


def end_test() -> None:
    """A test case ended: its simulators and monitors are stopped, so the next test starts from
    a quiet ward (the patients it left in their beds stay in the database)."""
    if _current is None:
        return
    for name, process in _current.processes.items():
        if name not in _running_before_test:
            process.kill()
    if _current.database_proxied:  # a test that failed with the database cut or silent
        database = _current.link("database")
        database.clear()
        database.restore()
    backend = _current.processes.get("backend")
    if backend is not None and not backend.alive:
        _current.start_backend()  # a test that killed it and failed before starting it again
    _forget_patients()


def remember(patient: str, bed: Bed, bed_id: str) -> None:
    key = normalize(patient)
    if key in _names:
        raise AssertionError(f"{patient} is already in this test; a name is used once")
    _names[key] = patient
    _beds[key] = bed
    _bed_ids[key] = bed_id


def bed_id_of(patient: str) -> str:
    bed_of(patient)  # says who is there, if the name is wrong
    return _bed_ids[normalize(patient)]


def replace_bed(patient: str, bed: Bed) -> None:
    """The patient's bed set changed (a sensor moved to or from it); the name stays."""
    key = normalize(patient)
    bed_of(patient)  # says who is known, if nobody is called that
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
    """The number of the next bed set: 1, 2, 3... one patient monitor and one MRN each. It never
    goes back inside a suite, as two tests must not register the same serial number."""
    global _numbered  # noqa: PLW0603
    _numbered += 1
    return _numbered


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


def remember_unassigned(patient: str, serial: str) -> None:
    _unassigned[normalize(patient)] = serial


def unassigned_serial(patient: str) -> str:
    serial = _unassigned.get(normalize(patient))
    if serial is None:
        raise AssertionError(f"No unassigned sensor was started next to {patient} in this test")
    return serial
