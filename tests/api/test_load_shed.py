"""Work over the limit is refused at once and never slows the classes that must not wait (F-24)."""

import asyncio
from typing import cast

import httpx
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from pulseguard.api.load_shed import Limits, LoadShed, classify

pytestmark = [pytest.mark.rule("R-PERF-01"), pytest.mark.anyio]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


READ = "/api/v1/overview"
INGEST = "/api/v1/ingest/batches"
ACK = "/api/v1/alarms/1/acknowledge"
HEALTH = "/api/v1/health"


def test_requests_are_sorted_into_the_three_classes_and_the_health_check_into_none() -> None:
    assert classify("GET", READ) == "reads"
    assert classify("HEAD", READ) == "reads"
    assert classify("POST", INGEST) == "ingest"
    assert classify("GET", "/api/v1/ingest/pairings") == "ingest"
    assert classify("POST", ACK) == "writes"
    assert classify("POST", "/api/v1/auth/login") == "writes"
    assert classify("GET", HEALTH) is None


class Gate:
    """A backend whose requests stay in flight until the test lets them go."""

    def __init__(self) -> None:
        self.open = asyncio.Event()
        self.entered = 0

    async def handler(self, request: Request) -> Response:
        self.entered += 1
        await self.open.wait()
        return JSONResponse({"ok": True})

    def client(self, limits: Limits) -> httpx.AsyncClient:
        routes = [Route("/{path:path}", self.handler, methods=["GET", "POST"])]
        app = LoadShed(Starlette(routes=routes), limits)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def settle() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


async def test_a_read_over_the_limit_is_refused_at_once_with_a_retry_after() -> None:
    gate = Gate()
    async with gate.client(Limits(ingest=2, reads=2, writes=1)) as client:
        held = [asyncio.create_task(client.get(READ)) for _ in range(2)]
        await settle()
        async with asyncio.timeout(2):  # a backend that does not refuse would wait for ever
            refused = await client.get(READ)  # answered while the two others are in flight
        assert refused.status_code == 503
        assert refused.json()["code"] == "OVERLOADED"
        assert 1 <= int(refused.headers["Retry-After"]) <= 3
        assert gate.entered == 2  # the refused one never reached the backend
        gate.open.set()
        assert [r.status_code for r in await asyncio.gather(*held)] == [200, 200]


async def test_a_crowd_of_reads_does_not_slow_the_monitors_or_a_nurses_acknowledge() -> None:
    gate = Gate()
    async with gate.client(Limits(ingest=2, reads=1, writes=1)) as client:
        reads = [asyncio.create_task(client.get(READ)) for _ in range(5)]
        await settle()
        batch = asyncio.create_task(client.post(INGEST))
        ack = asyncio.create_task(client.post(ACK))
        await settle()
        assert gate.entered == 3  # one read, the batch and the acknowledge are in
        gate.open.set()
        assert (await batch).status_code == 200 and (await ack).status_code == 200
        statuses = sorted(r.status_code for r in await asyncio.gather(*reads))
        assert statuses == [200, 503, 503, 503, 503]


async def test_the_health_check_is_never_refused() -> None:
    gate = Gate()
    async with gate.client(Limits(ingest=1, reads=1, writes=1)) as client:
        held = asyncio.create_task(client.get(READ))
        await settle()
        probe = asyncio.create_task(client.get(HEALTH))
        await settle()
        gate.open.set()
        assert (await probe).status_code == 200
        await held


async def test_a_finished_request_gives_its_place_back() -> None:
    gate = Gate()
    gate.open.set()
    async with gate.client(Limits(ingest=1, reads=1, writes=1)) as client:
        for _ in range(5):
            assert (await client.get(READ)).status_code == 200


async def test_a_request_that_fails_gives_its_place_back() -> None:
    async def broken(request: Request) -> Response:
        raise RuntimeError("boom")

    app = LoadShed(Starlette(routes=[Route("/{p:path}", broken)]), Limits(1, 1, 1))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        for _ in range(3):
            assert (await client.get(READ)).status_code == 500  # never 503: the place was freed


async def test_a_limit_of_zero_turns_the_class_off() -> None:
    gate = Gate()
    async with gate.client(Limits(ingest=0, reads=0, writes=0)) as client:
        held = [asyncio.create_task(client.get(READ)) for _ in range(30)]
        await settle()
        gate.open.set()
        assert {r.status_code for r in await asyncio.gather(*held)} == {200}


def test_the_app_uses_the_limits_of_its_settings_and_they_fit_the_thread_pool() -> None:
    from pulseguard.api.app import create_app
    from pulseguard.config import Settings
    from pulseguard.db import REQUEST_THREADS

    settings = Settings(jwt_secret="x" * 40, max_in_flight_reads=7)
    app = create_app(settings)
    shed = next(m for m in app.user_middleware if getattr(m.cls, "__name__", "") == "LoadShed")
    limits = cast(Limits, shed.kwargs["limits"])
    assert limits.reads == 7
    defaults = Limits()
    assert defaults.ingest + defaults.reads + defaults.writes <= REQUEST_THREADS
