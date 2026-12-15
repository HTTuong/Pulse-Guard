# ADR-003: pytest for rules, Robot Framework for acceptance

Status: Accepted. Date: 2026-12-15 (d268).

## Context

PulseGuard has two kinds of questions to answer about itself.

- **Does each rule hold, at its edges, for every wrong input?** The 20 protocol rules, the measurement ranges, the alarm engine, the database constraints, the API contract. These need thousands of cases, a fake clock, mutants and a test that runs in milliseconds. 2237 tests of this kind exist (d249 to d267).
- **Does the whole thing do what a person asked of it?** A nurse admits a patient, devices are paired, the sensor measures, an alarm rises, a nurse acknowledges it, the patient is discharged. These need real processes in real time, take minutes, and a reader who is not a programmer (a clinical engineer, a tester from another team) should be able to read the test and say "yes, that is what we agreed".

One tool can do both, but each is bad at the other's job. A rule test written in a keyword language is long and slow; an end to end flow written as 60 lines of Python with `httpx` calls hides the story it tells.

## Options

| Option | For | Against |
|---|---|---|
| Only pytest | One tool, one report, one language; fast; fixtures and `parametrize` fit rule tests | The acceptance flows read as code; a reader needs to know Python and the harness to check that they say the right thing |
| Only Robot Framework | Readable test cases, tags, one report for everyone | Slow for thousands of cases; no `parametrize` or property tests; mutants run for hours; a keyword for every wrong value is noise |
| pytest for rules and Robot for acceptance | Each does what it is good at; the acceptance suites stay few and readable; both can call the same Python harness | Two tools to learn and keep up to date; two reports; the risk that the same thing is tested twice |
| Gherkin (behave or pytest-bdd) | Readable scenarios in pytest | A third dialect; Robot gives the same readability with tags, libraries and a report included |

## Decision

pytest and Robot Framework, with a line between them.

| | pytest (`tests/`) | Robot Framework (`acceptance/`) |
|---|---|---|
| Question | Does this rule hold? | Does this flow work for the person doing it? |
| Unit of a test | A rule, an edge, a wrong value, a property | A story of a patient, a nurse, a device, from start to end |
| System under test | A function, the app in the same process, a database, or one pair of real processes | The real processes and the real HTTP API, only |
| Count and speed | Thousands, a minute or so for all of them (without `system`) | Tens, a few minutes each; night and on request only |
| Who reads it | A developer | A developer, a tester, a clinical engineer |
| Traceability | `@pytest.mark.rule("REQ-...")` into `docs/traceability.md` | `[Tags]    REQ-...` on each test case, checked against `prd.md` |
| Fault injection and mutants | Yes, this is where they live | No: a Robot test is run against a mutant by hand, as proof, never as the way to find one |

What does **not** go into Robot: a boundary value, a wrong field, a timer limit, a race, anything that needs a fake clock, anything where the answer is a list of 40 cases. What does **not** stay only in pytest: a requirement whose story passes through more than one process and a person's decision.

How they share work:

- **One harness.** Starting a database, the backend, a monitor and a sensor is written once, in `tests/system/harness.py`. The Robot libraries in `acceptance/libraries/` call it. They add words (keywords), not behaviour.
- **Keywords say what a person does.** `Start Sensor With Scenario desaturation For Anna`, not `POST /sessions`. A keyword that is a thin wrapper of one HTTP call is a sign that the library is at the wrong level.
- **Every test case has a requirement.** `[Tags]    REQ-ALM-03`, or `meta` for a test about the system itself. A test with neither fails a pytest check.
- **Settings by environment.** `acceptance/variables/local.py` and `ci.py` have the same names; the environment variable `PULSEGUARD_ENV` picks one. Only limits (how long to wait) differ, never what is asserted.

## Consequences

- Two reports: `reports/junit.xml` (pytest) and `reports/robot/` (`output.xml`, `log.html`, `report.html`), both kept by the night job.
- The acceptance suites run at night and on request, with the system tests, not on every push (docs/ci.md). A pytest test (`tests/test_acceptance_layout.py`) checks on every push that the suites are well formed: a dry run resolves every keyword, every test case has a requirement tag that exists, the variable files have the same names.
- Duplicate coverage is accepted where a story needs it. The test of the rule stays in pytest; the Robot test only shows that the rule is reached from the front door.
- If a flow in Robot starts to need a fake clock or a hundred cases, it moves to pytest.
