# Network lab: the sensor link seen from Linux (lesson 34/01)

What happens on the wire between a sensor and a patient monitor, and what the kernel does when the
network is bad. Everything here was run on 2026-12-19 on one box (2 cores, loopback only); the code is in
`labs/netlab/`, the experiments that keep the claims true are in `tests/labs/test_netlab.py`.
Where something was **not** run, the text says so.

## The tools

| Tool | Used for | In this lab |
|---|---|---|
| `tcpdump -i lo -w x.pcap 'tcp port 7600'` | Record the packets | `labs/netlab/world.py` starts it; `labs/netlab/pcap.py` reads the file (no Wireshark or scapy needed) |
| `ss -tni` | What the kernel knows about each connection: state, round trip time, bytes, repeated segments | `labs/netlab/ss.py` |
| `ss -K` | Destroy a connection from outside, like a broken network does | `ss.kill(port)` |
| `tc qdisc ... tbf` | Hold the link to a speed | `shape.rate_limit(kbit)` |
| `iptables -m statistic` | Drop a share of the packets, or all of them | `shape.loss(port, percent)`, `shape.blackhole(port)` |
| `tc qdisc ... netem` | Delay, jitter, loss, reordering | `shape.netem(...)`, **not run here** (see below) |
| `socat` | A virtual serial port in front of the monitor | `labs/netlab/serial.py` |

```bash
python -m labs.netlab can                          # which of these this machine allows
python -m labs.netlab decode capture.pcap --port 7600
python -m labs.netlab ss --port 7600
```

The shaping tools need root and change the kernel's network settings. Each one is a `with` block
that puts everything back when it ends, also after an error. They touch only `lo`.

## 1. A healthy connection, packet by packet

A sensor (`--scenario normal`) against a monitor with a fixed pairing table, captured on `lo`:

| Time (s) | Packet | What it is |
|---|---|---|
| 0.000 | `S` | Sensor asks to connect (SYN) |
| 0.000 | `S.` | Monitor accepts (SYN-ACK) |
| 0.000 | `.` | Sensor confirms (ACK); TCP is open, nothing of ours has been said yet |
| 0.000 | `P.` 158 bytes | HELLO frame (P-01: 4 byte length, then JSON) |
| 0.001 | `P.` 108 and 97 bytes | ACK of HELLO, then PAIR |
| 0.002 | `P.` | The sensor's ACK of PAIR |
| 1.001 | `P.` ×2 | The first two MEASUREMENTs (PR and SPO2), one second later |
| ... | `F.` `F.` | The sensor ends: FIN, FIN. An orderly close |

- TCP has its own acknowledgements (`.`) for every segment. The protocol's ACK (P-15) is a different
  thing: it says the reading was **stored**, and it is what the sensor waits for.
- `tcpdump` shows packets; whole frames come from joining the bytes of one direction and cutting
  them by the 4 byte length (`pcap.frames`). A frame split over two packets is whole when its
  last byte arrives (P-03).
- 53 packets in a 6 s run, no repeated segment. On a healthy loopback TCP never repeats itself.

### What `ss` shows during the run

Both ends of the connection are in the list, one from each side:

| End | State | Bytes sent | Bytes received |
|---|---|---|---|
| monitor (port 7611 in that run) | ESTAB | 633 | 968 |
| sensor (port 37740) | ESTAB | 968 | 633 |

What one end sent, the other received (a test checks it). The sensor sends more than the monitor
answers, because a reading is larger than the ACK for it. The round trip time on loopback is
about 0.1 to 3 ms.

After the sensor ends, `ss -tan` shows `TIME-WAIT` on the **sensor's** port, not the monitor's:
the side that closes first keeps its socket for 60 s. This matters for the monitor: when a monitor
closes the connection of a silent sensor (15 s), it is the monitor that keeps these sockets.

## 2. Breaking the network

All four runs use the real monitor and simulator. "Delay" means: time from the moment a MEASUREMENT
first went onto the wire to the moment its protocol ACK came back, read from the capture
(`pcap.ack_delays`). The capture sees a packet before the firewall drops it, so a lost packet shows
as a long delay.

### 2.1 Cut the connection (`ss -K`)

One sensor, 14 s, connection destroyed after 4 s.

| Event | Time (s) |
|---|---|
| Kernel sends RST (not FIN) | 3.943 |
| Sensor opens a new connection (SYN) | 4.940 |
| Wait before reconnecting | 0.997 (P-19: 1 s plus or minus 10 %) |

The sensor summary: 2 connections, 28 readings stored (14 s at 2 a second), 0 resent. Nothing was
lost, because the sensor kept every reading until the monitor answered (P-15) and sent the
unanswered ones again after reconnecting (P-20). The monitor's log shows the first connection
ending with `connection_error` and a SENSOR_LOST status event, then paired again.

### 2.2 A fifth of the packets lost (`iptables`, 20 %)

One sensor, 20 s, 20 % of the packets sent to the monitor's port dropped.

| | Median | p95 | Max | Segments TCP sent again |
|---|---|---|---|---|
| No loss | 0.7 ms | 1.6 ms | 2.1 ms | 0 |
| 20 % loss | 0.7 ms | **208 ms** | **415 ms** | 17 (15 seen in the capture) |

All 40 readings were stored, the sensor's own resend counter stayed at 0. TCP repaired every loss
by itself. 208 ms is TCP's first retransmission timer (a minimum of 200 ms on Linux); 415 ms is two
timers in a row. The sensor's own timer is 3 s (P-16), so it never fired. The application sees only
a late answer, which is why a loss problem looks like a "slow network" in the logs.

(n = 38 of 40 answers are in the capture: the last two came after the sensor had ended.)

### 2.3 The link goes silent for 6 s (`iptables`, 100 %)

One sensor, 24 s, every packet to the monitor dropped from second 5 to second 11.

- The sensor's connection **stayed open**: 1 connection, nothing was closed by either side. A dead
  link and a closed connection are different things; TCP does not know yet.
- TCP sent one stuck segment again at 5.66, 6.49, 8.15 and 11.58 s. The gaps are 0.83, 1.66 and
  3.43 s: **each wait is twice the one before** (exponential backoff).
- The sensor's own timer fired too: `resent: 10` readings sent again after 3 s without an answer
  (P-16).
- All 48 readings were stored. The longest answer delay was 6.57 s.

Two layers repair the same loss: TCP (invisible, doubling timer) and the protocol (visible, fixed
3 s). They do not know about each other, which leads to the next experiment.

### 2.4 A link slower than the sensors need (`tc tbf`)

20 sensors, 15 s, the loopback held to a speed. The need was measured first: **648 bytes a second
per sensor** (both directions, payload only, headers not counted), 104 kbit/s for 20 sensors.

| Speed of the link | Delay median / p95 / max | Readings stored | Resent by the sensors | Payload on the wire |
|---|---|---|---|---|
| No limit | 1 / 1 / 11 ms | 600 of 600 | 0 | 194 382 B |
| 256 kbit/s (more than the 104 needed) | 96 / 143 / 246 ms | 600 of 600 | 0 | 194 723 B |
| 64 kbit/s (less than needed) | 399 / **1 745** / **7 216** ms | 594 of 600 | **3 094** | **288 477 B (+48 %)** |

- With enough speed, a limit only adds delay (a queue of at most 50 ms plus waiting for the
  tokens).
- With too little speed, answers arrive later than 3 s, so the sensors **send the same readings
  again** (P-16), which adds load to a link that is already full. 48 % more bytes were sent for the
  same readings. 6 readings had no answer yet when the run ended.
- Not measured: 100 sensors. By multiplication from the 20 sensor run, 100 sensors would need about
  520 kbit/s of payload; that number is an estimate, not a measurement.
- This is finding **F-31** in `findings.md`.

**After the change (lesson 37/05)**, with `python -m labs.netlab.slow_link --kbit 64`, the same run on the same box, the old rule (a fixed 3 s) against the new one (3 s, 6 s, 12 s, with jitter):

| Rule | Readings stored | Resent by the sensors | Payload on the wire |
|---|---|---|---|
| fixed 3 s (P-16 before) | 585 of 600 | 3 119 | 302 790 B |
| 3, 6, 12 s (P-16 now) | 594 of 600 | **2 045 (-34 %)** | 297 091 B (-2 %) |
| 256 kbit/s, new rule | 600 of 600 | 0 | 194 379 B |

Honest reading: the number of copies falls by a third, the bytes only by 2 %. Most of the payload is the readings themselves and the TCP's own retransmissions on a link that is simply too slow; what the longer waits remove are copies of readings that were only late. The cure for a link under the need (104 kbit/s for 20 sensors) is a faster link; the rule only stops the sensors from making it worse. (The first run of this table was 288 477 B for the old rule: the byte count varies by about 5 % from run to run.)

`rate_limit` sets the MTU of `lo` to 1500 for the time of the limit and puts 65536 back: a token
bucket drops every packet bigger than its burst, and loopback packets are up to 64 KB, so
without it TCP stalls for good. (This hung the first version of the test.)

## 3. `netem`: delay and jitter (not run)

`netem` adds delay, jitter, loss, duplicates and reordering in one command:

```bash
sudo tc qdisc add dev lo root netem delay 100ms 20ms loss 1%
sudo tc qdisc show dev lo
sudo tc qdisc del dev lo root
```

The machine this lab was written on has no `netem`: its kernel is built without it
(`CONFIG_NET_SCH_NETEM is not set`), and `tc` answers `Specified qdisc kind is unknown`. So **no
`netem` number is in this document.** `shape.netem()` and the test
`test_netem_delay_adds_to_every_round_trip` are written, and the test skips with that message on a
machine without it. They have not been run once. On a machine that has it, the test expects a
50 ms delay each way to add at least 90 ms to the answer.

What the lab used instead: `tbf` for speed, `iptables` for loss and silence. Delay and jitter alone
are the only thing it could not make. (`tests/sensor/faultproxy.py` can delay a direction in
user space, and was used for the slow-link tests of lesson 15/01.)

## 4. A virtual serial port with `socat` (optional)

`socat` makes a pseudo-terminal that a program opens like `/dev/ttyUSB0`, and copies every byte
between it and the monitor's TCP port:

```bash
socat pty,raw,echo=0,link=/tmp/ttyPG0 tcp:127.0.0.1:7600
```

In the test, a HELLO frame written to that port comes back as the monitor's ACK of HELLO (108
bytes) followed by PAIR (97 bytes): 205 bytes, the same frames as over TCP. This is a bridge, not a serial
protocol: PulseGuard has no serial transport. A real UART has no ACK and no reconnect at the cable
level, which is one more reason the protocol has its own ACK and `seq`.

## What this lab does not show

- Only loopback. A real link has its own delay, a real NIC, and a switch in between.
- No `netem` (section 3). No packet duplication or reordering on the wire.
- The numbers are from one run each, on a box that also ran the monitor, the sensors and the
  capture. The shape (200 ms steps, doubling gaps, resend growing when the link is too slow) is the
  result; the exact milliseconds will differ.
