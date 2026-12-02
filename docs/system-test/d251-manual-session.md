# Manual system test, session 1 (d251)

The first time the whole system ran together as separate processes, driven by hand the way a ward would use it. Until now every test started its parts inside one pytest process, with fixed ids seeded by SQL.

- Date: 2026-12-02, 20:06 to 20:18 UTC. Tester: Tuong Hoang. Commit `627450f`.
- Setup: PostgreSQL 16 on port 5433, an empty database migrated with `alembic upgrade head`; backend `uvicorn pulseguard.main:app --port 8000`; one patient monitor `python -m pulseguard.monitor --serial SN-PM-0001 --backend http://127.0.0.1:8000 --buffer SN-PM-0001.sqlite3` with the credential printed at registration; sensors `python -m pulseguard.simulator --connect 127.0.0.1:7600 --device ... --scenario ...`. Everything through the API, as an admin, a technician and a nurse with fake data; the database only read to count rows, and once to find a bed id (F-09).
- Charter: explore one patient's stay from admission to discharge, with the three faults the design promises to survive (sensor leaves, backend down, monitor killed), and look for anything a nurse would see wrong.

## What was done and seen

| # | Step | Expected (source) | Seen | Result |
|---|---|---|---|---|
| 1 | Admin creates unit W1 (CLI), a nurse and a technician (`POST /users`) | 201 | 201 | Pass |
| 2 | Technician registers a monitor and two sensors | 201, a credential only for the monitor | as expected | Pass |
| 3 | Nurse registers a patient and admits them to a bed | needs a bed id from the API | `GET /units` and `GET /overview` are in `openapi.yaml` but answer 404; no route lists beds | **F-09**, bed id read from the database to go on |
| 4 | Nurse assigns monitor, oximeter and respiration sensor | 201 each | 201 each | Pass |
| 5 | Start the monitor | monitor CONNECTED; sensors UNKNOWN until they report (api.md) | as expected, within 6 s | Pass |
| 6 | Oximeter `tachycardia` (90 s), respiration `normal` (90 s) | sensors CONNECTED; PR MEDIUM alarm, escalated to HIGH (prd.md, NEWS2 limits) | CONNECTED within 15 s; MEDIUM at measured 20:08:25.653, HIGH 5 s later; seen in `GET /sessions/{id}/alarms` within 5 s | Pass |
| 7 | Nurse acknowledges the alarm, then presses again | 200 ACKNOWLEDGED, then 409 `ALARM_NOT_ACTIVE` | as expected; history shows MEDIUM, HIGH, ACKNOWLEDGED with the nurse's id | Pass, see O-1 |
| 8 | Sensors finish | SENSOR_LOST DISCONNECTED, sensors LOST | LOST within 8 s; 90 of 90 readings per parameter stored | Pass |
| 9 | Restart the oximeter's simulator (same serial) | readings continue (P-14: a sensor never reuses `seq`) | all 120 readings refused with `SEQ_CONFLICT`, 0 stored; device shown CONNECTED meanwhile | **F-10** |
| 10 | Swap to a new oximeter SN-PO-0002 (unassign, register, assign); stop the backend from second 10 to 40 | monitor buffers and forwards in order when the backend is back (REQ-CON-03) | 66 buffered readings forwarded 3 s after the backend was back; 180 of 180 stored, `seq` 1 to 180 with no gap; PR alarm RESOLVED by the normal readings 10 s after they began | Pass |
| 11 | New oximeter SN-PO-0003; `kill -9` the monitor at second 15 for 26 s | sensor reconnects and resends (P-20); monitor LOST after 15 s without a call (api.md) | still CONNECTED 11 s after the kill, LOST by 21 s; sensor reconnected once; 180 of 180 stored | Pass |
| 12 | Discharge | session CLOSED, devices AVAILABLE | as expected | Pass |
| 13 | Second patient with SN-PO-0004; kill the monitor; discharge while it is down; restart it | readings measured before the discharge are kept (prd.md, closed sessions) | the sensor got `NOT_PAIRED` after reconnecting; its 11 s of readings measured before the discharge were never stored | **F-11** |

Numbers worth keeping: alarm visible in the API at most 5 s after the reading that raised it; backlog of 30 s forwarded 3 s after the backend returned; monitor shown LOST between 11 and 21 s after it died (the rule is 15 s without a call, and the monitor calls every 5 s).

## Findings

- **F-09** The API has no way to find a bed, so admission needs the database. Seven operations in `openapi.yaml` are not implemented (`findings.md`).
- **F-10** The simulator starts `seq` at 1 on every start, against P-14. The monitor refuses everything, correctly, but nobody on the ward can see it (`findings.md`).
- **F-11** A sensor away at discharge loses its last readings of the stay (`findings.md`).
- **O-1** (observation, not a defect) The alarm's `escalated` flag is REQ-ALM-07 (not acknowledged within 120 s). The history calls the MEDIUM to HIGH change "escalated" too. Same word, two meanings, next to each other in one answer. To settle when REQ-ALM-07 is built: name the priority change "raised to HIGH".
- Known and documented, seen again: no technical alarm when a sensor goes silent (REQ-ALM-05, `monitor.md`). After step 8 the PR alarm stayed ACKNOWLEDGED with no data coming in at all.

## Why 759 passing tests did not find these

- F-09: every test admits patients with bed ids seeded by SQL (`tests/ward.py`). A test that seeds its own data cannot find that a user has no way to get that data.
- F-10: every simulator in the tests lives for one test, so no test restarted one. The protocol tests check the monitor's side of P-14, which is right; the sensor's side was never written.
- F-11: the unassignment tests unassign a sensor while the session stays open, and then the backend does report `unpaired_at`. Discharge also ends the monitor's own assignment, which is the case no test had.

All three sit between two parts that were each tested on their own.
