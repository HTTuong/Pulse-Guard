# Traceability: which tests check which requirement

Every requirement of [`prd.md`](prd.md) (`REQ-...`) should be checked by at least one test, and every
test should say what it is about. Both are read from the tests, not written by hand.

## The marks

```python
pytestmark = pytest.mark.rule("REQ-ALM-01", "REQ-ALM-02")        # the whole file

@pytest.mark.rule("REQ-CON-03", "R-REC-01")                      # one test (or one class)
def test_a_backend_outage_loses_no_reading(...): ...

@pytest.mark.meta                                                 # about no requirement
def test_unknown_path_is_a_problem_document(...): ...
```

`rule` takes requirement ids (`REQ-...`), risk ids (`R-...`, from `risk-analysis.md`) and, for the
protocol tests, rule ids (`P-xx`, see [`protocol-tests.md`](protocol-tests.md)). `meta` is for the
API's error format, the schema, the CI file, the OpenAPI check and the asyncio experiments: tests
that check the project itself and no requirement. A test with neither mark fails
`tests/test_traceability.py`, so a new test cannot be added without saying what it is for.

**How exact it is.** A mark on a file says the file's tests are about those requirements, not that
every test checks all of them. The table counts test functions per file (a parametrized function
counts once, whatever number of cases it has), so it tells you where to look, not how well a
requirement is checked. How well is a matter for the mutants of each day's document
([`checkpoint-d251.md`](checkpoint-d251.md), [`findings.md`](findings.md)). Where one test is the
only evidence for a requirement it is marked on its own (REQ-NFR-04, the system tests).

## Reports

pytest writes `reports/junit.xml` on every run (`pyproject.toml`), and CI keeps it as an artifact
of the run, also when a test fails. Each test case carries the property `rules` with its ids, so a
report says which requirement a red test is about:

```xml
<testcase classname="tests.sessions.test_discharge" name="test_...">
  <properties><property name="rules" value="REQ-SES-03"/></properties>
```

## Requirements without a test

| Requirement | Why |
|---|---|
| REQ-ALM-06 | Not built: changing a session's limits |
| REQ-ALM-07 | Not built: escalation after 120 s |
| REQ-VIEW-04 | The client's part (the central view); there is no client |
| REQ-NFR-01 | Not measured: alarm within 5 s plus debounce at 50 sessions |
| REQ-NFR-02 | Not measured: 50 sessions for 1 hour without loss |

The list is `PENDING` in `tests/test_traceability.py`. It may only shrink: a test fails when a
requirement on it gets a test.

## The table

Regenerate with `python -m tests.traceability --write`; a test fails when it is out of date.

<!-- matrix:start -->
| Requirement | | What it says | Test functions (count per file) |
|---|---|---|---|
| REQ-SES-01 | Must | A nurse admits a patient to a free bed of their unit, which opens a monitoring session | `access/test_units.py` (4), `db/test_database_rules.py` (9), `sessions/test_admission.py` (14), `sessions/test_patients.py` (8) |
| REQ-SES-02 | Must | A patient has at most one open session at a time | `db/test_database_rules.py` (9), `sessions/test_admission.py` (14) |
| REQ-SES-03 | Must | A nurse discharges a patient, which closes the session | `devices/test_assignment.py` (19), `sessions/test_discharge.py` (7), `system/test_stay.py` (2) |
| REQ-SES-04 | Must | A patient moves to another bed or unit without losing the session's history | `sessions/test_move.py` (19), `system/test_move.py` (1) |
| REQ-SES-05 | Should | A closed session's data stays readable for 6 days after discharge, read-only | `view/test_session_list.py` (11) |
| REQ-DEV-01 | Must | A technician registers a device (patient monitor or sensor) with a unique serial number and a type | `devices/test_registry.py` (8) |
| REQ-DEV-02 | Must | A device is assigned to one open session at a time | `db/test_database_rules.py` (9), `devices/test_assignment.py` (19), `devices/test_lifecycle.py` (1) |
| REQ-DEV-03 | Must | A device is unassigned on request or when its session closes, and becomes AVAILABLE | `devices/test_assignment.py` (19), `devices/test_lifecycle.py` (1), `system/test_stay.py` (1) |
| REQ-DEV-04 | Must | A technician retires a device that is not assigned; a retired device never comes back | `devices/test_lifecycle.py` (1), `devices/test_registry.py` (8) |
| REQ-DEV-05 | Must | A sensor is paired with its session's patient monitor, and a reading is accepted only from a paired sensor | `devices/test_assignment.py` (19), `monitor/test_forwarder.py` (19), `monitor/test_server.py` (30), `monitor/test_session.py` (41), `monitor/test_unpair.py` (12), `protocol/test_monitor_rules.py` (2) |
| REQ-MEA-01 | Must | A reading carries the device, a sequence number, the time it was measured, the parameter, the value and ... | `ingest/test_batches.py` (18), `measurements/test_rules.py` (22), `monitor/test_session.py` (41), `properties/test_rule_properties.py` (9), `protocol/test_monitor_rules.py` (2), `simulator/test_simulator.py` (24) |
| REQ-MEA-02 | Must | A value outside the plausible range of its parameter is refused, not stored as a measurement, and counted ... | `db/test_database_rules.py` (9), `ingest/test_batches.py` (18), `measurements/test_rules.py` (22), `monitor/test_session.py` (41), `properties/test_rule_properties.py` (9), `protocol/test_monitor_rules.py` (2) |
| REQ-MEA-03 | Must | A reading with the same device and sequence number as an earlier one is a duplicate: it is acknowledged ... | `db/test_database_rules.py` (9), `ingest/test_batches.py` (18), `monitor/test_session.py` (41), `protocol/test_monitor_rules.py` (3), `protocol/test_wire_conditions.py` (1), `simulator/test_seq_store.py` (5), `system/test_stay.py` (1) |
| REQ-MEA-04 | Must | Readings that arrive out of order are stored in order of their measured time, and the current value is the ... | `history/test_trends.py` (19), `ingest/test_batches.py` (18), `monitor/test_session.py` (41), `protocol/test_monitor_rules.py` (1), `protocol/test_wire_conditions.py` (1) |
| REQ-MEA-05 | Must | A reading measured more than 60 s in the future, or more than 24 h in the past, is refused | `ingest/test_batches.py` (18), `measurements/test_rules.py` (22), `monitor/test_session.py` (41), `properties/test_rule_properties.py` (9), `protocol/test_monitor_rules.py` (1) |
| REQ-MEA-06 | Must | A reading belongs to the session its sensor was assigned to at the measured time, never to the next patient | `ingest/test_late_readings.py` (8), `monitor/test_unpair.py` (12), `protocol/test_monitor_rules.py` (1), `system/test_stay.py` (1) |
| REQ-ALM-01 | Must | A physiological alarm is raised when a parameter stays in its high or medium band for the debounce time: 5 ... | `alarms/test_alarm_flow.py` (16), `alarms/test_engine.py` (27), `properties/test_engine_properties.py` (12), `system/test_stay.py` (1) |
| REQ-ALM-02 | Must | A condition raises one alarm, not one per reading | `alarms/test_alarm_flow.py` (16), `alarms/test_engine.py` (27), `db/test_database_rules.py` (9), `properties/test_engine_properties.py` (12) |
| REQ-ALM-03 | Must | An alarm moves ACTIVE → ACKNOWLEDGED → RESOLVED; each change records who, when and why | `alarms/test_alarm_flow.py` (16), `alarms/test_history_rules.py` (2), `history/test_alarm_history.py` (6), `system/test_stay.py` (1) |
| REQ-ALM-04 | Must | High priority alarms latch; medium priority alarms do not | `alarms/test_alarm_flow.py` (16), `alarms/test_engine.py` (27), `alarms/test_technical.py` (13), `properties/test_engine_properties.py` (12) |
| REQ-ALM-05 | Must | A technical alarm SENSOR_LOST (medium priority) is raised when a sensor of an open session sends nothing ... | `alarms/test_technical.py` (13), `alarms/test_technical_constraints.py` (3), `alarms/test_watchdog.py` (10), `alarms/test_watchdog_grace.py` (4), `alarms/test_watchdog_runner.py` (3), `properties/test_engine_properties.py` (12), `protocol/test_monitor_rules.py` (1), `system/test_central_view.py` (1), `system/test_stay.py` (2) |
| REQ-ALM-06 | Must | A nurse or physician may set a session's limits within the absolute limits; the change applies to new ... | **none** |
| REQ-ALM-07 | Should | A high priority alarm not acknowledged within 120 s is escalated: it is marked escalated and notified to ... | **none** |
| REQ-ALM-08 | Must | Alarms of a closed session are never shown as current (see REQ-SES-03) | `alarms/test_alarm_flow.py` (16), `view/test_alarm_list.py` (10) |
| REQ-CON-01 | Must | Sensors, the patient monitor and the backend exchange versioned messages; a message of an unknown version, ... | `monitor/test_server.py` (30), `monitor/test_session.py` (41), `properties/test_framing_properties.py` (5), `protocol/test_framing_and_codec.py` (17), `protocol/test_monitor_rules.py` (27), `protocol/test_rule_coverage.py` (2), `protocol/test_wire_conditions.py` (2), `sensor/test_sensor_messages.py` (1) |
| REQ-CON-02 | Must | The patient monitor acknowledges each reading; a sensor resends a reading until it is acknowledged | `ingest/test_batches.py` (18), `monitor/test_server.py` (30), `protocol/test_wire_conditions.py` (2), `sensor/test_outbox_backoff.py` (16), `sensor/test_sensor_messages.py` (5), `sensor/test_sensor_network.py` (8), `system/test_toxiproxy.py` (1) |
| REQ-CON-03 | Must | The patient monitor buffers readings while the backend cannot be reached and forwards them in measured ... | `monitor/test_buffer.py` (15), `monitor/test_forwarder.py` (19), `monitor/test_pipeline.py` (8), `protocol/test_monitor_rules.py` (3), `sensor/test_outbox_backoff.py` (17), `sensor/test_sensor_messages.py` (5), `sensor/test_sensor_network.py` (5), `system/test_stay.py` (2), `system/test_toxiproxy.py` (1) |
| REQ-CON-04 | Must | A device reconnects by itself after a lost connection, with growing waits between attempts | `sensor/test_outbox_backoff.py` (8), `sensor/test_sensor_network.py` (5) |
| REQ-CON-05 | Must | The current status of each device is visible: CONNECTED, or LOST since a given time | `ingest/test_events.py` (35), `monitor/test_pipeline.py` (8), `monitor/test_server.py` (30), `protocol/test_monitor_rules.py` (1), `system/test_stay.py` (1), `view/test_overview.py` (15) |
| REQ-ACC-01 | Must | Every request needs a valid token except login; a token is valid for at most 8 hours | `access/test_cli.py` (3), `access/test_login.py` (17), `access/test_login_throttle.py` (11), `access/test_tokens.py` (9), `api/test_wire.py` (16), `security/test_forged_tokens.py` (2) |
| REQ-ACC-02 | Must | Nurses and physicians see and act only on sessions of their own units; technicians see devices but no ... | `access/test_login.py` (17), `access/test_matrix.py` (1), `access/test_units.py` (4), `api/test_wire.py` (16), `security/test_idor.py` (8), `security/test_route_inventory.py` (3), `view/test_session_list.py` (11) |
| REQ-ACC-03 | Must | Devices authenticate to the backend with their own credentials; a reading from an unknown or retired ... | `api/test_wire.py` (16), `devices/test_registry.py` (8), `ingest/test_auth.py` (6) |
| REQ-VIEW-01 | Must | The central view lists the open sessions of the user's units with the latest value of each parameter and ... | `system/test_central_view.py` (1), `view/test_overview.py` (15), `view/test_overview_cost.py` (2) |
| REQ-VIEW-02 | Must | Alarms are listed by priority, then by start time, oldest first; a technical alarm is shown next to the ... | `system/test_central_view.py` (1), `view/test_alarm_list.py` (10), `view/test_overview.py` (15), `view/test_overview_cost.py` (2) |
| REQ-VIEW-04 | Must | When the central view cannot reach the backend for 10 s, it says so on every screen and marks all values ... | **none** |
| REQ-VIEW-03 | Should | The history of a session shows each parameter over a chosen time range, downsampled for long ranges, with ... | `history/test_alarm_history.py` (6), `history/test_trends.py` (19) |
| REQ-NFR-01 | Must | From the moment a sensor measures a value in a high priority band to the alarm appearing in the central ... | **none** |
| REQ-NFR-02 | Must | The system handles 50 open sessions with 3 parameters each (about 110 readings per second) for 1 hour ... | **none** |
| REQ-NFR-03 | Must | Simulated sensors produce the same readings for the same seed, so every test can be run again exactly | `sensor/test_outbox_backoff.py` (8), `sensor/test_sensor_network.py` (7), `simulator/test_simulator.py` (24) |
| REQ-NFR-04 | Must | No real personal data is used anywhere; names, ids and vital signs are generated | `security/test_invalid_input.py` (16), `sessions/test_patients.py` (1) |
<!-- matrix:end -->
