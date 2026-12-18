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
