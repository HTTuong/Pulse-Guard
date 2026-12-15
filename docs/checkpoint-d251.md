# Checkpoint after d251: what is built, what is proven, what is next

Written at the end of the device and communication part (d246 to d251), before the test framework part starts. Sources: the code at `627450f` plus the d251 documents, `pytest` on 2026-12-02 (759 passed in 175 s, PostgreSQL 16), `docs/prd.md`, `docs/risk-analysis.md`, `docs/findings.md`, and the manual session `docs/system-test/d251-manual-session.md`.

## Numbers

| | |
|---|---|
| Tests | 759: monitor 208, ingest 101, sensor 77, alarms 72, access 65, protocol 52, devices 51, sessions 41, history 41, simulator 29, labs 11, other 11 |
| Code | 5,334 lines in `src`, 7,377 in `tests` |
| Mutants run (d243 to d250) | 41 + 43 + 38 in the device part alone; every survivor became a test or a written reason |
| Findings | F-01 to F-11. Open: F-09, F-10, F-11 (all from d251) |
| Manual system test | 13 steps, 10 passed, 3 findings that 759 tests had not found |

## Requirements: where each one stands

"Tested" means a test names the requirement or clearly checks it. This was read by hand from the tests, not counted by a tool; a requirement no test names may still be checked without its id.

| State | Requirements |
|---|---|
| Built and tested | SES-01, SES-02, SES-03; DEV-01 to DEV-05; MEA-01 to MEA-06; ALM-01 to ALM-04, ALM-08; CON-01 to CON-05; ACC-01 to ACC-03; VIEW-03; NFR-03, NFR-04 |
| Built, but broken in one case | CON-03 at discharge (F-11); MEA-03 with a sensor that restarts (F-10, the simulator's side) |
| Partly built | ALM-05: the connection status it needs exists (d250), the technical alarm does not |
| Not built | SES-04 (move), SES-05 (6-day retention), ALM-06 (change limits), ALM-07 (escalation after 120 s), VIEW-01, VIEW-02, VIEW-04 (central view) |
| Not measured | NFR-01 (alarm within 5 s plus debounce at 50 sessions) and NFR-02 (50 sessions for 1 hour without loss). d251 saw one alarm in the API within 5 s with 1 session; that is an observation, not a measurement |

Of 40 requirements: 30 built and tested (2 of them broken in one case), 1 partly built, 7 not built, 2 not measured. CON-04 (reconnect with growing waits) is tested inside one process; d251 step 11 was its first check across processes. The missing ones are mostly the central view and the alarm features that sit on top of it.

## Top risks (P1 in `risk-analysis.md`)

| Risk | State | Evidence |
|---|---|---|
| R-ISO-01 wrong patient | Covered for unassignment in an open session; F-11 is the discharge case, where data is lost rather than mixed | pairing tests, `test_pipeline.py` |
| R-STALE-01 old value shown as current | **Open.** No technical alarm, no central view. F-10 showed it live: a sensor CONNECTED with nothing stored | d251 steps 8, 9 |
| R-ALM-01 alarm late or missing | Covered in the engine (debounce, escalation); end to end only by d251's single observation | `tests/alarms` |
| R-ALM-02 latched alarm clears itself | Covered | REQ-ALM-04 tests |
| R-REC-01 readings lost during an outage | Covered in tests and in d251 (180 of 180 through a 30 s backend outage and a monitor kill) | `test_pipeline.py`, d251 steps 10, 11 |
| R-REC-03 no technical alarm | **Open**, same cause as R-STALE-01 | |
| R-REC-05 dashboard shows old values during an outage | **Open**, no dashboard | |
| R-ORD-02 out of order readings | Covered | REQ-MEA-04 tests |
| R-ORD-04 sequence restarted | Covered on the monitor (SEQ_CONFLICT); the sensor side was missing (F-10) | protocol tests |
| R-ISO-02 device in two sessions | Covered, with the race tests of d241 | `tests/devices` |
| R-PROTO-01 malformed messages | Covered by the protocol tests and the mutants of d248 | `tests/protocol` |

## What d251 taught about the test suite

- Every finding was at a seam between two parts that were each tested alone: API and seeded data (F-09), simulator and monitor across a restart (F-10), discharge and pairing (F-11).
- Tests that build their own world with SQL and fixed ids are fast and precise, and they cannot see what a user cannot do. The next part needs at least one suite that only uses what a user or a device has: the API, the CLI, the processes.

## Plan from here

| Lesson | Content |
|---|---|
| d252 | Done: system test harness (`tests/system/`, 5 tests, 4 of 4 mutants caught), F-10 fixed in the simulator, `openapi.yaml` checked against the app (F-09 marked, F-08 corrected) |
| d253 | Done: F-11 fixed in three places (backend, monitor, sensor; the third found by the system test), F-09 fixed with `GET /units` |
| d254 | Done: technical alarms SENSOR_LOST and MONITOR_LOST (REQ-ALM-05) from stored data; migration 0006; watchdog in the backend; 10 of 10 mutants caught |
| d255 | Done: every API answer in the tests checked against `openapi.yaml` (`tests/contract.py`); the first run found 1191 mismatches of 25 kinds (F-12), all fixed; 9 of 9 mutants caught |
| d256 | Done: the central view's API, `GET /overview`, `GET /alarms`, `GET /sessions` (VIEW-01, VIEW-02, the listing part of SES-05); VIEW-04 is the client's part and waits for a client. 23 of 26 mutants caught, the 3 others cannot change behaviour today (findings, d256 note) |
| d257 | Done: the move between beds and units (SES-04), `POST /sessions/{id}/move`; migration 0007 records who moved; F-13 (the newest bed stay was ambiguous at one instant) found by the tests and fixed; 18 of 19 mutants caught, the survivor is a check the database also makes; `GET /sessions` by unit after a move tested (the third d256 survivor) |
| d258 | Done: the protocol test suite, monitor side: every test names its rule, a table of rule to test is generated and checked, P-01 to P-14 and P-18 covered (about 280 cases); F-14 (a list or an object in `type`, `device_type`, `status` or a huge `seq` crashed the connection; a missing `status` gave the wrong code; HELLO `v` unchecked) found by testing every wrong value of every field and fixed; 28 of 29 mutants caught, the survivor is equivalent |
| d259 | Done: the protocol test suite, sensor side and timers: all 20 rules have a test and the pending list is empty; the sensor's existing tests got their rule marks and about 600 cases were added with a scripted monitor (answer wait, window of 50, limit of 1200 with a live connection, reconnection order, wall-clock jumps, every wrong value of every message the monitor sends); F-15 (a sensor never answered rubbish with ERROR and dropped ACKs that came before a bad length) found by the tests and fixed; 38 of 38 mutants caught. Full suite 1713 passed, 8 system tests passed |
| d260 | Done: CI on GitHub Actions (`.github/workflows/ci.yml`, `docs/ci.md`): lint and types, the tests on Python 3.12 and 3.13 with PostgreSQL 17, the system tests every night and on request; 11 tests read the workflow against the project, 15 of 15 changes to it caught; the whole suite checked in a clean virtual environment (1713 passed) |
| d261 | Done: lesson 08/01 of the tracker: `reports/junit.xml` on every run and kept by CI (also on a failure), every test marked with the requirement it is about (`rule("REQ-...")`, 671 test functions; `meta` for the 61 that check the project itself), `docs/traceability.md` with a generated requirement to test table, and `tests/test_traceability.py` (every test marked, every requirement has a test or a reason, the table is current). The first run found that d258/d259 had marked tests with a risk id that does not exist (`R-TIME-01`; now `R-ORD-03`). 35 of 40 requirements have tests; the 5 without are ALM-06, ALM-07 (not built), VIEW-04 (no client), NFR-01, NFR-02 (not measured). Directories stay by module, not `unit/api/integration`: the kind of test is the marks `db` and `system`. 14 of 14 mutants of the new checks caught |
| d262 | Done: lessons 09/01 and 10/01 of the tracker. 09/01: `tests/factories.py` (valid bodies for reading, patient, device; units taken from the rules), `PULSEGUARD_TEST_ORDER=reverse` or `random:SEED` (`tests/ordering.py`), `tests/test_isolation.py`, and `docs/test-isolation.md`; the suite passes in reverse order and with two random seeds, so no test depends on another. JUnit now uses `xunit1`: with `xunit2` pytest dropped nothing but warned on every test (1743 warnings in d261). 10/01: `tests/measurements/test_rules.py`, 83 unit tests without database for every rule of `measurements/rules.py` on both sides of each edge, and three tests added to the alarm engine's; 51 mutants of `rules.py` and `engine.py` checked, the first run left 4 alive (SpO2 upper edge, CLEARED reported again at every reading, a side with only a medium limit), all caught after |
| d264 | Done: lesson 11/01 of the tracker: property-based tests with Hypothesis (`tests/properties/`, 34 tests, profiles `default` and `thorough`) for the measurement rules, the framing, the cursor and the alarm engine against a model; 44 mutants, 1 to 2 alive by chance, each caught by an older example test |
| d265 | Done: lesson 12/01: API tests over a real socket with `httpx` (`tests/api/`, 332 tests): every operation of the spec without or with a wrong token, the wrong kind of credential, and 10 bad bodies. Found F-16 (405 without `Allow`) and F-17 (`/sessions/` gave a 307), both fixed; 9 mutants, 7 caught, 1 equivalent, 1 gap closed |
| d266 | Done: lesson 13/01: `tests/db/test_database_rules.py` (9 tests on a real PostgreSQL): the rules of `database.md` are the constraints that exist, five rules raced on 8 separate connections, and a failure in the middle of a batch stores nothing; 8 mutants, 7 caught, 1 equivalent |
| d267 | Done: lessons 14/01 and 15/01: `tests/protocol/test_wire_conditions.py` (16 tests): frames cut into pieces, a burst, and a link under and over the ACK wait, with a real sensor and monitor; the fault proxy can chop and delay; 7 mutants, all caught |
| d268 | Done: lesson 16/01: Robot Framework project structure (`acceptance/`: resources, libraries, variables by environment, suites, `robot.args`), ADR-003 pytest against Robot, a smoke suite, `tests/test_acceptance_layout.py` (8 checks; a dry run resolves every keyword), the suites in the night job; 12 mutants, 11 caught, 1 equivalent (Robot ignores spaces in keyword names) |
| d269 | Done: lesson 17/01: custom Python keyword libraries `WardLibrary`, `DeviceLibrary`, `MonitorLibrary` (+ `state` and `words`) that control the real simulator and monitor processes in the words of the ward (`Start Sensor With Scenario desaturation For Anna`); a first acceptance suite for REQ-CON-05; tests of the libraries with a fake system (no process), and a keyword document written from the code; 16 mutants, 15 caught and 1 caught after a test was added |
| d270 | Done: lesson 18/01, acceptance suite `02_admission_to_discharge.robot` (REQ-SES-01/02/03/05, DEV-03/05, VIEW-01, CON-05, ACC-03): admission, pairing, monitoring and discharge of one patient, each step checked in the nurse's API and in what the devices show; a sensor registered for nobody is told NOT_PAIRED and none of its readings are taken; a second admission and a shared bed are refused. New keywords for the bed, the central view and the unassigned sensor. Found and fixed in the libraries while running it: tests of one suite share the database, so serial numbers repeated (the counter now never goes back inside a suite) and simulators of an earlier test kept running (now stopped when a test ends); a sensor nobody paired never ends by itself, so it is watched for as long as a paired one measures instead of awaited. 3 of 3 tests pass against real processes; 3 mutants of the product (discharge keeps devices assigned, bed stay not ended, no NOT_PAIRED) all caught; 41 tests of the libraries without a process |
| d271 | Done: lesson 19/01, acceptance suite `03_alarm_lifecycle.robot` (REQ-ALM-01 to 05 and 08, ACC-03) and a fifth keyword library `AlarmLibrary`: a high SpO2 alarm is raised once for however many readings are low, stays ACTIVE after the readings are back (latch) and is resolved by a nurse's acknowledgement (ACKNOWLEDGED_AFTER_CLEAR); a physician's acknowledgement while the condition lasts gives ACKNOWLEDGED and the readings then resolve it (AUTO_RESOLVED), and a second acknowledgement is refused (409); a silent patient monitor raises MONITOR_LOST, which a nurse of another ward, a technician, an admin (403) and a caller with no login (401) cannot acknowledge, and a nurse can; discharge resolves it (DISCHARGED) and the session shows no open alarm; the history of every alarm is checked step by step against the allowed steps, with who, when and why, written in the library on purpose and not read from the product. 3 of 3 pass against real processes. Fixed while writing it: the keyword for `/auth/me` read `id` and the field is `user_id` (found by the first real run). 5 mutants of the product (a high alarm that does not latch, a nurse of another ward who may acknowledge, an acknowledgement that does not name the person, a physician who may not acknowledge, a discharge that leaves alarms open), all 5 caught. 52 tests of the libraries without a process |
| d272 | Done: lesson 20/01, acceptance suite `04_isolation.robot` (REQ-ACC-02, MEA-06, DEV-02, DEV-03, ALM-02, VIEW-01): three patients monitored at once with four sensors in parallel (Anna's SpO2 falls and she has a respiration sensor too, Ben's pulse races, Cleo's are normal): each session holds exactly its own readings (70 of each parameter, none of a parameter she has no sensor for), with its own values, and only its own alarms (one per condition); discharging Anna resolves her alarm and leaves Ben's alarm, readings, devices and place on the central view alone; a second patient is given the very same patient monitor and sensor after a discharge and gets none of what the first one measured, while the first keeps hers and every reading lies inside the stay of its session; a nurse of another ward, a technician and an admin are refused a patient's session, readings and alarms (403) and she is in none of their lists. New keywords for the extremes of a parameter, the takeover of devices, the stay of a reading and who may not see a patient. 3 of 3 pass against real processes at the first run; 3 mutants of the product (a discharge that resolves every patient's alarms, a nurse of another ward who may read a session, a reading attributed to the first session its device ever had), all caught. 74 tests of the libraries without a process |
| After | Robot Framework system tests, fault injection at scale (NFR-01, NFR-02), Playwright |
