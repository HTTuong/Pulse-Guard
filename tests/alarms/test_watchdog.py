"""The watchdog against a real database: technical alarms from stored data (REQ-ALM-05, d254)."""

import threading
from datetime import timedelta

import pytest

from pulseguard.alarms.watchdog import sweep
from pulseguard.clock import to_wire
from tests.factories import reading
from tests.ingest.bed import Bed, equipped_bed
from tests.ward import NURSE_W1, Ward

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-ALM-05")]


class Stay:
    """One equipped bed, a clock that moves, and a sensor and monitor that act on cue."""

    def __init__(self, ward: Ward) -> None:
        self.ward = ward
        self.bed: Bed = equipped_bed(ward, 1)  # assigned now: the silence counts from here
        self.joined = ward.clock.now()
        self.seq = 0

    def wait(self, seconds: float) -> None:
        self.ward.clock.current += timedelta(seconds=seconds)

    def poll(self) -> None:
        """The monitor's call every 5 s: its heartbeat to the backend."""
        response = self.ward.client(None).get(
            "/api/v1/ingest/pairings", headers={"Authorization": f"Bearer {self.bed.credential}"}
        )
        assert response.status_code == 200, response.text

    def measure(self, sensor: str = "SN-PO-0001", parameter: str = "PR") -> None:
        """One reading measured now, sent at once, with the monitor's poll."""
        self.seq += 1
        response = self.bed.send([reading(sensor, self.seq, self.ward.clock.now(), parameter)])
        assert response.status_code == 200 and response.json()["stored"], response.text

    def live(self, seconds: int, sensors: tuple[str, ...] = ("SN-PO-0001", "SN-RR-0001")) -> None:
        """Seconds of normal life: each sensor measures every second, the monitor polls every 5."""
        for second in range(seconds):
            for sensor in sensors:
                self.measure(sensor, "RR" if sensor.startswith("SN-RR") else "PR")
            if second % 5 == 0:
                self.poll()
            self.wait(1)

    def sweep(self) -> int:
        with self.ward.sessions() as db:
            changed = sweep(db, self.ward.clock.now())
            db.commit()
        return changed

    def alarms(self) -> list[dict[str, object]]:
        rows = self.ward.client(NURSE_W1).get(
            f"/api/v1/sessions/{self.bed.session}/alarms",
            params={
                "from": to_wire(self.joined - timedelta(hours=1)),
                "to": to_wire(self.ward.clock.now() + timedelta(hours=1)),
            },  # fmt: skip
        )
        assert rows.status_code == 200, rows.text
        return [a for a in rows.json()["items"] if a["kind"] == "TECHNICAL"]

    def device(self, alarm: dict[str, object]) -> str:
        names = {v: k for k, v in self.bed.device_ids.items()}
        return names[str(alarm["device_id"])]


@pytest.fixture
def stay(ward: Ward) -> Stay:
    return Stay(ward)


def test_a_sensor_that_sends_nothing_raises_sensor_lost_and_the_others_do_not(stay: Stay) -> None:
    stay.live(16, sensors=("SN-PO-0001",))  # the respiration sensor never sends
    assert stay.sweep() == 1
    (alarm,) = stay.alarms()
    assert (stay.device(alarm), alarm["code"], alarm["priority"]) == (
        "SN-RR-0001", "SENSOR_LOST", "MEDIUM"
    )  # fmt: skip
    assert alarm["started_at"] == to_wire(stay.joined + timedelta(seconds=15))  # never sent
    assert stay.sweep() == 0  # nothing new: the same alarm, not a second one


def test_the_alarm_is_dated_when_the_silence_reached_15_s_not_when_it_was_found(
    stay: Stay,
) -> None:
    stay.live(3)
    last = stay.ward.clock.now() - timedelta(seconds=1)
    stay.wait(40)  # everyone silent, the sweep late
    stay.poll()  # the monitor is back, so the sensors' own silence counts
    stay.sweep()
    started = {stay.device(a): a["started_at"] for a in stay.alarms()}
    expected = to_wire(last + timedelta(seconds=15))
    assert started == {"SN-PO-0001": expected, "SN-RR-0001": expected}


def test_readings_that_are_refused_do_not_count_as_data(stay: Stay) -> None:
    """F-10 at the backend: frames come every second, none is stored, the sensor is lost."""
    for _ in range(16):
        future = reading("SN-PO-0001", 900 + stay.seq, stay.ward.clock.now() + timedelta(hours=1))
        stay.seq += 1
        response = stay.bed.send([future])
        assert response.json()["refused"], response.text
        stay.measure("SN-RR-0001", "RR")
        stay.poll()
        stay.wait(1)
    stay.sweep()
    assert [stay.device(a) for a in stay.alarms()] == ["SN-PO-0001"]


def test_sensor_lost_resolves_after_15_s_of_continuous_data(stay: Stay) -> None:
    stay.live(16, sensors=("SN-RR-0001",))
    stay.sweep()
    stay.live(14, sensors=("SN-PO-0001", "SN-RR-0001"))
    stay.sweep()
    (open_,) = [a for a in stay.alarms() if a["state"] != "RESOLVED"]
    assert stay.device(open_) == "SN-PO-0001"  # 14 s of data is not enough
    stay.live(2)
    stay.sweep()
    (alarm,) = stay.alarms()
    assert (alarm["state"], alarm["resolution"]) == ("RESOLVED", "DATA_BACK")


def test_a_gap_of_more_than_3_s_starts_the_15_s_again(stay: Stay) -> None:
    stay.live(16, sensors=("SN-RR-0001",))
    stay.sweep()
    stay.live(10)
    for _ in range(4):  # the oximeter skips 4 s while the rest goes on
        stay.measure("SN-RR-0001", "RR")
        stay.poll()
        stay.wait(1)
    stay.live(10)
    stay.sweep()
    assert [a["state"] for a in stay.alarms()] == ["ACTIVE"]


def test_a_silent_monitor_raises_monitor_lost_and_no_alarm_for_its_sensors(stay: Stay) -> None:
    stay.live(5)
    stay.wait(30)  # nothing from anyone: the monitor is gone
    stay.sweep()
    (alarm,) = stay.alarms()
    assert (stay.device(alarm), alarm["code"], alarm["priority"]) == (
        "SN-PM-0001", "MONITOR_LOST", "HIGH"
    )  # fmt: skip


def test_monitor_lost_latches_when_the_monitor_is_back_until_acknowledged(stay: Stay) -> None:
    stay.live(5)
    stay.wait(30)
    stay.sweep()
    stay.live(21)  # polls at 0, 5, 10, 15, 20: a run of 20 s
    stay.sweep()
    (alarm,) = stay.alarms()
    assert (alarm["state"], alarm["condition_cleared"]) == ("ACTIVE", True)
    answer = stay.ward.client(NURSE_W1).post(f"/api/v1/alarms/{alarm['id']}/acknowledge")
    assert answer.status_code == 200, answer.text
    (alarm,) = stay.alarms()
    assert (alarm["state"], alarm["resolution"]) == ("RESOLVED", "ACKNOWLEDGED_AFTER_CLEAR")


def test_a_sensor_taken_out_of_the_session_ends_its_alarm_when_it_left(stay: Stay) -> None:
    stay.live(16, sensors=("SN-PO-0001",))
    stay.sweep()
    sensor = stay.bed.device_ids["SN-RR-0001"]
    taken = stay.ward.client(NURSE_W1).delete(
        f"/api/v1/sessions/{stay.bed.session}/devices/{sensor}"
    )
    assert taken.status_code == 204
    stay.wait(5)
    assert stay.sweep() == 1
    (alarm,) = stay.alarms()
    assert (alarm["state"], alarm["resolution"]) == ("RESOLVED", "DEVICE_UNASSIGNED")


def test_two_sweeps_at_once_raise_one_alarm(stay: Stay) -> None:
    """The advisory lock: the second sweep finds it taken and does nothing that round."""
    stay.live(16, sensors=("SN-PO-0001",))
    first = stay.ward.sessions()
    assert sweep(first, stay.ward.clock.now()) == 1  # holds the lock: not committed yet
    results: list[int] = []
    thread = threading.Thread(
        target=lambda: results.append(sweep(stay.ward.sessions(), stay.ward.clock.now()))
    )
    thread.start()
    thread.join(10)
    first.commit()
    first.close()
    assert results == [0]
    assert len(stay.alarms()) == 1


def test_a_sensor_silent_just_before_its_monitor_waits_to_see_whose_silence_it_is(
    stay: Stay,
) -> None:
    """Found by the system test: the last reading is measured about 1 s before the monitor's
    last call that carried it, so when both die the sensor reaches 15 s first. A sweep in that
    second raised SENSOR_LOST for a silence that was the monitor's."""
    stay.live(5)
    stay.wait(0.5)
    stay.poll()  # the monitor's last call, half a second after the last reading
    stay.wait(14.8)  # sensors silent for 15.3 s (last reading at second 4), monitor for 14.8 s
    assert stay.sweep() == 0, [a["code"] for a in stay.alarms()]
    stay.wait(1)
    stay.sweep()
    assert [a["code"] for a in stay.alarms()] == ["MONITOR_LOST"]
