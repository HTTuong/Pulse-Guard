# Security testing of PulseGuard

Lesson 33/01. What was tested, what was found, what is accepted and what is not covered. The system is a practice system with synthetic data (REQ-NFR-04); the tests are written as if it were not.

## What is tested, and where

| Question | Test | What would show a failure |
|---|---|---|
| Which role may call which route? | `tests/access/test_matrix.py` (every route, 7 kinds of caller, snapshot of the database before and after) | a cell with another status, or a change in the database |
| Can a route exist that nobody put in the matrix? | `tests/security/test_route_inventory.py` | a route (from the schema the application builds) with no row, or a row with no route; only `POST /auth/login` is declared public |
| Can the right role reach another unit's patient with a known id (IDOR)? | `tests/security/test_idor.py` | a 200, or a patient's name or record number anywhere in a body, or a changed row; reads, writes, bed ids in the body, lists, cursors |
| Does a bad token work anywhere? | `tests/security/test_forged_tokens.py` | any of 20 bad tokens (other secret, `alg: none`, HS512, changed payload with old signature, expired, from the future, one year, wrong audience, unknown user, ...) not refused on any route |
| Is the role taken from the token? | same file | a nurse's token with `role: ADMIN` inside it that acts as admin |
| Can any field, id, query or body shape make a 500? | `tests/security/test_invalid_input.py` | a status of 500 or more, or the inside of the server (a traceback, SQL, a path) in a body |
| Are the written limits exact? | same file | 1 000 000 bytes read and 1 000 001 refused; 1000 readings and 1001 refused; `seq` 2^31-1 stored and 2^31 refused; also without `Content-Length` |
| Is hostile text only data? | same file | SQL, markup or template text stored changed, or run |
| Do the unit tests of the token code still hold? | `tests/access/test_tokens.py`, `test_login.py` | (existing) |

The sweep sends 480 requests with awkward values (`null`, empty, 5000 characters, NUL, `'; DROP TABLE`, markup, `2**63`, a float where an integer is wanted, lists and objects where text is wanted) and 60 with bad ids. It uses the rows of the matrix, so a new route is swept as soon as it has a row.

## Findings

| Id | What | Status |
|---|---|---|
| F-23 | `seq` over 32 bits: 500 | fixed |
| F-25 | NUL in any text: 500 (also on login, which needs no token) | fixed |
| F-26 | 1 MB limit checked `Content-Length` on ingest only | fixed (middleware counts bytes, every route) |
| F-27 | 100 000 `unit_codes`: 503 | fixed (limit 100) |
| F-28 | the same unit twice in `unit_codes`: 500 | fixed |
| F-29 | `GET /devices` shows session ids of other wards; 403 vs 404 shows that an id exists | accepted, see below |
| F-30 | no limit on failed logins | fixed (37/03): growing delay per email and address, 429 |

Details and steps are in `docs/findings.md`. The IDOR and token tests found nothing: every route answered as it should. That is a result, and the tests stay because the matrix before them had two routes missing (`/sessions/{id}/measurements` and `/sessions/{id}/alarms`), which are the ones that return vital signs.

## Decisions for the user

1. **Failed logins (F-30).** Options: (a) leave it, since the users are synthetic; (b) a growing delay per email and per address, which does not lock anyone out; (c) a lock after N tries, which an attacker can use to lock a nurse out in the middle of a shift. Recommendation: (b). **Done in lesson 37/03: (b).**
2. **Existence of ids (F-29).** Accepted now. If the rule becomes "another ward's id looks the same as no id", the unit check moves before the 404 and the device list hides `session_id` of other wards; the tests that pin today's 403/404 would then change on purpose.

## What was not tested

- **Transport**: TLS, certificates, headers such as HSTS; the backend is plain HTTP behind whatever the ward uses.
- **Secrets**: the JWT secret and device credentials are checked for length and hashing (`tests/access`), not for how the deployment stores them.
- **The TCP side** between sensor and monitor: frame size and malformed frames are tested in `tests/protocol` and `tests/monitor`, but not as an attack from the network (no authentication exists on that link by design, see `docs/protocol.md`).
- **Denial of service by volume**: the limits above bound one request; many requests are the load of `docs/performance.md` (and F-24 there).
- **The web page**: no `innerHTML` or `dangerouslySetInnerHTML` in `web/src` (searched), so names are shown as text; there is no browser test with a hostile name.
- **Dependencies**: no scan of known vulnerabilities in packages was run.
- **Timing**: wrong password and unknown user take about as long (`tests/access`); other timing differences were not looked for.

## Running

```
python -m pytest tests/security tests/access -q     # needs PULSEGUARD_TEST_ADMIN_URL, about 1 min
```
