"""Toxiproxy between the real processes, so a test can break a link on purpose (lesson 22/01).

Toxiproxy is a TCP proxy with a small HTTP API. A test puts one between two processes, then adds
"toxics" to it: delay, a link that stops answering, a cut connection, a link that carries a few
bytes and ends. Nothing in PulseGuard knows it is there: the sensor connects to the proxy's port
instead of the monitor's, and the monitor is given the proxy's URL instead of the backend's.

    sensor --(link "sensor-<monitor>")--> monitor --(link "backend-<monitor>")--> backend

`upstream` is client to server, `downstream` is server to client. For the first link the sensor
is the client; for the second the monitor is.

The binary is looked for in `PULSEGUARD_TOXIPROXY`, then on PATH as `toxiproxy-server`. The night
job downloads a pinned version (docs/ci.md). Without it the tests that need it are skipped, and
the ones that do not run as before.
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from tests.system import evidence
from tests.system.harness import Process, eventually, free_port

# Toxic types used by the fault suites (docs/fault-injection.md); the others exist in Toxiproxy.
LATENCY = "latency"  # attributes: latency (ms), jitter (ms)
TIMEOUT = "timeout"  # attributes: timeout (ms); 0 holds every byte until the link is closed
RESET_PEER = "reset_peer"  # attributes: timeout (ms) before the connection is reset
LIMIT_DATA = "limit_data"  # attributes: bytes; the connection is closed after that many
SLICER = "slicer"  # attributes: average_size, size_variation, delay (microseconds)
BANDWIDTH = "bandwidth"  # attributes: rate (KB/s)
SLOW_CLOSE = "slow_close"  # attributes: delay (ms)

UPSTREAM = "upstream"
DOWNSTREAM = "downstream"


class ToxiproxyMissing(RuntimeError):
    """There is no toxiproxy-server to run."""


def find_binary() -> str | None:
    named = os.environ.get("PULSEGUARD_TOXIPROXY")
    if named:
        return named if Path(named).is_file() else None
    return shutil.which("toxiproxy-server")


class Toxiproxy:
    """One toxiproxy-server process and the links made through it."""

    def __init__(self, workdir: Path, binary: str | None = None) -> None:
        found = binary or find_binary()
        if found is None:
            raise ToxiproxyMissing(
                "toxiproxy-server was not found: set PULSEGUARD_TOXIPROXY or put it on PATH"
            )
        self.api_port = free_port()
        self.api = f"http://127.0.0.1:{self.api_port}"
        self.process = Process(
            "toxiproxy",
            [found, "-host", "127.0.0.1", "-port", str(self.api_port)],
            {"PATH": os.environ.get("PATH", ""), "HOME": str(workdir)},
            workdir,
        )
        self.links: dict[str, Link] = {}

    def start(self) -> Toxiproxy:
        self.process.start()
        eventually(self.up, 15, "toxiproxy answering")
        return self

    def up(self) -> bool:
        try:
            return httpx.get(f"{self.api}/version", timeout=2).status_code == 200
        except httpx.HTTPError:
            return False

    def link(self, name: str, upstream_port: int) -> Link:
        """A proxy that listens on a free port and forwards to 127.0.0.1:upstream_port."""
        body = {"name": name, "listen": "127.0.0.1:0", "upstream": f"127.0.0.1:{upstream_port}",
                "enabled": True}  # fmt: skip
        made = httpx.post(f"{self.api}/proxies", json=body, timeout=5)
        made.raise_for_status()
        listen = made.json()["listen"]
        link = Link(self, name, int(listen.rsplit(":", 1)[1]))
        self.links[name] = link
        return link

    def stop(self) -> None:
        self.process.kill()


@dataclass
class Link:
    """One proxy. Its port stays the same when it is cut and restored."""

    toxiproxy: Toxiproxy
    name: str
    port: int

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _call(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        answer = httpx.request(
            method, f"{self.toxiproxy.api}/proxies/{self.name}{path}", timeout=5, **kwargs
        )
        answer.raise_for_status()
        return answer

    def _note(self, name: str, **fields: Any) -> None:
        evidence.event(self.toxiproxy.process.log.parent, name, link=self.name, **fields)

    def add(
        self, kind: str, stream: str = DOWNSTREAM, toxicity: float = 1.0, name: str | None = None,
        **attributes: Any,
    ) -> str:  # fmt: skip
        """Add a toxic; returns its name, for `remove`. toxicity is the share of connections."""
        toxic = name or f"{kind}-{stream}"
        self._call("POST", "/toxics", json={
            "name": toxic, "type": kind, "stream": stream, "toxicity": toxicity,
            "attributes": attributes,
        })  # fmt: skip
        self._note("toxic_added", toxic=toxic, kind=kind, stream=stream, **attributes)
        return toxic

    def remove(self, toxic: str) -> None:
        self._call("DELETE", f"/toxics/{toxic}")
        self._note("toxic_removed", toxic=toxic)

    def clear(self) -> None:
        """Remove every toxic: the link is a plain pipe again."""
        for toxic in self._call("GET", "/toxics").json():
            self.remove(toxic["name"])

    def toxics(self) -> list[str]:
        return [t["name"] for t in self._call("GET", "/toxics").json()]

    def cut(self) -> None:
        """Close every connection and refuse new ones: a pulled cable."""
        self._call("POST", "", json={"enabled": False})
        self._note("link_cut")

    def restore(self) -> None:
        self._call("POST", "", json={"enabled": True})
        self._note("link_restored")


def describe() -> str:
    found = find_binary()
    return found or f"not found (python {sys.version_info.major}.{sys.version_info.minor})"
