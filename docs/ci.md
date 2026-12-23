# Continuous integration

`.github/workflows/ci.yml`, added in d260. The same checks a developer runs by hand (see the README), on a clean machine, for every push to `main` and every pull request.

The jobs are stages of a pipeline. Each `needs` the one before, cheapest first, so a red run stops early and does not spend the minutes of the slow ones (lesson 36/02):

```
lint -> unit -> api -> protocol -> system (Robot) -> web-real
          \-> web (beside unit, from lint) ------/
```

| Stage | Runs | What | Report kept |
|---|---|---|---|
| `lint` | push, pull request, night, on request | `ruff check .`, `ruff format --check .`, `mypy` on Python 3.12 | none |
| `unit` | push, pull request, night, on request | `pytest -m "not db and not system"` without the protocol folders, Python 3.12 and 3.13, no database | `junit-unit-<version>` |
| `api` | push, pull request, night, on request | `pytest -m "db and not system"` without the protocol folders, Python 3.12 and 3.13, with PostgreSQL 17 as a service | `junit-api-<version>` |
| `protocol` | push, pull request, night, on request | `pytest -m "not system" tests/protocol tests/monitor tests/sensor tests/simulator`, Python 3.12, with PostgreSQL | `junit-protocol` |
| `web` | push, pull request, night, on request | types, vitest and the mocked browser suite (no backend) | `playwright-mocked` on failure |
| `system` | **night (03:41 UTC) and on request only** | `PULSEGUARD_SYSTEM_TESTS=1 pytest tests/system -q`, then the Robot acceptance suites (`robot -A acceptance/robot.args acceptance/suites`, `PULSEGUARD_ENV=ci`): the real backend, monitors and sensors as processes | `junit-system` and `robot-acceptance` (`output.xml`, `log.html`, `report.html`) |
| `quality` | night and on request only, after the stages above even when one is red | records the reports of that run in the history and draws the dashboard (`python -m qa record`, `python -m qa dashboard`, [`quality-tools.md`](quality-tools.md)) | `quality-dashboard` (`dashboard.html`, `history.jsonl`, 30 days) |
| `web-real` | night and on request only | the page, the backend, PostgreSQL and the simulator together in a real browser | `playwright-real` |

Before lesson 36/02 there was one `test` job with `pytest -q`. The three stages together run the same tests (a test in `tests/test_ci_config.py` collects each stage and checks that every test is in exactly one of unit, api, protocol and system), but they report separately: a red `unit` says it is not the database, a red `protocol` says it is not the API.

The system stage is the slow one: on a GitHub runner `pytest tests/system` takes about 6 minutes and the 34 Robot tests about 26, so the whole stage is about 33 minutes (nights of 20 to 22 December 2026). That is why it does not run on every push, and why Robot is not the stage after `protocol` for a push. A red system stage does not stop `web-real` (the condition is `!cancelled()` and the mocked browser suite passed); a red `web` does.

On request: Actions tab, CI, Run workflow.

## Why it is built like this

- **Python 3.12 and 3.13.** 3.12 is the lowest version `pyproject.toml` allows, so it is the one that must never break; 3.13 is the one in daily use. The lint job and the system tests use the lowest.
- **PostgreSQL 17, the version of `docker-compose.yml`.** The tests create and drop one database each, so the user is `postgres`. The job waits for `pg_isready` before the first test.
- **The system tests do not run on every push.** They take 6 minutes and start processes on real ports, which makes them the likeliest to be slow or flaky. A night run finds a problem within a day, and a push is not held up by it.
- **Read-only token, a time limit on every job, a new push cancels the run before it.** No secrets are used or needed: all data is synthetic and the database password is that of a throw-away container.
- **Actions are pinned to a major version** (`@v4`, `@v5`), not to a commit. That is a choice for a practice project; for a real one the commit hash is the safe pin.
- **The JUnit report is kept** (d261, one file per stage since 36/02). pytest writes `reports/junit.xml` by default (`pyproject.toml`); each stage passes `--junitxml=reports/junit-<stage>.xml`, which wins, so the uploads of the matrix cannot overwrite each other (the name has the Python version). The test jobs upload it as an artifact (`junit-python-3.12`, `junit-python-3.13`, `junit-system`, 14 days) after the tests, also when one fails, and fail if the file is missing. Each case has the property `rules` with its requirement ids ([`traceability.md`](traceability.md)).
- **The acceptance suites** (d268) run in the same night job, after the system tests, with the wider limits of `acceptance/variables/ci.py`. `reports/robot/` (`output.xml`, `log.html`, `report.html`) is kept like the JUnit report. On every push only their shape is checked, without starting a process (`tests/test_acceptance_layout.py`: a Robot dry run resolves every keyword, every test case has a requirement tag that exists). The job's limit is 45 minutes.
- **Toxiproxy for the fault tests** (d274): the night job downloads `toxiproxy-server` v2.12.0 from the project's GitHub release and checks its sha256 (`556d8911...2fc`, full value in `ci.yml`) before it may run, then sets `PULSEGUARD_TOXIPROXY`. The hash is the one in the release's own `checksums.txt`, which I compared on 2026-12-15 with the hash of the file I downloaded: it guards against a damaged or changed download, not against a release that was replaced on purpose, since both come from the same place. Without the binary, the tests that need it are skipped, not failed, so a developer's machine does not need it. Details of what it injects: [`fault-injection.md`](fault-injection.md). Full hash: `556d891134a3c582dc1e1a3f7335fd55142e5965769855a00b944e13e48302fc`.
- **A test reads the workflow** (`tests/test_ci_config.py`, 23 tests): the six jobs and their triggers, the commands against the README, the Python floor against `pyproject.toml`, the database against `docker-compose.yml`, the system tests only at night, pinned actions, read-only permissions, time limits. Changes to the file were tried one at a time, and each fails a test (10 more for the stages of 36/02). A last test checks that the commands in [`ci-debugging.md`](ci-debugging.md) are the ones the workflow runs.

## Run it the way CI does

CI starts from nothing. A virtual environment that has other packages in it can differ: in the one this was written in, `httpx2` came with another tool, `starlette` used it for its `TestClient`, and `mypy` reported 14 errors that a clean install does not have. So:

```bash
python3 -m venv /tmp/ci && /tmp/ci/bin/pip install -e ".[dev]"
/tmp/ci/bin/ruff check . && /tmp/ci/bin/ruff format --check . && /tmp/ci/bin/mypy
PULSEGUARD_TEST_ADMIN_URL=postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres /tmp/ci/bin/pytest -q
```

On 2026-12-12 this gave: ruff and mypy clean, 1713 passed, 8 skipped (the system tests).

## Not in CI yet

- **A notification when a night run fails.** It is a setting of GitHub (Settings, Notifications, Actions), not a file. Without it the red nights of 20 to 22 December went unseen for three days. How to read a red run: [`ci-debugging.md`](ci-debugging.md).

- **A new version of a dependency.** Only the direct dependencies are pinned in `pyproject.toml`, so a clean install takes the newest `starlette`, `anyio` and the others. The runs of a day can differ from the runs of the day before. Starlette already warns that its `TestClient` will want `httpx2`. A lock file would make a run repeatable; it is not done.
- **Logs of a failed system test** are in the job log (the report ends with the last lines of each process) and are not kept as a file; only the JUnit report is.
- **A required check on `main`**, so that a failing run blocks a merge, is a setting on GitHub, not a file in the repository.

- **The central view in a browser** (d282, lesson 30/01, [`ui-testing.md`](ui-testing.md)): job `web` on every push (types, vitest, the mocked Playwright suite; no backend, about a minute) and job `web-real` with the night job (the real backend, PostgreSQL and the simulator, about 1.5 minutes plus setup). The runner's own Chrome is used. A failed run keeps `web/test-results` (traces and screenshots) for 14 days.

## What the nights showed (2026-12-22)

A look at the nightly runs found `System and acceptance tests` red on 20, 21 and 22 December. One Robot test (FI-13, database down for 20 s) expected one MONITOR_LOST alarm and found none. It is a timing result of finding F-19, not a change of code: see F-36 in [`findings.md`](findings.md). The test now accepts none or one. Nobody had looked at the night run for three days, which is the lesson: **a schedule that nobody reads is not a check.** A failed night run now needs a notification (a setting of GitHub, not a file in the repository; see "Not in CI yet").
