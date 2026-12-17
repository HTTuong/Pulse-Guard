"""FaultLibrary: the network between the devices and the backend, broken on purpose (23/01).

`The Network Of Anna Can Be Disturbed` puts Toxiproxy on both links of her bed, before her
monitor is switched on:

    sensor --[the sensor link]--> patient monitor --[the backend link]--> backend

Then a test says what happens to a link, and for how long, in words: `The Sensor Link Of Anna Is
Cut For 20 Seconds`. The keyword returns when the fault is over and the link works again; what
the system does afterwards is for the test to check. The duration is the test's own (a fault that
lasts 20 s is the thing being tested), so these keywords wait for a time and not for a signal.
"""

import json
import sqlite3
import time
from contextlib import closing
from typing import Any

from robot.api import SkipExecution, logger
from robot.api.deco import keyword, library

from acceptance.libraries import state, words
from tests.system import toxiproxy
from tests.system.toxiproxy import DOWNSTREAM, UPSTREAM, Link, ToxiproxyMissing

LINKS = ("sensor", "backend")


def _link(patient: str, which: str) -> Link:
    said = which.strip().lower()
    if said not in LINKS:
        raise AssertionError(f"There is no '{which}' link. Say Sensor or Backend.")
    bed = state.bed_of(patient)
    try:
        link: Link = state.current().link(f"{said}-{bed.monitor}")
    except KeyError:
        raise AssertionError(
            f"The network of {patient} is not disturbable: say 'The Network Of {patient} Can Be "
            "Disturbed' before her monitor is switched on."
        ) from None
    return link


def _lasts(seconds: str | int | float) -> float:
    return float(seconds)


def _database() -> Link:
    try:
        link: Link = state.current().link("database")
    except KeyError:
        raise AssertionError(
            "The database cannot be cut: give the suite `${DATABASE_CAN_BE_CUT}    ${TRUE}` in "
            "its Variables section."
        ) from None
    return link


def _waiting_in_buffer(patient: str) -> int:
    """Readings in the monitor's own buffer file that are not marked forwarded."""
    bed = state.bed_of(patient)
    path = state.current().workdir / f"{bed.monitor}.sqlite3"
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)) as buffer:
        row = buffer.execute("SELECT COUNT(*) FROM reading WHERE forwarded = 0").fetchone()
    return int(row[0])


def _summary(patient: str) -> dict[str, Any]:
    """What the simulator printed when it ended: connections, answers, dropped, resent."""
    process = state.sensor_of(patient, words.PULSE_OXIMETER)
    lines = [ln for ln in process.out.read_text("utf-8").splitlines() if ln.startswith("{")]
    assert lines, f"the sensor of {patient} has not ended yet, so it has not said what it did"
    summary: dict[str, Any] = json.loads(lines[-1])
    return summary


@library(scope="GLOBAL", auto_keywords=False)
class FaultLibrary:
    @keyword("The Network Of ${patient} Can Be Disturbed")
    def the_network_can_be_disturbed(self, patient: str) -> None:
        """Puts Toxiproxy on the sensor link and the backend link of her bed. It comes before the
        monitor is switched on, because the monitor is told the proxy's address when it starts."""
        system = state.current()
        bed = state.bed_of(patient)
        if f"monitor-{bed.monitor}" in system.processes:
            raise AssertionError(
                f"The monitor of {patient} is already switched on; disturb the network first."
            )
        try:
            system.links(bed)
        except ToxiproxyMissing as problem:
            raise SkipExecution(str(problem)) from None

    # ---- what happens to a link, for how long -------------------------------------------------

    @keyword("The ${which} Link Of ${patient} Is Cut For ${seconds} Seconds")
    def a_link_is_cut(self, which: str, patient: str, seconds: str) -> None:
        """Every connection on the link is closed and a new one is refused, then it works
        again on the same address, as when a cable is pulled and put back."""
        link = _link(patient, which)
        logger.info(f"cutting {link.name} for {seconds} s")
        link.cut()
        try:
            time.sleep(_lasts(seconds))
        finally:
            link.restore()

    @keyword("The ${which} Link Of ${patient} Goes Silent For ${seconds} Seconds")
    def a_link_goes_silent(self, which: str, patient: str, seconds: str) -> None:
        """The connection stays open and nothing gets through in either direction."""
        link = _link(patient, which)
        logger.info(f"silencing {link.name} for {seconds} s")
        names = [
            link.add(toxiproxy.TIMEOUT, UPSTREAM, name="silent-up", timeout=0),
            link.add(toxiproxy.TIMEOUT, DOWNSTREAM, name="silent-down", timeout=0),
        ]
        try:
            time.sleep(_lasts(seconds))
        finally:
            for name in names:
                link.remove(name)

    @keyword("${which} Link Of ${patient} Lags ${ms} Ms For ${seconds} Seconds")
    def answers_are_delayed(self, which: str, patient: str, ms: str, seconds: str) -> None:
        """What the receiver says back arrives late; what the sender says is not slowed."""
        link = _link(patient, which)
        logger.info(f"delaying the answers on {link.name} by {ms} ms for {seconds} s")
        name = link.add(toxiproxy.LATENCY, DOWNSTREAM, latency=int(ms))
        try:
            time.sleep(_lasts(seconds))
        finally:
            link.remove(name)

    @keyword("The Backend Answers To ${patient} Break Off For ${seconds} Seconds")
    def answers_are_cut_in_two(self, patient: str, seconds: str) -> None:
        """The backend gets and stores each batch, but its answer is closed after 50 bytes: the
        monitor cannot tell the batch was stored, as when an answer is lost on the way back."""
        link = _link(patient, "backend")
        logger.info(f"cutting the answers on {link.name} in two for {seconds} s")
        name = link.add(toxiproxy.LIMIT_DATA, DOWNSTREAM, bytes=50)
        try:
            time.sleep(_lasts(seconds))
        finally:
            link.remove(name)

    # ---- the backend itself --------------------------------------------------------------------

    @keyword("The Backend Loses Power")
    def the_backend_loses_power(self) -> None:
        """Kills the backend process with no cleanup (SIGKILL), as when a container is killed
        or the power goes: whatever was not committed to the database is gone."""
        system = state.current()
        system.processes["backend"].kill()
        assert not system.healthy(), "the backend still answers after it was killed"

    @keyword("The Backend Stays Down For ${seconds} Seconds")
    def the_backend_stays_down(self, seconds: str) -> None:
        """A duration the test means, and a check that the backend really is down all that time."""
        system = state.current()
        end = time.monotonic() + _lasts(seconds)
        while time.monotonic() < end:
            assert not system.healthy(), "the backend answered while it should be down"
            time.sleep(min(1.0, max(0.0, end - time.monotonic())))

    @keyword("The Backend Is Switched On Again")
    def the_backend_is_switched_on_again(self) -> None:
        """Starts it again on the same port and the same database, and waits until it answers."""
        state.current().start_backend()

    @keyword("The System Is Left Alone For ${seconds} Seconds")
    def the_system_is_left_alone(self, seconds: str) -> None:
        """Nothing is done, so that what the last fault started can run its course: the waits of
        a retry, the time a monitor needs to deliver what it kept. A duration the test means."""
        time.sleep(_lasts(seconds))

    # ---- the database (26/01) ----------------------------------------------------------------

    @keyword("The Database Goes Down")
    def the_database_goes_down(self) -> None:
        """Every connection of the backend to PostgreSQL is closed and new ones are refused, as
        when the database server stops or its network goes. The PostgreSQL server itself is not
        touched; the suite must have been started with a database that can be cut."""
        _database().cut()

    @keyword("The Database Comes Back")
    def the_database_comes_back(self) -> None:
        """New connections are accepted again, on the same address."""
        link = _database()
        link.clear()
        link.restore()

    @keyword("The Database Goes Silent")
    def the_database_goes_silent(self) -> None:
        """Connections stay open and nothing passes either way: a database that hangs, not one that
        refuses. The backend cannot tell it from a slow one."""
        link = _database()
        link.add(toxiproxy.TIMEOUT, UPSTREAM, name="silent-up", timeout=0)
        link.add(toxiproxy.TIMEOUT, DOWNSTREAM, name="silent-down", timeout=0)

    @keyword("The Database Stays Down For ${seconds} Seconds")
    def the_database_stays_down(self, seconds: str) -> None:
        """A duration the test means, and a check that the backend really cannot reach the
        database all that time (its health answer says so)."""
        system = state.current()
        end = time.monotonic() + _lasts(seconds)
        while time.monotonic() < end:
            assert not system.healthy(), "the backend reached the database while it was cut"
            time.sleep(min(1.0, max(0.0, end - time.monotonic())))

    @keyword("The Monitor Of ${patient} Should Have Been Told 503")
    def the_monitor_was_told_503(self, patient: str) -> None:
        """What the backend said to the monitor's forward was 503 and its code, not 500."""
        bed = state.bed_of(patient)
        process = state.current().processes[f"monitor-{bed.monitor}"]
        assert process.logged("forward_failed", status=503, code="DATABASE_UNAVAILABLE"), (
            f"{patient}'s monitor was never told 503 DATABASE_UNAVAILABLE:\n{process.tail()}"
        )
        assert not process.logged("forward_failed", status=500), "the backend answered 500"

    @keyword("The Monitor Of ${patient} Should Hold ${count} Readings Or More")
    def the_monitor_is_holding(self, patient: str, count: str) -> None:
        """In its buffer file, readings that no answer from the backend has named yet."""
        waiting = _waiting_in_buffer(patient)
        assert waiting >= int(count), f"{patient}'s monitor holds {waiting}, not {count}"

    @keyword("The Monitor Of ${patient} Should Be Holding No Readings")
    def the_monitor_holds_nothing(self, patient: str) -> None:
        """Everything it was given has been named by the backend: its buffer waits for nothing."""

        def empty() -> tuple[bool, object]:
            waiting = _waiting_in_buffer(patient)
            return waiting == 0, waiting

        words.wait_for(
            empty, state.limit("STORED_TIMEOUT", 60), f"{patient}'s monitor to hold nothing"
        )

    # ---- what the processes say they went through ---------------------------------------------

    @keyword("Some Readings Of ${patient} Are Already Stored")
    def some_readings_are_stored(self, patient: str) -> None:
        """The path works before anything is broken: at least three pulse readings are stored."""
        bed = state.bed_of(patient)
        system = state.current()

        def some() -> tuple[bool, object]:
            found = len(system.readings(bed, "PR"))
            return found >= 3, found

        words.wait_for(
            some, state.limit("STORED_TIMEOUT", 20), f"some readings of {patient} to be stored"
        )

    @keyword("The Readings Of ${patient} Should Be In Measured Order")
    def readings_in_measured_order(self, patient: str) -> None:
        """For each sensor, a higher number was measured at a later or equal time."""
        bed = state.bed_of(patient)
        system = state.current()
        by_sensor: dict[str, list[tuple[int, str]]] = {}
        for parameter in ("PR", "SPO2", "RR"):
            for item in system.readings(bed, parameter):
                by_sensor.setdefault(item["serial"], []).append(
                    (int(item["seq"]), str(item["measured_at"]))
                )
        assert by_sensor, f"nothing stored for {patient}"
        for serial, items in by_sensor.items():
            times = [measured for _, measured in sorted(items)]
            assert times == sorted(times), f"{serial} of {patient}: a later number, an earlier time"

    @keyword("The Sensor Of ${patient} Should Have Reconnected")
    def the_sensor_reconnected(self, patient: str) -> None:
        """It lost its connection, waited, and connected again: the simulator logged both."""
        process = state.sensor_of(patient, words.PULSE_OXIMETER)
        assert process.logged("disconnected"), f"the sensor of {patient} never lost a connection"
        assert process.logged("reconnect_in"), f"the sensor of {patient} never waited to retry"
        assert len(process.logged("hello_acked")) >= 2, (
            f"the sensor of {patient} connected only once:\n{process.tail()}"
        )

    @keyword("The Sensor Of ${patient} Should Have Sent Readings Again")
    def the_sensor_sent_again(self, patient: str) -> None:
        """After it ended: it sent at least one reading a second time, because no answer came
        in time or the connection was lost with answers owed."""
        resent = _summary(patient)["resent"]
        assert resent > 0, f"the sensor of {patient} never sent a reading again"

    @keyword("The Sensor Of ${patient} Should Not Have Sent Readings Again")
    def the_sensor_did_not_send_again(self, patient: str) -> None:
        """After it ended: every reading went once, because every answer came in time."""
        summary = _summary(patient)
        assert summary["resent"] == 0, f"the sensor of {patient} sent again: {summary}"

    @keyword("The Sensor Of ${patient} Should Have Dropped No Reading")
    def the_sensor_dropped_nothing(self, patient: str) -> None:
        """After it ended: its outbox never overflowed, so it kept all it had not been answered."""
        summary = _summary(patient)
        assert summary["dropped"] == 0, f"the sensor of {patient} dropped readings: {summary}"

    @keyword("The Monitor Of ${patient} Should Have Kept Its Readings")
    def the_monitor_kept_its_readings(self, patient: str) -> None:
        """A forward failed, the monitor waited, and a later one got through."""
        bed = state.bed_of(patient)
        process = state.current().processes[f"monitor-{bed.monitor}"]
        assert process.logged("forward_failed"), f"no forward of {patient}'s monitor failed"
        assert process.logged("forward_retry_in"), f"{patient}'s monitor never waited to retry"
        assert process.logged("forwarded"), f"{patient}'s monitor never got a batch through"

    @keyword("The Monitor Of ${patient} Should Have Been Told Of Duplicates")
    def the_monitor_was_told_of_duplicates(self, patient: str) -> None:
        """The backend answered 'duplicate' for readings it already had: the batch was sent
        again after its first answer was lost."""
        bed = state.bed_of(patient)
        process = state.current().processes[f"monitor-{bed.monitor}"]
        told = sum(int(line.get("duplicates", 0)) for line in process.logged("forwarded"))
        assert told > 0, f"the backend never answered 'duplicate' to {patient}'s monitor"
