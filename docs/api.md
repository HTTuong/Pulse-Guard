# API: PulseGuard

Conventions of the backend HTTP API. The endpoints and their schemas are in `openapi.yaml` (OpenAPI 3.1, draft); each operation lists the requirements it serves in `x-requirements`.

Last updated: 2026-12-04 (d255: the spec checked against every answer). `openapi.yaml` passes `openapi-spec-validator` 0.9.0 (26 paths, 28 operations, 6 of them marked `x-planned`); a broken `$ref` put in on purpose was caught in d238, and a colon left unquoted in d250.

How the spec is kept true (d255): every answer the API gives in the tests is checked against it (`tests/contract.py`): the status must be listed for the operation, the content type for the status, and the body must validate against the schema, with no field the schema does not name. `tests/test_openapi_contract.py` checks that every operation is served or marked `x-planned`, and that the enums of the code and the spec are equal. The first run found 1191 answers that did not match (findings F-12).

For clients: a v1 client must ignore fields it does not know. The spec does not close its answers, so adding a field is not a breaking change; the tests hold the server to sending only what the spec names.

## Base and clients

- Base path `/api/v1`. A breaking change gets `/api/v2`; adding a field is not breaking, so clients must ignore fields they do not know.
- Staff use a user token from `POST /auth/login` (JWT, at most 8 hours, REQ-ACC-01). The token carries the user's `token_version`; deactivating a user or changing their role raises it, so old tokens stop working at once (Project 2, R-AUTH-01 there).
- Patient monitors use their own credential, issued once at registration, and may only call `/ingest/*` (REQ-ACC-03). A user token on `/ingest/*`, or a device token anywhere else, gets 403.
- The header must be exactly `Authorization: Bearer <token>`; another scheme, a second word or an extra space is 401.
- A token is HS256 with issuer `pulseguard` and audience `pulseguard-staff`, and holds only the user id and `token_version`. Role and units are read from the database on every request, so moving a nurse to another unit applies at once, without a new token. A deactivated user is refused even when the deactivation was made in the database without raising `token_version`.
- Expiry, issue time and the 8 hour cap are checked against the server clock; a token that claims a longer life, or was issued in the future, is refused.
- `POST /auth/login` answers 401 with the same body for an unknown email, a wrong password and a deactivated user, and runs the password hash for an unknown email too, so the time of the answer does not tell which emails exist. Emails are compared without case.
- The backend refuses to start without `PULSEGUARD_JWT_SECRET` of at least 32 characters.
- Not built yet: limits on login attempts (R-AUTH-01 in `risk-analysis.md`).

## Times

- Every time in a response is UTC with milliseconds and `Z`: `2026-11-12T18:52:03.000Z`.
- A time in a request must have an offset; one without is refused with 400 `INVALID_TIME`, never read as local time.
- `from` and `to` ranges are half open, `[from, to)`. `from` must be before `to` and the range at most 7 days, otherwise 400 `INVALID_RANGE`.

## Errors

Errors use Problem Details (RFC 9457), content type `application/problem+json`. `code` is stable and is what clients and tests check; `title` and `detail` are for people and may change.

```json
{"type":"/problems/bed-occupied","title":"Bed is occupied","status":409,"code":"BED_OCCUPIED","detail":"Bed B1 of W1 has an open session"}
```

| Status | When | Codes |
|---|---|---|
| 400 | The request itself is wrong; `errors` lists each field | `VALIDATION_FAILED`, `INVALID_TIME`, `INVALID_RANGE`, `INVALID_CURSOR` |
| 401 | No token, a bad one or an expired one | `UNAUTHENTICATED` |
| 403 | Valid token, but the role or unit does not allow it; nothing changed | `FORBIDDEN` |
| 404 | No such resource | `NOT_FOUND` |
| 409 | The request is fine but the current state does not allow it | `PATIENT_HAS_OPEN_SESSION`, `BED_OCCUPIED`, `ALREADY_IN_BED`, `SESSION_CHANGED`, `SESSION_CLOSED`, `DEVICE_NOT_AVAILABLE`, `DEVICE_ASSIGNED`, `DEVICE_RETIRED`, `SESSION_HAS_DEVICE_KIND`, `SERIAL_TAKEN`, `MRN_TAKEN`, `ALARM_NOT_ACTIVE`, `LIMIT_OUTSIDE_ABSOLUTE` |
| 413 | Any request body over 1 MB (counted as it arrives, with or without `Content-Length`), or an ingest batch over 1000 readings | `BATCH_TOO_LARGE` (ingest), `BODY_TOO_LARGE` (other routes) |
| 429 | Too many failed logins for this email or this address. `Retry-After` says how many seconds (1, 2, 4 ... at most 60); the right password is refused too until then (F-30) | `TOO_MANY_ATTEMPTS` |
| 500 | A bug; the body never contains a stack trace or SQL | `INTERNAL` |
| 503 | The database cannot be reached; the same request will work when it is back. `Retry-After` says how many seconds to wait (5). The body never contains a driver message, SQL or an address (F-18) | `DATABASE_UNAVAILABLE` |
| 503 | The backend has more requests in flight than it can serve in this class (ingest, reads, writes; `api/load_shed.py`). It answers at once and does not queue. `Retry-After` is 1 to 3 s, chosen at random. `/health` is never refused (F-24) | `OVERLOADED` |

- A constraint violation from the database is mapped to its 409 code, never shown as 500; the constraint names in `database.md` are what the mapping uses.
- The order of checks is fixed: authentication (401), then input (400), then existence (404), then permission (403), then state (409). The same request gets the same status every time, so tests can rely on it.
- Resources of another unit get 403, not 404, as REQ-ACC-02 says. This tells a caller that the id exists; accepted, because ids are random UUIDs and staff are trusted users.

## Pagination

- Lists that grow use cursor pagination: `?limit=50` (1 to 500), and `next_cursor` from the response for the next page; `next_cursor` is `null` on the last page.
- The cursor holds the sort key of the last item plus its id as a tie-breaker, so a page is stable while new readings and alarms keep arriving. With offset pagination, a new row at the front pushes rows across a page boundary, and a client sees one twice or misses one.
- Each list has one fixed order, given in `openapi.yaml`. A cursor from one query used with other filters gets 400 `INVALID_CURSOR`.
- `GET /overview` and `GET /sessions/{id}/limits` are not paginated: they are small and must be read as one consistent snapshot.

## Downsampling

`GET /sessions/{id}/measurements?parameter=PR&from=...&to=...` returns raw readings while the range holds at most `max_points` (10 to 2000, default 500); otherwise it returns equal time buckets with `count`, `min`, `max` and `mean`. Min and max are kept so that a short spike that raised an alarm is still visible on the chart (REQ-VIEW-03). Empty buckets are left out, so a gap in the data shows as a gap.

- `total` is the number of readings in the range; `downsampled` says which of the two forms came back.
- Bucket widths are whole microseconds, rounded up, so there are never more buckets than `max_points`. Bucket edges are exact: each bucket ends where the next one starts, the last one ends at `to`.
- Raw readings are paginated with a cursor on (measured time, id), so readings measured at the same moment are neither skipped nor repeated, and a late reading stored behind the cursor does not shift the next page. Buckets come in one response; a cursor with downsampled data is 400 `INVALID_CURSOR`.
- `GET /sessions/{id}/alarms?from=...&to=...` lists the alarms that overlap the range: started before `to` and not resolved before `from`. An alarm still open is in every later range; one resolved exactly at `from` is included, one starting exactly at `to` is not.
- Both work on closed sessions too, for nurses and physicians of the session's unit.
- The history of every alarm (`GET /alarms/{id}`) is a chain of allowed steps that ends in the alarm's current state, priority, start, resolution and acknowledgement times. `alarms/history.py` names each way it could break; the tests check every alarm they create, including seeded random scenarios.

## Ingest

`POST /ingest/batches` takes readings and status events from one patient monitor (ADR-002).

- Each reading is judged on its own: the response lists every item as stored, duplicate or refused with a code. One bad reading never refuses the batch.
- A whole batch is refused only when the request itself is wrong (400) or too large (413); then nothing is stored.
- Sending the same batch again is safe: stored readings come back as duplicates (REQ-MEA-03). A reading with the same seq and other content is refused with `SEQ_CONFLICT` (P-14 in `protocol.md`, R-ORD-04).
- The monitor removes a reading from its buffer only when it appears in `stored`, `duplicates` or `refused`. On a timeout or 5xx it keeps the batch and sends it again (REQ-CON-02, REQ-CON-03).
- Checks of one reading, in this order, each with its code: the sensor is known (`UNKNOWN_DEVICE`), not retired (`DEVICE_RETIRED`), measures this parameter (`WRONG_PARAMETER`), uses its unit (`BAD_UNIT`), has a measured time with an offset inside the window (`BAD_TIME`), has a plausible value (`OUT_OF_RANGE`), was assigned to a session at the measured time (`NO_SESSION`), and the calling monitor was in that same session at that time (`NOT_PAIRED`).
- A retired sensor's readings are refused even when they were measured while it was still in use.
- Values are kept with one decimal, rounded half away from zero as PostgreSQL does. Ranges and duplicates are judged on that stored value: 72.04 is stored as 72.0 and is a duplicate of 72.0; 300.05 becomes 300.1 and is out of range.
- `NaN`, `Infinity` and `-Infinity` are read by Python's JSON parser without an error, and are refused as `OUT_OF_RANGE`.
- At the exact moment a sensor moves, its readings belong to the new session (ranges are half open).
- Status events (d250) say what the monitor saw of a sensor: `SENSOR_LOST` with `reason` `DISCONNECTED` (the connection ended) or `NO_SIGNAL` (its heartbeat says the probe measures nothing), and `SENSOR_BACK`. At most 100 a batch. Each carries `event_seq`, per monitor and never reused, so a batch sent again stores nothing twice; the answer lists each in `events_stored`, `events_duplicates` or `events_refused`.
- Checks of one event, in this order: `UNKNOWN_DEVICE`, `DEVICE_RETIRED`, `NOT_A_SENSOR`, `BAD_TIME` (same window as readings), `NO_SESSION`, `NOT_PAIRED`; the same `event_seq` with other content is `EVENT_SEQ_CONFLICT`. One exception: a `SENSOR_LOST` from the monitor that last reported the sensor is always taken, so a sensor unassigned while connected does not stay CONNECTED.
- Changed in d250: until then a batch with any event was refused with 400, so that no event was dropped in silence. The first draft of `openapi.yaml` also had a HEARTBEAT event; it was dropped because every authenticated call to `/ingest` already shows the monitor is alive.
- Connection status (REQ-CON-05), shown in `GET /devices` and on each device of `GET /sessions/{id}`: a monitor is CONNECTED while it calls `/ingest` (it asks for pairings every 5 s) and LOST from its last call once 15 s pass without one. A sensor follows the events of its monitor: newest event wins, an older one is kept as history only, a repeated SENSOR_BACK keeps the first time. While its monitor is LOST, a sensor counts as LOST too. Never reported is UNKNOWN.
- `GET /ingest/pairings` tells the monitor which sensors it may accept, and when others were unpaired (P-09, P-10 in `protocol.md`). The monitor polls it every 5 s.

## Alarms

- `POST /alarms/{id}/acknowledge`: nurses and physicians of the patient's unit. An ACTIVE alarm becomes ACKNOWLEDGED; an ACTIVE alarm whose condition has already cleared becomes RESOLVED (`ACKNOWLEDGED_AFTER_CLEAR`). Anything else is 409 `ALARM_NOT_ACTIVE`. The alarm row is locked, so of several people pressing at once exactly one succeeds.
- `GET /alarms/{id}` returns the alarm with its full history: every change, its time, and the user when a person made it.
- `GET /sessions/{id}/limits` returns the session's limits; admission writes the defaults.
- Engine changes are timed by the measured time of the reading that caused them; changes made by people are timed by the server clock.
- `GET /auth/me` returns the caller's id, role and units. Admins create users with `POST /users` and change them with `PATCH /users/{id}` (active, role, units); an admin may not deactivate or demote themselves (409 `SELF_LOCKOUT`).
- Technical alarms (REQ-ALM-05, d254): `kind` TECHNICAL, `code` SENSOR_LOST (MEDIUM) or MONITOR_LOST (HIGH), with `device_id`. Raised when a device of an open session has no stored data for 15 s, dated when the 15 s were up: for a sensor its newest reading in the session by measured time, for a monitor its newest call. Resolved (`resolution` DATA_BACK) after 15 s of continuous data, readings no more than 3 s apart; MONITOR_LOST latches like any HIGH alarm and needs an acknowledgement. A sensor whose monitor has not called since its own 15 s were up gets no alarm of its own: the monitor's alarm says it. A device taken out of the session ends its alarm (`resolution` DEVICE_UNASSIGNED). The backend looks for silence about once a second (`PULSEGUARD_WATCHDOG_SECONDS`, 0 turns it off).
- Not built yet: changing limits (REQ-ALM-06) and escalation after 120 s (REQ-ALM-07).

## Moving a patient (d257)

- `POST /sessions/{id}/move` with `{"bed_id": ...}` moves the patient of an open session to a free bed, in the same unit or another (REQ-SES-04). The session keeps its id, readings, alarms, limits and devices; devices are not touched, since a reading belongs to its session through the sensor's assignment, not the bed.
- Who: a nurse of the unit the patient is in **and** of the unit of the new bed. A nurse who works on one of the two cannot move a patient into or out of a unit she does not work on (403).
- Checks in the usual order: unknown session or bed 404; not a nurse, or either unit not hers, 403; then `SESSION_CLOSED`, `ALREADY_IN_BED` (the bed the patient is in), `BED_OCCUPIED`. A refused move changes nothing.
- The move is recorded as two bed stays: the old one ends and the new one starts at the same instant, each with who started it (`bed_stay.started_by`, migration 0007). If the clock is behind the start of the current stay, the move is dated at that start, as a discharge is (d240). No endpoint lists the stays yet.
- From the moment of the move, everything that asks "which unit is this session in" (reading a session, its trends and alarms, the overview, `GET /alarms`, `GET /sessions`) uses the new bed: staff of the new unit see it, staff of the old unit get 403 and no longer find it in their lists, also for its history.
- A move and a discharge of the same session, or two moves of it, run one after the other: both lock the session's row first. `SESSION_CHANGED` is the database's last line if that ever fails; no test reaches it today.

## Central view (d256)

- `GET /overview` (nurses, physicians): every open session of the caller's units, by unit code and then bed in reading order, with the patient, the devices and their connection, the open alarms, and one entry for each of PR, SPO2 and RR. Not paginated: one snapshot at `server_time`.
- A value is `stale` when it is more than 15 s older than `server_time`, or was never measured (REQ-VIEW-01); exactly 15 s is still current. Age is judged by the server's clock, never by the client's against `measured_at`. A client with no answer for 10 s shows every value as not current (REQ-VIEW-04, the client's part; no client exists yet).
- Each entry lists the `alarm_ids` to show next to it (REQ-VIEW-02): its own physiological alarms, SENSOR_LOST of a sensor that measures it (a pulse oximeter: PR and SPO2), and MONITOR_LOST, which affects every parameter, because every reading passes the monitor.
- `GET /alarms`: the open alarms (ACTIVE, ACKNOWLEDGED) of open sessions of the caller's units, HIGH before MEDIUM, then oldest first, then id; the overview's `open_alarms` use the same order. `state` filters to one of the two; RESOLVED is 400. The list changes while it is read, so a central view reads it in one page.
- `GET /sessions`: open sessions and those closed less than 6 days ago (REQ-SES-05; at exactly 6 days a session is no longer listed), newest admission first, then id. A session belongs to the unit of its newest bed stay.
- `unit_id` narrows each of the three to one unit; a unit the caller does not work on is 403, whether or not it exists.

## Who may call what

| Endpoint group | Nurse | Physician | Technician | Admin | Patient monitor |
|---|---|---|---|---|---|
| Admit, discharge, move, register patient | Own units | No | No | No | No |
| Read sessions, overview, history, alarms | Own units | Own units | No | No | No |
| Acknowledge alarms, change limits | Own units | Own units | No | No | No |
| Register, retire devices | No | No | Yes | No | No |
| Assign, unassign devices | Own units | No | Yes | No | No |
| List devices (no vital signs) | Own units | No | Yes | No | No |
| List units and their beds (`GET /units`, d253) | Own units | Own units | Own units | All | No |
| Create units, users, absolute limits | No | No | No | Yes | No |
| `/auth/me` | Yes | Yes | Yes | Yes | No |
| `/ingest/*` | No | No | No | No | Own serial |

This table is the input for the role by endpoint matrix test, as in Project 2 (group G there): `tests/access/test_matrix.py` checks 24 routes for 7 callers (5 staff, no token, a monitor's credential), and that no refused request changed anything. Patients and devices belong to no unit, so any nurse may register a patient or list devices.
