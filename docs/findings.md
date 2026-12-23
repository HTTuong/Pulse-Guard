# Findings: PulseGuard

Defects and surprises found while building and testing, with the evidence and what was done. Ids continue across lessons.

## F-01: Discharge fails with 500 when the clock has not moved forward

- Found: 2026-11-16, d240, by a test written for the edge before the fix.
- Steps: admit a patient, then discharge at the same instant, or after the server's wall clock is set back (for example by NTP).
- Result: 500. The database refused the bed stay with `bed_stay_order_ck` (`to_at > from_at`), so the nurse could not discharge the patient at all.
- Severity: High. Discharge is blocked until the clock passes the admission time; the patient stays on the ward list as monitored.
- Fix: discharge time is `max(now, start of the current bed stay)`, logged as a warning when clamped; migration `0002` allows a stay that ends when it starts (`to_at >= from_at`).
- Tests: `test_discharge_at_the_same_instant_as_admission`, `test_discharge_when_the_wall_clock_went_back`.
- Related: R-ORD-03 (clock skew). The same pattern (`assignment_order_ck`) exists on device assignments and is checked in d241.

## F-02: Unassigning a device fails with 500 when the clock has not moved forward

- Found: 2026-11-16, d241, by tests written from F-01: the same constraint pattern existed on device assignments.
- Steps: assign a sensor to a session, then unassign it at the same instant, or after the wall clock is set back.
- Result: 500 from `assignment_order_ck` (`unassigned_at > assigned_at`). The state by action matrix also hit it: its ASSIGNED then unassign cell runs without moving the clock.
- Severity: High. A sensor put on the wrong patient by mistake cannot be taken off at once, and a discharge with such a sensor would fail the same way.
- Fix: unassign time is `max(now, assigned_at)`; migration `0003` allows `unassigned_at = assigned_at`.
- Tests: `test_unassign_at_the_same_instant_as_assign`, `test_unassign_when_the_wall_clock_went_back`, and the matrix cell ASSIGNED, unassign.
- Lesson: when a defect comes from a pattern, search for the pattern. All other order checks in the schema are now `>=` or allow the equal case: `session_closed_fields_ck` already did.

## Note: a race test can pass by luck

- In d241 the session row lock that keeps one sensor of each kind per session was removed on purpose. The test with 10 parallel assignments still passed in 1 of 5 runs.
- The test now repeats the race on 5 sessions. Without the lock it failed 10 of 10 runs; with the lock it passed 5 of 5.

## F-03: Two requirements disagreed about readings of a closed session

- Found: 2026-11-18, d242, while writing the test for a discharge during a backend outage.
- REQ-SES-03 said a reading for a closed session is refused. REQ-CON-03 says no buffered reading may be lost. A monitor that buffered readings measured at 10:00 and delivers them after a discharge at 10:05 cannot meet both.
- Decision: readings measured before the discharge are kept in the closed session's history and never shown as current; readings measured after it are refused with `NO_SESSION`. REQ-SES-03 now says so.
- Test: `test_after_discharge_only_readings_measured_before_it_are_kept`.
- Kind: a requirements defect, found before any code depended on the old wording.

## Note: two layers make one mutant harmless (d243)

- The ingest step runs only newly stored readings through the alarm engine, so a resent batch cannot raise an alarm twice. Removing that filter on purpose did not fail any test.
- The reason: a duplicate is never newer than the last reading the engine judged, and the engine skips such readings by itself. The mutant is equivalent by design, as the open session check in d240 was: the filter saves work, the engine's own order check keeps it correct.
- The race lesson of d241 came back: without the alarm row lock, two nurses acknowledging at once still passed 1 run in 8. The test now has 10 nurses and 3 alarms in turn; without the lock it failed 10 of 10 runs, with it it passed 5 of 5.

## Note: two weak tests found by mutants (d244)

- A token signed with HS512 was refused by its test, but because it lacked claims, not because of its algorithm. A mutant that allowed HS512 survived. The test now signs a complete, valid set of claims with HS256 (accepted) and with HS512 (refused).
- No test deactivated a user without raising `token_version`. Since the API always raises it, a mutant that ignored the `active` flag survived. A deactivation made straight in the database, as in an emergency, would have left the token working. The test now does exactly that.
- Both are tests that passed for the wrong reason. A green test only proves what it checks; mutants show what it does not.

## Note: two tests that checked less than they said (d245)

- A test claimed that rounding bucket widths down would give one bucket too many. Widths are in microseconds, so rounding down makes a bucket less than a microsecond shorter, and its 120 readings over 120 s never reached the extra bucket. A mutant that rounded down survived. The test now fills a 2 s range with 2000 readings one millisecond apart, where the extra bucket does appear.
- Seeded random alarm scenarios never produced a condition that came back after it had cleared. The step is covered by a written scenario instead; measuring which steps the random runs reach is how this showed up.
- One expected time was wrong in a first draft (an alarm resolves at 21 s, not 31 s); the engine's own unit test settled it.

## F-04: The protocol had no error code for a field with a value that is not allowed

- Found: 2026-11-25, d248, while writing the checks of HELLO and MEASUREMENT for the monitor.
- `protocol.md` had `MISSING_FIELD` for an absent field, and `BAD_UNIT`, `BAD_TIME` and `OUT_OF_RANGE` for three particular fields. Nothing covered a `device_type` that does not exist, parameters that do not fit the device type, `seq` of 0 or a text, a `value` that is not a number, or a second HELLO. Each would have had to borrow a code that says something else.
- Decision: a new code `BAD_FIELD` (P-06). The protocol is version 1 of a simulated system that nothing has used yet, so adding a code is not a version change.
- Also written down in `protocol.md` because the code needed a decision: ERROR `NOT_PAIRED` is sent once, not every 5 s (P-09); a `PAIR` frame from a sensor is `UNKNOWN_TYPE`.
- Kind: a specification gap, found by writing the code that has to apply the specification.

## F-05: `"v": true` was accepted as protocol version 1

- Found: 2026-11-25, d248, by a test of wrong version values written before the check was strict.
- Cause: in Python `True == 1` and `1.0 == 1`, so `message["v"] != version` let both through. A sensor that sent `"v": true` was treated as speaking version 1.
- Fix: the version must be the integer itself (`type(v) is int`), and P-07 says so. The test lists `2, 0, "1", null, 1.5, 1.0, true, [1]`.
- Lesson: the same trap exists for any `==` on a decoded JSON value. `seq` and `value` already reject `bool`; `parse_wire_time` accepts only text.

## Note: a limit I assumed was wrong, measured instead (d248)

- I expected a frame of 4096 bytes could nest JSON deeper than Python allows and crash the reader. On 2026-11-25 (Python 3.12.3) `json.loads` read 2048 levels of arrays without error and failed at 10000. A frame of at most 4096 bytes holds fewer than 2048 levels, so a frame alone cannot overflow the parser.
- The `RecursionError` is still caught as `BAD_JSON`, in case a later Python lowers its limit; a test forces it. A second test reads the deepest frame that fits.
- Also checked on the same day: `json.loads` accepts `NaN`, `Infinity` and repeated keys, and turns `1e999` into infinity. The last one is not in P-04 of the first draft and is now refused too.

## Note: what 41 mutants of the monitor showed (d248)

- 41 deliberate breaks of the framing, codec, session, buffer and server code. First run: 33 failed a test and 8 survived. After the new tests: 39 fail a test and 2 survive, both equivalent.
- Equivalent, by design (2): matching a time with `\d` instead of `[0-9]`, and `match` instead of `fullmatch`. `datetime.fromisoformat` rejects digits of other scripts and trailing text itself (checked), so the regex is a first layer and the parser a second. The regex stays strict so the rule reads in one place.
- Missing tests (6), now added:
  - Highest common version: with one supported version, highest and lowest are the same. A test now gives the monitor two versions.
  - A gap of exactly one missing reading: the test used a gap of two.
  - A frame that completes late must start a fresh deadline for the next one; a test that sends frame A late and then frame B late.
  - The silence timer must not be reset by bytes of an unfinished frame.
  - A HELLO without a common version closes the connection (only the session was tested, not the server's handling of `close`).
  - Cancellation must be passed on (`task.cancelled()`), not swallowed.
- Pinned limitation: a reading that arrives late, after its successor, is counted as a gap although nothing was lost (`test_pinned_a_late_reading_is_counted_as_a_gap_when_its_successor_came_first`). The monitor cannot tell late from lost at the moment of arrival; the backend sees the full order by `measured_at`.

## F-06: An ACK with `"seq": true` removed reading 1 from the sensor's outbox

- Found: 2026-11-26, d249, by a test of wrong `seq` values (`99, 0, -1, "1", null, 1.0, true, [1]`) written before the check was strict. The same family as F-05.
- Cause: `isinstance(True, int)` is true and `True == 1`, so `answered(True)` removed the reading with seq 1. The ERROR path already excluded `bool`; the ACK path did not.
- Fix: the ACK path excludes `bool` too. The test now covers both paths and every value above.
- Lesson: after F-05 the rule "never trust `==` or `isinstance(x, int)` on a decoded JSON value" was written down, but not applied to the code that was written next. A list of wrong values per field, run through every path that reads the field, is what catches it.

## Note: a fault the network cannot produce (d249)

- My first test of a silent monitor dropped the monitor's bytes for a while inside a live connection. It hung: the dropped bytes included PAIR, which the monitor sends once, so the sensor never learned it was paired. That is not a protocol defect. TCP never loses bytes in the middle of a live connection; a broken link ends the connection.
- The proxy now has `stall` and `release`: bytes are held and sent in order, like a network that stops for a while. Dropping bytes is kept only for the answers that were in flight when a connection is cut right after.
- Lesson: a fault injector must produce faults the real layer can produce, or a test fails for a reason that has no meaning in production.

## Note: what 43 mutants of the sensor and the unpairing showed (d249)

- 43 deliberate breaks of the backoff, outbox, sensor client, simulator `skip` and the monitor's pairing: all 43 fail a test. 28 of them are caught by the unit tests in under a second; the 15 that need a connection (cutting it, reconnect order, silence, backoff reset, NO_SIGNAL, time moving while unpaired) are caught only by the tests with real sockets.
- Two mutants did not run at first because my pattern did not match the file; the script reports that case, and they were rerun with the right pattern and caught.
- Pinned: readings acknowledged by a monitor are gone after it restarts (`test_pinned_readings_acknowledged_before_a_monitor_restart_...`). Resolved by the disk buffer in d250. Pinned: after pairing again the monitor accepts a reading measured during the unpaired gap, because it only knows the latest state; the backend refuses it.

## F-07: A shutdown during a connection's cleanup lost its SENSOR_LOST event and its close count

- Found: 2026-11-27, d250, by the pipeline test of a monitor restart: the backend showed a sensor CONNECTED after the monitor had stopped.
- Cause: `_cleanup` awaited the connection's background tasks before it counted the close and wrote SENSOR_LOST. When the sensor left and `stop()` came a few loop steps later, the cancel landed on that `await`, and the rest of the cleanup never ran. Reproduced with a script: 10 of 10 times with a pause of 5 loop steps, 0 of 10 with other pauses. The bug was in the d248 code; nothing showed it until d250 needed the event.
- Fix: everything that must happen is done before the first `await`; the waits that follow only tidy up. The test tries every pause from 0 to 30 loop steps, so it does not depend on where the gap happens to be. It failed before the fix (at a pause of 4 in that run).
- Lesson: this is the rule from the asyncio lab (d246) in a new form. "Do cleanup in finally" is not enough when the cleanup itself awaits: an `await` in a cleanup is a place where a second cancel can land.

## F-08: I wrote the status events without reading the contract that already defined them

- Found: 2026-11-27, d250, when updating `openapi.yaml` after the code was done.
- `openapi.yaml` (d238) and `architecture.md` (d236) named the events SENSOR_LOST and SENSOR_BACK, with a reason DISCONNECTED or NO_SIGNAL, and at most 100 a batch. I had written SENSOR_CONNECTED and SENSOR_LOST, no reason, and a limit of 1000 shared with readings.
- Decision: the code was brought to the contract, not the other way round, with one change to the contract and a reason for it. The HEARTBEAT event of the first draft was dropped, because every authenticated call to `/ingest` already shows the monitor is alive, and an event with a sequence number every 5 s would add about 17 000 rows a day for each monitor with no information in them.
- ~~A check now compares the enums of the code with those of `openapi.yaml`.~~ Correction in d252: no such check existed. The sentence described a check I meant to write and did not. It exists since d252 (`tests/test_openapi_contract.py`), and it failed against a code enum with one value added. The API tests planned for d255 will check every response against the spec.
- Lesson: read the contract before writing the code that implements it. A test written from the code checks the code against itself.

## Note: two tests that were wrong, not the code (d250)

- A test took the backend down and counted the stored readings at once. A batch already on its way still landed, so the count was 12 and not 10. The test now waits for that batch first.
- A test unassigned a sensor while the ward clock stood still and the simulated sensor's time ran on. Every later reading was measured after the unassignment, and the backend's NO_SESSION was the right answer. The test now moves the clock past those readings first.
- Both were found by asking what the system should do before changing the test. In both cases the answer was "exactly what it did".

## Note: what 38 mutants of the pipeline showed (d250)

- 38 deliberate breaks of the connection status, event ingest, buffer, forwarder and the monitor's events. First run: 28 failed a test, 8 survived, 2 did not run because my pattern was wrong (the script refuses a pattern that is missing or appears twice). After the new tests all 38 fail a test.
- The 8 survivors and what was added:
  - Two events at the same instant applied out of order. The older-event rule hid it whenever the times differed; a sensor that connects and drops at once gives the same time to both.
  - LOST "since" computed from the monitor alone. Correct only while the sensor's event is older than the monitor's last call; an event may be up to 60 s ahead.
  - The forwarder not starting its backoff again after a success, and the monitor reporting SENSOR_BACK before a sensor was paired.
  - The LOST event on a close losing its reason, and its time not being the last frame. The ward clock never moved in the tests, so "connect time" and "last frame" were the same instant.
  - `event_seq` reused after the newest event row is gone. Nothing deletes events today; the test checks the promise in the code, not today's behaviour.
  - `synchronous=OFF` instead of FULL. Only a power loss shows the difference, so the test checks the setting. This is a configuration check, and it is named as one.
- Seen again: a frozen clock in tests hides every rule that depends on two times being different. The fix is a test that moves the clock between the two events, not a moving clock everywhere.

## F-09: The API gives no way to find a bed, so a nurse cannot admit a patient

- Found: 2026-12-02, d251, manual system test, step 3 (`docs/system-test/d251-manual-session.md`).
- Steps: a fresh system with unit W1 and 12 beds made by the CLI. As a nurse, try to admit a patient: `POST /sessions` needs a `bed_id`.
- Result: no route returns bed ids. `GET /units` ("units with their beds") and `GET /overview` are in `openapi.yaml` and answer 404. Comparing `openapi.yaml` with the running app's routes: 7 operations are specified and not implemented (`GET /units`, `GET /overview`, `GET /sessions`, `GET /alarms`, `POST /sessions/{id}/move`, `PUT /sessions/{id}/limits/{parameter}`, `PUT /absolute-limits/{parameter}`), and none is marked as planned.
- Severity: High for use (admission impossible without database access), none for safety.
- Why the tests missed it: they admit with bed ids seeded by SQL (`tests/ward.py`), so they never needed the route a user needs.
- Status: fixed in d253. `GET /units` returns the units the caller works on (all for an admin) with their beds and whether each is occupied. Its 14 tests failed first (404); then the spec check failed on `/units` still marked `x-planned`, and the mark went. The system tests now admit through `GET /units`, without the database. Six operations stay planned. `api.md` said units were for admins only, which would not have fixed F-09; it now matches the spec.

## F-10: A restarted simulator reuses `seq`, and every reading is refused without anyone on the ward seeing it

- Found: 2026-12-02, d251, step 9.
- Steps: run `python -m pulseguard.simulator --connect ... --device SN-PO-0001` until it ends, then start it again with the same serial.
- Result: the new process numbers from 1 again. The monitor already holds `seq` 1 to 180 of that sensor with other content, so all 120 readings got `SEQ_CONFLICT` and none was stored. Meanwhile the device was shown CONNECTED, no new value came in, and no alarm was raised.
- Two parts:
  - The simulator breaks P-14 ("never reused, not after the sensor restarts, so the sensor stores its last `seq`"): it keeps `seq` in memory only. A defect in a test tool, but it blocks any test that restarts a sensor.
  - The monitor's refusal is right (R-ORD-04: refused instead of thrown away as duplicates), but it is visible only in the monitor's log. For a nurse this is R-STALE-01: a patient who looks monitored while nothing is stored.
- Severity: Medium for the simulator. For the product the risk is R-STALE-01 (Critical), which REQ-ALM-05 is meant to catch. When it is built, "sends nothing for 15 s" must mean "nothing stored", not "no frames": here frames kept arriving.
- Status: simulator part fixed in d252: `--state FILE` keeps the last `seq` on disk before a reading can be sent (`simulator/seqstore.py`). The test of a restart with the store failed with the save removed. The ward-visibility part stays open until REQ-ALM-05.

## F-11: A sensor away at discharge loses its last readings of the stay

- Found: 2026-12-02, d251, step 13; the code was read first, then the run showed it.
- Steps: admit a patient with a monitor and a pulse oximeter. While the sensor measures, kill the monitor. Discharge the patient. Start the monitor again. The sensor reconnects with the readings it measured between the kill and the discharge.
- Result: the monitor answers `NOT_PAIRED` and the sensor never sends them. Stored: 20:16:17.7 to 20:16:27.7 only; the readings measured from 20:16:28 to the discharge at 20:16:39.7 were never stored.
- Cause: discharge also ends the monitor's own assignment. `pairings_for_monitor` then finds no session for the monitor and returns no `unpaired` entries, so the monitor cannot tell "unpaired at 20:16:39.7" from "never paired". Unassigning one sensor while the session stays open works, because the monitor is still in the session and the backend reports `unpaired_at`.
- Requirement broken: prd.md, closed sessions: a reading measured before the discharge but arriving later is kept in the closed session's history (REQ-CON-03).
- Severity: Medium. The end of a stay is lost, and with it possibly the values just before a patient left or was moved, which is when a record is most needed.
- Why the tests missed it: the pairing tests unassign a sensor from an open session; none discharges while a sensor is away.
- Status: fixed in d253, in three places. Each got a test that failed first:
  - Backend: `pairings_for_monitor` pairs a sensor with the monitor for the overlap of their two assignments in a session, so a discharge (or a monitor taken out of a session) reports `unpaired_at` (`tests/devices/test_assignment.py`, 3 of 5 new tests failed first; the other 2 guard against pairing too much).
  - Monitor: a sensor that says HELLO after it was unassigned gets PAIR UNPAIRED with the time, not ERROR `NOT_PAIRED` (`tests/monitor/test_unpair.py`). P-10 now says so.
  - Sensor: after UNPAIRED it sent nothing at all, so what it held from before the unassignment stayed in its outbox for ever, against P-10. Found only by the system test, after the first two fixes: the sensor logged "unpaired", and not one reading of the window arrived (`tests/sensor/test_sensor_network.py`).
  - The pinned system test did not fail with its "F-11 looks FIXED" message. It failed earlier, at its wait for NOT_PAIRED, because the fix removed that message. A pinned test can flip at any of its steps; I now read where it failed before trusting why. It is now `test_a_sensor_away_at_discharge_still_delivers_what_it_measured_before_it`.

## Note: the system test harness and its own first bug (d252)

- The first run of the automated system tests failed: "all 140 readings stored" saw 50 of 70 per parameter. The sensor's own summary said 140 stored. The backend was right; the harness read one page of `GET /sessions/{id}/measurements`, which pages at 50 by default (api.md). The harness now follows `next_cursor`.
- The same 50 showed up in the manual session of d251 (`trend PR` printed "50 points" after 86 s of readings), and I did not notice, because the counts I recorded came from the database. A number that is a round default is worth a second look.
- The F-11 test is pinned, not red: the suite stays green, and the test fails with "F-11 looks FIXED" when the fix lands (d253).

## Note: what the technical alarms of d254 found on the way

Found while building, before any commit, so not numbered findings; kept because each one changed the design.

- **SENSOR_LOST counts stored data, not frames.** Decided from F-10: the alarm had to catch a sensor that is connected and sends, while nothing is stored. The system test now runs d251's step 9 again (a restarted sensor without `--state`) and gets SENSOR_LOST with the sensor shown CONNECTED.
- **A race between two clocks, found only by the system test.** The last reading of a sensor is measured about a second before the monitor's last call that carries it. When the monitor died, the sensor's 15 s were up first, and a sweep in that second raised SENSOR_LOST for a silence that was the monitor's. The unit rules and the database tests passed; the killed-monitor system test failed. The rule now: a sensor's silence is its own only if the monitor called after the sensor's 15 s were up. A database test sets up the exact second (`test_a_sensor_silent_just_before_its_monitor_waits_to_see_whose_silence_it_is`) and failed before the change.
- **My first system test of F-10 could not fail the way it should.** It ran the first sensor for 5 s and the restarted one for 60 s. Only the first 10 seqs were taken; from seq 11 the restarted sensor's readings were new and stored, so there was data and no alarm. d251 had a long first run and a short second one. A test that reproduces a bug has to reproduce its conditions, not its name.
- **An assert that could not fail.** A first draft of a database test compared a value with itself (`x == ""[:0] + x`). Ten mutants of the rules and the watchdog, one at a time, each failed at least one test (`tests/alarms`); that assert would not have.

## F-12: `openapi.yaml` and the served API disagreed in 25 ways that 817 passing tests did not see

- Found: 2026-12-04, d255, on the first run with every API answer in the tests checked against the spec (`tests/contract.py`, hooked into `Ward.client`).
- Result: 1191 answers did not match, of 25 kinds. Almost all were errors in the spec, not the code:
  - `Patient` and `Limits` were `allOf` of their input schema plus `id`/`changed_at`, and the input schema had `additionalProperties: false`, so no answer could ever be valid. The closure is now `unevaluatedProperties: false`, which sees through `allOf`; `Patient` and `Limits` are written out in full.
  - `POST /devices`: the description `shown once, null for a sensor` was unquoted, so YAML read the comma as the end of the value and made a property named `shown once`. `credential` is now `[string, "null"]`. `openapi-spec-validator` accepted it: it is a valid schema, it just says something else. A test now runs that validator on the spec (`test_the_spec_itself_is_valid_openapi_3_1`), which is the floor, not the check.
  - `GET /ingest/pairings`: the spec had a `pairing` field per sensor; the backend sends the serial and the monitor builds the pairing id (`serial@monitor`). The spec now says so.
  - 26 status codes the API answers with were not listed: 401 on every operation with a user token, 403 on `GET /units` and both `/ingest` operations, 400 on `GET /devices`.
  - One was the code ahead of the spec: resolution `DEVICE_UNASSIGNED`, added in d254, was missing from the enum. d252's enum test did not see it, because `AlarmOut.resolution` was a plain `str`. The alarm fields are now `Literal` types and the answer is built with `model_validate`, so the enum test reads them and a value outside the enum fails in the backend.
- Severity: Low for the product (nothing reached a patient), High for the spec as a document: a client generated from it could not have read one patient, one set of limits, or a new monitor's credential.
- Why the tests missed it: they assert what the test is about (a status, a field) and nothing about the rest of the answer. The spec was checked for being valid OpenAPI and for its enums, never against an answer.
- Status: fixed in d255; the full suite runs with the check on and fails on any mismatch. The check is stricter than the spec on one point: a field the spec does not declare fails it (the spec stays open for clients; the server sends only what is written). That strict mode found no further field.
- Mutants: 9 changes to code or spec, one at a time; each failed a test with the contract message. One first survived because I ran it against `tests/sessions`, which never reads a session's devices; against the tests that do (`tests/ingest/test_events.py`) it failed. Covered: a field added in the code (bed, alarm, a session device inside an `allOf`), a required field dropped, a field renamed or retyped in the spec, a status removed from the spec, an enum value removed.

## Note: the central view, d256

No numbered finding: the tests were written first and failed for the right reason (404 on all three routes, and the spec test saying three operations were neither served nor planned).

- **Stale is judged by the server's clock.** `stale` is true when a value is more than 15 s older than `server_time`; 15 s exactly is current. A test pins both sides (15 s, 15 s plus 1 µs), and the system test saw a real sensor's last value turn stale between 15 and 16 s after it was measured. R-STALE-01 now has its API side: an old value is never sent as current. Its client side (REQ-VIEW-04) needs a client.
- **My system test was a second early.** It read the last value as soon as the simulator exited, but the monitor forwards what it holds about a second later, so a newer value arrived after the test had read the "last" one. The test now waits for all 12 readings first. The same seam as F-10 and F-11: the sensor's end is not the backend's end.
- **26 mutants, 23 caught.** The 3 that survived change nothing a user can see today:
  - The overview and the alarm list ask for an open session and for a bed stay that has not ended. Discharge does both in one transaction, so either check alone gives the same answer; removing one survives. Kept as two layers on purpose, as in d243.
  - `GET /sessions` places a session in the unit of its newest bed stay. Taking the first stay instead survives, because nobody can move a patient yet. d257 (SES-04) must test the list after a move.
- One mutant was not a mutant: it called a function that does not exist, so it "failed" with a NameError. Replaced by one that builds the alarm cursor without the state filter, which the cursor test caught. A mutant that crashes proves nothing about the tests.

## F-13: a patient moved at the instant of admission was still placed in the old bed

- Found: 2026-12-05, d257, by the first run of `tests/sessions/test_move.py`, written before the move existed. 3 of 22 tests failed after the move was built: a move at the instant of admission, a move after the clock was set back, and 10 parallel moves of one patient.
- Cause: the code that decides which unit a session is in took the newest bed stay by `from_at` alone, in three places (reading a session, the unit of an alarm or a trend, `GET /sessions`). A move at the same instant as the admission leaves a stay that ends when it starts (allowed since d240), so two stays share `from_at` and PostgreSQL may return either. The session answered with its old bed, the nurse of the new unit got 403, and a second move ended the wrong stay, which `bed_stay_no_overlap_per_session` refused. The same happens when the clock is behind, because the move is dated at the start of the current stay, and with a fake clock in the parallel test, where every move has the same time.
- Latent since d240, unreachable until a session could have two stays.
- Status: fixed in d257. One ordering, `NEWEST_STAY_FIRST` in `models.py`: latest `from_at`, then the open stay, then the later end. All three places use it. Each of the 4 mutants that dropped or reversed the tie rule, in one place at a time, failed `test_a_move_at_the_instant_of_admission`.
- Open: three moves at one instant and then a discharge at that instant leave closed stays that are equal in every time, and the "last bed" of that closed session is then either of them. Not reachable in practice with a real clock.

## Note: the move between beds, d257

- **A move needs a nurse of both units.** The one who moves the patient must work on the unit the patient is in and on the unit of the new bed, as admission needs the bed's unit. The alternative, any nurse of the old unit, would let a nurse place a patient in a unit she cannot then see.
- **Devices are not touched.** A reading belongs to its session through the sensor's assignment (REQ-MEA-06), not the bed, so a move has nothing to do with the devices. The system test moves a patient while a pulse oximeter measures: 16 of 16 seconds stored in the one session, 5 or more of them measured after the move, the devices CONNECTED in the move's answer.
- **The session row is locked by the move and by the discharge.** Both end the current bed stay. Without the lock in the move, 10 parallel moves of one patient were not all carried out (409 `SESSION_CHANGED` or a 500, in three runs); without it in the discharge, a move and a discharge at once gave a 500 in 5 of 5 runs. With both locks the moves run one after another and all succeed. `SESSION_CHANGED` maps the per-session exclusion constraint, so if the lock is ever lost the answer is a 409 rather than a 500. The discharge race is caught by a 500, not by the check it was written for (a closed session with an open stay): the race does not get that far.
- **Who moved is recorded.** Migration 0007 adds `bed_stay.started_by`. Old rows take the admitting user, which is right because every earlier stay began with an admission. A migration test fills a database at 0006 and upgrades it. The check scripts (`docs/db/schema-checks.sql`, and the draft they also run on) now give the column. No endpoint lists the stays yet.
- **19 mutants, 18 caught; 1 more in the system test.** The survivor removes the check that the new bed is free in code. The exclusion constraint then refuses the insert with the same 409 `BED_OCCUPIED`, as for admission (d243). Kept as two layers on purpose. Unassigning the devices on a move was also run against the system test, which failed (no devices in the answer).
- d256's third survivor is covered: placing a session by its first stay now fails `test_after_a_move_to_another_unit_its_staff_see_it_and_the_old_unit_does_not`, which reads `GET /sessions` of both units after a move.

## F-14: a list or an object in one field crashed the monitor's connection, and four more checks were missing

- Found: 2026-12-09, d258, by "one field, every wrong value": for each field of each message, the test gives every kind of wrong value (text, number, `null`, list, object, huge integer, `true`) and demands one answer, ACK or ERROR with a code from the list, and never an exception. The probe found 17 (field, value) cases that crashed; the first run of the new tests failed 16 of 270.
- Cause: four places compared a value with a set or a dict before checking that it was text or a number: `type`, `device_type` in HELLO, `status` in HEARTBEAT (a list is not hashable, so the lookup raised), and `seq` of 2^63 or more (too big for the database column). The connection closed with `internal_error`, the sensor resent, and the same frame closed it again, a loop that kept one sensor off the monitor.
- Also found: a HEARTBEAT without `status` answered BAD_FIELD, where P-06 says MISSING_FIELD; the `v` of HELLO was not checked at all, so `"v": "x"` was accepted.
- Latent: no data lost, and other connections kept working. It stopped one sensor, which is what R-PROTO-01 names.
- Status: fixed in d258. Each of the four crashes has a mutant that puts it back, and each failed the test. P-04, P-05, P-06, P-07 and P-14 now say what the code does (a nested body is BAD_JSON, a non-text `type` is BAD_FIELD, `seq` runs from 1 to 9223372036854775807, "the same content" is the stored value).
- Lesson: R-PROTO-01 was marked covered after d248, which had mutants and hand-picked bad values. Four crash paths were missed because the values were picked by hand. Generating the wrong values from the field list found them in the first run.

## Note: the protocol test suite, monitor side, d258

- **Every test names its rule.** `@pytest.mark.rule("P-xx", ...)` on a test, and `tests/protocol/rulemap.py` reads the marks (no import needed) and builds the table in `docs/protocol-tests.md`. A test fails if the table is out of date, if a rule has no test and is not on the pending list, or if a test names a rule that does not exist.
- **P-01 to P-14 and P-18 are covered; P-15, P-16, P-17, P-19, P-20 are pending** (the sensor side, d259). They are on a list that the coverage test checks: a pending rule that gets a test must leave the list.
- **Most cases run on `Session`, which has no I/O,** so about 280 cases take seconds. TCP is used only for what needs a socket: framing, the HELLO timeout, and NOT_PAIRED.
- **29 mutants, 28 caught.** The survivor is an equivalent one (see `protocol-tests.md`).
- Full suite: 1113 passed, 8 skipped (the system tests, which need `PULSEGUARD_SYSTEM_TESTS=1`).

## F-15: a sensor never told the monitor that a frame was rubbish, and threw away the answers that came before a bad length

- Found: 2026-12-10, d259, by reading P-02 and P-04 as rules for the receiver, which is either side ("ERROR (both directions)"), and writing the test first. d258 had tested only the monitor as receiver. 5 tests failed before the fix: rubbish frames (1), a bad length of 0, 4097 and 2^32 - 1 (3), and answers in the same read as a bad length (1).
- Cause: in the sensor's read loop a frame that is not JSON was skipped with the comment "nothing to answer", and a bad length closed the connection at once. Neither sent the ERROR the document asks for. The decoder returns the frames that were whole before a bad length ("they arrived intact and were valid"), but the sensor left the loop before it looked at them, so an ACK that came in the same read as a bad frame was lost.
- Effect: small and latent since d249. A monitor that sent rubbish got no ERROR from the sensor, so it had nothing in its log to find the cause by. A lost ACK meant the reading was sent again and answered DUPLICATE, so no reading was lost or stored twice.
- Status: fixed in d259. The sensor sends ERROR `BAD_JSON` and goes on, sends ERROR `BAD_LENGTH` and closes, and reads the frames before a bad length first. The monitor logs an ERROR from a sensor and does not answer it, so two sides cannot answer each other for ever. Each of three mutants that puts the old behaviour back failed a test.
- Lesson: "the receiver" in a rule means both sides. A rule is tested once per receiver, not once.

## Note: the protocol test suite, sensor side, d259

- **All 20 rules have a test; the pending list is empty.** The sensor already had about 80 tests from d249 to d251. They got their rule marks (no test was changed), and 600 cases were added in `tests/protocol/test_sensor_rules.py` for what they could not show.
- **The proxy could not keep a connection alive and silent at once.** To test the answer wait, the window of 50 and the limit of 1200 on the wire, the monitor must send heartbeats and answer nothing. A proxy that drops the answers also drops the heartbeats, and the sensor then closes the connection as silent. `ScriptedMonitor` does exactly what a test says: it pairs, sends heartbeats and answers only what the test gives it.
- **P-17's last sentence had no test.** "The limit counts at all times, not only while disconnected" was written in d247 after a thought experiment, and checked only on the outbox with no connection. Now a monitor that sends heartbeats and answers nothing is on the wire: the queue stays at the limit, the oldest are dropped and counted, the sensor stays connected.
- **Time is read on the wire, with the monotonic clock.** The first resend of a reading comes 3 s (scaled) after its first send, not before and not much later, and each resend starts the wait again. A jump of the wall clock of a day forward or an hour back neither fires nor stops it (P-18, the sensor's side).
- **A wrong value in every field of every message the monitor sends** (6 kinds, 18 values): no crash and no wrong answer to a reading. Nothing found; this side was already sound.
- **38 mutants, 38 caught** (outbox, backoff, sensor). In the first run 34 of 35 were caught. The survivor changed the first value of the silent timer to the wall clock; every older test had frames flowing, and the first frame resets that value, so it never mattered. A test with a monitor that accepts and says nothing killed it.
- Full suite: 1713 passed and 8 skipped; with `PULSEGUARD_SYSTEM_TESTS=1` the 8 system tests passed too.

## F-16: a 405 answer had no `Allow` header

- Found: 2026-12-14, d265, by the first run of the API tests over a real socket (`tests/api/test_wire.py`): `DELETE /overview` gave 405 as a problem, but with no `Allow` header. RFC 9110 requires `Allow` on every 405.
- Cause: the handler for framework errors (`errors.py`) built a new answer from the status and the text and dropped the headers the framework had chosen, `Allow` among them.
- Effect: small. A client could not learn from the answer which methods a path has. No data was touched.
- Status: fixed in d265. The handler passes the headers of the framework's error on. A mutant that drops them again fails the test.

## F-17: `/sessions/` (with a slash) answered 307, not 404 as a problem

- Found: 2026-12-14, d265, in the same run. The contract hook failed on "path not in the spec": the answer was a 307 redirect to `/sessions`, and `docs/api.md` says every error is a problem document.
- Cause: the framework redirects a path with a trailing slash to the one without it unless told not to. It did so before authentication, for anybody.
- Effect: small. A client got a redirect for a path the spec does not have, with a `Location` built from the request's host. Nothing was stored or shown.
- Status: fixed in d265 with `redirect_slashes=False`. `/sessions/` is now 404 `NOT_FOUND`. A mutant that turns the redirect back on fails the test.
- Lesson for both: tests through a real connection and a contract hook on every answer see what a framework does on its own, which tests that call the app in the same process through `TestClient` and look only at the answers they ask for do not.

## Note: property tests and API tests, d264 and d265

- **Property tests (lesson 11/01, `tests/properties/`, 34 tests).** Hypothesis 6.173.3 with two profiles (`PULSEGUARD_HYPOTHESIS=thorough` runs 2000 cases, the default 100). They hold laws, not examples: a value is stored with one decimal and the stored value is within 0.05 of the sent one; times round-trip; a frame cut in any way gives the same frames; a bad length keeps the frames before it; an arbitrary text as a cursor gives only 400 `INVALID_CURSOR`; and the alarm engine, checked against a model written in the test from the numbers in `api.md` (5 s, 10 s, 10 s, 15 s, written as literals, not imported). Strategies are biased toward the edges, and a test per kind of change uses `find` to prove the generator reaches RAISE, ESCALATE, CLEARED, RECURRED and RESOLVE.
- **44 mutants of the property tests: 1 to 2 survive on a run, by chance.** The `SPO2` upper edge of 101 (the unit tests of d262 catch it) and `at <= last_at` versus `<` (an example test in `tests/alarms/test_engine.py` catches it). The first run left 22 alive; the cause was that the model imported the engine's own constants and that the generators drew independent readings, so a stretch above a limit long enough to matter was rare. Both were fixed in the tests.
- **API tests (lesson 12/01, `tests/api/`).** A real uvicorn server on a socket and `httpx.Client`. Every operation of `docs/openapi.yaml` is asked without a token, with garbage, with a wrong header form, with the wrong kind of credential (device credential on a staff path and the other way round), and with 10 kinds of bad body: never a 5xx, never a stack trace or SQL in the answer, always a problem document. Also on the wire: unknown path and wrong method, 60 requests on one connection, a batch over 1 MB (413 before the body is read), a 100 KB header, and a token from before a `token_version` bump.
- **9 mutants of the API behaviour: 7 caught, 1 equivalent** (no token read as an empty token, same 401), **1 was a gap** (the `token_version` check had no test over the wire; the test was added and kills it).

## Note: the database rules and the wire conditions, d266 and d267

- **Database rules on a real PostgreSQL (lesson 13/01, `tests/db/test_database_rules.py`, 9 tests).**
  - `docs/database.md` lists the rules the database keeps. A test reads that table and checks each named constraint or index exists in a database built by the migrations; another goes the other way and fails for a constraint of the schema that the document does not name. The seven constraints that are real but not one of the ten rules are on a list with a reason, which may only get shorter.
  - Five rules are raced on 8 separate connections released by a barrier, with no application in between: one stored reading per device and seq, one unresolved alarm per condition, one open session per patient, one session per bed (and the index change of migration 0006: a resolved alarm does not block the next, a second device has its own). Exactly one writer gets in and the other seven are refused by the named constraint.
  - A trigger makes the write of the alarm engine's state fail after the readings of a batch were inserted. The answer is 500 `INTERNAL` with nothing of the failure in it, no reading is stored, and the same batch sent again is stored as new, not answered DUPLICATE. This is the "one transaction" rule of `database.md`, shown by breaking it.
  - Nothing found. 8 mutants of the migrations and the document: 7 caught, 1 equivalent (the index in `0001` is dropped and made again by `0006`). A mutant that commits half way through `ingest` fails the transaction test.
- **Framing, order and time on a slow or cut link (lessons 14/01 and 15/01, `tests/protocol/test_wire_conditions.py`, 16 tests).** The fault proxy got two settings: `chop(direction, size)` and `delay(direction, seconds)`.
  - Every frame cut into pieces of 1, 2, 5 or 17 bytes, in either direction or both: all readings arrive once, no ERROR on the wire, one connection, no resend.
  - A burst: the sensor's frames held for longer than the ACK wait and then released in one go. Every reading is stored once.
  - A round trip of 0.06 s under an ACK wait of 0.15 s gives no resend at all. Answers delayed to 0.3 s give resends, DUPLICATE answers on the wire, each reading stored once, nothing refused.
  - Resends that overtake new readings after three cut connections: everything is kept, no gap.
  - Nothing found. 7 mutants of the decoder, the outbox and the buffer: 6 caught here; the seventh (a bad length of 4 bytes waits for a fifth) is caught by the older test of P-02. The sensor counts only the first answer to a `seq`, so a test about DUPLICATE reads the wire, not the sensor's counter.

## Note: a race test that failed once on CI, d273

- **What happened.** The push of lesson 20/01 failed on GitHub for Python 3.13 (3.12 passed, and the same tests passed 2320 times on my machine): `test_one_bed_holds_one_session_whoever_moves_in_when` got `DeadlockDetected` from seven of its eight writers in place of the named constraint. The test raced 8 raw inserts into `bed_stay`, which is guarded by an EXCLUDE constraint.
- **What it means.** Inserts that conflict on an exclusion constraint wait for each other, and PostgreSQL breaks a cycle by aborting some of them with a deadlock error. I did not look this up in the PostgreSQL documentation and could not reproduce it in 12 runs here, so the explanation is from the CI log only. The rule itself held: one row, one winner, no overlap.
- **The change.** The test now asks for one winner, losers refused by the constraint or by a detected deadlock, and exactly one `bed_stay` row for the bed. The other four races (unique indexes) are unchanged.
- **Not checked.** Whether two nurses admitting two patients to one bed at the same instant can get a 500 from a deadlock through the API. The API test with 10 parallel admissions to one bed (`tests/sessions/test_admission.py`) passes and gives 201 once and 409 BED_OCCUPIED nine times, but a deadlock may be rare enough not to show in it.

## F-18: a database that could not be reached was answered as 500 `INTERNAL`, the same as a bug

- Found: 2026-12-17, d278 (lesson 26/01), by the first fault test with the database cut (link C of `docs/fault-injection.md`). `GET /health` said 503 `degraded`, every other path said 500 `INTERNAL`. The unit test `test_unexpected_error_is_500_without_internals` had written this down as the wanted result.
- Steps: cut the link between the backend and PostgreSQL; ask any path that needs the database.
- Result: 500, the same body as for a defect. A client cannot tell "try again in a moment" from "the code is broken", and a person on call is told the backend is faulty when only its database is away. The monitor's forwarder kept the batch either way (it keeps on any 5xx), so no reading was lost.
- Severity: Medium. Nothing was lost; the answer was wrong for every client that is not the monitor, and for whoever reads the logs.
- Fix: a connection failure of the database (`OperationalError`, `InterfaceError`) is 503 `DATABASE_UNAVAILABLE` with `Retry-After: 5`, a problem document with no SQL, address or driver in it, and a warning in the log. A real defect is still 500. `docs/api.md` lists the code.
- Tests: `tests/test_errors.py` (503 and its body; a real bug is still 500), suite `09_database_unavailable` (over a real connection: the API, the health check, and the monitor's log say 503, never 500). A mutant that restores the generic 500 fails both.

## F-19: after a database outage longer than 15 s the backend raises technical alarms for devices that were fine

- **Fixed 2026-12-23 (lesson 37/02), option (a), decided by Claude on Tuong's instruction to follow best practice.** The watchdog stores when it last ran (`watchdog_state`, migration 0008). A round that finds the last one more than 5 s old knows that the backend was away (an outage, a restart, a pause) and for 35 s (longer than the monitor's 30 s wait) raises no new silence; open alarms are not touched, and a device still silent when the grace ends is raised then, dated by its own silence. The state is in the database, so a second process or a restart knows the same. Price: a real loss that began during the grace shows up to 35 s later. Tests: `tests/alarms/test_watchdog_grace.py`; FI-13 asserts no MONITOR_LOST again. Why not (b): a high alarm that appears and resolves at once teaches nurses to ignore alarms. Why not (c): the ward is where it hurts.

- Found: 2026-12-17, d278 (lesson 26/01), in the same run. Not fixed; the decision is the product owner's (see below).
- Steps: a monitor and a sensor work; cut the database for 20 s; restore it.
- Result:
  - The monitor's calls failed with 503, so the backend stored no call for 20 s. When the database came back it raised MONITOR_LOST (high) for a monitor that had been working all along, dated 15 s after its last stored call. It is latched: it stays until a nurse acknowledges it (REQ-ALM-04).
  - The monitor waits up to 30 s between tries (ADR-004), so for up to that long after the database is back the backend still holds no new readings. A sweep in that time found the sensor silent and raised SENSOR_LOST (medium); when the buffer arrived the alarm was resolved `DATA_BACK` in the same instant (`started_at` equal to `resolved_at`). Seen in one run of a probe; whether it appears depends on the timing of the sweep and the monitor's backoff, so the suite does not assert it.
  - No reading was lost and the readings are continuous in measured time; only the alarms are wrong.
- Why it follows the rules: REQ-ALM-05 says an alarm is raised when a device sends no heartbeat or data for 15 s, and "sends" is measured on what the backend **stored**. The backend cannot tell "the device was silent" from "I could not write".
- Severity: Medium for one ward, higher for several: every monitor of the ward raises a high alarm at the same moment, which is alarm fatigue (R-ALM-04) at the moment the nurses most need to trust the screen.
- Options, not decided: (a) a grace period after the sweep itself had a gap (the sweep runs every second, so a gap of its own is known) during which silence is not raised, at the price of a real loss being shown up to the grace later; (b) raise, but resolve at once and never latch an alarm whose silence was the backend's; (c) leave as is and write it in the operating notes. The test of FI-13 states the present behaviour (one MONITOR_LOST, latched, acknowledged by a nurse) so that a change is a deliberate one.
- Related: R-REC-06, R-REC-05.

## F-20: a database that hangs hangs the backend's requests, with no limit

- Found: 2026-12-17, d278, by the second fault of the lesson (a silent link, FI-14). Not fixed.
- Steps: put `timeout 0` on both directions of the link between the backend and PostgreSQL, then call `GET /health`.
- Result: no answer in 40 s (the client's limit). A new connection fails after 2 s (`connect_timeout`), but a connection that is already open and silent is waited on for ever: the driver has no read timeout, and the server-side `statement_timeout` cannot help when the server is not reachable. The monitor gives up after 10 s and sends again, and the requests that waited complete when the link is back, so every reading is stored once (the resend is answered `duplicate`). The backend works again as soon as the link does.
- Severity: Low to Medium. The data is safe. Each hung request holds one worker thread; with the ward's few monitors the limit of 40 threads is not near, but a long hang with many monitors could use them all.
- Not fixed because a limit that works for a silent peer needs a keepalive or a watchdog around each call, and a PostgreSQL that hangs for minutes without closing the connection is rare. `tcp_user_timeout` and keepalive settings would end a dead host, not a silent proxy. Written in `docs/fault-injection.md` as a known limit.

## F-21: `GET /overview` asked the database about each patient, one at a time

- Found: 2026-12-18, d284, lesson 32/01, by the load test of the central view (`docs/performance.md`).
- Steps: a ward of 50 patients, `GET /overview` from 1, 5, 10, 20 and 40 open views, every 2 s (ADR-005).
- Result: the answer took 280 ms (median) for 1 view, 1.4 s for 10, 4.0 s for 20 and 8.6 s for 40, and the server did not get faster as views were added (3.2 answers a second at most). Counting the statements of one call: 354 for 50 patients, 7 for every patient, so 600 ms of the database's time at a few viewers.
- Severity: High for REQ-VIEW-04 and REQ-NFR-01. With 10 nurses looking, the central view was already seconds behind.
- Fixed: the newest values, the devices, the patients and the connection rows are each asked for once for all patients (`current_values_many` with a LATERAL query that follows the index to the newest reading of each session and parameter, `open_assignments_many`, two preloads). 7 statements for 50 patients, 20 to 30 ms in the database; with 40 views the median is 56 ms and the 95th percentile 400 ms. The test `tests/view/test_overview_cost.py` counts the statements for 2 and for 8 patients and requires the same number; with the old loop it fails.

## F-22: under load the backend stopped answering: a pool of 15 connections for 40 threads

- Found: 2026-12-18, d284, lesson 32/01, in the run of 100 simulated devices (50 monitor processes).
- Steps: 50 patient monitors posting every second while a nurse signs in and opens the view.
- Result: `POST /auth/login`, `GET /overview` and even `GET /health` hung until the client gave up (60 s). In PostgreSQL 15 connections, all of the pool, were "idle in transaction" and the backend used 1 % of a CPU. Of 17 400 readings, 3 % had reached the database when the run ended. The monitors lost nothing (they hold their readings) but the data was minutes late and no screen showed it.
- Cause: FastAPI runs each synchronous dependency and route in a thread of a pool of 40. A request holds its connection from its first query on (the check of who is calling) and then waits for a free thread to run its route; the free threads were taken by new requests waiting for a connection of the pool of 15. Neither side could go on until SQLAlchemy's 30 s pool timeout.
- Severity: High. It is a deadlock that appears when more than about 15 requests arrive together, which 50 monitors do every second.
- Fixed: the pool has a connection for every thread (`pool_size` 40 and 4 more for the watchdog and the health check, `src/pulseguard/db.py`). The same run then stored all 17 400 readings the monitors had acknowledged (17 413 in the database: 13 more were sent in the last second, after the count of acknowledgements ended), with 2.5 s mean and 3.8 s 95th percentile from measuring to stored, and no failed request.
- Guard: `tests/test_db_pool.py` requires the pool to be at least as large as the thread pool. It does not reproduce the deadlock, the load test does (`perf/run.sh devices100`).

## F-23: an ingest reading with a `seq` over 2 147 483 647 answered 500 `INTERNAL`

- Found: 2026-12-18, d284, lesson 32/01, by accident: a load test that started its sequence numbers at four times the clock got an HTTP 500 for every batch.
- Result: `seq` is an integer of 32 bits in the database; the API accepts any integer of 1 or more, so the insert failed in PostgreSQL and the whole batch was a 500 (a bug-like answer, and the monitor retries it for ever).
- Severity: Low in practice (a sensor does not count so far) and Medium as an input check: a client can make any batch a 500 with one number. Fixed in lesson 33/01 (security testing): `seq` and `event_seq` above 2 147 483 647 are 400 (`src/pulseguard/inputs.py`, `MAX_SEQ`); 2 147 483 647 itself is stored. Test: `tests/security/test_invalid_input.py::test_a_seq_over_32_bits_is_400_and_the_largest_one_is_stored`.

## F-24: far above its capacity the backend slows for everyone instead of refusing some

- **Fixed 2026-12-23 (lesson 37/04), decided by Claude on Tuong's instruction to follow best practice: ADR-006.** A middleware refuses work over three limits in flight (ingest 30, reads 6, writes 4, adding up to the 40 threads of the pool) with 503 `OVERLOADED` and a random `Retry-After` of 1 to 3 s; `/health` is never refused. 160 views: the views' p95 35 000 ms became 480 ms, the monitors were no longer queued behind them. Results: `docs/perf-results/limits_load_shedding.md`. Tests: `tests/api/test_load_shed.py` (8; removing the check, the ingest class, the release or the health exemption each fails). Limits to re-measure on the real box.

- Found: 2026-12-18, d284, lesson 32/01, in the series of open views (`docs/perf-results/limits_viewers_after_auth_release.md`).
- Steps: 50 patients, no monitors, 160 and then 240 open views (each polling every 2 s).
- Result: 80 views are served (p50 1.8 s, p95 2.5 s, 19 answers a second, no failure). With 160 the answers take 5.5 s at the median and 35 s at the 95th percentile (client limit), 20 failed; with 240, 35 s at the median. 160 views ask for 80 answers a second, and the box answers about 20 to 25, so the queue only grows. Requests of the other kind (a monitor's POST) wait in the same queue.
- Part found on the way and fixed: the check of who is calling kept a database connection until the route finished, so waiting requests held the pool (same family as F-22). `current_actor` and `current_monitor` now end their read-only transaction before the route runs; `tests/test_db_pool.py` has a test for each side. The 160-view run went from 2 answers a second (all connections "idle in transaction") to 9.
- Severity: Medium. The limit is the box and not a defect (ADR-005 already names about 50 views as the threshold to watch), but nothing refuses work beyond it, so a crowd of views slows the monitors' ingest too.
- Not fixed: shedding load (a limit of concurrent requests that answers 503 with `Retry-After`, or a separate worker for ingest) is a design decision for the user, with the options in `docs/performance.md`.

## F-25: a NUL character in any text was a 500

- Found: 2026-12-18, d285, lesson 33/01, by the sweep of awkward values over every body field (`tests/security/test_invalid_input.py`).
- Steps: `POST /auth/login` with `"email": "a\u0000b"`; `POST /users` with a NUL in `email` or `display_name`; `POST /ingest/batches` with a NUL in a reading's `device`.
- Result: 500 `INTERNAL`. PostgreSQL cannot store NUL in text, so the insert or the query failed. `POST /patients` and `POST /devices` were already 400 only because their fields have a pattern.
- Severity: Medium. Login is the one route without a token, so any stranger could make 500s at will, and on ingest one reading with a NUL made the monitor retry the whole batch for ever.
- Fixed: all request bodies now derive from `Input` (`src/pulseguard/inputs.py`), which refuses a NUL in any string or key at any depth with a 400 before a rule of the route runs. Mutant (check removed) fails 5 cases.

## F-26: the 1 MB limit looked at the `Content-Length` header only

- Found: 2026-12-18, d285, lesson 33/01, by reading the check while writing the oversize tests.
- Steps: send a 3 MB body in chunks (no `Content-Length`) to `/ingest/batches`; or a 2 MB body to `/auth/login` without a token.
- Result: the first was read and parsed in full (a 400 only because the JSON was not a batch); the second was read in full as well, since the limit existed on ingest only. Even with the header, FastAPI had read the whole body before the dependency that checked it ran.
- Severity: Medium. A stranger can make the backend read and parse any amount of data on the unauthenticated route.
- Fixed: a small ASGI middleware (`src/pulseguard/api/body_limit.py`) counts the bytes as they arrive, for every route, and answers 413 (`BATCH_TOO_LARGE` on ingest, `BODY_TOO_LARGE` elsewhere) before anything else runs, with or without the header, and also when the header lies. A body of exactly 1 000 000 bytes is read; one byte more is 413. `docs/api.md` and `docs/openapi.yaml` list 413 on every route with a body.

## F-27: a list of unit codes had no limit; 100 000 of them answered 503

- Found: 2026-12-18, d285, lesson 33/01, by the sweep.
- Result: `POST /users` with `unit_codes` of 100 000 items made one query with 100 000 parameters; the driver refused it and the answer was 503 "database unavailable", which sends an on-call person to the wrong place.
- Severity: Low (admin only) to Medium (the wrong status).
- Fixed: at most 100 codes (`MAX_LIST`), 400 above; `events` of a batch uses the same constant.

## F-28: a unit listed twice in `unit_codes` was a 500

- Found: 2026-12-18, d285, lesson 33/01, by the same test (100 times `"W1"`).
- Result: two equal rows for `user_unit`, a primary key violation, 500.
- Fixed: a list with a repeated code is 400 (`UnitCodes` in `src/pulseguard/access/schemas.py`), on create and on change.

## F-29: a nurse sees the session id of every device, also in another ward (accepted)

- Found: 2026-12-18, d285, lesson 33/01, by the cross-ward tests.
- Result: `GET /devices` lists every device, with `session_id` when it is assigned, to every nurse and technician, because a nurse needs to find a free device. A nurse of W2 can read which session ids of W1 hold devices. No name, record number or bed is in the answer, and every route that takes a session id answers 403 for the other ward. In the same way `GET /sessions/{id}` is 403 for another ward's session and 404 for an id that does not exist, so a valid token can confirm that an id exists.
- Severity: Low. Ids are random 128-bit values; there is no patient data in these answers.
- Not changed: noted as accepted in `docs/security-testing.md`. If a stricter rule is wanted, the device list can show `session_id` only for the caller's own units, and the unit check can come before the 404; both are small changes.

## F-30: there is no limit on failed logins

- **Fixed 2026-12-23 (lesson 37/03), option (b), decided by Claude on Tuong's instruction to follow best practice.** `access/throttle.py`: after 5 failures of one email (30 of one address) every try waits 1, 2, 4 ... at most 60 s, answered 429 `TOO_MANY_ATTEMPTS` with `Retry-After`, the right password included, and before any password is hashed. Unknown emails count the same, so the answer never says which emails exist. A success clears the email's count; 15 minutes without a failure forgets it. The counts are in PostgreSQL (migration 0009), so several backend processes count together. Not a lock, on purpose: a stranger can make a nurse wait one minute, not keep her out. Not done: a per-address limit behind a reverse proxy needs the real address (uvicorn `--proxy-headers` with a trusted list); a second factor and breached-password checks are for a real deployment. Tests: `tests/access/test_login_throttle.py` (11, 4 mutations each fail one or more).

- Found: 2026-12-18, d285, lesson 33/01, by reading the login service for what protects it.
- Result: a script can try passwords at the speed of bcrypt (about 80 ms a try on the test box, and a wrong password costs the same as a right one on purpose) with no delay, lock or alert.
- Severity: Medium for a real deployment; for this practice system the passwords of the seeded users are synthetic.
- Not fixed: a lock, a growing delay or a limit per address is a decision for the user (it can lock out a nurse in an emergency, which is its own risk in a ward). Options are in `docs/security-testing.md`.

## F-31: when the link is too slow, the sensors resend and make it slower

- **Fixed 2026-12-23 (lesson 37/05), decided by Claude on Tuong's instruction to follow best practice.** P-16 now doubles the wait for each try of the same reading: 3 s, 6 s, 12 s, then 12 s, with 10 % of seeded jitter from the second wait on (the first stays exactly 3 s); a new connection starts again at 3 s (P-20). This is exponential backoff with jitter, as P-19 already does for reconnecting; the other options were not taken because "only the oldest" leaves the newer readings without a resend if the oldest is the one that is lost. Tests: `tests/sensor/test_outbox_backoff.py`, `tests/protocol/test_sensor_rules.py`. Measured: see `docs/network-lab.md` section 2.4, "after the change".

- Found: 2026-12-19, d286, lesson 34/01, by holding the loopback to 64 kbit/s with 20 sensors (they need 104 kbit/s).
- Result: the answer to a reading took 1.7 s at p95 and 7.2 s at most, so the 3 s resend of P-16 fired: the sensors sent 3 094 readings again and 48 % more bytes crossed the link for the same readings. With 256 kbit/s nobody resent (0). A resend of a reading that was only late does not help it, and costs the link that made it late. Each sensor resends up to 50 readings every 3 s (P-15, P-16).
- Severity: Low to Medium. No reading was lost and the monitor stores a repeated `seq` once. A real ward link is much faster than the 64 kbit/s used here, so this matters for a weak link (a shared wifi, a congested ward).
- Not changed: P-16 is a protocol rule (a fixed 3 s, ADR-004), and changing it is a decision for the user. Options: wait longer after each unanswered try (3, 6, 12 s, with the jitter of P-19), resend only the oldest unanswered reading, or lower the 50 waiting readings when answers are late.
- Evidence: `docs/network-lab.md`, section 2.4.

## F-32 to F-35: four faults of the page found by hand (lesson 35/01)

- Found: 2026-12-20, d287, in the exploratory session of `docs/exploratory-testing.md`, by looking at the page in a narrow window and with a hostile name.
- F-32: the page scrolled sideways below about 560 px (the alarm row is a grid of fixed columns, 564 px at a 375 px window). F-33: a name of 100 characters with no space ran out of its card and made the page 1631 px wide at a 1280 px window. F-34: serial numbers broke at the hyphen and "--" for a missing value broke into two lines. F-35: the browser asked for `/favicon.ico` on every load and got 404.
- Severity: Low. The central view is meant for a ward screen, but a zoomed page or a laptop window shows the same faults, and a nurse who has to scroll sideways to reach Acknowledge is slower.
- Fixed in `web/src/styles.css`, `web/src/Dashboard.tsx` and `web/index.html`. Tests: `web/tests/mocked/layout.spec.ts`, which fails on the old CSS (3 of 4) and passes now; F-34 was checked by eye only.
- O-2 to O-4 in `docs/exploratory-testing.md` (the 409 wording, the badge of an acknowledged alarm, the order of the panel) were decided and done on 2026-12-23 (lesson 37/06, by Claude on Tuong's instruction to follow best practice).

## F-36: the nightly acceptance run was red for three nights, because FI-13 asked for an alarm that F-19 only sometimes raises (lesson 36/02)

- Found: 2026-12-22, in the first look at the nightly runs of GitHub Actions after the lessons of the week. The night job `System and acceptance tests` failed on 20, 21 and 22 December; it had passed on 19 December with the same commit (e3be0cd). `pytest tests/system` and every other job were green; the one red test was the first scenario of `acceptance/suites/09_database_unavailable.robot` (FI-13), with `Anna has 0 MONITOR_LOST alarms, expected 1: []`.
- Reproduced here, with the Robot suite alone, three times, and also on the commit before lesson 32/01 (01252d3). So it is not a change of those lessons. Alarms of that run: one SENSOR_LOST (raised and resolved `DATA_BACK`), no MONITOR_LOST.
- A separate run with the same steps (a bed, 20 s without the database, polling the alarms every second) did raise MONITOR_LOST one second after the database was back, and kept it active until the end. So the alarm is not gone from the product; in one run it comes and in another it does not.
- Why it can be both: after an outage the alarm is raised if the watchdog's next sweep (every second) comes before the monitor's next call is stored. If the call comes first the silence is over and nothing is raised. That is the timing F-19 already described for SENSOR_LOST; it holds for MONITOR_LOST too. The suite stated one outcome as if it were the rule.
- **Not found:** why the order changed on 20 December on the same commit, and why it differs between two runs on one machine. Newer versions of dependencies (only the direct ones are pinned, see docs/ci.md) are a possible cause and were not tested.
- Severity: Low for the product (F-19 is still open and still the real question), High for the signal: a night run that is red every night is not looked at, and a real failure would hide in it.
- Changed: the test now accepts none or one MONITOR_LOST (`Should Have At Most 1`) and checks the alarm's life (cleared, acknowledged, resolved, history consistent) when there is one. The keywords `The Number Of ${code} Alarms Of ${patient}` and `${patient} Should Have At Most ${count} ${code} Alarms` were added to `AlarmLibrary.py`. It passes now (1 test, 51 s here). The test is weaker on purpose: it can no longer fail if the alarm stops being raised at all.
- Closed by the fix of F-19 (lesson 37/02): the grace period makes the outcome "never raised", and FI-13 asserts it exactly again.
- Related: F-19.
