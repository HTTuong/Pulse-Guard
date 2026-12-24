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
| receive credentials | patterns are redacted before a text is sent | `test_secrets_and_addresses_are_taken_out_before_a_text_can_be_sent` |

It may: propose scenarios, propose a failure class and where to look, quote logs, list what it
cannot tell from the input.

## Data

- All data in the project is synthetic. **Do not point these tools at real patient data**: the
  redaction removes credentials and e-mail addresses, not names or health data.
- With the `ollama` provider nothing leaves the machine. With the `anthropic` provider the
  redacted prompt is sent to the Claude API. With no provider configured nothing is sent.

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
- Nothing runs in CI.
