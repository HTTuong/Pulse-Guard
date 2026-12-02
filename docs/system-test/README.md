# System tests

The whole system as separate processes, driven only through what a user or a device has: the CLI, the HTTP API, and the processes `uvicorn`, `pulseguard.monitor` and `pulseguard.simulator`. Manual sessions come first; what they teach becomes an automated test.

| | |
|---|---|
| Manual sessions | [`d251-manual-session.md`](d251-manual-session.md) |
| Automated | `tests/system/` (d252): `harness.py` starts and stops the processes, `test_stay.py` holds the tests |

## Run

```bash
export PULSEGUARD_TEST_ADMIN_URL=postgresql+psycopg://postgres@127.0.0.1:5433/postgres
PULSEGUARD_SYSTEM_TESTS=1 pytest tests/system -q      # about 3 minutes; skipped without the flag
```

Each test gets a new database, migrated with `alembic upgrade head` and filled with the CLI, a backend on a free port, its own patient monitor and simulators. When a test fails, the report ends with the last lines each process wrote, because the cause is usually in another process than the test.

## Rules the harness keeps

- **No shortcut a user does not have.** Users, devices, patients, admissions and assignments are made through the API. One exception, named in the code: the bed id is read from the database until `GET /units` exists (F-09, d253).
- **Wait on a signal, never on a guess.** `eventually()` polls an API answer, a log line or a process exit, with a deadline and the last value seen in the error. The one fixed sleep is the length of the backend outage, a duration the test chooses.
- **Every process writes its own log**, JSON lines, kept in the test's temporary folder.
- **A sensor keeps its `seq` between runs** (`--state`, P-14), so a test can restart a sensor as a real one would restart.

## What is covered

| Test | d251 step | Requirements and risks |
|---|---|---|
| Tachycardia raises a PR alarm, a nurse acknowledges it, discharge frees the devices | 5 to 8, 12 | REQ-ALM-01 to 03, REQ-CON-05, REQ-DEV-03; R-ALM-01 |
| A backend outage loses no reading, and the backlog arrives in order | 10 | REQ-CON-03; R-REC-01 |
| A killed monitor is shown LOST, and after its restart nothing is missing | 11 | REQ-CON-02, REQ-CON-04, REQ-CON-05; R-REC-01 |
| A restarted sensor goes on from its stored `seq` | 9 | P-14, REQ-MEA-03; R-ORD-04, F-10 |
| PINNED: a sensor away at discharge loses the readings it measured before it | 13 | F-11; fails with "F-11 looks FIXED" when it is fixed, then flip it |

## Do the tests fail when the code is wrong?

Four deliberate breaks, one at a time, each against the test meant to catch it (2026-12-02):

| Mutant | Test | Result |
|---|---|---|
| The monitor drops a batch the backend did not answer | backend outage | Failed: 21 of 30 readings per parameter stored |
| A device counts as LOST after 60 s instead of 15 s | killed monitor | Failed: monitor not LOST within 30 s |
| The simulator ignores `--state` | restarted sensor | Failed: every reading of the second run SEQ_CONFLICT |
| A HIGH alarm needs 120 s in the band instead of 5 s | tachycardia | Failed: no HIGH PR alarm within 90 s |

Not checked this way yet: that the pinned F-11 test flips when the behaviour is fixed. That happens for real in d253.

## Limits

- One session at a time. NFR-01 and NFR-02 (50 sessions) are not measured here; the alarm test checks the 5 s bound for one alarm only, and says so.
- Real time: a tachycardia needs about 60 s to reach the HIGH band, so the suite takes minutes. It runs when asked, not on every test run.
- Processes on one machine. No network faults between them yet (delay, loss); those come with the protocol tests (d258, d259).
