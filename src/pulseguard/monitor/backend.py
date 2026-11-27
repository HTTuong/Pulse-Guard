"""The patient monitor's side of the HTTP API: forwarding readings and asking for pairings.

- `Forwarder` sends what the buffer holds to `POST /ingest/batches`, oldest measured first, at most
  1000 items a batch, and marks an item forwarded only when the answer names it as stored,
  duplicate or refused (docs/api.md, Ingest). On a timeout, a lost connection or a 5xx it keeps
  everything and tries again after a growing wait (REQ-CON-03).
- `BackendPairing` asks `GET /ingest/pairings` every 5 s. That call is also the monitor's
  heartbeat: the backend counts a monitor that has not called for 15 s as LOST.

The credential is the one issued when the monitor was registered (REQ-ACC-03).
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import httpx

from pulseguard.clock import Clock, to_wire
from pulseguard.monitor.buffer import ReadingBuffer
from pulseguard.monitor.logs import log_event
from pulseguard.monitor.pairing import Pairing
from pulseguard.protocol.codec import parse_wire_time
from pulseguard.simulator.backoff import Backoff

log = logging.getLogger("pulseguard.monitor.backend")
API = "/api/v1"
BATCH_LIMIT = 1000  # readings in one batch (docs/api.md)
EVENT_LIMIT = 100  # status events in one batch (docs/openapi.yaml)
UNITS = {"PR": "beats/min", "SPO2": "%", "RR": "breaths/min"}


def make_client(
    base_url: str,
    credential: str,
    timeout_s: float = 10.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=base_url,
        headers={"Authorization": f"Bearer {credential}"},
        timeout=timeout_s,
        transport=transport,
    )


@dataclass
class ForwarderStats:
    batches: int = 0
    failures: int = 0
    readings_refused: list[dict[str, Any]] = field(default_factory=list)
    events_refused: list[dict[str, Any]] = field(default_factory=list)


class Forwarder:
    def __init__(
        self,
        client: httpx.AsyncClient,
        monitor: str,
        buffer: ReadingBuffer,
        clock: Clock,
        interval_s: float = 1.0,
        backoff_scale: float = 1.0,
        keep_forwarded: timedelta = timedelta(hours=1),
        seed: int = 1,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.client, self.monitor, self.buffer, self.clock = client, monitor, buffer, clock
        self.interval_s = interval_s
        self.batch_limit = BATCH_LIMIT
        self.keep_forwarded = keep_forwarded
        self.backoff = Backoff(seed, f"{monitor}:forwarder", scale=backoff_scale)
        self.stats = ForwarderStats()
        self._sleep = sleep

    async def run(self) -> None:
        """Forward for ever: at once while there is more, every `interval_s` when idle."""
        while True:
            outcome = await self.forward_once()
            if outcome == "failed":
                delay = self.backoff.next_delay()
                log_event(log, "forward_retry_in", seconds=round(delay, 3))
                await self._sleep(delay)
                continue
            if outcome == "sent":
                self.backoff.reset()
                continue  # there may be more waiting
            await self._sleep(self.interval_s)  # "idle", or "shrunk" after a 413

    def _batch(self) -> tuple[dict[str, Any], list[tuple[str, int]], list[int]]:
        events = self.buffer.pending_events(min(EVENT_LIMIT, self.batch_limit))
        readings = self.buffer.pending(self.batch_limit)
        body = {
            "monitor": self.monitor,
            "sent_at": to_wire(self.clock.now()),
            "readings": [
                {
                    "device": device,
                    "seq": seq,
                    "parameter": entry.parameter,
                    # The value as the monitor stored it; JSON numbers carry it exactly enough for
                    # one decimal, which is all the backend keeps (docs/api.md).
                    "value": float(entry.value),
                    "unit": UNITS[entry.parameter],
                    "measured_at": to_wire(entry.measured_at),
                }
                for device, seq, entry in readings
            ],
            "events": [
                {"event_seq": e.event_seq, "type": e.type, "device": e.device, "at": to_wire(e.at)}
                | ({"reason": e.reason} if e.reason else {})
                for e in events
            ],
        }
        return body, [(d, s) for d, s, _ in readings], [e.event_seq for e in events]

    async def forward_once(self) -> str:
        """One batch. Returns "idle", "sent", "shrunk" or "failed"."""
        body, keys, event_seqs = self._batch()
        if not keys and not event_seqs:
            return "idle"
        try:
            response = await self.client.post(f"{API}/ingest/batches", json=body)
        except httpx.HTTPError as problem:  # refused, reset, timed out: the batch is kept
            self.stats.failures += 1
            log_event(log, "forward_failed", logging.WARNING, error=type(problem).__name__,
                      readings=len(keys), events=len(event_seqs))  # fmt: skip
            return "failed"
        if response.status_code == 413 and self.batch_limit > 1:
            self.batch_limit = max(1, self.batch_limit // 2)
            log_event(log, "forward_batch_smaller", logging.WARNING, limit=self.batch_limit)
            return "shrunk"
        if response.status_code != 200:
            # 5xx: the backend is in trouble. 4xx: this monitor sends something the backend cannot
            # read, which is a bug; keeping the batch and logging it loudly loses nothing.
            self.stats.failures += 1
            level = logging.WARNING if response.status_code >= 500 else logging.ERROR
            log_event(log, "forward_failed", level, status=response.status_code,
                      code=_code(response))  # fmt: skip
            return "failed"
        result = response.json()
        answered = {
            (item["device"], item["seq"])
            for group in ("stored", "duplicates", "refused")
            for item in result[group]
        }
        # Only what the answer names leaves the buffer; anything else is sent again.
        self.buffer.mark_forwarded([k for k in keys if k in answered])
        events_answered = set(result["events_stored"]) | set(result.get("events_duplicates", []))
        events_answered |= {e["event_seq"] for e in result.get("events_refused", [])}
        self.buffer.mark_events_forwarded([s for s in event_seqs if s in events_answered])
        for refused in result["refused"]:
            self.stats.readings_refused.append(refused)
            log_event(log, "reading_refused", logging.WARNING, device=refused["device"],
                      seq=refused["seq"], code=refused["code"])  # fmt: skip
        for refused in result.get("events_refused", []):
            self.stats.events_refused.append(refused)
            log_event(log, "event_refused", logging.WARNING, event_seq=refused["event_seq"],
                      code=refused["code"])  # fmt: skip
        self.stats.batches += 1
        log_event(log, "forwarded", readings=len(result["stored"]),
                  duplicates=len(result["duplicates"]), refused=len(result["refused"]),
                  events=len(result["events_stored"]))  # fmt: skip
        self.buffer.prune(self.clock.now() - self.keep_forwarded)
        return "sent"


def _code(response: httpx.Response) -> str | None:
    with contextlib.suppress(ValueError):
        body = response.json()
        if isinstance(body, dict):
            code = body.get("code")
            return str(code) if code is not None else None
    return None


class BackendPairing:
    """A PairingSource that asks the backend. While the backend cannot be reached, the last
    answer stands: sensors stay paired and their readings are buffered (REQ-CON-03)."""

    def __init__(self, client: httpx.AsyncClient, monitor: str, interval_s: float = 5.0) -> None:
        self.client, self.monitor, self.interval_s = client, monitor, interval_s
        self.paired: set[str] = set()
        self.unpaired: dict[str, datetime] = {}
        self.loaded = False
        self.failures = 0

    async def run(self) -> None:
        while True:
            await self.refresh()
            await asyncio.sleep(self.interval_s)

    async def refresh(self) -> bool:
        try:
            response = await self.client.get(f"{API}/ingest/pairings")
        except httpx.HTTPError as problem:
            self.failures += 1
            log_event(log, "pairings_failed", logging.WARNING, error=type(problem).__name__)
            return False
        if response.status_code != 200:
            self.failures += 1
            log_event(log, "pairings_failed", logging.WARNING, status=response.status_code)
            return False
        body = response.json()
        if body.get("monitor") != self.monitor:
            log_event(
                log, "pairings_for_another_monitor", logging.ERROR, monitor=body.get("monitor")
            )
            return False
        self.paired = {item["serial"] for item in body["paired"]}
        self.unpaired = {}
        for item in body["unpaired"]:
            at = parse_wire_time(item["unpaired_at"])
            if at is not None:
                self.unpaired[item["serial"]] = at
        self.loaded = True
        return True

    async def pairing_of(self, device: str, monitor: str) -> Pairing | None:
        if not self.loaded:
            await self.refresh()
        pairing_id = (
            f"{device}@{self.monitor}"  # the backend has no id for a pairing; this is stable
        )
        if device in self.paired:
            return Pairing(pairing_id)
        if device in self.unpaired:
            return Pairing(pairing_id, self.unpaired[device])
        return None
