# Protocol tests: which test checks which rule

The rules of [`protocol.md`](protocol.md) are numbered `P-01` to `P-20`. Every test that checks one says so with a mark, so the question "is this rule tested, and where" has an answer that a test checks.

```python
@pytest.mark.rule("P-02", "REQ-CON-01", "R-PROTO-01")
def test_a_length_outside_1_to_4096_gets_bad_length_without_waiting_for_the_bytes(...): ...
```

The mark names the rules first and then the requirements and risks the test is about (the same ids as in `prd.md` and `risk-analysis.md`).

## Run

```bash
pytest tests/protocol -q                 # about 15 s; no database, no processes (a sensor and a
                                         # scripted monitor talk over TCP on localhost)
python -m tests.protocol.rulemap         # prints the table below
```

## What keeps the document and the tests together

`tests/protocol/test_rule_coverage.py` fails when:

- a rule in `protocol.md` has no test (the list of rules allowed to have none, `PENDING`, was five long until d259 and is empty now; it stays so that a rule can only be left without a test on purpose);
- a test names a rule that the document does not have (a typo, or a rule that was removed);
- a rule on that list has got a test, so it can only get shorter;
- an example message in `protocol.md` is not accepted by the monitor as written, or the messages the monitor sends have other fields than the examples show (the 184 byte example is checked byte by byte);
- the table below is not the one the marks give.

## The suites

| Suite | Rules | How |
|---|---|---|
| `tests/protocol/test_monitor_rules.py` (d258) | P-01 to P-14 as the monitor keeps them | Bytes and timers over real TCP on localhost with short timers; what a message may contain with a `Session`, which takes the bytes of one frame and has no I/O, so hundreds of variants run in a second |
| `tests/protocol/test_framing_and_codec.py` (d247) | P-01 to P-05, the decoder alone | Plain function calls |
| `tests/protocol/test_sensor_rules.py` (d259) | P-15 to P-17, P-19, P-20, the sensor's side of P-02, P-04 and P-18 | A sensor against `ScriptedMonitor` (`tests/protocol/fakemonitor.py`), a monitor that pairs, sends heartbeats and answers only what the test says. It can stay alive and silent at once, which the proxy cannot. Time is read on the monitor's side with the event loop's monotonic clock |
| `tests/protocol/test_wire_conditions.py` (d267) | P-01, P-03, P-15, P-16 and P-14 end to end | A real sensor and a real monitor, with the fault proxy cutting every frame into pieces of 1, 2, 5 or 17 bytes in either direction, holding the sensor's frames for a burst, and delaying the answers below and above the ACK wait; nothing scripts the messages |
| `tests/sensor/` (d249 to d251, marked in d259) | The outbox and the backoff as functions; the sensor against the real monitor, with the fault proxy (`tests/sensor/faultproxy.py`: cut the connection, hold one direction, drop the answers) | Marks added in d259; no test changed |
| `tests/monitor/`, `tests/simulator/` (d247 to d250) | Behaviour of the monitor and of the simulator | Marked where a rule is the point (P-13, P-18); the rest is not marked |

Two kinds of check in `test_monitor_rules.py` deserve a word:

- **One field, every wrong value.** For each message type and each field, 15 values that do not belong (`null`, `true`, `-1`, `1.5`, `""`, a list, an object, an integer of 400 digits, ...) are put in that field of an otherwise valid frame. The monitor must answer with one ACK or one ERROR whose code is in the document's list, and must not raise. Written from P-06 ("wrong JSON type gets BAD_FIELD"), it found F-14 on its first run.
- **Every wrong value, the sensor's side (d259).** The same idea turned round: for each message the monitor sends (ACK of a HELLO, ACK of a reading, ERROR, PAIR both ways, HEARTBEAT) and each of its fields, 18 wrong values. The sensor must not raise, must end the resend of a reading only for an ACK or ERROR with a whole-number `seq` that it holds (`true` is not the number 1, F-05), and must acknowledge only a PAIR it understands. It found nothing: this side was already sound, and the test keeps it so.
- **Edges of every limit,** on both sides: 4096 and 4097 bytes, 60 s and 60.001 s ahead, 24 h and 24 h and a millisecond behind, PR 300 and 300.05, a `seq` of 2^63 − 1 and 2^63, a reading measured at the unassignment time and a millisecond before it.

## Mutants

Run on 2026-12-09 (d258): 29 one-line changes to the framing, the codec, the session, the range rules and the buffer, one at a time, each against `tests/protocol`. **28 were caught; 1 survived.**

| Area | Changes tried (all caught) |
|---|---|
| Framing (P-01, P-02) | limit 4097; length 0 allowed; little-endian length |
| Codec (P-03 to P-05) | repeated keys, `NaN`, `1e999` accepted; milliseconds optional; very deep nesting not caught |
| Versions, HELLO, PAIR (P-07 to P-10) | `true` or `1.0` taken as 1 in `v` and in `versions`; second HELLO taken; PAIR from a sensor taken; NOT_PAIRED sent on every check; UNPAIRED time closed |
| Field checks (P-06) | `type` as a list, `device_type` as a list, heartbeat `status` as a list (each crashed before d258); missing `status` as BAD_FIELD; unit not checked; device not compared |
| Range and window (P-11) | window 61 s ahead or 25 h behind; upper bound open; SPO2 as a fraction |
| `seq` (P-14) | 0 allowed; no upper bound; every `seq` counted as a gap; duplicate judged on the parameter only |

Survivor: **other digits allowed.** Replacing `\d` with `[0-9]` in the time part of the regex changes nothing, because `datetime.fromisoformat` also refuses non-ASCII digits. The two layers stay on purpose, and the tests have a case with an ASCII date and Arabic time digits. Same kind of survivor as in d256 and d257.

### Mutants, the sensor's side (d259)

Run on 2026-12-10: 38 one-line changes to `outbox.py`, `backoff.py` and `sensor.py`, one at a time, each against `tests/sensor` and `test_sensor_rules.py`. **All 38 were caught.** In the first run 34 of 35 were caught; the survivor, the silent timer started on the wall clock, was killed by a new test with a monitor that says nothing.

| Area | Changes tried (all caught) |
|---|---|
| Window and answer wait (P-16) | window 51 and off by one; wait 4 s and the boundary open; a resend that does not restart the wait; the config values 3.5 s and 60 |
| Order (P-16, P-20) | resends newest first; new readings newest first; no resend at once after a lost connection; `connection_lost` never called |
| Limit (P-17) | 1201; off by one; the newest dropped instead of the oldest; drops not counted; config limit 1000 |
| Seq (P-14, P-15) | a seq may be reused; an ERROR that does not end the resend; `true` answers reading 1 |
| Waits (P-19) | last step 32 s; jitter 20 %; no jitter; waits that never grow or start over; reset to 2 s; never reset; reset on connect; the device not in the seed |
| Timers (P-18) | the answer timer and the silent timer on the wall clock; config heartbeat 6 s and silent 20 s |
| Frames (P-02, P-04, P-09) | no ERROR for bad JSON or bad length; a rubbish frame or a bad length that is kept; frames before a bad length dropped; readings sent before PAIR |

## Rules and tests

Counts are the number of marked tests per file; a parametrized test counts once.

<!-- matrix:start -->
| Rule | What it says | Tests (count per file) |
|---|---|---|
| P-01 | Every message is one frame: a 4 byte unsigned big-endian length N, followed by exactly N bytes of UTF-8 JSON | `protocol/test_monitor_rules.py` (2), `protocol/test_rule_coverage.py` (2), `protocol/test_wire_conditions.py` (1) |
| P-02 | N must be from 1 to 4096 | `protocol/test_monitor_rules.py` (4), `protocol/test_sensor_rules.py` (2) |
| P-03 | A receiver must handle a frame split over several reads and several frames in one read | `protocol/test_monitor_rules.py` (3), `protocol/test_wire_conditions.py` (2) |
| P-04 | The JSON must be a single object | `protocol/test_monitor_rules.py` (3), `protocol/test_rule_coverage.py` (1), `protocol/test_sensor_rules.py` (1) |
| P-05 | Times are ISO 8601 in UTC with milliseconds and a `Z`, for example `2026-11-12T18:52:03.000Z` | `protocol/test_monitor_rules.py` (3), `protocol/test_sensor_rules.py` (1) |
| P-06 | A missing required field gets ERROR `MISSING_FIELD` with the field's name; a field that is present but has a value ... | `protocol/test_monitor_rules.py` (11), `protocol/test_sensor_rules.py` (1) |
| P-07 | HELLO lists the versions the sensor supports in `versions` | `protocol/test_monitor_rules.py` (6) |
| P-08 | HELLO must be the first frame and must arrive within 5 s of connecting; otherwise the monitor closes | `protocol/test_monitor_rules.py` (3), `sensor/test_sensor_network.py` (1) |
| P-09 | After HELLO the monitor sends PAIR with `status` PAIRED if the backend has paired this sensor with this monitor's ... | `protocol/test_monitor_rules.py` (2), `protocol/test_rule_coverage.py` (1), `protocol/test_sensor_rules.py` (1), `sensor/test_sensor_messages.py` (2), `sensor/test_sensor_network.py` (2) |
| P-10 | When the backend unassigns the sensor, the monitor sends PAIR with `status` UNPAIRED and the time `unpaired_at` | `protocol/test_monitor_rules.py` (2), `protocol/test_sensor_rules.py` (1), `sensor/test_outbox_backoff.py` (1), `sensor/test_sensor_messages.py` (2), `sensor/test_sensor_network.py` (2) |
| P-11 | The monitor checks the plausible range (REQ-MEA-02: RR 0 to 120, SPO2 0 to 100, PR 0 to 300) and the time window ... | `protocol/test_monitor_rules.py` (5) |
| P-12 | The monitor sends ACK for a MEASUREMENT only after the reading is in its disk buffer, so an acknowledged reading ... | `protocol/test_monitor_rules.py` (3), `protocol/test_rule_coverage.py` (1) |
| P-13 | Each side sends HEARTBEAT every 5 s, whether or not other frames are sent | `monitor/test_server.py` (1), `protocol/test_monitor_rules.py` (2), `protocol/test_sensor_rules.py` (1), `sensor/test_sensor_network.py` (1) |
| P-14 | `seq` starts at 1 for a new device and goes up by 1 for each MEASUREMENT, across all parameters of the device | `protocol/test_monitor_rules.py` (8), `protocol/test_wire_conditions.py` (1), `sensor/test_outbox_backoff.py` (2), `sensor/test_sensor_network.py` (5) |
| P-15 | A sensor keeps every MEASUREMENT until it gets ACK or ERROR for that `seq` | `protocol/test_sensor_rules.py` (4), `protocol/test_wire_conditions.py` (3), `sensor/test_outbox_backoff.py` (2), `sensor/test_sensor_messages.py` (5), `sensor/test_sensor_network.py` (3) |
| P-16 | A reading with no answer within 3 s is sent again with the same `seq` and content, and each further try waits twice ... | `protocol/test_sensor_rules.py` (5), `protocol/test_wire_conditions.py` (3), `sensor/test_outbox_backoff.py` (11), `sensor/test_sensor_network.py` (2) |
| P-17 | While not connected, the sensor keeps up to 1200 readings, 10 minutes of a pulse oximeter | `protocol/test_sensor_rules.py` (2), `sensor/test_outbox_backoff.py` (3), `sensor/test_sensor_network.py` (2) |
| P-18 | All timers use a monotonic clock, so a change of the wall clock does not fire or stop them | `monitor/test_server.py` (1), `protocol/test_sensor_rules.py` (2) |
| P-19 | After a closed or failed connection the sensor waits and tries again: 1 s, 2 s, 4 s, 8 s, 16 s, then 30 s for every ... | `protocol/test_sensor_rules.py` (3), `sensor/test_outbox_backoff.py` (8), `sensor/test_sensor_network.py` (5) |
| P-20 | After reconnecting, the sensor sends HELLO, waits for PAIR, then resends every reading still waiting for an answer, ... | `protocol/test_sensor_rules.py` (1), `sensor/test_outbox_backoff.py` (4), `sensor/test_sensor_network.py` (3) |
<!-- matrix:end -->
