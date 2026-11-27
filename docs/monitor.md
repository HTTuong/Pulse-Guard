# Patient monitor (TCP server)

The monitor is the TCP server that sensors connect to. It applies the rules of `protocol.md` to every frame, acknowledges readings it has kept, and answers every frame it refuses with an ERROR.

Run it by hand, with the simulator as a sensor:

    python -m pulseguard.monitor --port 7600 --pair SN-PO-0001=pr-1
    python -m pulseguard.simulator --connect 127.0.0.1:7600 --scenario tachycardia --seconds 20

The monitor writes one JSON object per line to stderr; the simulator prints every frame the monitor sent back.

## Layers

| Layer | File | Does I/O | What it holds |
|---|---|---|---|
| Frames | `protocol/framing.py` | no | Length prefix, split and joined frames, bad lengths (P-01 to P-03) |
| JSON | `protocol/codec.py` | no | Strict JSON and strict times (P-04, P-05) |
| Rules | `monitor/session.py` | no | HELLO, pairing, MEASUREMENT, duplicates, every ERROR code |
| Buffer | `monitor/buffer.py` | no | Readings kept until the backend has them; duplicate and conflict detection |
| Server | `monitor/server.py` | yes | One task per connection, timers, heartbeats, shutdown |

The split is why most rules are tested with a function call and plain bytes, and only the timers and the connection life cycle need a socket.

## What each timer does

All values are in `MonitorConfig`; the tests use tenths of seconds.

| Timer | Default | Closes with reason |
|---|---|---|
| No HELLO after connecting | 5 s | `hello_timeout` |
| A frame that has started and is not complete | 5 s | `incomplete_frame` |
| No complete frame at all | 15 s | `silent` (the monitor's own heartbeats do not count) |
| Bad frame length | at once | `bad_length`, after ERROR BAD_LENGTH |
| Version not supported in HELLO | at once | `unsupported_version` |

The nearest deadline decides how long a read may wait, so one loop serves all three timers. They use the event loop's clock, which is monotonic (P-18): a test moves the wall clock by years and no timer fires.

## Decisions made while writing it

- ACK follows `buffer.store`, and `store` returns after a commit to a SQLite file with `synchronous=FULL` (d250), so an ACK survives a restart of the monitor (REQ-CON-03). Until d250 the buffer was in memory and a restart lost what was acknowledged; the test that pinned that limit is kept for `MemoryBuffer`, and a test of the pipeline shows the file buffer closes it. If `store` raises, nothing is acknowledged and the connection is closed (reason `internal_error`), and other connections go on.
- A first NOT_PAIRED is sent once, not at each 5 s check (F-04).
- ERROR is never answered with ERROR, so two monitors or sensors cannot ping-pong.
- A conflicting `seq` is refused but the connection stays open; the sensor decides what to do (R-ORD-04).
- Log fields that come from a sensor are cut at 200 characters and only ever appear inside a JSON string, so a device name with a newline cannot fake a log line.

## Log events

`listening`, `connection_open`, `hello`, `paired`, `not_paired`, `measurement` (with `result` STORED or DUPLICATE), `seq_gap`, `seq_conflict`, `frame_refused` (with `code`), `sensor_error`, `timeout` (with `timer`), `connection_error`, `internal_error`, `connection_closed` (with `reason`).

## Pairing while connected (d249)

The monitor asks the backend every `pair_check_s` for as long as the connection lives, and says what changed: PAIR PAIRED (also when the pairing id changes), PAIR UNPAIRED with `unpaired_at` (once), ERROR NOT_PAIRED (once, if never paired). A reading measured before `unpaired_at` is still accepted; one measured at or after it is refused with NOT_PAIRED. The monitor only knows the latest state, so after pairing again it accepts a reading measured during the gap; the backend refuses it because no session covered that time (pinned by a test).

## To the backend (d250)

Run it against a backend, with the credential printed when the monitor was registered:

    export PULSEGUARD_MONITOR_CREDENTIAL=...
    python -m pulseguard.monitor --serial SN-PM-0001 --backend http://127.0.0.1:8000 --buffer SN-PM-0001.sqlite3

| Part | File | What it does |
|---|---|---|
| Buffer | `monitor/buffer.py` | SQLite. Readings by sensor and seq, marked forwarded once the backend answered; kept an hour after that so a resend is still a DUPLICATE. Status events with an `event_seq` SQLite never reuses (AUTOINCREMENT) |
| Forwarder | `monitor/backend.py` | Every second, up to 1000 readings oldest measured first and up to 100 events to `POST /ingest/batches`. An item leaves the buffer only when the answer names it. A timeout, a lost answer or a 5xx keeps everything and waits 1, 2, 4 ... 30 s; a 413 halves the batch |
| Pairings | `monitor/backend.py` | `GET /ingest/pairings` every 5 s. This is also the monitor's heartbeat. While the backend cannot be reached, the last answer stands |
| Status events | `monitor/server.py` | SENSOR_BACK once a sensor is paired, SENSOR_LOST with NO_SIGNAL while its heartbeat says so, SENSOR_LOST with DISCONNECTED when its connection ends, timed by its last frame |

A connection's cleanup does everything that matters (cancel its tasks, write SENSOR_LOST, count the close, close the socket, log) before its first `await`. Found in d250 (F-07): `stop()` arriving during the cleanup cancelled it at that `await`.

## Not here yet

- Technical alarms SENSOR_LOST and MONITOR_LOST (REQ-ALM-05): the backend now knows the connection status they are built on, but raises no alarm yet.
- Two connections for the same serial are both accepted. What the monitor should do is not in the protocol yet.
