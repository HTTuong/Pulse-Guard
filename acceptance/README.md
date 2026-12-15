# Acceptance suites (Robot Framework)

The stories of PulseGuard, told with real processes and read like a script. The line between
these and the pytest tests is [ADR-003](../docs/adr/ADR-003-pytest-and-robot-framework.md).

```
acceptance/
  robot.args        options for every run (python path, output folder)
  resources/        what suites share: settings, libraries, setup and teardown (common.resource)
  libraries/        Python keyword libraries; one `state.py` they share; they call tests/system/harness.py
  variables/        settings by environment: local.py (default) and ci.py, same names
  suites/           the .robot files, numbered in the order they are worth reading
```

## Run

Needs a PostgreSQL server and a user who may create databases. From the repository root:

```bash
pip install -e ".[dev]"
export PULSEGUARD_TEST_ADMIN_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres
robot -A acceptance/robot.args acceptance/suites                       # everything
robot -A acceptance/robot.args --include REQ-ALM-03 acceptance/suites  # one requirement
robot -A acceptance/robot.args --dryrun acceptance/suites              # no processes: only checks that every keyword exists
PULSEGUARD_ENV=ci robot -A acceptance/robot.args acceptance/suites     # the wider limits of the night run
```

The reports are in `reports/robot/` (`log.html` has the last lines of every process for a failed test).

## Keywords

Four libraries, all in the words of the ward ([`docs/acceptance-keywords.md`](../docs/acceptance-keywords.md), written from the code):

- **Platform**: the whole system for a suite: start, stop, health.
- **WardLibrary**: what staff do and see: `Anna Is Admitted With A Pulse Oximeter`, `The Nurse Discharges Anna`, `The Devices Of Anna Should Be AVAILABLE`.
- **DeviceLibrary**: the sensors, as simulator processes: `Start Sensor With Scenario desaturation For Anna`, `The Sensor Of Anna Should Be Shown As CONNECTED`.
- **MonitorLibrary**: the patient monitor of a bed: `The Patient Monitor Of Anna Is Switched On`, `... Loses Power`.

A patient is named in the test and the libraries find her bed, devices and processes by that name (`libraries/state.py`). A keyword name never has a URL, a verb of HTTP or an id in it. The libraries are tested without a process, with a fake system in place of the real one (`tests/acceptance_libraries/`).

**One database per suite, one ward per test.** A suite starts the system once, so the tests of a suite share its database. Each test starts with an empty list of names (`Anna` is free again, and is a new patient), and when it ends the simulators and monitors it started are stopped. The numbers of serials, MRNs and monitors never go back inside a suite, so two tests cannot register the same device. The patients a test leaves in their beds stay in the database; unit W1 has 12 beds, so a suite can leave at most 12 patients in them; a test that admits more discharges its patients.

## Rules for a suite

- It starts with `Resource    ../resources/common.resource` and uses `Suite Setup    Start The System For This Suite`.
- Every test case has `[Documentation]` and `[Tags]` with at least one requirement id of `docs/prd.md` (or `meta` for the system itself).
- Waiting is on a signal, never a fixed `Sleep`.
- Data is generated; the names are made up (REQ-NFR-04).
