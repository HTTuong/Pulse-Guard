# ADR-006: Over its capacity the backend refuses, by class, and does not queue

Status: Accepted. Date: 2026-12-23 (lesson 37/04, F-24). Decided by Claude on Tuong's instruction
to follow best practice for systems that scale up.

## Context

At 160 open central views the backend answered in 5.5 s at the median and 35 s at the 95th
percentile, and the monitors' posts waited in the same queue (F-24). The box serves about 20 to 25
answers a second; beyond that a queue only grows, and every client waits longer than the one
before, so everyone is hurt instead of some. A patient's data must not wait behind screens.

## Decision

A middleware (`api/load_shed.py`) counts the requests in flight in three classes and refuses a
request over its class's limit at once, with `503 OVERLOADED` and `Retry-After` of 1 to 3 s at
random:

| class | what | limit |
|---|---|---|
| ingest | `/ingest/*`: the monitors | 30 |
| reads | every other GET: the central views | 6 |
| writes | everything else: acknowledge, admit, login | 4 |

The limits add up to the 40 threads of the pool (`db.py`), so a request that is let in never
waits for a thread or a connection (F-22). `/health` is never refused. They are settings
(`PULSEGUARD_MAX_IN_FLIGHT_*`), per process: N processes take N times as much.

Why these patterns: a **bulkhead** per class (a crowd of views cannot take the place of a
monitor or of a nurse's acknowledge), **fail fast** instead of a queue (a bounded wait, a client
that knows at once), and **jitter** in Retry-After (refused clients do not come back together).

## Measured (docs/perf-results/limits_load_shedding.md, 2 cores, load generator on the box)

160 views with 50 monitors: the views' p95 went from 35 000 ms to 480 ms, the others are refused
(1 717 of 2 036 requests); the monitors' batches took 690 ms at the median and 1 000 ms at the
95th percentile, with about 10 % refused at this overload (before the change this mixed run was
not measured; the views alone queued for 35 s). 20 views with 50 monitors: no overload to speak of (8 % of views
and 1.6 % of batches refused, on a box shared with the load generator).

## Consequences

- A refused monitor keeps its readings and sends again (ADR-004, P-16): nothing is lost. A
  refused view keeps what it shows and polls again in 2 s; its data grow stale and say so after
  15 s (REQ-VIEW-01). The page does not yet read Retry-After.
- The limits were found on a 2-core box with the load generator on it: **measure again** on the
  real box and raise them with the cores. A limit is not a capacity plan: the way to serve more
  views is more processes, a read replica or a cache of `/overview`, not a higher limit.
- Not done: shedding by user (one nurse's script), an adaptive limit (a limit that follows the
  latency, as in Netflix's concurrency-limits), and a queue-depth metric to alert on.
