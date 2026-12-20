"""Experiments with the network under the sensor link (lesson 34/01, docs/network-lab.md).

Part 1 needs nothing: it reads made-up packets and made-up `ss` text. Part 2 starts the real
monitor and sensors on 127.0.0.1 and watches them with tcpdump and ss. Part 3 breaks the network
(drops packets, limits the rate, cuts connections) and needs root. A test that needs a tool or a
privilege the machine does not have is skipped with the reason, never passed: on a machine
without root, 6 of the 11 experiments are skipped, and the report says so.

Every number in the assertions has a wide margin; the exact numbers measured are in the document.
"""

import os
import socket
import struct
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from labs.netlab import serial, shape, ss
from labs.netlab.pcap import ack_delays, frames, read_packets, retransmissions
from labs.netlab.world import Lab, tcpdump_missing
from pulseguard.protocol.framing import encode_frame
from pulseguard.simulator import wire

pytestmark = pytest.mark.meta

NO_TCPDUMP = tcpdump_missing()
NO_ROOT = None if os.geteuid() == 0 else "needs root (it changes the network)"
needs_tcpdump = pytest.mark.skipif(NO_TCPDUMP is not None, reason=str(NO_TCPDUMP))
needs_root = pytest.mark.skipif(NO_ROOT is not None, reason=str(NO_ROOT))


def skip_unless(reason: str | None) -> None:
    if reason is not None:
        pytest.skip(reason)


# 1. Reading packets and ss output: no network needed


def pcap_bytes(packets: list[tuple[float, int, int, int, int, int, bytes]]) -> bytes:
    """A classic pcap with Ethernet + IPv4 + TCP packets: (time, src_port, dst_port, seq, ack,
    flags, payload). Both ends are 127.0.0.1."""
    out = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
    for moment, src, dst, seq, ack, flags, payload in packets:
        tcp = struct.pack(">HHIIBBHHH", src, dst, seq, ack, 5 << 4, flags, 65535, 0, 0) + payload
        loopback = bytes([127, 0, 0, 1])
        ip = struct.pack(
            ">BBHHHBBH4s4s", 0x45, 0, 20 + len(tcp), 0, 0, 64, 6, 0, loopback, loopback
        )
        frame = b"\x00" * 12 + b"\x08\x00" + ip + tcp
        seconds, micro = divmod(round(moment * 1_000_000), 1_000_000)
        out += struct.pack("<IIII", seconds, micro, len(frame), len(frame)) + frame
    return out


SYN, FIN, RST, PSH, ACK = 0x02, 0x01, 0x04, 0x08, 0x10


def test_the_reader_tells_flags_and_joins_a_frame_split_over_two_packets(tmp_path: Path) -> None:
    body = encode_frame({"v": 1, "type": "ACK", "ack": "HELLO"})
    capture = tmp_path / "x.pcap"
    capture.write_bytes(
        pcap_bytes(
            [
                (0.0, 5000, 7600, 100, 0, SYN, b""),
                (0.1, 7600, 5000, 900, 101, SYN | ACK, b""),
                (0.2, 7600, 5000, 901, 101, PSH | ACK, body[:10]),
                (0.7, 7600, 5000, 911, 101, PSH | ACK, body[10:]),
            ]
        )
    )
    packets = read_packets(capture)
    assert [p.flag_text for p in packets] == ["S", "S.", "P.", "P."]
    ((moment, client, direction, message),) = frames(packets, 7600)
    assert (client, direction, message["ack"]) == (5000, "monitor->sensor", "HELLO")
    assert moment == pytest.approx(0.7), "a frame is whole when its last byte has arrived"


def test_a_retransmission_is_seen_and_its_bytes_count_once(tmp_path: Path) -> None:
    body = encode_frame({"v": 1, "type": "HEARTBEAT", "status": "OK"})
    capture = tmp_path / "x.pcap"
    capture.write_bytes(
        pcap_bytes(
            [
                (0.0, 5000, 7600, 100, 1, PSH | ACK, body),
                (0.2, 5000, 7600, 100, 1, PSH | ACK, body),  # TCP sent it again after 200 ms
            ]
        )
    )
    packets = read_packets(capture)
    assert len(retransmissions(packets)) == 1
    assert [m["type"] for _, _, _, m in frames(packets, 7600)] == ["HEARTBEAT"]


def test_a_retransmission_cut_differently_still_gives_one_frame(tmp_path: Path) -> None:
    body = encode_frame({"v": 1, "type": "HEARTBEAT", "status": "OK"})
    capture = tmp_path / "x.pcap"
    capture.write_bytes(
        pcap_bytes(
            [
                (0.0, 5000, 7600, 100, 1, PSH | ACK, body[:12]),
                (0.4, 5000, 7600, 100, 1, PSH | ACK, body),  # sent again, now in one piece
            ]
        )
    )
    ((moment, *_, message),) = frames(read_packets(capture), 7600)
    assert message["status"] == "OK" and moment == pytest.approx(0.4)


def test_ack_delay_is_the_time_from_the_first_try_to_the_answer(tmp_path: Path) -> None:
    measurement = encode_frame({"v": 1, "type": "MEASUREMENT", "seq": 7})
    ack = encode_frame({"v": 1, "type": "ACK", "ack": "MEASUREMENT", "seq": 7})
    capture = tmp_path / "x.pcap"
    capture.write_bytes(
        pcap_bytes(
            [
                (0.0, 5000, 7600, 100, 1, PSH | ACK, measurement),
                (0.2, 5000, 7600, 100, 1, PSH | ACK, measurement),
                (0.2005, 7600, 5000, 1, 100 + len(measurement), PSH | ACK, ack),
            ]
        )
    )
    assert ack_delays(read_packets(capture), 7600) == [pytest.approx(0.2005)]


def test_a_file_that_is_not_pcap_is_refused(tmp_path: Path) -> None:
    (tmp_path / "x").write_bytes(b"not a capture at all")
    with pytest.raises(ValueError, match="not a classic pcap"):
        read_packets(tmp_path / "x")


SS_SAMPLE = """\
ESTAB 0 0 127.0.0.1:7600 127.0.0.1:37740
\t ts sack bbr rto:204 rtt:0.092/0.124 bytes_sent:633 bytes_received:968 retrans:0/3 segs_out:11
ESTAB 0 0 127.0.0.1:37740 127.0.0.1:7600
\t ts sack bbr rto:204 rtt:3.443/6.664 bytes_sent:968 bytes_received:633 segs_out:12
LISTEN 0 100 127.0.0.1:7600 0.0.0.0:*
\t cubic cwnd:10
"""


def test_ss_output_is_read_into_connections() -> None:
    server, client = ss.parse_connections(SS_SAMPLE)
    assert server.state == "ESTAB"
    assert (server.local, server.peer) == ("127.0.0.1:7600", "127.0.0.1:37740")
    assert (server.bytes_sent, server.bytes_received, server.retrans_total) == (633, 968, 3)
    assert client.rtt_ms == pytest.approx(3.443) and client.retrans_total == 0
    assert len(ss.parse_connections(SS_SAMPLE)) == 2, "the listening socket is not a connection"


# 2. The real link, watched


@needs_tcpdump
def test_a_connection_starts_with_the_handshake_then_hello_ack_pair() -> None:
    with Lab() as lab:
        lab.start(["SN-PO-0001"])
        lab.start_sensors(1, seconds=3)
        lab.wait_sensors()
        time.sleep(0.3)
        lab.stop()
        packets = lab.packets()
    assert [p.flag_text for p in packets[:3]] == ["S", "S.", "."], "SYN, SYN-ACK, ACK"
    said = [(d, m["type"]) for _, _, d, m in frames(packets, lab.port)][:4]
    assert said == [
        ("sensor->monitor", "HELLO"),
        ("monitor->sensor", "ACK"),
        ("monitor->sensor", "PAIR"),
        ("sensor->monitor", "ACK"),
    ]
    assert retransmissions(packets) == [], "on a healthy loopback TCP never repeats itself"
    assert any(p.flags & FIN for p in packets), "the closing is orderly: FIN, not RST"
    assert not any(p.flags & RST for p in packets)


@needs_tcpdump
def test_ss_shows_both_ends_with_the_bytes_each_one_sent() -> None:
    with Lab(capture=False) as lab:
        lab.start(["SN-PO-0001"])
        lab.start_sensors(1, seconds=6)
        time.sleep(3.5)
        both = ss.connections(lab.port)
        lab.wait_sensors()
        lab.stop()
    assert len(both) == 2 and {c.state for c in both} == {"ESTAB"}
    server = next(c for c in both if c.local.endswith(f":{lab.port}"))
    sensor = next(c for c in both if c is not server)
    # What one end sent, the other received: the kernel's counters agree with each other.
    assert server.bytes_sent == sensor.bytes_received
    assert sensor.bytes_sent == server.bytes_received
    assert sensor.bytes_sent > server.bytes_sent, (
        "readings are larger than the ACKs that answer them"
    )


@needs_tcpdump
def test_the_side_that_closes_first_keeps_the_socket_in_time_wait() -> None:
    with Lab(capture=False) as lab:
        lab.start(["SN-PO-0001"])
        lab.start_sensors(1, seconds=2)
        lab.wait_sensors()
        time.sleep(0.5)
        waiting = ss.time_wait_ports(lab.port)
        lab.stop()
    assert len(waiting) == 1 and not waiting[0].endswith(f":{lab.port}"), (
        "the sensor ended the connection, so its end (a high port) waits 60 s, not the monitor's"
    )


# 3. A broken network


@needs_root
@needs_tcpdump
def test_a_reset_connection_is_taken_up_again_and_no_reading_is_lost() -> None:
    skip_unless(NO_ROOT)
    with Lab() as lab:
        lab.start(["SN-PO-0001"])
        lab.start_sensors(1, seconds=10)
        time.sleep(3)
        assert ss.kill(lab.port) == 1
        (summary,) = lab.wait_sensors()
        time.sleep(0.3)
        lab.stop()
        packets = lab.packets()
    assert any(p.flags & RST for p in packets), "ss -K ends a connection with a reset, not a FIN"
    assert summary["connections"] == 2, "the sensor opened a new connection"
    assert summary["answers"] == {"STORED": 20}, "10 s at 2 readings a second, none lost"
    syns = [p.time for p in packets if p.flags == SYN]
    reset = next(p.time for p in packets if p.flags & RST)
    assert 0.5 < syns[1] - reset < 2.5, "first wait of the backoff is 1 s plus or minus 10 % (P-19)"


@needs_root
@needs_tcpdump
def test_with_a_fifth_of_the_packets_lost_tcp_hides_it_but_answers_come_late() -> None:
    skip_unless(shape.iptables_missing())
    with Lab() as lab:
        lab.start(["SN-PO-0001"])
        with shape.loss(lab.port, 20):
            lab.start_sensors(1, seconds=20)
            (summary,) = lab.wait_sensors()
        time.sleep(0.3)
        lab.stop()
        packets = lab.packets()
    assert summary["answers"] == {"STORED": 40}, "every reading arrived"
    assert retransmissions(packets), "TCP sent segments again; the sensor never knew"
    delays = sorted(ack_delays(packets, lab.port))
    assert delays[len(delays) // 2] < 0.05, "most readings were not touched"
    seen = f"{len(retransmissions(packets))} segments again; slowest {delays[-3:]}"
    assert delays[-1] > 0.15, f"a lost one waits for TCP's timer, at least 200 ms ({seen})"
    assert delays[-1] < 3, "and TCP repairs it before the sensor's own 3 s timer (P-16) fires"


@needs_root
@needs_tcpdump
def test_a_silent_link_is_repaired_by_tcp_then_by_the_sensors_own_resend() -> None:
    skip_unless(shape.iptables_missing())
    with Lab() as lab:
        lab.start(["SN-PO-0001"])
        lab.start_sensors(1, seconds=16)
        time.sleep(3)
        with shape.blackhole(lab.port):
            time.sleep(5)
        (summary,) = lab.wait_sensors()
        time.sleep(0.3)
        lab.stop()
        packets = lab.packets()
    assert summary["connections"] == 1, "nothing was closed: the link was only silent for 5 s"
    assert summary["answers"] == {"STORED": 32}, "and nothing was lost"
    assert isinstance(summary["resent"], int) and summary["resent"] > 0, (
        "after 3 s without an ACK the sensor sent readings again (P-16)"
    )
    # TCP's own timer doubles: the gaps between sendings of one stuck segment grow.
    biggest = max(retransmissions(packets), key=lambda p: len(p.payload))
    same = sorted(
        p.time for p in packets if (p.src, p.seq) == (biggest.src, biggest.seq) and p.payload
    )
    gaps = [b - a for a, b in zip(same, same[1:], strict=False)]
    assert len(gaps) >= 2 and gaps[-1] > gaps[0] * 1.5, f"gaps should grow, got {gaps}"


@needs_root
def test_a_rate_limit_slows_a_bulk_transfer_to_the_set_speed() -> None:
    skip_unless(shape.tbf_missing())
    size = 60_000  # bytes; at 1 Mbit/s that is 0.48 s

    def transfer() -> float:
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen()
            port = server.getsockname()[1]
            received = bytearray()

            def accept() -> None:
                connection, _ = server.accept()
                with connection:
                    while chunk := connection.recv(65536):
                        received.extend(chunk)

            thread = threading.Thread(target=accept)
            thread.start()
            begin = time.monotonic()
            with socket.create_connection(("127.0.0.1", port)) as client:
                client.sendall(b"x" * size)
            thread.join()
            assert len(received) == size
            return time.monotonic() - begin

    free = transfer()
    with shape.rate_limit(1000, queue_ms=500):
        limited = transfer()
    assert free < 0.2
    assert 0.35 < limited < 2.0, f"60 kB at 1 Mbit/s is about 0.5 s, took {limited:.2f} s"


@needs_root
def test_netem_delay_adds_to_every_round_trip() -> None:
    skip_unless(shape.netem_missing())
    with shape.netem(delay_ms=50), Lab() as lab:
        lab.start(["SN-PO-0001"])
        lab.start_sensors(1, seconds=4)
        lab.wait_sensors()
        time.sleep(0.3)
        lab.stop()
        delays = ack_delays(lab.packets(), lab.port)
    # 50 ms each way: the answer to a reading comes about 100 ms later than on a plain loopback.
    assert min(delays) > 0.09


# 4. A virtual serial port in front of the monitor


def test_a_frame_written_to_a_pseudo_terminal_reaches_the_monitor_and_the_answer_comes_back() -> (
    None
):
    skip_unless(serial.socat_missing())
    hello = wire.hello("SN-PO-0001", "PULSE_OXIMETER", ("PR", "SPO2"), datetime.now(UTC))
    with Lab(capture=False) as lab:
        lab.start(["SN-PO-0001"])
        with serial.bridge(lab.port) as port:
            answer = serial.exchange(port, hello, wait=1.5)
        lab.stop()
    (length,) = struct.unpack(">I", answer[:4])
    assert b'"ack":"HELLO"' in answer[4 : 4 + length], "the monitor answered the HELLO"
    assert b'"type":"PAIR"' in answer[4 + length :], "and paired the sensor, over a cable"
