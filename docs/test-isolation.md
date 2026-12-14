# Fixtures, factories and test isolation

How the tests get their data and why one test cannot disturb another (lesson 09/01).

## Fixtures

| Fixture | Scope | What it gives |
|---|---|---|
| `fake_clock` | per test | a clock the test sets by hand, always starting at 2026-11-12 18:52:03 UTC |
| `fresh_database_url` | per test | a new, empty PostgreSQL database with a random name, dropped after the test (`WITH (FORCE)`) |
| `migrated_database_url` | per test | the same, with every migration applied |
| `ward` (`tests/ward.py`) | per test | the app on a migrated database with two wards, 24 beds and five users seeded, and the fake clock; methods to act as a user, read one value and make a patient, an admission or a device |

Nothing is shared between tests at a wider scope. A test that needs the database asks for it and
gets its own (marker `db`; skipped when `PULSEGUARD_TEST_ADMIN_URL` is not set). The price is a
migrated database per test (about 0.1 s); the gain is that no test can see another one's rows.

The application itself has no module level state a test could leave behind: the source has no
caches (`lru_cache`), globals or module level lists and dicts. The clock is passed in, never read
from the system, so a test that moves time moves only its own.

## Factories

`tests/factories.py` builds valid request bodies: `reading(...)`, `patient(...)`, `device(...)`.
Every one is valid by default and a test changes only what it is about, so the one wrong field is
the one the test names: `reading(PO, 1, at, value=300.1)`. They use no database, no clock and no
randomness, so the same call is the same body. The units of a reading come from
`measurements/rules.py`, not from a copy, and a test checks that what the factory builds passes
every rule.

Further down are the builders that need a database or a running ward and so are not plain
factories: `tests/ingest/bed.py` (`equipped_bed`: a bed with a monitor and two sensors, `Pulse`:
readings one per second), `tests/view/world.py`, `tests/monitor/helpers.py` (messages for the
monitor protocol) and `tests/system/harness.py` (real processes).

## Isolation is tested, not assumed

- `tests/test_isolation.py`: the same test three times, each expecting an empty database, the same
  start time and an app with no user override. A shared database, clock or app would fail the
  second run, whatever order the runs come in.
- `PULSEGUARD_TEST_ORDER` runs the whole suite in another order (`tests/ordering.py`):

```
PULSEGUARD_TEST_ORDER=reverse pytest
PULSEGUARD_TEST_ORDER=random:11 pytest        # any whole number is a seed; same seed, same order
```

  The setting is shown in the report header. A test that only passes after another one then
  fails, and the seed lets you run the failure again. On 2026-12-14 the suite passed in reverse
  order and with seeds 11 and 2026 (1753 passed, 8 skipped each): no test depends on another.

What this does not cover: tests run one after the other in one process. Running them in parallel
(`pytest-xdist`) would need each worker to get its own database names, which they already do (the
name has a random part), but it has not been tried.

## Property tests

`tests/properties/` uses Hypothesis. `PULSEGUARD_HYPOTHESIS=thorough pytest tests/properties` runs
2000 cases per test instead of 100. A failing case is printed as a `@reproduce_failure` line;
put it on the test to run the same case again. The `.hypothesis/` folder (its example database)
is not committed.
