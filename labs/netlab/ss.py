"""Look at TCP connections with `ss`, and cut one the way a broken network would.

`ss -tni` shows, for every connection, what the kernel knows and the application does not: the
smoothed round trip time, how many segments were sent again, how many bytes went each way.
"""

import re
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class Connection:
    state: str
    recv_q: int
    send_q: int
    local: str
    peer: str
    rtt_ms: float | None
    retrans_total: int
    bytes_sent: int
    bytes_received: int


def _run(*args: str) -> str:
    return subprocess.run(["ss", *args], capture_output=True, text=True, check=True).stdout


def parse_connections(text: str) -> list[Connection]:
    """Read the output of `ss -H -tni`: one line for the sockets and one for what the kernel
    knows about it, for each connection. The listening socket is left out."""
    lines = [line for line in text.splitlines() if line.strip()]
    result: list[Connection] = []
    for head, detail in zip(lines[::2], lines[1::2], strict=False):
        columns = head.split()
        if columns[0] == "LISTEN":
            continue
        rtt = re.search(r"\brtt:([\d.]+)/", detail)
        retrans = re.search(r"\bretrans:\d+/(\d+)", detail)
        sent = re.search(r"\bbytes_sent:(\d+)", detail)
        received = re.search(r"\bbytes_received:(\d+)", detail)
        result.append(
            Connection(
                state=columns[0],
                recv_q=int(columns[1]),
                send_q=int(columns[2]),
                local=columns[3],
                peer=columns[4],
                rtt_ms=float(rtt.group(1)) if rtt else None,
                retrans_total=int(retrans.group(1)) if retrans else 0,
                bytes_sent=int(sent.group(1)) if sent else 0,
                bytes_received=int(received.group(1)) if received else 0,
            )
        )
    return result


def connections(port: int) -> list[Connection]:
    """Both ends of every established connection that has `port` as its local or remote port."""
    return parse_connections(_run("-H", "-tni", f"( sport = :{port} or dport = :{port} )"))


def time_wait_ports(port: int) -> list[str]:
    """Local addresses stuck in TIME-WAIT: the side that closed first keeps the socket for 60 s."""
    text = _run("-H", "-tan", "state", "time-wait", f"( sport = :{port} or dport = :{port} )")
    return [line.split()[2] for line in text.splitlines() if line.strip()]


def kill(port: int) -> int:
    """`ss -K`: destroy every established connection of `port`. The kernel answers with a reset
    (RST), not the orderly FIN of a program that exits. Needs root. Returns how many it killed."""
    out = subprocess.run(
        [
            "ss",
            "-K",
            "-H",
            "-tn",
            "state",
            "established",
            f"( sport = :{port} or dport = :{port} )",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return len([line for line in out.splitlines() if line.strip()])
