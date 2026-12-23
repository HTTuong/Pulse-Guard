# Debugging a red CI run

A red run is a question with three parts: **which stage, which test, and does it happen on my machine?** This page is the order in which to ask them. It was written after the night of 2026-12-22, when the same acceptance test was red three nights in a row and nobody had looked (F-36, [`findings.md`](findings.md)).

## 1. Find the run and the stage

```bash
gh run list --limit 5                       # status, event (push / schedule), commit
gh run view <run-id>                        # the jobs, in the order of the chain
gh run view <run-id> --log-failed           # only the log of the steps that failed
```

The jobs are a chain (`lint` → `unit` → `api` → `protocol` → `system` → `web-real`, see [`ci.md`](ci.md)), so **the first red job is the one to open**. A job that says "skipped" below it did not fail: it was never started.

## 2. Find the test

The last lines of a pytest log name it: `FAILED tests/...::test_name - message`. For a Robot test the log says `Anna has 0 MONITOR_LOST alarms, expected 1: []`: the text is the keyword's message. If the log is long, the report of each stage is kept for 14 days as an artifact:

```bash
gh run download <run-id> -n junit-api-3.12      # junit-unit-<v>, junit-api-<v>, junit-protocol, junit-system
gh run download <run-id> -n robot-acceptance    # output.xml, log.html, report.html
```

## 3. Run the same stage on your machine

Use the **same command as the workflow**, not "pytest" on everything: the stage decides which tests run. The commands are in `ci.yml`; a test (`tests/test_ci_config.py::test_debugging_guide_matches_workflow`) fails if this page and the file drift apart.

```bash
pytest -q -m "not db and not system" --ignore=tests/protocol --ignore=tests/monitor --ignore=tests/sensor --ignore=tests/simulator    # unit, no database
pytest -q -m "db and not system" --ignore=tests/protocol --ignore=tests/monitor --ignore=tests/sensor --ignore=tests/simulator       # api, needs PostgreSQL
pytest -q -m "not system" tests/protocol tests/monitor tests/sensor tests/simulator                                                     # protocol
pytest tests/system -q                                                                                                                  # night: needs PULSEGUARD_SYSTEM_TESTS=1
robot -A acceptance/robot.args acceptance/suites                                                                                        # night, 26 minutes: run one suite or one test instead
```

The tests that need a database read `PULSEGUARD_TEST_ADMIN_URL` (for example `postgresql+psycopg://postgres@127.0.0.1:5432/postgres`). Without it they are skipped, which looks like a pass; check the count of skipped tests.

## 4. Decide what kind of failure it is

| Sign | Probably | What to do |
|---|---|---|
| Fails every time, here and on CI | A real bug or a changed requirement | Fix the code, or the test if the requirement changed. Write down which. |
| Passes here, fails on CI | The environment: a Python version, a newer dependency, a slower machine, a port | Compare the Python version (3.12 is the floor) and the versions in the log's `pip install` step. |
| Fails one time in several, same test | A timing test (F-19, F-36) | Run it 5 times. Do not add a sleep to make it pass; ask what the requirement says about the time. |
| Fails only at night | A system or acceptance test | Run `workflow_dispatch` (`gh workflow run ci.yml --ref main`) to repeat the night chain on a commit of your choice. |
| The job did not start | The workflow file itself | `gh run view` shows "workflow file issue"; the cause is in `needs`, `if` or a name. |

## 5. Close it

A fix is done when the stage is green on CI, not on your machine. If a test was **weakened** (as FI-13 was), the finding says so and who decides the real fix. A red night that nobody reads is the failure to prevent: turn on the GitHub notification for failed workflow runs.
