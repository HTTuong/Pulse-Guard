"""Status events from monitors, and the connection status they produce (REQ-CON-05, d250)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any

import pytest

from pulseguard.clock import to_wire
from tests.factories import reading
from tests.ingest.bed import Bed, equipped_bed, later
from tests.ward import NURSE_W1, TECHNICIAN, Ward

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-CON-05")]
PO, RR, PM = "SN-PO-0001", "SN-RR-0001", "SN-PM-0001"


@pytest.fixture
def bed(ward: Ward) -> Bed:
    equipped = equipped_bed(ward, 1)
    ward.clock.current += timedelta(minutes=1)
    return equipped


def event(seq: int, kind: str, device: str, at: datetime) -> dict[str, object]:
    return {"event_seq": seq, "type": kind, "device": device, "at": to_wire(at)}


def events(bed: Bed, *items: dict[str, object]) -> dict[str, Any]:
    response = bed.send([], events=list(items))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def connection(ward: Ward, serial: str) -> dict[str, Any]:
    response = ward.client(TECHNICIAN).get("/api/v1/devices", params={"limit": 500})
    assert response.status_code == 200, response.text
    (device,) = [d for d in response.json()["items"] if d["serial"] == serial]
    result: dict[str, Any] = device["connection"]
    return result


def poll_pairings(bed: Bed) -> None:
    response = bed.ward.client(None).get(
        "/api/v1/ingest/pairings", headers={"Authorization": f"Bearer {bed.credential}"}
    )
    assert response.status_code == 200, response.text


# ---- events are stored once ----------------------------------------------------------------


def test_a_connected_event_is_stored_and_the_sensor_shows_connected_since_then(
    bed: Bed, ward: Ward
) -> None:
    at = later(ward, -5)
    body = events(bed, event(1, "SENSOR_BACK", PO, at))
    assert (body["events_stored"], body["events_duplicates"], body["events_refused"]) == (
        [1],
        [],
        [],
    )
    assert connection(ward, PO) == {"state": "CONNECTED", "since": to_wire(at)}
    assert ward.scalar("SELECT count(*) FROM device_status_event") == 1


def test_a_sensor_never_reported_is_unknown(bed: Bed, ward: Ward) -> None:
    assert connection(ward, RR) == {"state": "UNKNOWN", "since": None}


def test_a_lost_event_after_connected_makes_it_lost_since_that_time(bed: Bed, ward: Ward) -> None:
    lost_at = later(ward, -2)
    events(bed, event(1, "SENSOR_BACK", PO, later(ward, -9)), event(2, "SENSOR_LOST", PO, lost_at))
    assert connection(ward, PO) == {"state": "LOST", "since": to_wire(lost_at)}


def test_events_are_applied_in_event_seq_order_whatever_their_order_in_the_batch(
    bed: Bed, ward: Ward
) -> None:
    events(
        bed,
        event(2, "SENSOR_LOST", PO, later(ward, -2)),
        event(1, "SENSOR_BACK", PO, later(ward, -9)),
    )
    assert connection(ward, PO)["state"] == "LOST"


def test_an_older_event_is_kept_as_history_but_does_not_change_the_status(
    bed: Bed, ward: Ward
) -> None:
    now_at = later(ward, -2)
    events(bed, event(5, "SENSOR_BACK", PO, now_at))
    body = events(bed, event(6, "SENSOR_LOST", PO, later(ward, -30)))  # measured earlier
    assert body["events_stored"] == [6]
    assert connection(ward, PO) == {"state": "CONNECTED", "since": to_wire(now_at)}


def test_connected_again_keeps_the_first_time_it_connected(bed: Bed, ward: Ward) -> None:
    first = later(ward, -20)
    events(
        bed,
        event(1, "SENSOR_BACK", PO, first),
        event(2, "SENSOR_BACK", PO, later(ward, -5)),
    )
    assert connection(ward, PO) == {"state": "CONNECTED", "since": to_wire(first)}


def test_the_same_batch_again_stores_nothing_twice(bed: Bed, ward: Ward) -> None:
    item = event(1, "SENSOR_BACK", PO, later(ward, -5))
    events(bed, item)
    body = events(bed, item)
    assert (body["events_stored"], body["events_duplicates"]) == ([], [1])
    assert ward.scalar("SELECT count(*) FROM device_status_event") == 1


def test_the_same_event_seq_with_other_content_is_refused_and_the_first_is_kept(
    bed: Bed, ward: Ward
) -> None:
    at = later(ward, -5)
    events(bed, event(1, "SENSOR_BACK", PO, at))
    for changed in (
        event(1, "SENSOR_LOST", PO, at),
        event(1, "SENSOR_BACK", RR, at),
        event(1, "SENSOR_BACK", PO, at - timedelta(milliseconds=1)),
    ):
        body = events(bed, changed)
        assert [r["code"] for r in body["events_refused"]] == ["EVENT_SEQ_CONFLICT"]
    assert connection(ward, PO) == {"state": "CONNECTED", "since": to_wire(at)}


def test_one_event_seq_twice_in_one_batch(bed: Bed, ward: Ward) -> None:
    at = later(ward, -5)
    body = events(bed, event(1, "SENSOR_BACK", PO, at), event(1, "SENSOR_BACK", PO, at))
    assert (body["events_stored"], body["events_duplicates"]) == ([1], [1])
    body = events(bed, event(2, "SENSOR_BACK", PO, at), event(2, "SENSOR_LOST", PO, at))
    assert body["events_stored"] == [2]
    assert [r["code"] for r in body["events_refused"]] == ["EVENT_SEQ_CONFLICT"]


def test_event_seq_belongs_to_the_monitor_two_monitors_may_use_the_same_number(
    bed: Bed, ward: Ward
) -> None:
    other = equipped_bed(ward, 2)
    events(bed, event(1, "SENSOR_BACK", PO, later(ward, -5)))
    # Bed 2 was equipped just now: an event from before that would be NO_SESSION.
    body = events(other, event(1, "SENSOR_BACK", "SN-PO-0002", later(ward, 0)))
    assert body["events_stored"] == [1]


def test_two_identical_batches_at_once_store_the_event_once(bed: Bed, ward: Ward) -> None:
    at = later(ward, -5)
    for seq in range(1, 6):  # repeated: one lucky run would prove nothing
        items = [event(seq, "SENSOR_BACK", PO, at)]
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda batch: bed.send([], events=batch), [items] * 4))
        assert [r.status_code for r in results] == [200] * 4, [r.text for r in results]
        bodies = [r.json() for r in results]
        assert sum(len(b["events_stored"]) for b in bodies) == 1
        assert sum(len(b["events_duplicates"]) for b in bodies) == 3
    assert ward.scalar("SELECT count(*) FROM device_status_event") == 5


# ---- refusals ------------------------------------------------------------------------------


def refusal(bed: Bed, item: dict[str, object]) -> str:
    body = events(bed, item)
    assert body["events_stored"] == []
    (refused,) = body["events_refused"]
    return str(refused["code"])


def test_an_unknown_sensor_is_refused(bed: Bed, ward: Ward) -> None:
    assert refusal(bed, event(1, "SENSOR_BACK", "SN-PO-9999", later(ward, -1))) == "UNKNOWN_DEVICE"


def test_a_retired_sensor_is_refused(bed: Bed, ward: Ward) -> None:
    spare = ward.new_device("SN-PO-0777", "PULSE_OXIMETER")
    assert ward.client(TECHNICIAN).post(f"/api/v1/devices/{spare}/retire").status_code == 200
    assert refusal(bed, event(1, "SENSOR_BACK", "SN-PO-0777", later(ward, -1))) == "DEVICE_RETIRED"


def test_an_event_about_a_monitor_is_refused(bed: Bed, ward: Ward) -> None:
    assert refusal(bed, event(1, "SENSOR_LOST", PM, later(ward, -1))) == "NOT_A_SENSOR"


@pytest.mark.parametrize("offset", [61, -86401])
def test_an_event_outside_the_time_window_is_refused(bed: Bed, ward: Ward, offset: int) -> None:
    assert refusal(bed, event(1, "SENSOR_BACK", PO, later(ward, offset))) == "BAD_TIME"


@pytest.mark.parametrize("at", ["2026-11-12T18:53:00", "yesterday", "2026-02-30T00:00:00.000Z"])
def test_an_event_time_without_an_offset_or_that_does_not_exist_is_refused(
    bed: Bed, ward: Ward, at: str
) -> None:
    assert (
        refusal(bed, {"event_seq": 1, "type": "SENSOR_LOST", "device": PO, "at": at}) == "BAD_TIME"
    )


def test_an_event_from_before_the_sensor_was_assigned_is_no_session(bed: Bed, ward: Ward) -> None:
    assert refusal(bed, event(1, "SENSOR_BACK", PO, later(ward, -61))) == "NO_SESSION"


def test_an_event_about_another_beds_sensor_is_not_paired(bed: Bed, ward: Ward) -> None:
    equipped_bed(ward, 2)
    assert refusal(bed, event(1, "SENSOR_BACK", "SN-PO-0002", later(ward, 0))) == "NOT_PAIRED"


def test_a_refused_event_changes_no_status(bed: Bed, ward: Ward) -> None:
    equipped_bed(ward, 2)
    events(bed, event(1, "SENSOR_BACK", "SN-PO-0002", later(ward, 0)))
    assert connection(ward, "SN-PO-0002")["state"] == "UNKNOWN"
    assert ward.scalar("SELECT count(*) FROM device_status_event") == 0


def test_a_lost_from_the_monitor_that_reported_the_sensor_is_taken_even_after_it_was_unassigned(
    bed: Bed, ward: Ward
) -> None:
    events(bed, event(1, "SENSOR_BACK", PO, later(ward, -5)))
    unassign = ward.client(NURSE_W1).delete(
        f"/api/v1/sessions/{bed.session}/devices/{bed.device_ids[PO]}"
    )
    assert unassign.status_code in (200, 204), unassign.text
    ward.clock.current += timedelta(seconds=2)
    body = events(bed, event(2, "SENSOR_LOST", PO, later(ward, 0)))
    assert body["events_stored"] == [2]  # NO_SESSION for anything else: the status must not lie
    assert connection(ward, PO)["state"] == "LOST"
    body = events(bed, event(3, "SENSOR_BACK", PO, later(ward, 0)))
    assert [r["code"] for r in body["events_refused"]] == ["NO_SESSION"]


# ---- whole batch ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "broken",
    [
        {"type": "SENSOR_LOST", "device": PO, "at": "2026-11-12T18:53:00.000Z"},
        {"event_seq": 0, "type": "SENSOR_LOST", "device": PO, "at": "2026-11-12T18:53:00.000Z"},
        {"event_seq": 1, "type": "SENSOR_ASLEEP", "device": PO, "at": "2026-11-12T18:53:00.000Z"},
        {"event_seq": 1, "type": "SENSOR_LOST", "at": "2026-11-12T18:53:00.000Z"},
        {"event_seq": "one", "type": "SENSOR_LOST", "device": PO, "at": "2026-11-12T18:53:00.000Z"},
    ],
)
def test_an_event_that_cannot_be_read_makes_the_whole_batch_400(
    bed: Bed, ward: Ward, broken: dict[str, object]
) -> None:
    response = bed.send([reading(PO, 1, later(ward, -1))], events=[broken])
    assert response.status_code == 400
    assert ward.scalar("SELECT count(*) FROM measurement") == 0
    assert ward.scalar("SELECT count(*) FROM device_status_event") == 0


def test_more_than_100_events_is_400_and_100_with_1000_readings_is_fine(
    bed: Bed, ward: Ward
) -> None:
    items = [event(n, "SENSOR_BACK", PO, later(ward, -1)) for n in range(1, 102)]
    assert bed.send([], events=items).status_code == 400  # maxItems 100 in openapi.yaml
    readings = [reading(PO, n, later(ward, -1)) for n in range(1, 1001)]
    response = bed.send(readings, events=items[:100])
    assert response.status_code == 200, response.text
    assert len(response.json()["events_stored"]) == 100


# ---- reason (architecture.md: SENSOR_LOST, SENSOR_BACK) -----------------------------------


def test_a_lost_event_may_say_why_and_the_reason_is_kept(bed: Bed, ward: Ward) -> None:
    events(bed, event(1, "SENSOR_BACK", PO, later(ward, -9)))
    lost = {**event(2, "SENSOR_LOST", PO, later(ward, -3)), "reason": "NO_SIGNAL"}
    assert events(bed, lost)["events_stored"] == [2]
    assert ward.scalar("SELECT reason FROM device_status_event WHERE event_seq = 2") == "NO_SIGNAL"
    assert connection(ward, PO)["state"] == "LOST"


def test_the_reason_is_part_of_the_event_so_another_reason_is_a_conflict(
    bed: Bed, ward: Ward
) -> None:
    at = later(ward, -3)
    events(bed, {**event(1, "SENSOR_LOST", PO, at), "reason": "NO_SIGNAL"})
    body = events(bed, {**event(1, "SENSOR_LOST", PO, at), "reason": "DISCONNECTED"})
    assert [r["code"] for r in body["events_refused"]] == ["EVENT_SEQ_CONFLICT"]
    body = events(bed, {**event(1, "SENSOR_LOST", PO, at), "reason": "NO_SIGNAL"})
    assert body["events_duplicates"] == [1]


@pytest.mark.parametrize(
    "item",
    [
        {"type": "SENSOR_BACK", "reason": "NO_SIGNAL"},  # a sensor that is back has no reason
        {"type": "SENSOR_LOST", "reason": "BATTERY"},
        {"type": "HEARTBEAT"},  # in the first draft of openapi.yaml; dropped in d250
    ],
)
def test_an_event_with_a_reason_or_type_that_is_not_allowed_is_400(
    bed: Bed, ward: Ward, item: dict[str, object]
) -> None:
    body = {"event_seq": 1, "device": PO, "at": to_wire(later(ward, -1))} | item
    assert bed.send([], events=[body]).status_code == 400
    assert ward.scalar("SELECT count(*) FROM device_status_event") == 0


# ---- the monitor's own status --------------------------------------------------------------


def test_a_monitor_that_never_called_is_unknown(ward: Ward) -> None:
    equipped_bed(ward, 1)
    assert connection(ward, PM) == {"state": "UNKNOWN", "since": None}


def test_a_batch_or_a_pairing_poll_makes_the_monitor_connected(bed: Bed, ward: Ward) -> None:
    poll_pairings(bed)
    assert connection(ward, PM) == {"state": "CONNECTED", "since": to_wire(ward.clock.now())}


def test_a_monitor_silent_for_15_s_is_lost_since_it_was_last_heard(bed: Bed, ward: Ward) -> None:
    heard = ward.clock.now()
    events(bed)
    ward.clock.current = heard + timedelta(seconds=14, milliseconds=999)
    assert connection(ward, PM)["state"] == "CONNECTED"
    ward.clock.current = heard + timedelta(seconds=15)
    assert connection(ward, PM) == {"state": "LOST", "since": to_wire(heard)}


def test_a_monitor_heard_every_5_s_keeps_the_time_it_first_connected(bed: Bed, ward: Ward) -> None:
    first = ward.clock.now()
    for _ in range(12):
        poll_pairings(bed)
        ward.clock.current += timedelta(seconds=5)
    assert connection(ward, PM) == {"state": "CONNECTED", "since": to_wire(first)}


def test_a_monitor_back_after_being_lost_is_connected_since_it_came_back(
    bed: Bed, ward: Ward
) -> None:
    poll_pairings(bed)
    ward.clock.current += timedelta(seconds=40)
    back = ward.clock.now()
    poll_pairings(bed)
    assert connection(ward, PM) == {"state": "CONNECTED", "since": to_wire(back)}


def test_while_its_monitor_is_lost_a_connected_sensor_shows_lost_too(bed: Bed, ward: Ward) -> None:
    connected_at = later(ward, -5)
    events(bed, event(1, "SENSOR_BACK", PO, connected_at))
    heard = ward.clock.now()
    ward.clock.current += timedelta(seconds=20)
    assert connection(ward, PO) == {"state": "LOST", "since": to_wire(heard)}
    poll_pairings(bed)  # the monitor is back: what it said about the sensor holds again
    assert connection(ward, PO) == {"state": "CONNECTED", "since": to_wire(connected_at)}


def test_the_session_view_shows_each_devices_connection(bed: Bed, ward: Ward) -> None:
    at = later(ward, -5)
    events(bed, event(1, "SENSOR_BACK", PO, at))
    response = ward.client(NURSE_W1).get(f"/api/v1/sessions/{bed.session}")
    assert response.status_code == 200, response.text
    by_serial = {d["serial"]: d for d in response.json()["devices"]}
    assert (by_serial[PO]["connection"], by_serial[PO]["connection_since"]) == (
        "CONNECTED",
        to_wire(at),
    )
    assert (by_serial[PM]["connection"], by_serial[PM]["connection_since"]) == (
        "CONNECTED",
        to_wire(ward.clock.now()),
    )
    assert (by_serial[RR]["connection"], by_serial[RR]["connection_since"]) == ("UNKNOWN", None)


def test_a_staff_token_still_cannot_send_events(bed: Bed, ward: Ward) -> None:
    response = ward.as_token(ward.token(NURSE_W1)).post(
        "/api/v1/ingest/batches",
        json={"monitor": PM, "sent_at": to_wire(ward.clock.now()), "readings": [], "events": []},
    )
    assert response.status_code == 403
    assert connection(ward, PM)["state"] == "UNKNOWN"  # a refused call is not a heartbeat


# ---- added after mutation testing (d250) ---------------------------------------------------


def test_two_events_at_the_same_instant_are_applied_in_event_seq_order(
    bed: Bed, ward: Ward
) -> None:
    # A sensor that connects and drops at once gives BACK and LOST with the same time; the
    # older-event rule cannot order them, only event_seq can. Sent in reverse on purpose.
    at = later(ward, -2)
    events(bed, event(2, "SENSOR_LOST", PO, at), event(1, "SENSOR_BACK", PO, at))
    assert connection(ward, PO) == {"state": "LOST", "since": to_wire(at)}


def test_a_sensor_reported_after_its_monitor_was_last_heard_is_lost_from_its_own_time(
    bed: Bed, ward: Ward
) -> None:
    # An event may be up to 60 s ahead of the server clock. Lost "since" must never be before
    # the sensor was even back.
    heard = ward.clock.now()
    back_at = later(ward, 10)
    events(bed, event(1, "SENSOR_BACK", PO, back_at))
    ward.clock.current = heard + timedelta(seconds=20)
    assert connection(ward, PO) == {"state": "LOST", "since": to_wire(back_at)}
