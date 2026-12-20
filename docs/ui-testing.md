# Testing the central view in a browser

Lesson 30/01. The page (`web/`) has three layers of test, and each answers a different question.

| Layer | Where | Runs | Question it answers |
|---|---|---|---|
| Unit | `web/src/*.test.ts` (vitest) | `npm test`, about 0.4 s | Is the decision right? Which value is "not current", in what order are alarms listed, where does the chart line stop? No browser, no React. |
| Mocked browser | `web/tests/mocked` (Playwright) | `npm run test:e2e:mocked`, about 7 s | Does the page do the right thing when the backend does *this*? The backend is a script (`page.route`). |
| Real browser | `web/tests/real` (Playwright) | `npm run test:e2e:real`, about 1.5 min | Does the page work with the real backend, database and sensors? |
| Contract | `tests/test_web_contract.py` (pytest) | with the Python suite | Do the hand-written types in `web/src/api.ts` match `docs/openapi.yaml`? |

## When to mock the backend and when not

**Mock when the test needs the backend to do something on cue that a real one will not, or
should not, do:**

- silence for exactly 10 s, and a request that never answers (REQ-VIEW-04). With Playwright's
  clock the 10 s take milliseconds, and the boundary (8 s: nothing, 11 s: banner) can be tested;
- an HTTP 401, 403 or 500 at a chosen moment;
- a 409 on acknowledge, because a colleague was one click ahead. A real backend can do this only
  with two browsers and luck;
- a stale value, a lost device, ten alarms of every kind, a role the seed data does not have.

A mocked test is fast and does not flake. Its weakness is that it proves the page agrees with
the *test's idea* of the backend. If the backend renames a field, every mocked test stays green.

**Do not mock when the thing being tested is the agreement between page and backend, or real timing:**

- the page can sign in, read `/overview`, and shows what the simulator sent (types, field names, units);
- an alarm raised by the engine from real readings reaches the screen, and the acknowledge changes
  the database (the test asks the API afterwards, it does not trust the page);
- what each role sees, because the server enforces it: a nurse of another unit gets other data, a
  technician gets 403. A mock would only repeat what the test already believes;
- the backend stopping and coming back.

A real test is slow (a tachycardia alarm needs about 70 s of simulated time), needs PostgreSQL, and
can fail because of the machine. So there are few of them, they share one world, and each uses its
own bed.

**Rules that follow from this**

1. Every requirement gets its edge cases in the mocked suite and one happy path in the real suite.
2. The contract test and the real suite are what protect the mocks from drifting: the mocks'
   shapes were checked against `docs/openapi.yaml`, and a real run follows each mocked claim.
3. A mock answers every route the test needs and nothing else: an unmocked call is a 502 that
   fails the test, so a new request in the page cannot slip through unnoticed.
4. The real suite never fakes time. The mocked suite always may.
5. Tests find things by `data-testid` and by role and label, not by CSS or position.

## What the first browser run found

The unit tests and the build were green when the page was first opened against the real backend,
and it crashed: the hand-written `Me` type had `units` where the API sends `unit_ids`. Two more
fields were optional in the API but typed as always present. That is why the contract test exists
and why the real suite is not optional.

## Running it

```
cd web && npm ci
npm test                   # unit
npm run test:e2e:mocked    # builds the page, serves it, runs the mocked suite
npm run test:e2e:real      # also needs PostgreSQL (PULSEGUARD_TEST_ADMIN_URL) and `pip install -e ".[dev]"`
```

Chrome is the one on the machine (`/usr/bin/google-chrome`, or `PULSEGUARD_CHROME`); without one,
run `npx playwright install chromium` first. `PULSEGUARD_PYTHON` names the Python that has
PulseGuard installed (default `python`).

## Cost of one poll (for ADR-005)

12 patients in one unit, one viewer, 100 requests, on the test machine with backend, database and
12 simulators on the same two cores: 13.4 KB an answer, median 94 ms, 95th percentile 179 ms.
Not measured: many viewers at once. That is the number to take before the viewer count passes
about 50, and the reason ADR-005 names a threshold.

## Mutants

Ten changes to the page, each of which a test must notice (`vitest` or the mocked suite): the
silence limit 10 s to 20 s; the server's stale flag ignored; a 409 treated as a failure; alarm order
reversed; no refresh after acknowledge; no cancel of a hanging request; a lost device not marked; a
technician let into the view; alarm marks on the chart removed; a 401 ignored. **10 of 10 killed**;
two survived the first version of the suite (no refresh after acknowledge, and the 10 s limit, which
was in a constant written differently from what the mutant looked for) and the acknowledge tests
were tightened (the list must change within 1 s of the click, sooner than the next poll).

## Not covered

- Layout and looks (no screenshot comparison); only that the right things are shown.
- Other browsers than Chrome; a screen reader.
- Many viewers at once; a tab in the background for hours.
- Alarm sounds: the page makes none (decision for a later lesson, not an oversight).

## What a session by hand found (lesson 35/01)

The three layers above did not catch four faults of layout (a page that scrolls sideways on a narrow window, a long name that leaves its card) because no test looked at the width of the page. They were found by an exploratory session ([`exploratory-testing.md`](exploratory-testing.md)) and now have mocked tests (`web/tests/mocked/layout.spec.ts`). The test of the rule "do not scroll sideways" costs one line (`scrollWidth - clientWidth <= 0`); knowing to ask took a person looking at a phone-sized window.
