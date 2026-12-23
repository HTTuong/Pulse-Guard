# Performance of PulseGuard

Load tests with Locust (`perf/`). Everything here was measured; where something was not measured it
says so. All data is synthetic. The numbers are for one machine, and they are numbers of *this*
machine, not promises (see "What the machine is").

## What the machine is

One box with **2 CPU cores and 8 GB**, running everything at once: PostgreSQL 17, the backend (one
`uvicorn` process, one worker), one patient-monitor process for each bed, and Locust itself. A
real ward would not share cores like this, so the absolute numbers are lower than a deployed
system would give; the *shape* (what falls over first, and how it falls) is what carries over. The
raw Locust summaries of every run are in [`perf-results/`](perf-results/).

## Lesson 31/01: 100 simulated devices

### What is loaded

`perf/world.py` builds a ward of 50 beds with one synthetic patient each. Every bed has a pulse
oximeter (PR and SpO2, 2 readings a second) and a respiration sensor (RR, 1 reading a second):
100 devices, 150 readings a second. Every bed has its own patient monitor process.
`perf/locustfile.py` has three kinds of user:

| User | What it is | What is measured |
|---|---|---|
| `SensorUser` | one sensor: TCP to its monitor, HELLO, PAIR, then one frame per reading | **TCP ingestion**: time from sending a MEASUREMENT frame to the monitor's ACK |
| `DashboardUser` | one open central view: `GET /overview` every 2 s (ADR-005), now and then a trend | **API**: latency of the calls; and the age of the readings it was shown |
| `IngestUser` | a monitor without the process: a `POST /ingest/batches` of its bed's readings every second | the backend alone (used in 32/01) |

Two numbers a Locust client cannot see come from the database after the run: how many readings
were stored, and `received_at - measured_at` (the delay from sensor to database).

Each run starts a **fresh world** (`perf/run.sh`): a sensor's sequence numbers continue from its
last run (P-14), so a second run on the same database would be refused.

```
python -m pip install -e ".[perf]"
perf/run.sh devices100 50 50 "-u 105 -r 25 -t 120s --reset-stats SensorUser DashboardUser"
```

### Result

| | 20 devices (10 beds, 2 viewers) | **100 devices (50 beds, 5 viewers)** |
|---|---|---|
| Readings sent by the sensors | 2 700 in 90 s (30/s) | 17 400 in 120 s (151/s) |
| **TCP: MEASUREMENT to ACK**, median / p95 / max | 4 ms / 13 ms / 169 ms | 3 ms / **11 ms** / 62 ms |
| TCP failures (no ACK in 5 s) | 0 | 0 |
| Readings **stored** in the database | 2 700 (100 %) | **539 (3 %)** |
| Sensor to database, mean / p95 | 0.6 s / 1.0 s | 6.6 s / **30.7 s** (max 91 s) |
| **API: `GET /overview`**, median / p95 | 140 ms / 240 ms | **60 000 ms** (the client's limit) / 60 000 ms; 5 of 9 failed |
| `POST /auth/login`, median | 85 ms | 1 400 ms |
| Age of readings on a screen, mean | 1.1 s | 2.9 s (only 4 answers came) |

### What it says

1. **The TCP link is not the problem.** A monitor answers a sensor in a few milliseconds whatever
   the backend does, because it acknowledges what it has put in its own buffer (that is the
   design: REQ-CON-03). p95 11 ms at 100 devices.
2. **That is also why a TCP number alone would have been a lie.** All 17 400 readings were
   acknowledged, and 3 % had reached the database when the run ended. The monitors' buffers were
   holding the rest (the data is not lost, it is late: 30 s at p95 for what did arrive).
3. **The API is the part that fails.** At 20 devices everything is comfortable. At 100 devices a
   nurse's overview does not arrive, and signing in takes seconds. A central view that shows
   nothing for a minute is the failure REQ-VIEW-04 describes, caused by load, not by a fault.
4. The two failures (the backend taking all the ingest, the overview being slow) are not yet
   separated here. 32/01 does that with the backend alone.

### Not measured in this lesson

Anything above 100 devices; the backend alone; the alarm path under load; long runs (hours).

## Lesson 32/01: finding the limit, and a budget

All numbers: one box with 2 CPU cores and 8 GB, where PostgreSQL, the backend, the monitors and Locust all run. They say where *this* box stops, not what production hardware does. `perf/limits.py` makes the whole series on a fresh world per run (`python -m perf.limits --beds 50 --seconds 60`); the raw tables are in `docs/perf-results/`.

### What was found

Two defects, both found by measuring, both fixed (`docs/findings.md`):

- **F-21**: `GET /overview` asked the database about each patient in turn (354 statements for 50 patients). Now 7. At 10 views the median fell from 1.4 s to 39 ms.
- **F-22**: the pool had 15 connections for 40 request threads, so about 15 simultaneous requests deadlocked until a 30 s timeout. This was the whole cause of the 31/01 result (3 % stored, overview timeouts). Pool now 40 plus 4.
- F-23 (a `seq` above 2^31-1 gave a 500) and F-24 (no load shedding) are listed there too.

### Open views, `GET /overview`, 50 patients (p50 / p95 ms, no other load)

| views | first code | after F-21 | final |
|---|---|---|---|
| 1 | 280 / 618 | 34 / 90 | |
| 5 | 520 / 1300 | 39 / 110 | |
| 10 | 1400 / 2700 | 39 / 140 | |
| 20 | 4000 / 4800 | 38 / 250 | |
| 40 | 8600 / 10000 | 56 / 400 | 73 / 630 |
| 80 | | | 1800 / 2500 (19 req/s, none failed) |
| 160 | | | 5500 / 35000, 20 failed |
| 240 | | | 35000 / 36000, 30 failed |

(The 80-view row was 1300 / 1700 in an earlier run; the two runs differ by about 40 %, so read the 80-view row as "about 2 s".) The box serves about 20 to 25 answers a second. At 2 s polling that is **about 50 to 80 views**, which matches the threshold in ADR-005. Beyond it the queue grows without limit (F-24).

### Ingest, backend alone (monitors posting one batch a second per bed)

| monitors | batches/s | p50 / p95 ms | failed |
|---|---|---|---|
| 10 | 9.5 | 51 / 340 | 0 |
| 20 | 17.9 | 82 / 440 | 0 |
| 30 | 26.7 | 83 / 400 | 0 |
| 40 | 31.9 | 230 / 590 | 0 |
| 50 | 33.5 | 500 / 900 | 0 |

The ceiling is about **33 batches a second** (the demand of 50 beds is 50 a second if every reading is sent alone; a real monitor sends what it has buffered, so it sends fewer, larger batches). One batch costs 38 statements (the alarm engine writes per reading); this is where to look first if more is needed. With 50 monitors and 20 views together the ingest median is 1.2 s and the overview median 0.6 s (`ward50_v20`).

### Full run and soak

| | 100 devices, 2 min | 100 devices, 10 min |
|---|---|---|
| Readings acknowledged / stored | 17 400 / 17 413 | 89 250 / 89 242 |
| Sensor to database, p95 / max | 3.8 s / 5.1 s | 3.9 s / 5.5 s |
| TCP ACK p95 | 15 ms | 15 ms |
| `GET /overview` p50 / p95 (5 views, box full) | 1.5 s / 2.0 s | 1.3 s / 1.7 s |
| Age of readings on screen, mean | 3.9 s | 3.9 s |
| Failed requests | 0 | 0 |

(Stored may exceed acknowledged by a few readings sent in the last second.)

### Performance budget

| Budget | Source | Measured on this box | Verdict |
|---|---|---|---|
| TCP ACK p95 <= 100 ms at 100 devices | design (ACK from the monitor's buffer, REQ-CON-03) | 15 ms | met |
| No reading lost at 50 sessions (about 110/s) | REQ-NFR-02 | 89 242 of 89 250 acknowledged stored in 10 min, 0 failures | met for 10 min; **1 h not run** |
| Sensor to database p95 <= 5 s | derived from REQ-NFR-01 (5 s on screen including debounce) | 3.9 s, max 5.5 s | **not met at the maximum**; the box was full |
| Reading on screen: age mean <= 5 s | REQ-NFR-01 | 3.9 s | met on the mean; the 95 % figure for alarms was **not measured** (no alarms in the load) |
| `GET /overview` p95 <= 1 s up to 50 views | ADR-005 | 0.6 s at 40 views alone; 1.7 to 2.5 s at 80 views; 1.7 to 2.0 s at 5 views while 50 monitors post | met alone up to about 40 views; **not met** when the box also ingests |
| Sign-in <= 2 s | usability | about 1 s | met |
| Failed requests 0 below the limit | | 0 | met |

Where the budget is not met, the cause is one box doing everything at once. The budget is a number to hold, not a promise for production.

### Not measured

1 h soak; more than 50 beds; alarms on screen under load (REQ-NFR-01 for 95 % of alarms); a separate database host; load shedding (F-24); the web page's own rendering time with 50 patients.

### Decision for the user (F-24)

Shed load or not. Options: (a) leave it, because 50 views is the stated limit; (b) a limit on concurrent requests that answers 503 + `Retry-After`; (c) a second worker (one test with 2 workers reached 43 batches/s before the pool fix, not repeated after it). **Done in lesson 37/04: (b) with a class of its own for ingest, ADR-006.**
