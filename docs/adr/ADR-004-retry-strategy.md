# ADR-004: Retry strategy: keep, resend, and make a repeat harmless

Status: Accepted. Date: 2026-12-15 (d274). This records what the code does and why; it did not
change the code.

## Context

Between a sensor and the database there are two network links and three processes, and each can
fail at any moment. A reading is a vital sign. The two bad outcomes are **a reading that never
arrives** and **a reading stored twice** (two samples for one instant make a trend look wrong and
can make a debounce timer count twice). The risks are R-REC-01 (loss), R-ORD-03 (order) and
R-REC-02 (a reconnect storm).

Whoever sends a message cannot tell "it did not arrive" from "it arrived and the answer did not".
A sender that wants no loss must therefore send again when it hears nothing, and so the receiver
will sometimes see the same message twice.

## Options

| Option | For | Against |
|---|---|---|
| At most once: send, and forget on failure | Simplest; never a duplicate | Loses a reading whenever a link blinks. Not acceptable for REQ-CON-02 and REQ-CON-03 |
| Exactly once by a two-phase exchange (MQTT QoS 2 style) | No duplicate at the protocol level | Four frames per reading at about 110 readings a second; the state is still lost when a process is killed between the phases |
| **At least once, with a repeat made harmless** | Simple on the wire; each side only needs to remember what is not yet answered; works through a killed process | The receiver must recognise a repeat: it needs an identity (`device`, `seq`) and an answer for "already have it" |
| Retry at a fixed short interval | Recovers fast | A backend that is down is hit by every monitor and sensor every second; a ward restarting together is a storm |
| Retry for ever at a fixed long interval | Gentle on the backend | Recovery is as slow as the interval, always |

## Decision

At least once, in three places, each with its own wait and its own limit.

| Link | Sender keeps | Resends when | Wait between attempts | Limit |
|---|---|---|---|---|
| Sensor to monitor (A) | its outbox, in `seq` order | no answer within **3 s** (P-16), then 6 s and 12 s for the next tries of the same reading (F-31, lesson 37/05), and after every reconnect, in order (P-20) | reconnect after 1, 2, 4, 8, 16, then 30 s, each plus or minus 10 % by a seeded jitter (P-19); reset to 1 s after a connection that got through its handshake | 50 readings waiting for an answer at once; **1200** readings kept, the oldest dropped beyond that (P-17) |
| Monitor to backend (B) | its disk buffer (SQLite) until the backend names the reading as stored, duplicate or refused | the request fails (timeout 10 s, connection lost) or the answer is 5xx; a 4xx is kept and logged as an error | the same backoff, reset after an answer | batches of 1000, oldest first; a 413 halves the batch; no count limit on the buffer |
| Backend | nothing | never; it answers | none | `(device, seq)` is unique, and a repeat gets `DUPLICATE` (P-14) |

Rules that make a repeat harmless:

- **The identity of a reading is `(device, seq)`**, and a `seq` is never used again, also after the
  sensor process restarts (its state file, F-10). The same reading is always sent with the same
  content.
- **The monitor's answer to a sensor (ACK) is sent only after the reading is in its disk buffer**
  (P-12). A sensor that has an ACK may forget the reading; one that has none keeps it.
- **A reading leaves the monitor's buffer only when the backend's answer names it** as stored,
  duplicate or refused. A missing name, a timeout, a 5xx or a 4xx keeps it.
- **A reading that is refused for good is not retried** (an unknown device, a value out of range):
  it is answered `refused` with a code and logged. Retrying it would never succeed.
- **The monitor forwards oldest first, by measured time** (REQ-CON-03), so a batch that is sent
  again goes out in the same order as the first time.

## Consequences

- **Duplicates are normal.** After a fault, DUPLICATE answers appear in the logs and a test that
  counts them as an error is wrong. A test counts what is **stored**, not what was sent.
- **Loss is bounded and visible, not impossible.** A sensor that has more than 1200
  readings waiting drops the oldest; a pulse oximeter sends two a second (PR and SpO2), so that is
  about 10 minutes cut off from its monitor. `monitor/buffer.py` has no count limit, so a long
  backend outage grows a file on disk until the disk is full; nobody has tested that.
- **Recovery takes time.** After a 60 s outage the next attempt can be up to 30 s away, so the
  tests wait on the stored readings with a deadline longer than the backoff, never a fixed sleep.
- **A storm is limited by the jitter, not prevented.** 10 % jitter on 30 s spreads attempts over
  six seconds. A ward of 50 monitors restarting together has not been measured.
- **The fault tests are the proof.** `docs/fault-injection.md` lists what is broken and what must
  hold; lessons 23/01 to 25/01 run it against the real processes.

## Not decided here

- A limit on the monitor's buffer and what to drop when it is reached.
- Whether the monitor should stop answering the sensor when its own buffer is full (backpressure).
