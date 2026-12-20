"""Read a tcpdump capture of the sensor link without Wireshark or scapy.

`tcpdump -i lo -w x.pcap 'tcp port 7600'` writes classic pcap. On Linux the loopback interface
looks like Ethernet (link type 1), so every packet has a 14 byte Ethernet header, then IPv4, then
TCP. This module takes those layers apart, tells retransmissions from new data, and joins the
payload of one direction back into protocol frames (P-01: 4 byte length, then JSON).

It reads only what the lab needs: IPv4, TCP, classic pcap in either byte order.
"""

import json
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ETHERNET = 1
FLAG_NAMES = ((0x02, "S"), (0x01, "F"), (0x04, "R"), (0x08, "P"), (0x10, "."))


@dataclass(frozen=True)
class Packet:
    time: float
    src: tuple[str, int]
    dst: tuple[str, int]
    flags: int
    seq: int
    ack: int
    payload: bytes

    @property
    def flag_text(self) -> str:
        """tcpdump's letters: S syn, F fin, R reset, P push, . ack."""
        return "".join(name for bit, name in FLAG_NAMES if self.flags & bit) or "none"


def read_packets(path: Path) -> list[Packet]:
    data = path.read_bytes()
    magic = data[:4]
    if magic in (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1"):
        order = "<"
    elif magic in (b"\xa1\xb2\xc3\xd4", b"\xa1\xb2\x3c\x4d"):
        order = ">"
    else:
        raise ValueError(f"{path} is not a classic pcap file (pcapng is not read)")
    nanoseconds = magic in (b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d")
    link_type = struct.unpack(order + "I", data[20:24])[0]
    if link_type != ETHERNET:
        raise ValueError(f"link type {link_type}: only Ethernet (1) is read, as `-i lo` writes it")
    packets: list[Packet] = []
    offset = 24
    while offset + 16 <= len(data):
        seconds, fraction, captured, _ = struct.unpack(order + "IIII", data[offset : offset + 16])
        offset += 16
        frame = data[offset : offset + captured]
        offset += captured
        packet = _parse(frame, seconds + fraction / (1e9 if nanoseconds else 1e6))
        if packet is not None:
            packets.append(packet)
    return packets


def _parse(frame: bytes, time: float) -> Packet | None:
    if len(frame) < 14 or frame[12:14] != b"\x08\x00":  # not IPv4
        return None
    ip = frame[14:]
    header = (ip[0] & 0x0F) * 4
    if ip[9] != 6:  # not TCP
        return None
    total = struct.unpack(">H", ip[2:4])[0]
    src_ip = ".".join(str(b) for b in ip[12:16])
    dst_ip = ".".join(str(b) for b in ip[16:20])
    tcp = ip[header:total]
    src_port, dst_port, seq, ack = struct.unpack(">HHII", tcp[:12])
    data_offset = (tcp[12] >> 4) * 4
    return Packet(
        time=time,
        src=(src_ip, src_port),
        dst=(dst_ip, dst_port),
        flags=tcp[13],
        seq=seq,
        ack=ack,
        payload=tcp[data_offset:],
    )


def retransmissions(packets: list[Packet]) -> list[Packet]:
    """Packets that carry data (or a SYN/FIN) whose sequence number was already sent in the same
    direction. This is what TCP does by itself when an answer is late; the application sees only
    a delay."""
    seen: set[tuple[tuple[str, int], int, int]] = set()
    repeated: list[Packet] = []
    for packet in packets:
        size = len(packet.payload) + (1 if packet.flags & 0x03 else 0)
        if size == 0:
            continue
        key = (packet.src, packet.seq, size)
        if key in seen:
            repeated.append(packet)
        seen.add(key)
    return repeated


def frames(
    packets: list[Packet], server_port: int
) -> Iterator[tuple[float, int, str, dict[str, Any]]]:
    """(time, client port, direction, message) for every whole frame, in the order the last byte of
    the frame first arrived. The client port tells the connections apart (one sensor, one
    connection; a sensor that reconnects has a new port). Direction is "sensor->monitor" or
    "monitor->sensor". Bytes are placed by their TCP sequence number, so a retransmission, even
    one cut differently from the first try, is counted once. Sequence numbers are not wrapped
    around: a lab capture is short."""
    out: list[tuple[float, int, str, dict[str, Any]]] = []
    streams: dict[tuple[int, bool], list[Packet]] = {}
    for packet in packets:
        if not packet.payload:
            continue
        from_server = packet.src[1] == server_port
        client = packet.dst[1] if from_server else packet.src[1]
        streams.setdefault((client, from_server), []).append(packet)
    for (client, from_server), data in streams.items():
        direction = "monitor->sensor" if from_server else "sensor->monitor"
        origin = min(p.seq for p in data)
        size = max(p.seq + len(p.payload) for p in data) - origin
        buffer = bytearray(size)
        arrived: list[float | None] = [None] * size
        for packet in data:  # in capture order, so the first arrival of a byte wins
            start = packet.seq - origin
            for i, byte in enumerate(packet.payload):
                if arrived[start + i] is None:
                    buffer[start + i] = byte
                    arrived[start + i] = packet.time
        position = 0
        while position + 4 <= size:
            length = struct.unpack(">I", bytes(buffer[position : position + 4]))[0]
            end = position + 4 + length
            if length == 0 or end > size or any(t is None for t in arrived[position:end]):
                break
            moment = max(t for t in arrived[position:end] if t is not None)
            message = json.loads(bytes(buffer[position + 4 : end]))
            out.append((moment, client, direction, message))
            position = end
    yield from sorted(out, key=lambda item: item[0])


def ack_delays(packets: list[Packet], server_port: int) -> list[float]:
    """Seconds from the moment a MEASUREMENT first went onto the wire to the moment the monitor's
    ACK for the same `seq` came back, one number per measurement that was answered (per
    connection). The capture sees a packet before the firewall drops it, so a lost packet shows
    as a long delay."""
    sent: dict[tuple[int, int], float] = {}
    answered: set[tuple[int, int]] = set()
    delays: list[float] = []
    for moment, client, direction, message in frames(packets, server_port):
        if message["type"] == "MEASUREMENT" and direction == "sensor->monitor":
            sent.setdefault((client, message["seq"]), moment)
        elif message["type"] == "ACK" and message.get("ack") == "MEASUREMENT":
            key = (client, message.get("seq", -1))
            if key in sent and key not in answered:
                answered.add(key)
                delays.append(moment - sent[key])
    return delays
