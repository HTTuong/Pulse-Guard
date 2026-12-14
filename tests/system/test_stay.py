"""One patient's stay through the real processes: the manual session of d251, automated (d252).

Each test admits a patient through the API, starts a patient monitor and simulated sensors as
processes, and checks what a nurse would see through the API. Step numbers refer to
docs/system-test/d251-manual-session.md.
"""

import time
from datetime import UTC, datetime

import pytest

from tests.system.harness import Bed, System, eventually, parse

OXIMETER = {"SN-PO-0001": "PULSE_OXIMETER"}


def seqs(readings: list[dict[str, object]]) -> list[int]:
    return sorted(int(r["seq"]) for r in readings)  # type: ignore[call-overload]


def all_stored(system: System, bed: Bed, per_parameter: int) -> bool:
    pr, spo2 = system.readings(bed, "PR"), system.readings(bed, "SPO2")
    assert (len(pr), len(spo2)) == (per_parameter, per_parameter), (len(pr), len(spo2))
    return True


def assert_no_reading_lost(system: System, bed: Bed, per_parameter: int) -> None:
    """Every reading stored once, and no seq missing: PR has the odd seqs, SPO2 the even ones."""
    every = seqs(system.readings(bed, "PR")) + seqs(system.readings(bed, "SPO2"))
    assert sorted(every) == list(range(1, 2 * per_parameter + 1))


def started(system: System, bed: Bed) -> System:
    system.monitor(bed).start()
    eventually(lambda: system.connections(bed)[bed.monitor] == "CONNECTED", 15, "monitor shown")
    return system


# ---- steps 5 to 8, 12: the plain stay ------------------------------------------------------


@pytest.mark.rule("REQ-ALM-01", "REQ-ALM-03", "REQ-SES-03", "REQ-DEV-03")
def test_tachycardia_raises_a_pr_alarm_a_nurse_acknowledges_and_discharge_frees_the_devices(
    system: System,
) -> None:
    bed = system.equipped_bed(1, OXIMETER)
    started(system, bed)
    assert system.connections(bed)["SN-PO-0001"] == "UNKNOWN"  # never reported (api.md)
    sensor = system.sensor(bed, "SN-PO-0001", "tachycardia", seconds=70).start()
    eventually(lambda: system.connections(bed)["SN-PO-0001"] == "CONNECTED", 15, "sensor shown")

    def high_pr_alarm() -> dict[str, object] | None:
        found = [a for a in system.alarms(bed) if a["parameter"] == "PR"]
        return found[0] if found and found[0]["priority"] == "HIGH" else None

    alarm = eventually(high_pr_alarm, 90, "HIGH PR alarm")
    seen = datetime.now(UTC)
    # NFR-01 asks for at most 5 s from the reading to the view, with 50 sessions. This is one
    # session and one alarm: an observation that it holds here, not the measurement NFR-01 needs.
    raised = system.call("nurse", "GET", f"/alarms/{alarm['id']}").json()["history"][-1]["at"]
    assert (seen - parse(raised)).total_seconds() <= 5 + 0.5

    acknowledged = system.call("nurse", "POST", f"/alarms/{alarm['id']}/acknowledge").json()
    assert acknowledged["state"] == "ACKNOWLEDGED"
    again = system.call("nurse", "POST", f"/alarms/{alarm['id']}/acknowledge", expect=409)
    assert again.json()["code"] == "ALARM_NOT_ACTIVE"

    assert sensor.wait(timeout=120) == 0
    eventually(lambda: all_stored(system, bed, 70), 15, "all 140 readings stored")
    assert_no_reading_lost(system, bed, 70)
    eventually(lambda: system.connections(bed)["SN-PO-0001"] == "LOST", 15, "sensor LOST")

    closed = system.call("nurse", "POST", f"/sessions/{bed.session_id}/discharge").json()
    assert closed["status"] == "CLOSED"
    devices = system.call("technician", "GET", "/devices?limit=100").json()["items"]
    assert {d["serial"]: d["status"] for d in devices} == {
        "SN-PM-0001": "AVAILABLE", "SN-PO-0001": "AVAILABLE"
    }  # fmt: skip


# ---- step 10: the backend goes away and comes back -----------------------------------------


@pytest.mark.rule("REQ-CON-03")
def test_a_backend_outage_loses_no_reading_and_the_backlog_arrives_in_order(
    system: System,
) -> None:
    bed = system.equipped_bed(2, {"SN-PO-0002": "PULSE_OXIMETER"})
    started(system, bed)
    sensor = system.sensor(bed, "SN-PO-0002", "normal", seconds=30).start()
    eventually(lambda: len(system.readings(bed, "PR")) >= 3, 20, "first readings stored")

    system.processes["backend"].stop()
    monitor = system.monitor(bed)
    eventually(lambda: monitor.logged("forward_failed"), 10, "monitor notices the outage")
    time.sleep(10)  # the outage itself: a duration the test chooses, not a wait for a signal
    system.start_backend()

    assert sensor.wait(timeout=60) == 0
    eventually(lambda: all_stored(system, bed, 30), 20, "backlog forwarded")
    assert_no_reading_lost(system, bed, 30)
    batches = [line["readings"] for line in monitor.logged("forwarded")]
    assert max(batches) >= 10, "the backlog should arrive in a few batches, not one by one"


# ---- step 11: the monitor dies -------------------------------------------------------------


@pytest.mark.rule("REQ-CON-05", "REQ-ALM-05", "REQ-CON-03")
def test_a_killed_monitor_is_shown_lost_and_after_its_restart_nothing_is_missing(
    system: System,
) -> None:
    bed = system.equipped_bed(3, {"SN-PO-0003": "PULSE_OXIMETER"})
    started(system, bed)
    sensor = system.sensor(bed, "SN-PO-0003", "normal", seconds=40).start()
    eventually(lambda: len(system.readings(bed, "PR")) >= 3, 20, "first readings stored")

    monitor = system.monitor(bed)
    monitor.kill()
    killed = time.monotonic()
    eventually(lambda: system.connections(bed)[bed.monitor] == "LOST", 30, "monitor LOST")
    # api.md: LOST once 15 s pass without a call; the monitor calls every 5 s.
    assert 10 <= time.monotonic() - killed <= 15 + 5 + 2
    assert system.connections(bed)["SN-PO-0003"] == "LOST"  # follows its monitor

    # REQ-ALM-05 (d254): one HIGH alarm for the monitor, none for the sensor it took with it.
    (lost,) = eventually(lambda: system.technical(bed, "MONITOR_LOST", bed.monitor), 10,
                         "MONITOR_LOST raised")  # fmt: skip
    assert (lost["priority"], lost["state"]) == ("HIGH", "ACTIVE")
    assert system.technical(bed, "SENSOR_LOST", "SN-PO-0003") == []

    monitor.start()
    eventually(lambda: system.connections(bed)[bed.monitor] == "CONNECTED", 15, "monitor back")
    assert sensor.wait(timeout=90) == 0
    eventually(lambda: all_stored(system, bed, 40), 20, "everything stored")
    assert_no_reading_lost(system, bed, 40)

    # Back for 15 s: a HIGH alarm latches (REQ-ALM-04) until a nurse acknowledges it.
    eventually(lambda: system.technical(bed, "MONITOR_LOST", bed.monitor)[0]["condition_cleared"],
               30, "MONITOR_LOST cleared")  # fmt: skip
    system.call("nurse", "POST", f"/alarms/{lost['id']}/acknowledge")
    (done,) = system.technical(bed, "MONITOR_LOST", bed.monitor)
    assert (done["state"], done["resolution"]) == ("RESOLVED", "ACKNOWLEDGED_AFTER_CLEAR")


# ---- step 9: the sensor restarts (F-10) ----------------------------------------------------


@pytest.mark.rule("REQ-MEA-03")
def test_a_restarted_sensor_goes_on_from_its_stored_seq_and_every_reading_is_kept(
    system: System,
) -> None:
    bed = system.equipped_bed(4, {"SN-PO-0004": "PULSE_OXIMETER"})
    started(system, bed)
    for run in (1, 2):
        sensor = system.sensor(bed, "SN-PO-0004", "normal", seconds=8, seed=run).start()
        assert sensor.wait(timeout=60) == 0
        assert '"refused":[]' in sensor.out.read_text(), sensor.out.read_text()
    eventually(lambda: all_stored(system, bed, 16), 15, "both runs stored")
    assert_no_reading_lost(system, bed, 16)
    monitor = system.monitor(bed)
    assert monitor.logged("seq_conflict") == []


# ---- step 9 as it happened in d251: frames arrive, nothing is stored (F-10, d254) -----------


@pytest.mark.rule("REQ-ALM-05")
def test_a_sensor_whose_every_reading_is_refused_raises_sensor_lost_though_connected(
    system: System,
) -> None:
    """What the ward could not see in d251: the sensor CONNECTED, its frames refused, no data.
    REQ-ALM-05 counts stored data, so this is SENSOR_LOST (d254)."""
    bed = system.equipped_bed(6, {"SN-PO-0006": "PULSE_OXIMETER"})
    started(system, bed)
    # As in d251, the second run is shorter than the first: every seq it uses is already held
    # with other content. (A longer one gets past the old seqs and is stored again: the first
    # draft of this test ran 5 s then 60 s, and SENSOR_LOST never came.)
    first = system.sensor(bed, "SN-PO-0006", "normal", seconds=40).start()
    assert first.wait(timeout=90) == 0
    again = system.sensor(bed, "SN-PO-0006", "normal", seconds=35, seed=2, state=False).start()
    eventually(lambda: again.logged("refused", code="SEQ_CONFLICT"), 15, "readings refused")
    (lost,) = eventually(lambda: system.technical(bed, "SENSOR_LOST", "SN-PO-0006"), 25,
                         "SENSOR_LOST raised")  # fmt: skip
    assert lost["priority"] == "MEDIUM"
    assert system.connections(bed)["SN-PO-0006"] == "CONNECTED"  # the connection looks fine
    again.kill()


# ---- step 13: discharge while a sensor is away (F-11) ---------------------------------------


@pytest.mark.rule("REQ-MEA-06", "REQ-SES-03")
def test_a_sensor_away_at_discharge_still_delivers_what_it_measured_before_it(
    system: System,
) -> None:
    """F-11, fixed in d253. Pinned in d252; the fix made it fail at the wait for NOT_PAIRED,
    because the monitor no longer says it, before it ever reached its "looks FIXED" message."""
    bed = system.equipped_bed(5, {"SN-PO-0005": "PULSE_OXIMETER"})
    started(system, bed)
    sensor = system.sensor(bed, "SN-PO-0005", "normal", seconds=60).start()
    eventually(lambda: len(system.readings(bed, "PR")) >= 3, 20, "first readings stored")

    monitor = system.monitor(bed)
    monitor.kill()
    killed = datetime.now(UTC)
    eventually(lambda: len(sensor.logged("connect_failed")) >= 2, 30, "sensor measures, away")
    closed = system.call("nurse", "POST", f"/sessions/{bed.session_id}/discharge").json()
    discharged = parse(closed["discharged_at"])
    assert (discharged - killed).total_seconds() > 3, "the test needs readings in that window"
    monitor.start()
    eventually(lambda: sensor.logged("unpaired"), 30, "sensor told UNPAIRED on its return")

    def measured(reading: dict[str, object]) -> datetime:
        return parse(str(reading["measured_at"]))

    def window_stored() -> bool:
        stored = system.readings(bed, "PR") + system.readings(bed, "SPO2")
        between = [r for r in stored if killed < measured(r) < discharged]
        # one reading per parameter per second, from the kill to the discharge
        expected = 2 * int((discharged - killed).total_seconds())
        assert len(between) >= expected - 2, (len(between), expected)
        assert all(measured(r) < discharged for r in stored), "a reading after the discharge"
        return True

    eventually(window_stored, 30, "readings measured before the discharge stored")
    # It stopped measuring (P-10) but the CLI runs its --seconds out, then ends drained.
    assert sensor.wait(timeout=75) == 0
    assert '"refused":[]' in sensor.out.read_text(), sensor.out.read_text()
    assert sensor.logged("error_from_monitor", code="NOT_PAIRED") == []
