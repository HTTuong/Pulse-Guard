# AI integration: what it does, what it may not do

Lesson 11/02. Decision record: [ADR-007](adr/ADR-007-ai-proposes-a-person-decides.md).

## Two uses

| Use | Input | Output | Who decides |
|---|---|---|---|
| Test design (12/02) | one requirement from `prd.md` | test scenarios (positive, negative, boundary, timing, recovery, security) | a person accepts or rejects each one |
| Failure analysis (13/02) | Robot report, application log, device log, network events | a suggested class with evidence quoted from the logs | the person who investigates the failure |

```mermaid
flowchart LR
    A[requirement or<br>report and logs] --> B[redact secrets]
    B --> C{model<br>configured?}
    C -- no --> P[prompt saved as a file]
    C -- yes --> M[model: typed answer only,<br>no tools]
    P -. answer pasted back .-> V
    M --> V[automatic checks:<br>shape, REQ id, quotes, numbers]
    V --> R[proposal in reports/ai or docs/ai/reviews]
    R --> H{person}
    H -- accepts --> T[the person writes the test<br>or fixes the defect]
    H -- rejects --> X[kept with the reason]
```

## May and may not

| The AI may not | How it is held | Test |
|---|---|---|
| decide pass or fail | no code in `src/`, `qa/`, `acceptance/` or `tests/` imports `ai/` | `test_nothing_that_decides_a_pass_or_a_fail_imports_the_ai_tools` |
| change an expected result, a requirement, a test or the product | every write goes through `ai/store.py`, which allows two folders only | `test_the_writer_refuses_tests_expected_results_defects_and_the_product`, `test_every_file_the_ai_tools_write_goes_through_the_guarded_writer` |
| close or hide a defect | no program can be run, no issue tracker is reachable, `findings.md` is not writable | `test_the_ai_tools_cannot_run_programs_so_they_cannot_commit_push_or_close_anything` |
| have its output used before review | `review.accepted()` returns only what a person accepted | `test_a_proposal_counts_for_nothing_until_a_person_accepts_it` |
| keep an approval after the content changed | the decision is bound to a fingerprint | `test_editing_a_proposal_after_the_decision_makes_it_a_proposal_again` |
| approve itself | model and script names are refused as reviewer | `test_the_model_or_a_script_cannot_sign_off_its_own_proposal` |
| state a cause that no log line shows | a quote that is not in the cited line is removed; a class with no quote left becomes `UNCLASSIFIED` | `test_a_quote_that_cannot_be_found_is_taken_out_and_said`, `test_a_class_without_one_real_quote_is_unclassified` |
| receive credentials | patterns are redacted before a text is sent | `test_secrets_and_addresses_are_taken_out_before_a_text_can_be_sent` |

It may: propose scenarios, propose a failure class and where to look, quote logs, list what it
cannot tell from the input.

## Data

- All data in the project is synthetic. **Do not point these tools at real patient data**: the
  redaction removes credentials and e-mail addresses, not names or health data.
- With the `ollama` provider nothing leaves the machine. With the `anthropic` provider the
  redacted prompt is sent to the Claude API. With no provider configured nothing is sent.

## Test design (lesson 12/02)

```
python -m ai design REQ-ALM-01                      # ask the configured model
python -m ai design REQ-ALM-01 --prompt-only        # or: write the prompt, paste it anywhere
python -m ai design REQ-ALM-01 --answer a.json --model NAME
python -m ai show   docs/ai/reviews/test-scenarios-REQ-ALM-01.json
python -m ai accept docs/ai/reviews/test-scenarios-REQ-ALM-01.json S1 --by "Your Name" --reason "..."
python -m ai reject ... S6 --by "Your Name" --reason "..."
python -m ai export docs/ai/reviews/test-scenarios-REQ-ALM-01.json
```

To call a model, set `PULSEGUARD_AI_PROVIDER` (`ollama`, with `PULSEGUARD_AI_MODEL`, or
`anthropic`, with `PULSEGUARD_AI_API_KEY`; `pip install -e ".[ai]"`). `ANTHROPIC_*` variables are
not used on purpose.

The model gets one requirement with its sub-points, the requirements it names, and the
conventions, decisions and default limits of `prd.md`. It must answer as a `ScenarioSet`
(Pydantic, sent as a JSON schema). Checks that need no model then run:

| Check | Result |
|---|---|
| `req_id` is not the requirement asked for | the scenario is dropped, and said |
| `requirement_quote` is not in the text (15 characters or more) | warning: the expected result has no source |
| a number in `expected_result` is not in the requirement or in a real quote | warning |
| no steps, or the same title twice | warning |
| a category has no scenario and no reason | note |

A scenario with a warning can be accepted only with `--seen-warnings`. A person may edit the
content in the JSON file; `accept` checks the edited text again, and an earlier decision no longer
applies to it. `export` writes the accepted ones to `reports/ai/` as a work list with pytest
stubs. They are not written into `tests/`: an unwritten test must not count as coverage in the
traceability matrix.

**The example in the repository** (`docs/ai/reviews/test-scenarios-REQ-ALM-01.json`) was written
by Claude in the coding session and imported with `--answer`; no model API was called. It is not a
blind trial: the author had seen the product. All eight scenarios are still proposals. One of them
(S6) quotes the header of the limits table instead of the pulse row, and the number check caught
it. It also asks two questions the requirement does not answer (the exact 5 s edge; whether time
in the medium band counts towards the high one).

## Failure analysis (lesson 13/02)

```
python -m ai analyze reports/robot/output.xml                  # every failed test (--limit 5)
python -m ai analyze reports/robot/output.xml --test "cut link" --prompt-only
python -m ai analyze reports/robot/output.xml --test "cut link" --answer a.json --model NAME
python -m ai accept reports/ai/failure-....json F1 --by "Your Name" --reason "..."
```

The model is configured as for test design. Exit code 0 means the analysis was written, whatever
class it says.

**Where the input comes from.** The suite's logs lived in a temporary folder that was deleted with
it. Now, when a Robot test fails, `acceptance/` copies them to `<output dir>/logs/failure-N/` with
the start and end of the test (`tests/system/evidence.py`); CI uploads them with the reports. For a
run downloaded from CI, unpack the artifact and point the command at its `output.xml`.

| Input | From | Sent |
|---|---|---|
| Robot report | `output.xml` | failure message, keywords down to the one that failed, its messages; the text of the requirements the test names |
| application log | `monitor-*.log`, `backend.log`, `backend.out` | lines of the time of the test; from the access log (no times) only errors and 4xx/5xx |
| device log | `sensor-*.log`, `sensor-*.out` | the same, and the simulator's closing count |
| network events | `events.log`, `toxiproxy.out` | every link cut, slowed or restored and every process started, stopped or killed; Toxiproxy's own lines without debug and trace |

Every line is redacted and keeps its file and line number (`monitor-SN-PM-0001.log:97`). Long runs
of the same event keep their first and last lines, and about 30 000 characters are shared between
network, application and device so that a talkative log cannot push the others out. What was left
out is listed, for the model and for the reader.

**Output.** A class of the five from [quality-tools.md](quality-tools.md) or `UNCLASSIFIED`, the
model's own confidence, a summary, the evidence (`file:line`, the quote, what it shows), what was
ruled out and what to check next. Beside it stands the class of the word rules of 08/02, and a
warning when the two differ. The checks prove that a quoted line exists. They do not prove that it
shows what the model says it shows: that is the reader's work.

**One real failure** (`tests/ai/data/failed_run/`): the cut-link test FI-07, run once with a defect
put into the monitor on purpose (buffered readings dropped when a forward failed). The report says
only "found 19 of 35" and the word rules say `UNCLASSIFIED`. The logs show that the sensor had 70
readings acknowledged, that the failed batches held only 2 to 14 readings each, and that one batch
of 32 was forwarded after the cut. The `answer.json` next to it was written by hand to test the
command; no model was called, so there is no result yet about how well a model finds this.

## Ways it can go wrong

| Failure | What limits it | What is left |
|---|---|---|
| invented evidence | a quote must be found in the cited log line | real quotes, wrong conclusion |
| invented numbers in an expected result | numbers are compared with the requirement text | a wrong reading of a correct number |
| instructions hidden in a log line (prompt injection) | the model has no tools; its answer is only data that a person reads | a misleading suggestion |
| different answer each run | provenance is stored; a verdict never depends on it | two reviewers may see different proposals |
| model unavailable or refuses | the command says so and stops; tests and CI do not depend on it | no suggestion |
| cost and size | input is cut to a budget, tokens are recorded | a long log can lose the line that mattered |

## Not done

- No measured quality yet. A *golden set* (failures with a known cause, requirements with a
  reviewed scenario list) and the share the model gets right are the next step, and until then
  nothing here is evidence that the suggestions are good.
- No model has been run on a failure or a requirement yet.
- Nothing of `ai/` runs in CI. Logs are kept for Robot failures only, not for failed pytest system
  tests.
