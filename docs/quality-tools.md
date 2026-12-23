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
| upload `robot-acceptance` | always | now holds `reports/robot` and `reports/robot-rerun` |

None of these steps can make a green job red: they run only after a failure and end with
`|| true`, so the job stays as red as the tests made it, never redder.

## Tests of the tools

`tests/qa/` (marked `meta`: they test the test tools, not a requirement). Every rule, the rule
order, the flaky verdict, the flip rate, the rerun (once with a fake runner and once with a real
pytest in a temporary directory), the history file and the commands have a test, and each was
seen failing when the code was broken on purpose (mutation check). `tests/test_ci_config.py`
checks the CI steps above, including that the Robot rerun is skipped when Robot did not run.
