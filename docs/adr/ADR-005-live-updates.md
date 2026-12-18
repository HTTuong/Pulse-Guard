# ADR-005: How the central view stays current: poll `/overview`

Status: Accepted. Date: 2026-12-18 (d280, lesson 28/01).

## Context

The central view (REQ-VIEW-01 to REQ-VIEW-04) shows every open patient of a nurse's units with
their vital signs and open alarms, and must tell the nurse when what it shows is not current. The
numbers that matter:

- A reading is **stale** after 15 s (server's clock, REQ-VIEW-01). A technical alarm for a lost
  device is raised after 15 s. So a view that is 2 s behind loses little; one that is 15 s behind
  shows stale values as current.
- A client with **no answer for 10 s** must show every value as not current (REQ-VIEW-04). The
  client has to know when it last heard from the server, whatever way it listens.
- The backend has **one read model for this**: `GET /overview`, a snapshot at `server_time` that
  already carries the open alarms and the devices. It has no push channel, and the alarm engine
  works from stored data (technical alarms are dated by data, F-19), not from events in memory.
- A ward has some tens of beds and a few viewers (nurse stations, a physician's screen).

## Options

| Option | For | Against |
|---|---|---|
| **Poll `GET /overview` every 2 s** | Nothing new in the backend; each answer is a whole consistent snapshot, so the view cannot be half updated; "no answer for 10 s" is just "no successful poll for 10 s"; works through any proxy; a missed answer costs 2 s, not a state | Constant load, also when nothing changes; latency is up to one interval; each poll re-sends devices and alarms |
| WebSocket | Lowest latency; no load when idle | The backend has no change feed: it would need a broadcaster over the alarm engine and the ingest path, and then one more thing that can lose a message while the view looks fine. The client must detect a dead socket (ping and pong) to meet the 10 s rule, and after a reconnect it must fetch a snapshot anyway |
| Server-sent events | One way, simple in the browser, reconnects by itself | Same missing change feed. Long-lived connections through proxies; the 10 s rule needs a heartbeat event |
| Long polling | Lower latency than polling | A held request per viewer, and the same missing feed to wake it |

## Decision

**Poll `GET /overview` every 2 s.** Rules, all in `web/src/poller.ts` and tested there:

- The next poll is scheduled **after the previous one ends** (answer, error or timeout), so a slow
  server is never hit by overlapping requests from one view.
- A request that has not answered in **5 s** is cancelled and counts as no answer.
- The view remembers when the **last successful answer** came, by its own clock, and shows every
  value as not current once **10 s** have passed without one (REQ-VIEW-04). The age of a reading
  is the server's judgment (`stale`), never the browser's clock against `measured_at`.
- A **401** ends polling and goes to the sign-in page; a **403** shows that the role has no
  central view. Any other failure keeps the last snapshot on screen, marked as old.
- The view polls only while the page is visible (`visibilitychange`); when it becomes visible
  again it polls at once.
- Alarms come in the same answer (`open_alarms`), so the alarm panel and the vitals are never from
  two different moments.

## Consequences

- **Load:** one request per viewer every 2 s, so 0.5 requests a second for each open view. Ten
  viewers are 5 requests a second. Measured on the test machine (2 CPU cores,
  backend, PostgreSQL and 12 simulators on the same box), 12 patients in one unit, one viewer,
  100 requests: an answer is **13.4 KB** (about 1.1 KB a patient), median **94 ms**, 95th
  percentile **179 ms**. Fifty viewers of a 12-bed unit would be 25 requests a second and about
  330 KB/s; the answer time with that many viewers at once was **not** measured, which is why the
  1 s threshold below is a threshold to watch and not a claim that 50 is safe (see
  `docs/ui-testing.md`).
- **Latency:** a change reaches the screen in at most 2 s plus the answer time, on top of the
  backend's own delay. An alarm on screen is up to about 2 s behind the engine. For this ward this
  is inside what a nurse notices; it is not a hard real-time channel and is not claimed to be.
- **Simple failure:** there is no connection to lose, only answers that stop. A test cuts the
  answer and looks at the screen (the mocked suite of lesson 30/01).
- **When to revisit:** if viewers grow past about 50 per backend, if an answer takes more than a
  second on the real data, or if a requirement asks for an alarm on screen within 1 s. Then the
  first step is a change feed in the backend (a counter of the last change, served with
  `If-None-Match` or SSE), and the view keeps `GET /overview` as its snapshot and as its fallback.
- **The data stays small:** an answer is one JSON snapshot, not paginated; a ward of 50 beds is the
  limit this was sized for (api.md, central view).

## Update 2026-12-18 (lesson 32/01): measured cost of a poll

The threshold of about 50 views is now measured on the 2-core test box (`docs/performance.md`): with a ward of 50 patients, 40 views are answered at p50 73 ms / p95 630 ms, 80 views at about 2 s, and above 160 the queue grows without limit (F-24). The answer used to cost 354 database statements and now costs 7 (F-21). The decision is unchanged; the change feed becomes worth building when real views pass about 50 or the box also has to ingest at full rate.
