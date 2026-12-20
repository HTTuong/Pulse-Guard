"""A small world for the lab: a patient monitor, one or more sensors and a tcpdump, all started
as real processes on 127.0.0.1, with no database (the monitor uses a fixed pairing table).

    with Lab() as lab:
        lab.start_sensors(1, seconds=8)
        lab.wait_sensors()
    packets = lab.packets()
"""

import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import TracebackType

from labs.netlab.pcap import Packet, read_packets


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def tcpdump_missing() -> str | None:
    """None if tcpdump can capture on `lo` here, otherwise why not."""
    try:
        done = subprocess.run(
            ["tcpdump", "-i", "lo", "-c", "1", "-nn", "-w", os.devnull, "port 1"],
            capture_output=True, text=True, timeout=1, check=False,
        )  # fmt: skip
    except FileNotFoundError:
        return "tcpdump is not installed"
    except subprocess.TimeoutExpired:
        return None  # it opened lo and is waiting for a packet: capture works
    return done.stderr.strip() or None if done.returncode != 0 else None


class Lab:
    def __init__(self, *, capture: bool = True) -> None:
        self.port = free_port()
        self.capture = capture
        self.directory = Path(tempfile.mkdtemp(prefix="netlab-"))
        self.pcap = self.directory / "capture.pcap"
        self._monitor: subprocess.Popen[bytes] | None = None
        self._dump: subprocess.Popen[bytes] | None = None
        self._sensors: list[subprocess.Popen[bytes]] = []
        self._pairs: list[str] = []
        self.sensor_summaries: list[dict[str, object]] = []

    def __enter__(self) -> "Lab":
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.stop()

    # -- processes

    def start_monitor(self, serials: list[str]) -> None:
        pairs = [f"--pair={serial}=pr-{i}" for i, serial in enumerate(serials)]
        self._monitor = subprocess.Popen(
            [sys.executable, "-m", "pulseguard.monitor", "--port", str(self.port), *pairs],
            stdout=(self.directory / "monitor.log").open("wb"),
            stderr=subprocess.STDOUT,
        )
        self._wait_listening()

    def _wait_listening(self) -> None:
        """Wait until `ss` shows the monitor listening. (Connecting to find out would add a
        connection of our own to the capture and to the monitor's log.)"""
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            listening = subprocess.run(
                ["ss", "-H", "-ltn", f"sport = :{self.port}"], capture_output=True, text=True
            ).stdout
            if listening.strip():
                return
            time.sleep(0.1)
        raise TimeoutError("the monitor did not start listening")

    def start_dump(self) -> None:
        log = self.directory / "tcpdump.log"
        self._dump = subprocess.Popen(
            ["tcpdump", "-i", "lo", "-nn", "-U", "-w", str(self.pcap), f"tcp port {self.port}"],
            stdout=log.open("wb"),
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if b"listening on" in log.read_bytes():
                return
            time.sleep(0.05)
        raise TimeoutError("tcpdump did not start")

    def start_sensors(self, count: int, *, seconds: int, scenario: str = "normal") -> None:
        for i in range(count):
            serial = f"SN-PO-{i + 1:04d}"
            self._sensors.append(
                subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "pulseguard.simulator",
                        "--connect",
                        f"127.0.0.1:{self.port}",
                        "--device",
                        serial,
                        "--scenario",
                        scenario,
                        "--seconds",
                        str(seconds),
                        "--seed",
                        str(i + 1),
                    ],  # fmt: skip
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )
            )

    def wait_sensors(self, timeout: float = 120) -> list[dict[str, object]]:
        """Wait until every sensor has finished its run; each prints one JSON summary."""
        for sensor in self._sensors:
            out, _ = sensor.communicate(timeout=timeout)
            lines = [line for line in out.decode().splitlines() if line.startswith("{")]
            if lines:
                self.sensor_summaries.append(json.loads(lines[-1]))
        self._sensors.clear()
        time.sleep(1.0)  # the closing (FIN) reaches the capture a moment after the process ends
        return self.sensor_summaries

    def start(self, serials: list[str]) -> None:
        self.start_monitor(serials)
        if self.capture:
            self.start_dump()

    def stop(self) -> None:
        for process in [*self._sensors, self._dump, self._monitor]:
            if process is not None and process.poll() is None:
                process.send_signal(signal.SIGTERM)
        for process in [*self._sensors, self._dump, self._monitor]:
            if process is not None:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=5)
                if process.poll() is None:
                    process.kill()
        self._sensors.clear()

    def packets(self) -> list[Packet]:
        return read_packets(self.pcap)

    def monitor_log(self) -> list[dict[str, object]]:
        path = self.directory / "monitor.log"
        return [json.loads(x) for x in path.read_text().splitlines() if x.startswith("{")]
