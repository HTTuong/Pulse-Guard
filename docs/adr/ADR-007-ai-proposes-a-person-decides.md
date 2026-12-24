# ADR-007: AI proposes, a person decides

Status: Accepted. Date: 2026-12-24 (lesson 11/02). Written by Claude for Tuong's project; Tuong
has not reviewed it yet.

## Context

A language model can write test ideas and read a failure report faster than a person. It can also
be confidently wrong: invent a number that no requirement contains, quote a log line that does not
exist, or explain a product defect away as "timing". Its answer to the same question can differ
between two runs. In a monitoring system a missed defect can mean a missed alarm (R-ALM in the
risk analysis), and a test suite is only worth something if its expected results come from the
requirements, not from whatever the product (or a model) happens to say.

## Decision

The model **proposes**; a named person **decides**. In particular it never:

1. decides that a test passed or failed,
2. writes or changes an expected result,
3. closes, downgrades or hides a defect,
4. puts anything into a test suite, the product or the requirements.

These are enforced by the shape of the code, not by the prompt, because a prompt is a request and
a model (or a log line with instructions in it) can ignore it:

- the AI tools have no way to run a program and write only into `reports/ai/` and
  `docs/ai/reviews/` (`ai/store.py`);
- nothing that decides a verdict imports them;
- a proposal is `proposed` until a person's decision, bound to a fingerprint of the exact content,
  says otherwise (`ai/review.py`);
- the model's answer is a typed structure with no field for a verdict, a test status or a defect
  state, and automatic checks compare what it claims with the requirement or the log it quotes.

No model is called unless one is configured, and secrets are removed from every text first.

## Alternatives considered

| Alternative | Why not |
|---|---|
| AI triage that closes "flaky" or "known" failures by itself | one wrong closure hides a real defect, and nobody looks at what is closed |
| "Self-healing" tests that update the expected result when the product changes | turns every regression into the new truth |
| An AI gate in CI that passes or fails a build | a verdict that differs between two runs of the same code cannot be trusted or reproduced |
| Generated tests committed directly | tests that assert what the code does, not what it should do, and count as coverage in the traceability matrix |
| No AI at all | gives up a useful second reader of logs and a checklist of test ideas, which are safe when a person decides |

## Consequences

- Slower than full automation: each accepted item costs a person's reading. That is the point.
- The review can become a rubber stamp. The reason field and the warnings from the automatic
  checks make it harder, not impossible.
- The reviewer's name is not authentication; the git history of `docs/ai/reviews/` is the record.
- Automatic checks catch invented quotes and numbers, not wrong reasoning built from real quotes.
