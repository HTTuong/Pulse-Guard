"""The Robot keyword libraries, tested without a process (lesson 17/01).

A fake system stands where the real one is: it records what a keyword asked of it and answers
what a test tells it to. What is tested is what the libraries own: which words mean which
devices, the checks and their messages, the waiting, and that the keywords read like a person
(no URL, no verb of HTTP) and do not clash. That the real system does the right thing is the
job of the suites in acceptance/suites.
"""

import re
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from robot.api import TestSuite as RobotSuite  # not `TestSuite`: pytest would collect it

from acceptance.libraries import state, words
from acceptance.libraries.AlarmLibrary import AlarmLibrary, _person, history_problems
from acceptance.libraries.DeviceLibrary import DeviceLibrary
from acceptance.libraries.FaultLibrary import FaultLibrary
from acceptance.libraries.MonitorLibrary import MonitorLibrary
from acceptance.libraries.WardLibrary import WardLibrary
from tests.system.harness import Bed

pytestmark = pytest.mark.meta
ROOT = Path(__file__).resolve().parents[2]
LIBRARIES = (WardLibrary, DeviceLibrary, MonitorLibrary, AlarmLibrary, FaultLibrary)


class FakeProcess:
    def __init__(self, name: str) -> None:
        self.name, self.started, self.killed, self.stopped, self.code = name, False, False, False, 0
        self.events: list[tuple[str, dict[str, Any]]] = []

    def start(self) -> "FakeProcess":
        self.started = True
        return self

    def kill(self) -> None:
        self.killed = True

    def stop(self) -> None:
        self.stopped = True

    def wait(self, timeout: float) -> int:
        return self.code

    def tail(self) -> str:
        return f"last words of {self.name}"

    def logged(self, event: str, **fields: Any) -> list[dict[str, Any]]:
        return [
            {"event": name, **have}
            for name, have in self.events
            if name == event and all(have.get(k) == v for k, v in fields.items())
        ]


@dataclass
class FakeAnswer:
    body: Any
    status_code: int = 200

    def json(self) -> Any:
        return self.body

    @property
    def text(self) -> str:
        return str(self.body)


@dataclass
class FakeSystem:
    """Answers `call` from `answers` (path -> body); `states` gives each device's connection."""

    answers: dict[str, Any] = field(default_factory=dict)
    states: dict[str, str] = field(default_factory=dict)
    stored: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    beds: list[Bed] = field(default_factory=list)
    started: list[tuple[str, str, str, int]] = field(default_factory=list)
    processes: dict[str, FakeProcess] = field(default_factory=dict)
    calls: list[tuple[str, str, str]] = field(default_factory=list)
    alarm_list: list[dict[str, Any]] = field(default_factory=list)
    statuses: dict[str, int] = field(default_factory=dict)  # path -> status of a call to it
    tokens: dict[str, str] = field(default_factory=dict)
    base_url: str = "http://127.0.0.1:1"
    database_proxied: bool = False

    def equipped_bed(self, number: int, sensors: dict[str, str], given_name: str = "Test") -> Bed:
        bed = Bed(f"session-{number}", f"SN-PM-{number:04d}", 9000 + number, "credential", sensors,
                  {s: f"id-{s}" for s in [f"SN-PM-{number:04d}", *sensors]})  # fmt: skip
        self.beds.append(bed)
        return bed

    def sensor(self, bed: Bed, serial: str, scenario: str, seconds: int, **_: Any) -> FakeProcess:
        self.started.append((bed.session_id, serial, scenario, seconds))
        return self.processes.setdefault(f"sensor-{serial}", FakeProcess(f"sensor-{serial}"))

    def register(self, serial: str, kind: str) -> dict[str, Any]:
        self.states.setdefault(serial, "AVAILABLE/UNKNOWN")
        return {"id": f"id-{serial}", "serial": serial, "credential": "credential"}

    def monitor(self, bed: Bed) -> FakeProcess:
        return self.processes.setdefault(f"monitor-{bed.monitor}", FakeProcess(bed.monitor))

    def alarms(self, bed: Bed) -> list[dict[str, Any]]:
        return self.alarm_list

    def free_bed(self) -> str:
        return "bed-free"

    def call(self, who: str, method: str, path: str, body: Any = None, expect: Any = 200) -> Any:
        self.calls.append((who, method, path))
        if path.split("?")[0] in self.statuses:
            return FakeAnswer({"code": "ALARM_NOT_ACTIVE"}, self.statuses[path.split("?")[0]])
        if method == "POST" and path == "/patients":
            return FakeAnswer({"id": "patient-new"})
        if method == "POST" and path == "/sessions":
            return FakeAnswer({"id": "session-new", "bed_id": "bed-new"})
        if path.endswith("/acknowledge"):
            return FakeAnswer({})
        if path == "/auth/me":
            return FakeAnswer({"user_id": f"id-of-{who}"})
        if path.startswith("/devices"):
            return FakeAnswer({"items": [
                {"id": f"id-{s}", "serial": s, "status": st.split("/")[0],
                 "connection": {"state": st.split("/")[-1]}} for s, st in self.states.items()
            ]})  # fmt: skip
        if path.startswith("/sessions/") and path not in self.answers:
            number = path.rsplit("-", 1)[-1]
            return FakeAnswer({"status": "OPEN", "bed_id": f"bed-{number}", "patient": {"id": "p"}})
        return FakeAnswer(self.answers[path])

    def readings(self, bed: Bed, parameter: str, minutes: int = 15) -> list[dict[str, Any]]:
        return self.stored.get(parameter, [])


@pytest.fixture
def system(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeSystem]:
    fake = FakeSystem()
    state.start(fake)  # type: ignore[arg-type]
    monkeypatch.setattr(state, "limit", lambda name, default: 0.3)  # no test waits for long
    yield fake
    state.stop()


# ---- which words mean which devices --------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "kinds"),
    [
        ("A Pulse Oximeter", {"pulse oximeter": "PULSE_OXIMETER"}),
        ("a respiration sensor", {"respiration sensor": "RESPIRATION"}),
        ("A Pulse Oximeter And A Respiration Sensor", {"pulse oximeter": "PULSE_OXIMETER",
                                                        "respiration sensor": "RESPIRATION"}),
    ],
)  # fmt: skip
def test_the_words_for_sensors_mean_their_device_kinds(said: str, kinds: dict[str, str]) -> None:
    assert words.sensor_kinds(said) == kinds


def test_admitting_a_patient_with_no_sensor_named_says_what_to_write() -> None:
    with pytest.raises(AssertionError, match="say which sensors"):
        words.sensor_kinds("a thermometer")


def test_a_patient_is_admitted_with_a_monitor_and_the_sensors_named_and_found_again_by_name(
    system: FakeSystem,
) -> None:
    ward = WardLibrary()
    ward.is_admitted_with("Anna", "A Pulse Oximeter And A Respiration Sensor")
    ward.is_admitted_with("Ben", "A Pulse Oximeter")
    first, second = system.beds
    assert first.sensors == {"SN-PO-0001": "PULSE_OXIMETER", "SN-RR-0001": "RESPIRATION"}
    assert second.sensors == {"SN-PO-0002": "PULSE_OXIMETER"}  # the next number, its own devices
    assert state.bed_of("anna") is first and state.bed_of("Ben") is second  # case is not a name


def test_a_name_is_used_once_and_an_unknown_name_lists_who_is_there(system: FakeSystem) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    with pytest.raises(AssertionError, match="already in this test"):
        WardLibrary().is_admitted_with("ANNA", "A Pulse Oximeter")
    with pytest.raises(AssertionError, match=r"no patient called Cleo\. Admitted so far: Anna"):
        state.bed_of("Cleo")


def test_a_new_test_makes_a_name_free_again_but_the_numbers_of_the_suite_go_on(
    system: FakeSystem,
) -> None:
    """The database lives as long as the suite: two tests may not register one serial number."""
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    state.end_test()
    state.begin_test()
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")  # the same name, a new patient
    first, second = system.beds
    assert first.sensors == {"SN-PO-0001": "PULSE_OXIMETER"}
    assert second.sensors == {"SN-PO-0002": "PULSE_OXIMETER"}
    assert state.bed_of("Anna") is second  # and only the new one is known


def test_the_end_of_a_test_stops_what_the_test_started_and_nothing_older(
    system: FakeSystem,
) -> None:
    older = system.processes["monitor-SN-PM-0000"] = FakeProcess("older")
    state.begin_test()
    newer = system.processes["sensor-SN-PO-0001"] = FakeProcess("newer")
    state.end_test()
    assert newer.killed and not older.killed


def test_the_end_of_a_test_without_a_system_does_nothing() -> None:
    state.stop()
    state.end_test()  # a listener must not fail a run that never started


def _stray_sensor(system: FakeSystem, events: list[tuple[str, dict[str, Any]]]) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    DeviceLibrary().an_unassigned_sensor_measures("Anna")
    process = next(p for name, p in system.processes.items() if "9" in name.split("-")[-1])
    process.events = events
    process.code = 0


@pytest.fixture
def quick_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    from acceptance.libraries import DeviceLibrary as device_module

    monkeypatch.setattr(device_module, "_HOLD_SECONDS", 0.01)


def test_an_unassigned_sensor_passes_when_the_monitor_said_not_paired_and_never_paired_it(
    system: FakeSystem, quick_hold: None
) -> None:
    _stray_sensor(system, [("hello_acked", {}), ("error_from_monitor", {"code": "NOT_PAIRED"})])
    DeviceLibrary().the_unassigned_sensor_should_not_be_paired("Anna")


@pytest.mark.parametrize(
    ("events", "complaint"),
    [
        ([], "answer the unassigned sensor"),
        ([("hello_acked", {})], "did not say NOT_PAIRED"),
        (
            [("hello_acked", {}), ("error_from_monitor", {"code": "NOT_PAIRED"}), ("paired", {})],
            "paired an unassigned sensor",
        ),
    ],
)
def test_an_unassigned_sensor_fails_for_each_way_it_can_go_wrong(
    system: FakeSystem,
    quick_hold: None,
    events: list[tuple[str, dict[str, Any]]],
    complaint: str,
) -> None:
    _stray_sensor(system, events)
    with pytest.raises(AssertionError, match=complaint):
        DeviceLibrary().the_unassigned_sensor_should_not_be_paired("Anna")


def test_a_keyword_before_the_suite_setup_says_what_is_missing() -> None:
    state.stop()
    with pytest.raises(AssertionError, match="Start PulseGuard"):
        state.current()


# ---- sensors -------------------------------------------------------------------------------


def test_a_sensor_starts_for_the_length_of_its_scenario_or_the_one_asked(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter And A Respiration Sensor")
    device = DeviceLibrary()
    device.start_sensor_with_scenario("desaturation", "Anna")
    device.start_sensor_with_scenario("normal", "Anna", seconds="12")  # a string, as from a .robot
    device.start_respiration_sensor("Anna", "tachycardia")
    assert system.started == [
        ("session-1", "SN-PO-0001", "desaturation", 70),
        ("session-1", "SN-PO-0001", "normal", 12),
        ("session-1", "SN-RR-0001", "tachycardia", 70),
    ]
    assert all(p.started for p in system.processes.values())


def test_an_unknown_scenario_and_a_sensor_the_patient_does_not_have_are_said_plainly(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    with pytest.raises(AssertionError, match="no scenario called panic. Known: desaturation"):
        DeviceLibrary().start_sensor_with_scenario("panic", "Anna")
    with pytest.raises(AssertionError, match="Anna has no respiration"):
        DeviceLibrary().start_respiration_sensor("Anna", "normal")
    with pytest.raises(AssertionError, match="No pulse oximeter of Anna was started"):
        DeviceLibrary().the_sensor_loses_power("Anna")


def test_a_sensor_that_loses_power_is_killed_not_stopped(system: FakeSystem) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    DeviceLibrary().start_sensor_with_scenario("normal", "Anna")
    DeviceLibrary().the_sensor_loses_power("Anna")
    process = system.processes["sensor-SN-PO-0001"]
    assert process.killed and not process.stopped


def test_a_sensor_that_ends_with_an_error_fails_with_what_it_said(system: FakeSystem) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    DeviceLibrary().start_sensor_with_scenario("normal", "Anna")
    system.processes["sensor-SN-PO-0001"].code = 3
    with pytest.raises(AssertionError, match="ended with code 3:\nlast words of sensor-SN-PO-0001"):
        DeviceLibrary().the_sensor_should_finish("Anna")


# ---- what the ward shows, and waiting for it -----------------------------------------------


def test_a_connection_state_is_checked_by_waiting_and_a_wrong_one_names_what_was_wanted(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.states = {"SN-PO-0001": "ASSIGNED/CONNECTED", "SN-PM-0001": "ASSIGNED/UNKNOWN"}
    DeviceLibrary().the_sensor_should_be_shown_as("Anna", "connected")  # any case
    with pytest.raises(
        AssertionError,
        match="Waited 0.3 s for the pulse oximeter of Anna .* LOST, but found CONNECTED",
    ):
        DeviceLibrary().the_sensor_should_be_shown_as("Anna", "LOST")
    with pytest.raises(AssertionError, match="patient monitor of Anna to be shown as CONNECTED"):
        MonitorLibrary().should_be_shown_as("Anna", "CONNECTED")
    with pytest.raises(AssertionError, match="'ONLINE' is not a connection state"):
        MonitorLibrary().should_be_shown_as("Anna", "ONLINE")


def test_switching_a_monitor_on_waits_until_it_is_seen_and_off_and_power_loss_differ(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.states = {"SN-PM-0001": "ASSIGNED/UNKNOWN"}
    with pytest.raises(AssertionError, match="to be shown as CONNECTED"):
        MonitorLibrary().is_switched_on("Anna")  # started, but the ward never saw it
    system.states = {"SN-PM-0001": "ASSIGNED/CONNECTED"}
    MonitorLibrary().is_switched_on("Anna")
    MonitorLibrary().is_switched_off("Anna")
    process = system.processes["monitor-SN-PM-0001"]
    assert process.started and process.stopped and not process.killed
    MonitorLibrary().loses_power("Anna")
    assert process.killed


def test_devices_of_a_patient_must_all_have_the_status_and_the_wrong_ones_are_named(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.states = {"SN-PM-0001": "AVAILABLE/UNKNOWN", "SN-PO-0001": "ASSIGNED/UNKNOWN"}
    with pytest.raises(
        AssertionError, match=r"should be AVAILABLE, but: \{'SN-PO-0001': 'ASSIGNED'"
    ):
        WardLibrary().the_devices_should_be("Anna", "available")
    system.states = {"SN-PM-0001": "AVAILABLE/UNKNOWN"}
    with pytest.raises(AssertionError, match="Devices of Anna not listed"):
        WardLibrary().the_devices_should_be("Anna", "AVAILABLE")


def test_a_session_status_is_compared_in_any_case(system: FakeSystem) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.answers["/sessions/session-1"] = {"status": "CLOSED"}
    WardLibrary().the_session_should_be("Anna", "closed")
    with pytest.raises(AssertionError, match="The session of Anna is CLOSED, expected OPEN"):
        WardLibrary().the_session_should_be("Anna", "OPEN")


def numbers(*seqs: int, serial: str = "SN-PO-0001") -> list[dict[str, Any]]:
    return [{"serial": serial, "seq": n} for n in seqs]


def test_no_reading_lost_accepts_a_run_from_one_and_names_a_gap_a_repeat_and_nothing(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    ward = WardLibrary()
    system.stored = {"PR": numbers(1, 3, 5), "SPO2": numbers(2, 4, 6)}  # PR odd, SPO2 even
    ward.no_reading_should_be_lost("Anna")
    system.stored = {"PR": numbers(1, 3), "SPO2": numbers(2, 4, 6)}
    with pytest.raises(AssertionError, match=r"SN-PO-0001 of Anna: .*gap or a repeat: \[1, 2, 3"):
        ward.no_reading_should_be_lost("Anna")
    system.stored = {"PR": numbers(1, 3, 3), "SPO2": numbers(2, 4, 6)}
    with pytest.raises(AssertionError, match="gap or a repeat"):
        ward.no_reading_should_be_lost("Anna")
    system.stored = {}
    with pytest.raises(AssertionError, match="SN-PO-0001 of Anna: nothing stored"):
        ward.no_reading_should_be_lost("Anna")


def test_the_count_of_stored_readings_must_be_exact_and_the_failure_says_what_was_found(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.stored = {"PR": numbers(1, 3, 5)}
    WardLibrary().should_have_stored_readings("Anna", "3", "pr")
    with pytest.raises(
        AssertionError, match="Waited 0.3 s for 2 stored readings of PR for Anna, but found 3"
    ):
        WardLibrary().should_have_stored_readings("Anna", "2", "PR")


# ---- the keywords read like a person --------------------------------------------------------


def keyword_names() -> list[tuple[str, str]]:
    found = []
    for library in LIBRARIES:
        for name in dir(library):
            method = getattr(library, name)
            if hasattr(method, "robot_name"):
                found.append((library.__name__, method.robot_name))
    return found


def test_every_library_has_keywords_and_every_keyword_says_in_its_documentation_what_it_does() -> (
    None
):
    assert {lib for lib, _ in keyword_names()} == {
        "WardLibrary",
        "DeviceLibrary",
        "MonitorLibrary",
        "AlarmLibrary",
        "FaultLibrary",
    }
    for library in LIBRARIES:
        for name in dir(library):
            method = getattr(library, name)
            if hasattr(method, "robot_name"):
                assert (method.__doc__ or "").strip(), f"{library.__name__}.{name}: no docstring"


def test_no_keyword_name_talks_http_or_shows_an_id_or_a_url() -> None:
    forbidden = re.compile(
        r"\b(post|get|put|delete|patch|http|json|uuid|api|endpoint)\b|[/_]", re.I
    )
    for library, name in keyword_names():
        assert not forbidden.search(name), f"{library}: '{name}' is written for a machine"


def test_every_keyword_is_a_sentence_of_two_to_ten_words() -> None:
    for library, name in keyword_names():
        count = len(re.sub(r"\$\{\w+\}", "x", name).split())
        assert 2 <= count <= 10, f"{library}: '{name}' has {count} words"


def test_no_text_is_taken_by_two_keywords() -> None:
    """With embedded arguments two names can match the same line; Robot then stops with an
    error at run time. Each keyword is filled with sample words and tried against all the others."""
    names = [name for _, name in keyword_names()]
    patterns = {
        name: re.compile(
            "(.+?)".join(re.escape(piece) for piece in re.split(r"\$\{\w+\}", name)), re.I
        )
        for name in names
    }
    for name in names:
        sample = re.sub(r"\$\{\w+\}", "Anna", name)
        takers = [n for n, pattern in patterns.items() if pattern.fullmatch(sample)]
        assert takers == [name], f"'{sample}' is taken by {takers}"


def used_in_a_suite(name: str, text: str) -> bool:
    """Is there a line of the suite that says this keyword, with anything for each ${argument}?"""
    pieces = [re.escape(piece) for piece in re.split(r"\$\{\w+\}", name)]
    line = r"^\s+(?:\$\{\w+\}\s*=\s+)?" + ".+".join(pieces) + r"(\s|$)"
    return re.search(line, text, re.M | re.I) is not None


def test_the_keywords_no_suite_uses_yet_are_listed_and_the_list_only_gets_shorter() -> None:
    suites = (ROOT / "acceptance" / "suites").glob("*.robot")
    texts = [p.read_text("utf-8") for p in suites]
    every = {name for _, name in keyword_names()}
    used = {name for name in every if any(used_in_a_suite(name, t) for t in texts)}
    assert every - used <= NOT_USED_YET, sorted(every - used - NOT_USED_YET)
    assert not (NOT_USED_YET & used), f"now used, take off the list: {sorted(NOT_USED_YET & used)}"


# Written in 17/01 for the suites of 18/01 to 20/01. Each lesson takes its keywords off this list.
NOT_USED_YET: set[str] = {
    "The Respiration Sensor Of ${patient} Should Be Shown As ${state}",
    "The Patient Monitor Of ${patient} Is Switched Off",
}


def test_a_suite_with_every_keyword_resolves_in_a_dry_run() -> None:
    """The names above are the ones a .robot file would write: build such a suite in memory."""
    suite = RobotSuite("All keywords")
    suite.resource.imports.library("acceptance.libraries.WardLibrary")
    suite.resource.imports.library("acceptance.libraries.DeviceLibrary")
    suite.resource.imports.library("acceptance.libraries.MonitorLibrary")
    suite.resource.imports.library("acceptance.libraries.AlarmLibrary")
    suite.resource.imports.library("acceptance.libraries.FaultLibrary")
    case = suite.tests.create("Every keyword")
    for _, name in keyword_names():
        case.body.create_keyword(name=re.sub(r"\$\{\w+\}", "Anna", name))
    result = suite.run(dryrun=True, output=None, log=None, report=None, stdout=None, stderr=None)
    assert result.return_code == 0, result.suite.tests[0].message


def test_a_state_that_comes_later_is_waited_for_and_found(
    system: FakeSystem, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Waiting is on the state, not a fixed pause: the sensor is LOST at once or after a while,
    and the keyword returns when it is, not when the limit is up."""
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.states = {"SN-PO-0001": "ASSIGNED/CONNECTED"}
    monkeypatch.setattr(state, "limit", lambda name, default: 5.0)
    timer = threading.Timer(0.5, lambda: system.states.update({"SN-PO-0001": "ASSIGNED/LOST"}))
    timer.start()
    started = time.monotonic()
    DeviceLibrary().the_sensor_should_be_shown_as("Anna", "LOST")
    timer.join()
    assert 0.4 <= time.monotonic() - started < 2.5


def test_each_sensor_is_shown_by_its_own_serial_not_by_the_other_ones(system: FakeSystem) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter And A Respiration Sensor")
    system.states = {"SN-PO-0001": "ASSIGNED/CONNECTED", "SN-RR-0001": "ASSIGNED/LOST"}
    DeviceLibrary().the_sensor_should_be_shown_as("Anna", "CONNECTED")
    DeviceLibrary().the_respiration_sensor_should_be_shown_as("Anna", "LOST")
    with pytest.raises(AssertionError, match="respiration sensor of Anna .* CONNECTED"):
        DeviceLibrary().the_respiration_sensor_should_be_shown_as("Anna", "CONNECTED")


def test_the_keyword_document_is_the_one_the_libraries_give() -> None:
    from tests.acceptance_libraries.keyworddoc import DOC, render

    assert DOC.read_text("utf-8") == render(), (
        "update it: python -m tests.acceptance_libraries.keyworddoc --write"
    )


# ---- the alarm keywords --------------------------------------------------------------------


def _alarm(**changes: Any) -> dict[str, Any]:
    alarm: dict[str, Any] = {
        "id": "alarm-1", "code": "SPO2_LOW", "state": "ACTIVE", "priority": "HIGH",
        "condition_cleared": False, "started_at": "2026-12-15T10:00:00Z",
        "acknowledged_at": None, "acknowledged_by": None, "resolved_at": None,
        "resolution": None,
    }  # fmt: skip
    return {**alarm, **changes}


def _step(at: str, before: str | None, after: str, user: str | None = None, **more: Any) -> Any:
    event = {"at": at, "from_state": before, "to_state": after, "priority": "HIGH",
             "by_user": user, "reason": "why"}  # fmt: skip
    return {**event, **more}


GOOD_ALARM = _alarm(
    state="RESOLVED", acknowledged_at="2026-12-15T10:02:00Z", acknowledged_by="nurse-id",
    resolved_at="2026-12-15T10:02:00Z", resolution="ACKNOWLEDGED_AFTER_CLEAR",
)  # fmt: skip
GOOD_HISTORY = [
    _step("2026-12-15T10:00:00Z", None, "ACTIVE"),
    _step("2026-12-15T10:02:00Z", "ACTIVE", "RESOLVED", "nurse-id"),
]


def test_a_history_that_leads_to_the_state_of_the_alarm_has_no_problem() -> None:
    assert history_problems(GOOD_ALARM, GOOD_HISTORY) == []


@pytest.mark.parametrize(
    ("alarm_changes", "history", "complaint"),
    [
        ({}, [], "no history"),
        (
            {},
            [GOOD_HISTORY[0], _step("2026-12-15T10:01:00Z", "ACKNOWLEDGED", "RESOLVED")],
            "starts from ACKNOWLEDGED, not ACTIVE",
        ),
        (
            {},
            [_step("2026-12-15T10:00:00Z", None, "RESOLVED")],
            "None to RESOLVED is not allowed",
        ),
        (
            {},
            [GOOD_HISTORY[0], _step("2026-12-15T09:00:00Z", "ACTIVE", "RESOLVED", "nurse-id")],
            "dated before",
        ),
        (
            {},
            [GOOD_HISTORY[0], _step("2026-12-15T10:02:00Z", "ACTIVE", "RESOLVED", "nurse-id",
                                    reason="")],
            "has no reason",
        ),
        (
            {},
            [GOOD_HISTORY[0], _step("2026-12-15T10:01:00Z", "ACTIVE", "ACTIVE", "someone"),
             GOOD_HISTORY[1]],
            "names a person but is not an acknowledgement",
        ),
        ({"state": "ACKNOWLEDGED"}, GOOD_HISTORY, "history ends RESOLVED, the alarm is"),
        ({"priority": "MEDIUM"}, GOOD_HISTORY, "history ends with HIGH, the alarm has MEDIUM"),
        ({"started_at": "2026-12-15T09:59:00Z"}, GOOD_HISTORY, "it starts at"),
        ({"resolved_at": "2026-12-15T10:03:00Z"}, GOOD_HISTORY, "resolved at"),
        ({"acknowledged_by": "somebody-else"}, GOOD_HISTORY, "not in the history"),
        ({"acknowledged_at": None, "acknowledged_by": None},
         [GOOD_HISTORY[0], _step("2026-12-15T10:01:00Z", "ACTIVE", "ACKNOWLEDGED", "nurse-id"),
          _step("2026-12-15T10:02:00Z", "ACKNOWLEDGED", "RESOLVED")],
         "an acknowledgement the alarm does not"),
    ],
)  # fmt: skip
def test_a_history_is_not_consistent_in_each_way_it_can_go_wrong(
    alarm_changes: dict[str, Any], history: list[dict[str, Any]], complaint: str
) -> None:
    problems = history_problems({**GOOD_ALARM, **alarm_changes}, history)
    assert any(complaint in problem for problem in problems), problems


def test_a_person_of_the_ward_is_found_by_the_words_a_nurse_would_use() -> None:
    assert _person("The Nurse") == "nurse"
    assert _person("the nurse of ANOTHER ward") == "other_nurse"
    assert _person("Nobody") == "nobody"
    with pytest.raises(AssertionError, match=r"nobody called The Janitor\. Known: the nurse"):
        _person("The Janitor")


def test_one_condition_is_one_alarm_and_the_message_says_what_was_found(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.alarm_list = [_alarm(), _alarm(id="alarm-2", state="RESOLVED")]
    AlarmLibrary().should_have_alarms("Anna", "2", "spo2_low")  # case does not matter
    with pytest.raises(AssertionError, match=r"has 2 SPO2_LOW alarms, expected 1"):
        AlarmLibrary().should_have_alarms("Anna", "1", "SPO2_LOW")
    with pytest.raises(AssertionError, match="has 2 SPO2_LOW alarms, expected one"):
        AlarmLibrary().alarm_should_have_cleared("SPO2_LOW", "Anna")


def test_the_alarm_of_a_patient_is_waited_for_and_a_wrong_state_names_the_one_seen(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.alarm_list = [_alarm()]
    AlarmLibrary().alarm_should_be("SPO2_LOW", "Anna", "active")
    with pytest.raises(AssertionError, match="to be RESOLVED, but found ACTIVE"):
        AlarmLibrary().alarm_should_be("SPO2_LOW", "Anna", "RESOLVED")
    with pytest.raises(AssertionError, match="is not an alarm state"):
        AlarmLibrary().alarm_should_be("SPO2_LOW", "Anna", "SLEEPING")


def test_a_refused_acknowledgement_must_be_403_or_for_nobody_401(
    system: FakeSystem, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "httpx.post",
        lambda url, **_: FakeAnswer({}, system.statuses["/alarms/alarm-1/acknowledge"]),
    )
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.alarm_list = [_alarm()]
    system.statuses["/alarms/alarm-1/acknowledge"] = 403
    AlarmLibrary().is_refused("The Technician", "SPO2_LOW", "Anna")
    with pytest.raises(AssertionError, match="expected 401, got 403"):
        AlarmLibrary().is_refused("Nobody", "SPO2_LOW", "Anna")
    system.statuses["/alarms/alarm-1/acknowledge"] = 200
    with pytest.raises(AssertionError, match="expected 403, got 200"):
        AlarmLibrary().is_refused("The Admin", "SPO2_LOW", "Anna")


def test_an_acknowledgement_that_is_refused_is_reported_with_the_answer(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.alarm_list = [_alarm()]
    AlarmLibrary().acknowledges("The Nurse", "SPO2_LOW", "Anna")
    system.statuses["/alarms/alarm-1/acknowledge"] = 403
    with pytest.raises(AssertionError, match="could not acknowledge the SPO2_LOW alarm of Anna"):
        AlarmLibrary().acknowledges("The Physician", "SPO2_LOW", "Anna")


def test_the_person_who_acknowledged_is_named_in_the_alarm_and_alone_in_its_history(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    mine = _alarm(state="ACKNOWLEDGED", acknowledged_by="id-of-nurse")
    system.alarm_list = [mine]
    system.answers["/alarms/alarm-1"] = {"history": [_step("t", None, "ACTIVE", "id-of-nurse")]}
    AlarmLibrary().acknowledged_by("SPO2_LOW", "Anna", "The Nurse")
    with pytest.raises(
        AssertionError, match="was acknowledged by id-of-nurse, not by The Physician"
    ):
        AlarmLibrary().acknowledged_by("SPO2_LOW", "Anna", "The Physician")
    system.answers["/alarms/alarm-1"] = {"history": [_step("t", None, "ACTIVE", "someone-else")]}
    with pytest.raises(AssertionError, match="The history names"):
        AlarmLibrary().acknowledged_by("SPO2_LOW", "Anna", "The Nurse")


# ---- isolation -----------------------------------------------------------------------------


def _readings(*values: float, at: str = "2026-12-15T10:00:30Z") -> list[dict[str, Any]]:
    return [
        {"value": v, "serial": "SN-PO-0001", "seq": i, "measured_at": at}
        for i, v in enumerate(values, 1)
    ]


@pytest.mark.parametrize(
    ("extreme", "comparison", "limit", "fine"),
    [
        ("Highest", "Above", "130", True), ("Highest", "Above", "141", False),
        ("Highest", "Below", "141", True), ("Highest", "Below", "140", False),
        ("Lowest", "Below", "92", True), ("Lowest", "Below", "88", False),
        ("Lowest", "Above", "87", True), ("Lowest", "Above", "88", False),
    ],
)  # fmt: skip
def test_the_highest_and_lowest_value_are_compared_strictly_to_the_limit(
    system: FakeSystem, extreme: str, comparison: str, limit: str, fine: bool
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.stored["SPO2"] = _readings(97, 88, 140)  # one list serves both: 88 lowest, 140 highest
    system.stored["PR"] = system.stored["SPO2"]
    if fine:
        WardLibrary().an_extreme_should_be(extreme, "PR", "Anna", comparison, limit)
    else:
        with pytest.raises(AssertionError, match="is (88|140).0, not"):
            WardLibrary().an_extreme_should_be(extreme, "PR", "Anna", comparison, limit)


def test_an_extreme_needs_readings_and_known_words(system: FakeSystem) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    with pytest.raises(AssertionError, match="Nothing is stored of RR for Anna"):
        WardLibrary().an_extreme_should_be("Highest", "rr", "Anna", "Above", "1")
    with pytest.raises(AssertionError, match="say Highest or Lowest"):
        WardLibrary().an_extreme_should_be("Biggest", "PR", "Anna", "Above", "1")
    with pytest.raises(AssertionError, match="say Above or Below"):
        WardLibrary().an_extreme_should_be("Highest", "PR", "Anna", "Near", "1")


def test_a_patient_takes_over_the_devices_of_a_discharged_one(system: FakeSystem) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.states = {"SN-PM-0001": "AVAILABLE/UNKNOWN", "SN-PO-0001": "AVAILABLE/UNKNOWN"}
    WardLibrary().takes_over_the_devices("Ben", "Anna")
    anna, ben = state.bed_of("Anna"), state.bed_of("Ben")
    assert ben.session_id == "session-new" and anna.session_id != ben.session_id
    assert (ben.monitor, ben.sensors, ben.device_ids) == (
        anna.monitor, anna.sensors, anna.device_ids,
    )  # fmt: skip
    assigned = [c for c in system.calls if c[2] == "/sessions/session-new/devices"]
    assert len(assigned) == 2  # the patient monitor and the sensor


def test_devices_that_are_still_assigned_cannot_be_taken_over(system: FakeSystem) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.states = {"SN-PM-0001": "ASSIGNED/CONNECTED", "SN-PO-0001": "AVAILABLE/UNKNOWN"}
    with pytest.raises(AssertionError, match=r"not free yet \(discharge her first\)"):
        WardLibrary().takes_over_the_devices("Ben", "Anna")


@pytest.mark.parametrize(
    ("measured", "complaint"),
    [
        ("2026-12-15T10:00:30Z", None),
        ("2026-12-15T09:59:59Z", "outside her stay"),  # before the admission
        ("2026-12-15T10:05:01Z", "outside her stay"),  # after the discharge
    ],
)
def test_a_reading_must_be_from_the_stay_of_the_patient(
    system: FakeSystem, measured: str, complaint: str | None
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.answers["/sessions/session-1"] = {
        "admitted_at": "2026-12-15T10:00:00Z", "discharged_at": "2026-12-15T10:05:00Z",
    }  # fmt: skip
    system.stored["PR"] = _readings(70, at=measured)
    if complaint is None:
        WardLibrary().every_reading_should_be_from_the_stay("Anna")
    else:
        with pytest.raises(AssertionError, match=complaint):
            WardLibrary().every_reading_should_be_from_the_stay("Anna")


def _closed_doors(system: FakeSystem) -> None:
    for path in ("/sessions/session-1", "/sessions/session-1/measurements",
                 "/sessions/session-1/alarms"):  # fmt: skip
        system.statuses[path] = 403
    for path in ("/sessions", "/overview", "/alarms"):
        system.answers[path] = {"items": []}


def test_somebody_who_does_not_see_the_patient_is_refused_everywhere(system: FakeSystem) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    _closed_doors(system)
    WardLibrary().should_not_see("The Nurse Of Another Ward", "Anna")


@pytest.mark.parametrize(
    ("door", "answer", "complaint"),
    [
        ("/sessions/session-1", 200, "expected 403, got 200"),
        ("/sessions/session-1/measurements", 200, "expected 403, got 200"),
        ("/sessions/session-1/alarms", 200, "expected 403, got 200"),
        ("/overview", {"items": [{"session_id": "session-1"}]}, "sees Anna in the list /overview"),
        ("/sessions", {"items": [{"id": "session-1"}]}, "sees Anna in the list /sessions"),
        ("/alarms", {"items": [{"session_id": "session-1"}]}, "sees Anna in the list /alarms"),
    ],
)
def test_each_way_somebody_may_see_the_patient_is_found(
    system: FakeSystem, door: str, answer: Any, complaint: str
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    _closed_doors(system)
    if isinstance(answer, int):
        system.statuses[door] = answer
    else:
        system.answers[door] = answer
    with pytest.raises(AssertionError, match=complaint):
        WardLibrary().should_not_see("The Technician", "Anna")


def test_nobody_cannot_be_asked_to_see(system: FakeSystem) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    with pytest.raises(AssertionError, match="Nobody has no login"):
        WardLibrary().should_not_see("Nobody", "Anna")


# ---- a device changes patient --------------------------------------------------------------


def test_a_sensor_moved_to_another_patient_changes_both_bed_sets(system: FakeSystem) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    WardLibrary().is_admitted_with("Ben", "No Sensors")
    anna, ben = state.bed_of("Anna"), state.bed_of("Ben")
    serial = next(iter(anna.sensors))
    WardLibrary().a_sensor_is_moved("Pulse Oximeter", "Anna", "Ben")
    assert state.bed_of("Anna").sensors == {}
    assert serial not in state.bed_of("Anna").device_ids  # her monitor stays
    assert state.bed_of("Ben").sensors[serial] == "PULSE_OXIMETER"
    assert state.bed_of("Ben").device_ids[serial] == anna.device_ids[serial]
    assert len(ben.sensors) == 0 and len(state.bed_of("Ben").sensors) == 1
    methods = [
        (c[1], c[2]) for c in system.calls if c[2].endswith("/devices") or "/devices/" in c[2]
    ]
    assert ("DELETE", f"/sessions/{anna.session_id}/devices/{anna.device_ids[serial]}") in methods
    assert ("POST", f"/sessions/{ben.session_id}/devices") in methods
    with pytest.raises(AssertionError, match="Anna has no pulse oximeter to move"):
        WardLibrary().a_sensor_is_moved("Pulse Oximeter", "Anna", "Ben")


def _on_view(system: FakeSystem, vitals: list[dict[str, Any]], alarms: list[str]) -> None:
    system.answers["/overview"] = {
        "sessions": [{"session_id": "session-1", "vitals": vitals, "open_alarms": alarms}]
    }


@pytest.mark.parametrize(
    ("vital", "fine"),
    [
        ({"parameter": "SPO2", "value": None, "stale": True}, True),
        ({"parameter": "SPO2", "value": 88.0, "stale": True}, True),  # not current: not shown
        ({"parameter": "SPO2", "value": 88.0, "stale": False}, False),  # hers, and current
    ],
)
def test_the_view_shows_no_value_when_it_is_missing_or_not_current(
    system: FakeSystem, vital: dict[str, Any], fine: bool
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    _on_view(system, [vital], [])
    if fine:
        WardLibrary().the_view_shows_no_value("SpO2", "Anna")
    else:
        with pytest.raises(AssertionError, match="shows 88.0 for SPO2 of Anna"):
            WardLibrary().the_view_shows_no_value("SpO2", "Anna")


@pytest.mark.parametrize(
    ("vitals", "alarms", "fine"),
    [
        ([{"parameter": "PR", "alarm_ids": []}], [], True),
        ([{"parameter": "PR", "alarm_ids": ["a1"]}], [], False),  # beside a value
        ([{"parameter": "PR", "alarm_ids": []}], ["a1"], False),  # in the open alarms
    ],
)
def test_the_view_shows_no_alarm_beside_a_value_or_in_the_open_alarms(
    system: FakeSystem, vitals: list[dict[str, Any]], alarms: list[str], fine: bool
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    _on_view(system, vitals, alarms)
    if fine:
        WardLibrary().the_view_shows_no_alarm("Anna")
    else:
        with pytest.raises(AssertionError, match="shows alarms for Anna"):
            WardLibrary().the_view_shows_no_alarm("Anna")


# ---- lesson 24/01: an alarm is dated by the readings, and a sensor that lost power ----------


def _at(second: int) -> dict[str, Any]:
    return {"serial": "SN-PO-0001", "seq": second, "measured_at": f"2026-12-15T10:00:{second:02d}Z"}


def _silent(system: FakeSystem, started: str, resolved: str | None) -> None:
    """Readings at :00 to :10 and then from :26 on; an alarm dated as the given times say."""
    system.stored["PR"] = [_at(s) for s in (*range(0, 11), *range(26, 40))]
    system.alarm_list = [
        _alarm(code="SENSOR_LOST", started_at=started, resolved_at=resolved, state="RESOLVED")
    ]


def test_an_alarm_starts_with_the_silence_when_it_is_dated_15_s_after_the_last_reading(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    alarms = AlarmLibrary()
    _silent(system, "2026-12-15T10:00:25Z", None)  # 10 + 15
    alarms.alarm_starts_with_the_silence("SENSOR_LOST", "Anna")
    for wrong in ("2026-12-15T10:00:24Z", "2026-12-15T10:00:26Z"):  # a second early, a second late
        _silent(system, wrong, None)
        system.stored["PR"] = [_at(s) for s in range(0, 11)]  # nothing after the silence
        with pytest.raises(AssertionError, match=r"starts \d+\.\d s after her last reading"):
            alarms.alarm_starts_with_the_silence("SENSOR_LOST", "Anna")
    alarms.alarm_starts_with_the_silence("SENSOR_LOST", "Anna", late="1.5")  # a monitor's call


def test_an_alarm_ends_with_the_return_when_it_is_dated_15_s_after_the_first_reading_back(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    alarms = AlarmLibrary()
    _silent(system, "2026-12-15T10:00:25Z", "2026-12-15T10:00:41Z")  # 26 + 15
    alarms.alarm_ends_with_the_return("SENSOR_LOST", "Anna")
    _silent(system, "2026-12-15T10:00:25Z", "2026-12-15T10:00:37Z")  # too early
    with pytest.raises(AssertionError, match=r"ended \d+\.\d s after her readings came back"):
        alarms.alarm_ends_with_the_return("SENSOR_LOST", "Anna")
    _silent(system, "2026-12-15T10:00:25Z", None)
    with pytest.raises(AssertionError, match="has not ended"):
        alarms.alarm_ends_with_the_return("SENSOR_LOST", "Anna")


def test_an_alarm_with_no_reading_before_or_after_it_cannot_be_dated(system: FakeSystem) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    system.alarm_list = [_alarm(code="SENSOR_LOST", started_at="2026-12-15T10:00:25Z")]
    system.stored["PR"] = [_at(30)]
    with pytest.raises(AssertionError, match="no reading before"):
        AlarmLibrary().alarm_starts_with_the_silence("SENSOR_LOST", "Anna")
    system.stored["PR"] = [_at(5)]
    system.alarm_list = [
        _alarm(
            code="SENSOR_LOST",
            started_at="2026-12-15T10:00:25Z",
            resolved_at="2026-12-15T10:00:41Z",
        )
    ]
    with pytest.raises(AssertionError, match="no reading after"):
        AlarmLibrary().alarm_ends_with_the_return("SENSOR_LOST", "Anna")


def test_a_sensor_that_lost_power_may_miss_a_few_numbers_and_never_repeats_one(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    ward = WardLibrary()
    system.stored = {"PR": numbers(1, 3, 5), "SPO2": numbers(2, 4, 6)}
    ward.at_most_readings_missing("0", "Anna")
    system.stored = {"PR": numbers(1, 3, 7), "SPO2": numbers(2, 4, 6)}  # 5 never came
    ward.at_most_readings_missing("1", "Anna")
    with pytest.raises(AssertionError, match="1 numbers missing up to 7, at most 0"):
        ward.at_most_readings_missing("0", "Anna")
    system.stored = {"PR": numbers(1, 3, 3), "SPO2": numbers(2, 4, 6)}
    with pytest.raises(AssertionError, match="a number twice"):
        ward.at_most_readings_missing("5", "Anna")
    system.stored = {}
    with pytest.raises(AssertionError, match="nothing stored"):
        ward.at_most_readings_missing("5", "Anna")


def test_an_alarm_noted_before_is_the_same_one_after_and_a_new_one_is_not(
    system: FakeSystem,
) -> None:
    WardLibrary().is_admitted_with("Anna", "A Pulse Oximeter")
    alarms = AlarmLibrary()
    with pytest.raises(AssertionError, match="Is Noted"):
        alarms.alarm_is_the_noted_one("SPO2_LOW", "Anna")
    system.alarm_list = [_alarm()]
    alarms.alarm_is_noted("SPO2_LOW", "Anna")
    alarms.alarm_is_the_noted_one("spo2_low", "ANNA")  # the case of the names does not matter
    system.alarm_list = [_alarm(state="ACKNOWLEDGED")]  # the same alarm, in another state
    alarms.alarm_is_the_noted_one("SPO2_LOW", "Anna")
    system.alarm_list = [_alarm(id="alarm-2")]  # lost, and raised again for the same condition
    with pytest.raises(AssertionError, match="not the one noted before"):
        alarms.alarm_is_the_noted_one("SPO2_LOW", "Anna")
    system.alarm_list = [_alarm(started_at="2026-12-15T10:05:00Z")]  # same id, another start
    with pytest.raises(AssertionError, match="not the one noted before"):
        alarms.alarm_is_the_noted_one("SPO2_LOW", "Anna")
