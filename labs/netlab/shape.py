"""Make the loopback network worse on purpose, and always put it back.

Everything here changes the kernel's network settings, so it needs root, and it touches only the
loopback interface `lo` and rules that carry a comment of this lab. Each tool is a context
manager: leaving the `with` block removes what it added, also after an error.

- `rate_limit`: `tc qdisc add dev lo root tbf`. Bytes wait in a queue, so they arrive later; a
  full queue drops.
- `loss`: `iptables -m statistic --mode random`. A share of the packets vanishes and TCP sends
  them again after a timeout.
- `blackhole`: `iptables -j DROP`. Every packet vanishes: the link looks dead, nothing is closed.
- `netem`: `tc qdisc add dev lo root netem`. Delay, jitter, loss, duplicates and reordering.

`netem` is a kernel module that not every kernel has (the workspace used for lesson 34 has none:
CONFIG_NET_SCH_NETEM is not set), so `netem_missing()` says why, and the tests that need it skip.
"""

import contextlib
import os
import shutil
import subprocess
from collections.abc import Iterator

COMMENT = "pulseguard-netlab"
DEVICE = "lo"


class Unavailable(RuntimeError):
    """The machine cannot do this; the message says what is missing."""


def _run(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, check=check)


def _need(tool: str) -> None:
    if os.geteuid() != 0:
        raise Unavailable("changing the network needs root (run with sudo)")
    if shutil.which(tool) is None:
        raise Unavailable(f"{tool} is not installed (apt install iproute2 iptables)")


def _qdisc_works(kind: str, *settings: str) -> str | None:
    """None if the kernel accepts this queue discipline on `lo`, otherwise the reason."""
    try:
        _need("tc")
    except Unavailable as problem:
        return str(problem)
    added = _run("tc", "qdisc", "add", "dev", DEVICE, "root", kind, *settings, check=False)
    if added.returncode != 0:
        return added.stderr.strip() or f"tc could not add {kind}"
    _run("tc", "qdisc", "del", "dev", DEVICE, "root", check=False)
    return None


def netem_missing() -> str | None:
    return _qdisc_works("netem", "delay", "1ms")


def tbf_missing() -> str | None:
    return _qdisc_works("tbf", "rate", "1mbit", "burst", "10kb", "latency", "50ms")


def iptables_missing() -> str | None:
    try:
        _need("iptables")
    except Unavailable as problem:
        return str(problem)
    rule = _loss_rule(1, 1)
    added = _run("iptables", "-A", "INPUT", *rule, check=False)
    if added.returncode != 0:
        return added.stderr.strip() or "iptables could not add a rule"
    _run("iptables", "-D", "INPUT", *rule, check=False)
    return None


@contextlib.contextmanager
def _qdisc(kind: str, *settings: str) -> Iterator[None]:
    _need("tc")
    _run("tc", "qdisc", "del", "dev", DEVICE, "root", check=False)
    added = _run("tc", "qdisc", "add", "dev", DEVICE, "root", kind, *settings, check=False)
    if added.returncode != 0:
        raise Unavailable(f"{kind}: {added.stderr.strip()}")
    try:
        yield
    finally:
        _run("tc", "qdisc", "del", "dev", DEVICE, "root", check=False)


@contextlib.contextmanager
def rate_limit(kbit: int, *, queue_ms: int = 50) -> Iterator[None]:
    """Everything on `lo` is held to `kbit` kilobit/s; a packet waits at most `queue_ms`.

    `lo` has an MTU of 65536, and a token bucket drops every packet bigger than its burst, so
    TCP would stall for good. The MTU is set to 1500 for the time of the limit, like a real
    network, and put back afterwards."""
    _need("tc")
    before = _run("cat", "/sys/class/net/lo/mtu").stdout.strip()
    _run("ip", "link", "set", DEVICE, "mtu", "1500")
    burst = max(3200, kbit * 1000 // 8 // 100)  # about 10 ms of data, never below two packets
    try:
        with _qdisc("tbf", "rate", f"{kbit}kbit", "burst", str(burst), "latency", f"{queue_ms}ms"):
            yield
    finally:
        _run("ip", "link", "set", DEVICE, "mtu", before, check=False)


def netem(
    delay_ms: int = 0, jitter_ms: int = 0, loss_percent: float = 0.0
) -> contextlib.AbstractContextManager[None]:
    settings: list[str] = []
    if delay_ms:
        settings += ["delay", f"{delay_ms}ms"] + ([f"{jitter_ms}ms"] if jitter_ms else [])
    if loss_percent:
        settings += ["loss", f"{loss_percent}%"]
    return _qdisc("netem", *settings)


def _loss_rule(port: int, probability_ppm: int) -> list[str]:
    return [
        "-i", DEVICE, "-p", "tcp", "--dport", str(port),
        "-m", "statistic", "--mode", "random",
        "--probability", f"{probability_ppm / 1_000_000:.6f}",
        "-m", "comment", "--comment", COMMENT,
        "-j", "DROP",
    ]  # fmt: skip


@contextlib.contextmanager
def loss(port: int, percent: float) -> Iterator[None]:
    """`percent` of the packets sent to `port` are dropped (the direction toward the server)."""
    _need("iptables")
    rule = _loss_rule(port, round(percent * 10_000))
    added = _run("iptables", "-A", "INPUT", *rule, check=False)
    if added.returncode != 0:
        raise Unavailable(f"iptables: {added.stderr.strip()}")
    try:
        yield
    finally:
        _run("iptables", "-D", "INPUT", *rule, check=False)


def blackhole(port: int) -> contextlib.AbstractContextManager[None]:
    """Every packet to `port` is dropped: no reset, no close, only silence."""
    return loss(port, 100.0)
