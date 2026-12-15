# Fault injection: what is broken, where, and what must still be true

Lesson 22/01 (d274). This is the design of the fault tests of lessons 23/01 to 25/01. The decision
about retrying is in [ADR-004](adr/ADR-004-retry-strategy.md). The risks it answers are
R-REC-01 to R-REC-05 in [risk-analysis.md](risk-analysis.md).

## Where faults go

```
sensor --[link A: sensor-<monitor>]--> monitor --[link B: backend-<monitor>]--> backend --> database
   process kill ^                     process kill ^                  process kill ^
```

- **Links A and B** are TCP proxies of Toxiproxy (`tests/system/toxiproxy.py`). The sensor connects
  to A's port, the monitor is told B's URL as its backend. Nothing in PulseGuard knows they exist.
  `System.links(bed)` makes both for one bed and must be called before the monitor and the sensor
  start.
- **Processes** are killed with SIGKILL (no cleanup runs, as when the power goes) and started
  again with the same arguments, the same port and the same database or buffer file.
- There is no container runtime in this environment and the system is not in containers, so
  "kill the container" of the backend is "kill the backend process". The effect on the data is the
  same: whatever was not committed is gone, and the monitors see a refused connection.

## What a fault can and cannot be

Toxiproxy works on TCP streams. It can delay a stream, hold it silent, cut the connection, reset it,
carry a number of bytes and end, cut the stream into small pieces or slow it down. It **cannot drop
single packets**: TCP below it would send them again. "Packet loss" in this project therefore means
what a reader of the application sees when packets are lost for long enough: a connection that
stalls (`timeout`), ends (`reset_peer`, `cut`) or ends half way through an answer (`limit_data`).
Real packet loss at the IP level (for example `tc netem`) needs root and is not used.

| Toxic | Attributes used | What the application sees |
|---|---|---|
| `latency` | `latency` ms, `jitter` ms | every chunk of that stream arrives later |
| `timeout` | `timeout` 0 | the stream goes silent while the connection stays open |
| `reset_peer` | `timeout` ms | the connection is reset (RST) after that long |
| `limit_data` | `bytes` | the connection is closed after that many bytes: an answer cut in two |
| `slicer` | `average_size`, `size_variation`, `delay` | frames arrive in pieces |
| `bandwidth` | `rate` KB/s | a slow link |
| `cut()` and `restore()` | none | every connection closed and new ones refused, then accepted again on the same port |

`upstream` is the client's bytes, `downstream` the server's. On link A the sensor is the client,
on link B the monitor is.

## The failure model

"Promise" is what must hold after the fault, in the words of the rule. The promise of a planned row
is an expectation read from the code and the protocol, not yet a result: the lesson that runs it
may find the expectation wrong and says so in `docs/findings.md`. "Planned" rows have no test yet; the list shrinks with each lesson, and a test (`tests/test_fault_model.py`) fails if a row
names a lesson that is over and a suite that does not exist.

| Id | Fault | Where | Injected as | Promise afterwards | Rules and risks | Suite |
|---|---|---|---|---|---|---|
| FI-01 | A slow answer, below the 3 s wait | A, monitor to sensor | `latency` 400 ms downstream for 15 s | no reading is sent a second time; each is stored once, in order | P-16, R-ORD-03 | 23/01 `06_network_faults` |
| FI-02 | A slow answer, above the 3 s wait | A, monitor to sensor | `latency` 4000 ms downstream for 15 s | the sensor sends readings again (its own summary says so); each is stored once, in order | P-14, P-16, REQ-CON-02 | 23/01 `06_network_faults` |
| FI-03 | A silent link | A | `timeout` 0 both ways for 20 s | both sides give up after 15 s without a frame; the sensor connects again, drops nothing, and all readings are stored once, in order. The technical alarm this raises is FI-10 | P-13, P-19, P-20, R-REC-01 | 23/01 `06_network_faults` |
| FI-04 | A cut link | A | `cut()` for 20 s, `restore()` | the sensor connects again and drops nothing; every reading is stored once, in order. Unlike FI-03 nothing was waiting for an answer at the cut, so no reading is sent a second time (found by the first run, which expected it); that the waits grow is P-19's own test | P-19, REQ-CON-04 | 23/01 `06_network_faults` |
| FI-05 | A slow backend link | B | `latency` 2000 ms downstream for 20 s | all readings stored once, in measured order | REQ-CON-03, R-REC-01 | 23/01 `06_network_faults` |
| FI-06 | A silent backend link | B | `timeout` 0 both ways for 25 s | the forwarder's calls fail, it waits longer each time and keeps every batch; after the link is back every reading is stored once, in order. MONITOR_LOST is FI-11 | REQ-CON-03, R-REC-01, R-REC-05 | 23/01 `06_network_faults` |
| FI-07 | A cut backend link | B | `cut()` for 25 s, `restore()` | the same as FI-06 | REQ-CON-03 | 23/01 `06_network_faults` |
| FI-08 | An answer cut in two ("lost on the way back") | B | `limit_data` 50 bytes downstream for 15 s | batches were stored but their answers were not seen: they are sent again and answered as duplicates (the monitor's log counts them); stored once | REQ-CON-03, P-14 | 23/01 `06_network_faults` |
| FI-09 | Frames in small pieces | A | `slicer` | every frame still decoded; no ERROR | P-02 | `tests/protocol/test_wire_conditions.py` (done, d259, own proxy) |
| FI-10 | A sensor that stops and starts again | the sensor process | it ends, or SIGKILL, then starts with its state file | SENSOR_LOST (medium) is dated exactly 15 s after its last reading and the ward shows the sensor LOST; it ends by itself (DATA_BACK) exactly 15 s after the first reading back; the numbers go on from the last one and none is used twice; after a graceful stop no reading is missing, after SIGKILL at most the 2 not yet answered | REQ-ALM-05, REQ-CON-05, P-14, R-REC-03 | 24/01 `07_device_reconnect` |
| FI-11 | A monitor that stops and starts again | the monitor process | SIGKILL, then start with its buffer file | MONITOR_LOST (high) is dated 15 s after the monitor's last call (15 to 21 s after the last reading); after the monitor is back the alarm stays ACTIVE with its condition cleared until a nurse acknowledges it (ACKNOWLEDGED_AFTER_CLEAR); every reading measured meanwhile is stored once | REQ-ALM-04, REQ-ALM-05, REQ-CON-03, R-REC-01, R-REC-05 | 24/01 `07_device_reconnect` |
| FI-12 | The backend dies while readings arrive | the backend process | SIGKILL after the first readings, 15 s or 10 s down, restart on the same port and database | every reading is stored once, none missing, in measured order, and the monitor kept its batches while it was down; an alarm that was open stays open, exactly once, with a consistent history, and a nurse can still acknowledge it | REQ-CON-03, REQ-ALM-02, R-REC-01, R-REC-04 | 25/01 `08_backend_restart` |

## How each test is built

1. Start the system and a bed, then `System.links(bed)`, then the monitor and the sensor.
2. Wait for a signal that the path works (the monitor is shown CONNECTED), not for a time.
3. Inject the fault, wait **a duration the test means** (the fault lasting 20 s is the test), then
   remove it.
4. Wait for a signal that the system has recovered (the readings are stored), with a deadline.
5. Compare with what was sent: the set of `seq` is complete, none twice, the measured times are
   in order, the alarms are what the promise says.

A fault suite that passes with the fault switched off proves nothing, so each toxic has a test of
its own that it does what it says (`tests/system/test_toxiproxy.py`), and each suite is run once
against a product with the recovery broken on purpose (a mutant).

## What this does not cover

- Packet loss, reordering and corruption below TCP.
- Two faults at once on different links, except where a row says so.
- A debounce timer that is running while the backend dies (the second half of R-REC-04): the test of FI-12 kills the backend with an alarm already open, not one that is still counting.
- Faults while 50 sessions run: NFR-01 and NFR-02 are not measured here.
- A real network between real machines: every process is on one host.
