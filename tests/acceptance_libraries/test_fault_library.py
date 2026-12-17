"""FaultLibrary without a process (lesson 23/01): what each keyword asks of a link.

A fake system and fake links stand in. The real Toxiproxy is tested in
tests/system/test_toxiproxy.py, and the devices' real behaviour in
acceptance/suites/06_network_faults.robot.
"""

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from robot.api import SkipExecution

from acceptance.libraries import state
from acceptance.libraries.FaultLibrary import FaultLibrary
from tests.acceptance_libraries.test_libraries import FakeProcess, FakeSystem
from tests.system.harness import Bed
from tests.system.toxiproxy import ToxiproxyMissing

pytestmark = pytest.mark.meta


@dataclass
class FakeLink:
    name: str
    done: list[tuple[str, Any]] = field(default_factory=list)

    def cut(self) -> None:
        self.done.append(("cut", None))

    def restore(self) -> None:
        self.done.append(("restore", None))

    def add(self, kind: str, stream: str = "downstream", name: str | None = None, **a: Any) -> str:
        toxic = name or f"{kind}-{stream}"
        self.done.append(("add", (kind, stream, toxic, a)))
        return toxic

    def remove(self, toxic: str) -> None:
        self.done.append(("remove", toxic))

    def clear(self) -> None:
        self.done.append(("clear", None))


class Backend(FakeProcess):
    """The backend process: alive until it is killed, alive again when it is started."""

    alive = True

    def kill(self) -> None:
        super().kill()
        self.alive = False

    def start(self) -> "Backend":
        self.started, self.alive = True, True
        self.starts_seen = getattr(self, "starts_seen", 0) + 1
        return self


@dataclass
class Network(FakeSystem):
    made: dict[str, FakeLink] = field(default_factory=dict)
    missing: bool = False
    answering: bool = True  # whether /health is answered
    readings_of: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    workdir: Path = Path(".")
    database_proxied: bool = False

    def links(self, bed: Bed) -> tuple[FakeLink, FakeLink]:
        if self.missing:
            raise ToxiproxyMissing("toxiproxy-server was not found")
        for kind in ("sensor", "backend"):
            self.made[f"{kind}-{bed.monitor}"] = FakeLink(f"{kind}-{bed.monitor}")
        return self.made[f"sensor-{bed.monitor}"], self.made[f"backend-{bed.monitor}"]

    def healthy(self) -> bool:
        return self.answering and self.processes["backend"].alive  # type: ignore[attr-defined]

    def start_backend(self) -> None:
        self.processes["backend"].start()

    def link(self, name: str) -> FakeLink:
        if name not in self.made:
            raise KeyError(name)
        return self.made[name]

    def readings(self, bed: Bed, parameter: str, minutes: int = 15) -> list[dict[str, Any]]:
        return self.readings_of.get(parameter, [])


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Iterator[Network]:
    fake = Network()
    state.start(fake)  # type: ignore[arg-type]
    monkeypatch.setattr(state, "limit", lambda name, default: 0.3)
    slept: list[float] = []
    monkeypatch.setattr(time, "sleep", slept.append)
    fake.slept = slept  # type: ignore[attr-defined]
    yield fake
    state.stop()


def admitted(network: Network, disturbed: bool = True) -> Bed:
    bed = network.equipped_bed(1, {"SN-PO-0001": "PULSE_OXIMETER"})
    state.remember("Anna", bed, "bed-1")
    if disturbed:
        FaultLibrary().the_network_can_be_disturbed("Anna")
    return bed


def test_the_network_is_disturbed_before_the_monitor_and_not_after(network: Network) -> None:
    bed = admitted(network, disturbed=False)
    network.processes[f"monitor-{bed.monitor}"] = FakeProcess("monitor")
    with pytest.raises(AssertionError, match="already switched on"):
        FaultLibrary().the_network_can_be_disturbed("Anna")
    assert not network.made


def test_without_toxiproxy_the_test_is_skipped_not_failed(network: Network) -> None:
    network.missing = True
    admitted(network, disturbed=False)
    with pytest.raises(SkipExecution, match="not found"):
        FaultLibrary().the_network_can_be_disturbed("Anna")


def test_a_cut_closes_the_link_for_that_long_and_brings_it_back(network: Network) -> None:
    bed = admitted(network)
    FaultLibrary().a_link_is_cut("Sensor", "Anna", "20")
    assert network.made[f"sensor-{bed.monitor}"].done == [("cut", None), ("restore", None)]
    assert network.slept == [20.0]  # type: ignore[attr-defined]
    assert network.made[f"backend-{bed.monitor}"].done == []


def test_a_link_is_brought_back_even_when_the_wait_is_interrupted(
    network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    bed = admitted(network)

    def interrupted(_: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(time, "sleep", interrupted)
    with pytest.raises(KeyboardInterrupt):
        FaultLibrary().a_link_is_cut("Backend", "Anna", "20")
    assert network.made[f"backend-{bed.monitor}"].done[-1] == ("restore", None)


def test_silence_holds_both_directions_and_removes_both_when_it_is_over(network: Network) -> None:
    bed = admitted(network)
    FaultLibrary().a_link_goes_silent("backend", "Anna", "25")
    done = network.made[f"backend-{bed.monitor}"].done
    assert [d for d in done if d[0] == "add"] == [
        ("add", ("timeout", "upstream", "silent-up", {"timeout": 0})),
        ("add", ("timeout", "downstream", "silent-down", {"timeout": 0})),
    ]
    assert sorted(d[1] for d in done if d[0] == "remove") == ["silent-down", "silent-up"]
    assert network.slept == [25.0]  # type: ignore[attr-defined]


def test_late_answers_delay_only_what_comes_back(network: Network) -> None:
    bed = admitted(network)
    FaultLibrary().answers_are_delayed("Sensor", "Anna", "4000", "20")
    done = network.made[f"sensor-{bed.monitor}"].done
    assert done[0] == ("add", ("latency", "downstream", "latency-downstream", {"latency": 4000}))
    assert done[-1] == ("remove", "latency-downstream")


def test_answers_cut_in_two_are_on_the_backend_link_after_50_bytes(network: Network) -> None:
    bed = admitted(network)
    FaultLibrary().answers_are_cut_in_two("Anna", "15")
    done = network.made[f"backend-{bed.monitor}"].done
    assert done[0] == ("add", ("limit_data", "downstream", "limit_data-downstream", {"bytes": 50}))
    assert done[-1] == ("remove", "limit_data-downstream")


def test_a_link_that_does_not_exist_or_was_not_made_says_what_to_do(network: Network) -> None:
    admitted(network)
    with pytest.raises(AssertionError, match="Say Sensor or Backend"):
        FaultLibrary().a_link_is_cut("Radio", "Anna", "1")
    network.made.clear()
    with pytest.raises(AssertionError, match="Can Be Disturbed"):
        FaultLibrary().a_link_is_cut("Sensor", "Anna", "1")


def reading(serial: str, seq: int, at: str) -> dict[str, Any]:
    return {"serial": serial, "seq": seq, "measured_at": at}


def test_readings_in_measured_order_pass_and_a_swapped_pair_fails(network: Network) -> None:
    admitted(network)
    network.readings_of["PR"] = [
        reading("S", 3, "2026-01-01T00:00:03.000Z"),
        reading("S", 1, "2026-01-01T00:00:01.000Z"),
        reading("S", 2, "2026-01-01T00:00:02.000Z"),
    ]
    FaultLibrary().readings_in_measured_order("Anna")  # the order of the list does not matter
    network.readings_of["PR"][0] = reading("S", 3, "2026-01-01T00:00:00.500Z")
    with pytest.raises(AssertionError, match="a later number, an earlier time"):
        FaultLibrary().readings_in_measured_order("Anna")
    network.readings_of.clear()
    with pytest.raises(AssertionError, match="nothing stored"):
        FaultLibrary().readings_in_measured_order("Anna")


def test_a_sensor_has_reconnected_when_it_lost_a_connection_waited_and_said_hello_twice(
    network: Network,
) -> None:
    admitted(network)
    sensor = FakeProcess("sensor")
    state.remember_sensor("Anna", "PULSE_OXIMETER", sensor)  # type: ignore[arg-type]
    sensor.events = [("hello_acked", {})]
    with pytest.raises(AssertionError, match="never lost a connection"):
        FaultLibrary().the_sensor_reconnected("Anna")
    sensor.events = [("hello_acked", {}), ("disconnected", {})]
    with pytest.raises(AssertionError, match="never waited"):
        FaultLibrary().the_sensor_reconnected("Anna")
    sensor.events = [("hello_acked", {}), ("disconnected", {}), ("reconnect_in", {})]
    with pytest.raises(AssertionError, match="connected only once"):
        FaultLibrary().the_sensor_reconnected("Anna")
    sensor.events.append(("hello_acked", {}))
    FaultLibrary().the_sensor_reconnected("Anna")


def test_the_monitor_kept_its_readings_when_a_forward_failed_waited_and_later_got_through(
    network: Network,
) -> None:
    bed = admitted(network)
    monitor = FakeProcess("monitor")
    network.processes[f"monitor-{bed.monitor}"] = monitor
    cases: list[tuple[list[tuple[str, dict[str, Any]]], str]] = [
        ([], "failed"),
        ([("forward_failed", {})], "never waited"),
        ([("forward_failed", {}), ("forward_retry_in", {})], "never got a batch through"),
    ]
    for have, missing in cases:
        monitor.events = have
        with pytest.raises(AssertionError, match=missing):
            FaultLibrary().the_monitor_kept_its_readings("Anna")
    monitor.events.append(("forwarded", {"duplicates": 0}))
    FaultLibrary().the_monitor_kept_its_readings("Anna")


def test_duplicates_are_counted_over_every_batch_that_got_through(network: Network) -> None:
    bed = admitted(network)
    monitor = FakeProcess("monitor")
    network.processes[f"monitor-{bed.monitor}"] = monitor
    monitor.events = [("forwarded", {"duplicates": 0}), ("forwarded", {"duplicates": 0})]
    with pytest.raises(AssertionError, match="never answered 'duplicate'"):
        FaultLibrary().the_monitor_was_told_of_duplicates("Anna")
    monitor.events.append(("forwarded", {"duplicates": 3}))
    FaultLibrary().the_monitor_was_told_of_duplicates("Anna")


def ended_sensor(tmp_path: Path, summary: dict[str, Any] | None) -> FakeProcess:
    sensor = FakeProcess("sensor")
    sensor.out = tmp_path / "sensor.out"  # type: ignore[attr-defined]
    lines = ["a line the simulator printed first"]
    if summary is not None:
        lines.append(json.dumps(summary))
    sensor.out.write_text("\n".join(lines) + "\n", "utf-8")  # type: ignore[attr-defined]
    state.remember_sensor("Anna", "PULSE_OXIMETER", sensor)  # type: ignore[arg-type]
    return sensor


def test_what_a_sensor_sent_again_is_read_from_the_summary_it_printed_when_it_ended(
    network: Network, tmp_path: Path
) -> None:
    admitted(network)
    ended_sensor(tmp_path, {"resent": 0, "dropped": 0, "connections": 1})
    FaultLibrary().the_sensor_did_not_send_again("Anna")
    FaultLibrary().the_sensor_dropped_nothing("Anna")
    with pytest.raises(AssertionError, match="never sent a reading again"):
        FaultLibrary().the_sensor_sent_again("Anna")
    ended_sensor(tmp_path, {"resent": 4, "dropped": 2, "connections": 2})
    FaultLibrary().the_sensor_sent_again("Anna")
    with pytest.raises(AssertionError, match="sent again"):
        FaultLibrary().the_sensor_did_not_send_again("Anna")
    with pytest.raises(AssertionError, match="dropped readings"):
        FaultLibrary().the_sensor_dropped_nothing("Anna")


def test_a_sensor_that_has_not_ended_has_not_said_what_it_did(
    network: Network, tmp_path: Path
) -> None:
    admitted(network)
    ended_sensor(tmp_path, None)
    with pytest.raises(AssertionError, match="has not ended yet"):
        FaultLibrary().the_sensor_sent_again("Anna")


def with_backend(network: Network) -> Backend:
    backend = Backend("backend")
    network.processes["backend"] = backend
    return backend


def test_the_backend_is_killed_stays_down_for_the_time_and_is_started_again(
    network: Network,
) -> None:
    backend = with_backend(network)
    faults = FaultLibrary()
    faults.the_backend_loses_power()
    assert backend.killed and not backend.alive
    faults.the_backend_stays_down("2")
    assert sum(network.slept) >= 1.0  # type: ignore[attr-defined]
    faults.the_backend_is_switched_on_again()
    assert backend.alive and backend.started


def test_a_backend_that_still_answers_after_it_was_killed_is_a_failure(network: Network) -> None:
    with_backend(network)
    network.answering = True

    class Immortal(Backend):
        def kill(self) -> None:
            self.killed = True  # the process says it was killed but is still alive

    network.processes["backend"] = Immortal("backend")
    with pytest.raises(AssertionError, match="still answers"):
        FaultLibrary().the_backend_loses_power()


def test_a_backend_that_comes_up_during_the_time_it_should_be_down_is_a_failure(
    network: Network,
) -> None:
    backend = with_backend(network)
    backend.kill()
    network.answering = False
    FaultLibrary().the_backend_stays_down("1")  # down, as it should be
    backend.start()
    network.answering = True
    with pytest.raises(AssertionError, match="answered while it should be down"):
        FaultLibrary().the_backend_stays_down("1")


def test_a_test_that_left_the_backend_dead_does_not_leave_it_so_for_the_next_one(
    network: Network,
) -> None:
    backend = with_backend(network)
    state.begin_test()  # the backend was running before the test, as in a suite
    backend.kill()
    state.end_test()
    assert backend.alive  # the end of the test brought it back
    state.end_test()  # and a backend that is up is left alone
    assert backend.starts_seen == 1


# ---- the database (lesson 26/01) -------------------------------------------------------------


def with_database(network: Network) -> FakeLink:
    network.made["database"] = FakeLink("database")
    network.database_proxied = True
    return network.made["database"]


def test_the_database_goes_down_by_cutting_its_link_and_comes_back_clean(
    network: Network,
) -> None:
    database = with_database(network)
    FaultLibrary().the_database_goes_down()
    FaultLibrary().the_database_comes_back()
    assert database.done == [("cut", None), ("clear", None), ("restore", None)]


def test_a_silent_database_is_silent_in_both_directions_and_comes_back(network: Network) -> None:
    database = with_database(network)
    FaultLibrary().the_database_goes_silent()
    added = [what for kind, what in database.done if kind == "add"]
    assert sorted(stream for _, stream, _, _ in added) == ["downstream", "upstream"]
    assert all(
        kind == "timeout" and attributes == {"timeout": 0} for kind, _, _, attributes in added
    )


def test_a_suite_that_did_not_ask_for_a_cuttable_database_is_told_how_to_ask(
    network: Network,
) -> None:
    with pytest.raises(AssertionError, match="DATABASE_CAN_BE_CUT"):
        FaultLibrary().the_database_goes_down()


def test_the_wait_for_a_database_that_is_down_fails_when_the_backend_reaches_it(
    network: Network,
) -> None:
    with_backend(network)
    network.answering = False
    FaultLibrary().the_database_stays_down("1")
    network.answering = True
    with pytest.raises(AssertionError, match="reached the database while it was cut"):
        FaultLibrary().the_database_stays_down("1")


def test_a_monitor_must_have_been_told_503_with_the_code_and_never_500(network: Network) -> None:
    bed = admitted(network)
    monitor = FakeProcess("monitor")
    network.processes[f"monitor-{bed.monitor}"] = monitor
    with pytest.raises(AssertionError, match="never told 503"):
        FaultLibrary().the_monitor_was_told_503("Anna")
    monitor.events.append(("forward_failed", {"status": 500, "code": "INTERNAL"}))
    with pytest.raises(AssertionError, match="never told 503"):
        FaultLibrary().the_monitor_was_told_503("Anna")
    monitor.events.append(("forward_failed", {"status": 503, "code": "DATABASE_UNAVAILABLE"}))
    with pytest.raises(AssertionError, match="answered 500"):
        FaultLibrary().the_monitor_was_told_503("Anna")
    monitor.events.remove(("forward_failed", {"status": 500, "code": "INTERNAL"}))
    FaultLibrary().the_monitor_was_told_503("Anna")


def buffer_of(network: Network, bed: Bed, waiting: int, forwarded: int) -> None:
    import sqlite3

    path = network.workdir / f"{bed.monitor}.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE reading (device TEXT, seq INTEGER, forwarded INTEGER)")
        rows = [("d", n, 0) for n in range(waiting)] + [("d", 100 + n, 1) for n in range(forwarded)]
        db.executemany("INSERT INTO reading VALUES (?, ?, ?)", rows)
    db.close()


def test_the_monitor_counts_only_the_readings_the_backend_has_not_named(
    network: Network, tmp_path: Path
) -> None:
    network.workdir = tmp_path
    bed = admitted(network)
    buffer_of(network, bed, waiting=7, forwarded=30)
    FaultLibrary().the_monitor_is_holding("Anna", "7")
    with pytest.raises(AssertionError, match="holds 7, not 8"):
        FaultLibrary().the_monitor_is_holding("Anna", "8")
    with pytest.raises(AssertionError, match="to hold nothing, but found 7"):
        FaultLibrary().the_monitor_holds_nothing("Anna")


def test_a_monitor_with_nothing_waiting_holds_nothing(network: Network, tmp_path: Path) -> None:
    network.workdir = tmp_path
    bed = admitted(network)
    buffer_of(network, bed, waiting=0, forwarded=30)
    FaultLibrary().the_monitor_holds_nothing("Anna")


def test_the_end_of_a_test_puts_the_database_link_back(network: Network) -> None:
    database = with_database(network)
    state.begin_test()
    state.end_test()
    assert database.done == [("clear", None), ("restore", None)]
