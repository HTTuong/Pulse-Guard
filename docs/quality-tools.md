# Quality tools (`qa/`)

Small tools that read the reports the test stages already write (pytest JUnit XML, Robot `output.xml`)
and answer three questions: *what kind of failure is this*, *is the test flaky or broken*, and
*how does the quality change over time*. They use only the standard library and never change a
test result: they describe it.

```
python -m qa classify  reports/junit-unit.xml reports/robot/output.xml
python -m qa rerun     reports/junit-api.xml --times 2
python -m qa judge     reports/robot/output.xml reports/robot-rerun/rerun.xml
python -m qa record    reports/junit-unit.xml --run-id 123 --commit abc1234 --event push
python -m qa flaky     --last 10 --threshold 0.3
```

## 1. Failure classes (lesson 08/02)

A failed test gets one class. The class says who has to look first.

| Class | Meaning | Who looks | Typical words in the message |
|---|---|---|---|
| `PRODUCT_DEFECT` | The product does not do what the requirement says | Developer | `assert`, `AssertionError`, HTTP 500 |
| `AUTOMATION_DEFECT` | The test itself is wrong | Tester | `ImportError`, `NameError`, fixture error, Robot "No keyword with name", Playwright strict-mode locator |
| `INFRASTRUCTURE` | The machine around the test failed | Whoever runs CI | connection refused, no space left, browser missing, process killed, Robot "stopped due to a fatal error" |
| `TIMING` | Something was too slow or too early | Tester first | `Timeout 5000ms exceeded`, `TimeoutError` |
| `TEST_DATA` | The data the test used was not free or not valid | Tester | duplicate key, `MRN_TAKEN`, `SEQ_CONFLICT` |
| `UNCLASSIFIED` | No rule matched | Whoever opens it, then add a rule | (anything else) |

How it decides (`qa/classify.py`): a list of rules in a fixed order, **the first match wins**.
The order is deliberate: a missing import also contains the word "error", so the automation
rules come before the infrastructure rules, and the infrastructure rules before the product
rules, because "connection refused" inside an `assert` message is not a product defect.
A passed or skipped test has no class (`None`).

**Honest limit.** The classification reads words, not meaning. The documented example is F-36:
the message was `assert 0 == 1`, which the rules call `PRODUCT_DEFECT`, while the rerun showed
the test passes on a second try, so it was a timing problem. The class is the *starting point*
for the person who reads the failure; the rerun (next section) gives the second piece of evidence.
`tests/qa/test_results_and_classes.py` keeps this example as a test so the limit stays visible.

## 2. Flaky detection by rerun (lesson 08/02)

*Flaky* = the same test, on the same code, passes and fails. Only a rerun can show that, so:

| Attempts (same commit) | Verdict |
|---|---|
| all passed | `STABLE_PASS` |
| all failed | `STABLE_FAIL` — broken, not flaky |
| some failed, some passed | `FLAKY` |

The verdict also keeps the class of the *first* failure, and the number of failed attempts.
A flaky test is not a pass: it is reported (summary, exit code of `qa flaky`) so it gets fixed
rather than hidden by retries.

- **pytest:** `qa rerun` runs only the failed tests again, `--times N` times (attempts are
  numbered 2..N+1), and prints the verdicts.
- **Robot:** CI runs `robot --rerunfailed reports/robot/output.xml` and `qa judge` compares the
  first report with the rerun. `judge` exits 1 when a test failed on every attempt, 0 when
  everything that failed once passed later (flaky tests are listed but do not make the step red;
  the stage itself is already red from the first run).
- **Over time:** `qa record` appends one line per run to `reports/qa/history.jsonl`
  (run id, commit, time, event, one result per test). `qa flaky --last 10 --threshold 0.3`
  looks at the last runs: a test that flips between pass and fail at least 30 % of the time
  (`flip_rate`) is *flaky by history*. A test that failed on every run is broken, not flaky;
  a test whose results differ on one commit (`mixed_on_one_commit`) is flaky for sure.

## 3. What CI does with it

| Step | When | What |
|---|---|---|
| `python -m qa classify <junit>` after unit / api / protocol / system | the stage failed | writes the class of each failed test into the GitHub step summary |
| `robot --rerunfailed` + `qa classify` + `qa judge` after Robot | **Robot** failed (not when an earlier pytest step stopped the job: then there is no `output.xml`) | the failed acceptance tests run once more; the summary says flaky or failing every time |
| upload `robot-acceptance` | always | now holds `reports/robot` and `reports/robot-rerun`, with the process logs of each failed test in their `logs/` (13/02, [ai-integration.md](ai-integration.md)) |

None of these steps can make a green job red: they run only after a failure and end with
`|| true`, so the job stays as red as the tests made it, never redder.

## 4. The dashboard (lesson 09/02)

```
python -m qa dashboard                       # history -> reports/qa/dashboard.html
python -m qa dashboard reports/junit-unit.xml reports/robot/output.xml   # + these, as the run "now"
```

One HTML file with no script library and no address to load from (it opens offline, light and
dark). It reads the history (`reports/qa/history.jsonl`) and, if given, JUnit XML and Robot
`output.xml` files directly.

| Part | What it shows | How the number is made (`qa/summary.py`) |
|---|---|---|
| Tiles | pass rate, tests, failed, flaky candidates, test time of the latest run | pass rate = passed / (passed + failed), skipped tests are left out |
| Failed tests per run | stacked columns, one colour per class | the class of each failure by the rules of section 1 |
| Flaky rate | line, one point per run | share of the run's tests that passed and failed on one commit, or changed result in at least 30 % of the last 5 runs |
| Test time per run | line | sum of the test durations, **not** the wall clock of the job (tests that run in parallel add up) |
| Slowest tests | ten bars, latest run | the longest durations |
| Flaky candidates, tables | text | the same numbers as the charts, so no colour is needed to read them |

Rules behind the numbers: a test that appears twice in one run (the unit stage runs on Python
3.12 and 3.13) counts once, failed if either failed; a rerun recorded after a run is evidence
about that run's commit but adds no point of its own. Colours are the validated default palette
of the dataviz method (the five class colours pass the colour-blindness separation test in both
modes; four of them are below 3:1 contrast on a white page, which is why every chart has the legend,
the hover text and the table under it). Hovering a run shows its id, commit, time and numbers.

### Where the history comes from

CI job `quality` runs with the night chain and on request. It records the reports of that run
(`junit-*.xml` of the stages that ran, and Robot's `output.xml`) as **one line** of the history and
draws the page. The history is kept as a rolling GitHub Actions **cache** (the newest one is
restored, a new one saved under the run id), and the artifact `quality-dashboard` holds
`dashboard.html` and `history.jsonl` for 30 days. Only night and on-request runs are recorded: a
push run has no system or Robot tests, and mixing them would make test count and time jump up
and down for no reason. A push run still gets its classification in the step summary.

**Limits, said plainly**

- The history starts with the first night after this job exists. Reports of older runs cannot be
  imported from this workstation (GitHub's artifact storage is blocked here), and they are
  deleted after 14 days anyway. `qa record --at <time>` can add an old run by hand.
- GitHub drops a cache that is not used for 7 days: after a quiet week the history starts again,
  but the last `history.jsonl` is still in the artifact for 30 days and can be put back.
- The dashboard shows what the tools measure. With few runs, a flaky rate is a guess:
  one run draws no line, and "flaky" needs at least one change of result.

## 5. Requirement traceability matrix (lesson 10/02)

```
python -m tests.rtm                # the matrix on the screen
python -m tests.rtm --write        # into docs/traceability.md
python -m tests.rtm --csv rtm.csv  # one row per requirement, for a spreadsheet
```

The matrix is **requirement by layer** and is generated from the places where a test names its
requirement: `@pytest.mark.rule` (pytest, split into unit / api / protocol / system by the CI stage
that runs it), `[Tags]` in the Robot suites, and the id in the title of a vitest or Playwright test
or of the `describe` around it. Nothing is imported or run; the files are read as text. Details and
the matrix itself: [`traceability.md`](traceability.md).

What it shows that the old pytest-only table did not:

- **REQ-VIEW-04** (the central view says after 10 s that it cannot reach the backend) looked like
  "no test" in the pytest table. The web tests (vitest and Playwright) check it, so it is not
  a gap. It was a reading error of the table, not of the product.
- **The requirements with no test in any layer** are four, each with its reason: REQ-ALM-06 and
  REQ-ALM-07 are not built, REQ-NFR-01 and REQ-NFR-02 need a load run that has not been done.
- **Requirements that one layer alone checks**: REQ-DEV-01, REQ-DEV-04 and REQ-NFR-04, all in the
  API layer. A change that breaks the API tests' blind spot has no second net.

The tests of the matrix (`tests/test_rtm.py`) fail when: the document is out of date; a test names
an id that is not in the PRD (a typo would otherwise make a requirement look covered by nothing, or
by a test that checks something else); a requirement has no test and no written reason; the Robot
reader disagrees with Robot's own parser on a test or a tag; or a layer does not hold exactly the
tests of the CI stage that runs it.

**Limits.** The counts are tests that *name* the requirement, not proof that they check it well
(that is the job of the mutation checks of each lesson). A mark on a whole file counts every test
of the file. A parametrized test, and a Playwright test that a `for` loop writes several times,
count once. A requirement named only in a comment is not found. The CI job `quality` prints the
matrix in the run summary and uploads `rtm.csv` with the dashboard.

## Tests of the tools

`tests/qa/` (marked `meta`: they test the test tools, not a requirement). Every rule, the rule
order, the flaky verdict, the flip rate, the rerun (once with a fake runner and once with a real
pytest in a temporary directory), the history file and the commands have a test, and each was
seen failing when the code was broken on purpose (mutation check). `tests/test_ci_config.py`
checks the CI steps above, including that the Robot rerun is skipped when Robot did not run.
