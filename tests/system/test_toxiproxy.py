"""Toxiproxy between the real processes (lesson 22/01, docs/fault-injection.md).

The first tests check the tool itself on a plain TCP echo, because a fault suite is only as good
as its faults: a "latency" that does nothing would make every recovery test pass for nothing.
The last one puts both links of a bed behind it and checks that a stay still works through them.
"""

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.system.harness import System, eventually
from tests.system.toxiproxy import (
    DOWNSTREAM,
    LATENCY,
    LIMIT_DATA,
    TIMEOUT,
    UPSTREAM,
    Link,
    Toxiproxy,
    ToxiproxyMissing,
    find_binary,
)

OXIMETER = {"SN-PO-0001": "PULSE_OXIMETER"}


class Echo:
    """A TCP server that sends back what it gets, in a thread."""

    def __init__(self) -> None:
        self.arrived: list[float] = []  # when each chunk reached the server
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen()
        self.port: int = self.server.getsockname()[1]
        self.open: list[socket.socket] = []
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self) -> None:
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            self.open.append(client)
            threading.Thread(target=self.serve, args=(client,), daemon=True).start()

    def serve(self, client: socket.socket) -> None:
        try:
            client.sendall(b"hi")  # the server speaks first, so a stream can be timed alone
            while data := client.recv(4096):
                self.arrived.append(time.monotonic())
                client.sendall(data)
        except OSError:
            pass

    def close(self) -> None:
        self.server.close()
        for client in self.open:
            client.close()


@pytest.fixture
def tool(tmp_path: Path) -> Iterator[Toxiproxy]:
    import os

    if os.environ.get("PULSEGUARD_SYSTEM_TESTS") != "1":
        pytest.skip("system tests run with PULSEGUARD_SYSTEM_TESTS=1")
    try:
        started = Toxiproxy(tmp_path).start()
    except ToxiproxyMissing:
        pytest.skip("toxiproxy-server is not installed (PULSEGUARD_TOXIPROXY)")
    try:
        yield started
    finally:
        started.stop()


@pytest.fixture
def echo() -> Iterator[Echo]:
    server = Echo()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def link(tool: Toxiproxy, echo: Echo) -> Iterator[Link]:
    yield tool.link("echo", echo.port)


def connect(link: Link) -> socket.socket:
    """A connection with the server's greeting already read, so the tests start from silence."""
    connection = socket.create_connection(("127.0.0.1", link.port), timeout=5)
    assert connection.recv(2) == b"hi"
    return connection


def round_trip(connection: socket.socket, data: bytes = b"ping") -> tuple[bytes, float]:
    """What came back and how long it took."""
    began = time.monotonic()
    connection.sendall(data)
    got = b""
    while len(got) < len(data):
        piece = connection.recv(4096)
        if not piece:
            break
        got += piece
    return got, time.monotonic() - began


@pytest.mark.meta
def test_a_link_with_no_toxic_is_a_plain_pipe(link: Link) -> None:
    with connect(link) as connection:
        got, took = round_trip(connection, b"x" * 5000)
    assert got == b"x" * 5000
    assert took < 1.0
    assert link.toxics() == []


@pytest.mark.meta
def test_a_latency_toxic_delays_the_stream_it_is_put_on_and_removing_it_ends_the_delay(
    link: Link,
) -> None:
    name = link.add(LATENCY, DOWNSTREAM, latency=400)
    with connect(link) as connection:
        _, slow = round_trip(connection)
        assert slow >= 0.38, slow
        link.remove(name)
        assert link.toxics() == []
        _, fast = round_trip(connection)
        assert fast < 0.2, fast


@pytest.mark.meta
def test_a_downstream_toxic_delays_what_the_server_says_and_not_what_the_client_says(
    link: Link, echo: Echo
) -> None:
    link.add(LATENCY, DOWNSTREAM, latency=400)
    began = time.monotonic()
    with socket.create_connection(("127.0.0.1", link.port), timeout=5) as connection:
        connection.sendall(b"ping")  # goes upstream: not delayed
        assert connection.recv(2) == b"hi"  # comes downstream: delayed
        heard = time.monotonic() - began
        eventually(lambda: bool(echo.arrived), 5, "the server got the client's bytes")
        sent_arrived = echo.arrived[0] - began
    assert heard >= 0.38, heard
    assert sent_arrived < 0.2, sent_arrived


@pytest.mark.meta
def test_an_upstream_toxic_delays_what_the_client_says_and_not_what_the_server_says(
    link: Link, echo: Echo
) -> None:
    link.add(LATENCY, UPSTREAM, latency=400)
    began = time.monotonic()
    with socket.create_connection(("127.0.0.1", link.port), timeout=5) as connection:
        assert connection.recv(2) == b"hi"  # downstream: not delayed
        heard = time.monotonic() - began
        connection.sendall(b"ping")
        eventually(lambda: bool(echo.arrived), 5, "the server got the client's bytes")
        sent_arrived = echo.arrived[0] - began
    assert heard < 0.2, heard
    assert sent_arrived >= 0.38, sent_arrived


@pytest.mark.meta
def test_a_timeout_toxic_of_zero_holds_every_byte_until_the_connection_is_closed(
    link: Link,
) -> None:
    link.add(TIMEOUT, DOWNSTREAM, timeout=0)
    with socket.create_connection(("127.0.0.1", link.port), timeout=5) as connection:
        connection.sendall(b"ping")
        connection.settimeout(1.0)
        with pytest.raises(TimeoutError):
            connection.recv(10)  # nothing comes: the link is up and silent, not closed


@pytest.mark.meta
def test_a_limit_data_toxic_closes_the_connection_after_that_many_bytes(link: Link) -> None:
    link.add(LIMIT_DATA, DOWNSTREAM, bytes=10)
    with socket.create_connection(("127.0.0.1", link.port), timeout=5) as connection:
        connection.sendall(b"0123456789abcdef")
        got = b""
        connection.settimeout(3.0)
        while piece := connection.recv(100):
            got += piece
    assert got == b"hi01234567"  # the first 10 bytes (the greeting and 8 echoed), then the end


@pytest.mark.meta
def test_cut_closes_open_connections_and_refuses_new_ones_and_restore_brings_the_same_port_back(
    link: Link,
) -> None:
    port = link.port
    connection = connect(link)
    assert round_trip(connection)[0] == b"ping"
    link.cut()
    connection.settimeout(3.0)
    try:
        ended = connection.recv(10) == b""
    except OSError:
        ended = True  # a reset is also an end
    assert ended, "an open connection must be closed by a cut"
    connection.close()
    with pytest.raises(OSError), connect(link) as refused:
        # a connection may be accepted and closed at once, or refused: neither carries data
        refused.sendall(b"x")
        if refused.recv(10) == b"":
            raise ConnectionError("closed")
    link.restore()
    assert link.port == port
    with connect(link) as again:
        assert round_trip(again)[0] == b"ping"


@pytest.mark.meta
def test_clear_removes_every_toxic(link: Link) -> None:
    link.add(LATENCY, DOWNSTREAM, latency=100)
    link.add(LATENCY, UPSTREAM, latency=100)
    assert sorted(link.toxics()) == ["latency-downstream", "latency-upstream"]
    link.clear()
    assert link.toxics() == []


@pytest.mark.meta
def test_the_binary_is_found_by_name_or_by_the_variable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("PULSEGUARD_TOXIPROXY", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert find_binary() is None
    with pytest.raises(ToxiproxyMissing):
        Toxiproxy(tmp_path)
    fake = tmp_path / "toxiproxy-server"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    assert find_binary() == str(fake)
    elsewhere = tmp_path / "other"
    elsewhere.write_text("")
    monkeypatch.setenv("PULSEGUARD_TOXIPROXY", str(elsewhere))
    assert find_binary() == str(elsewhere)
    monkeypatch.setenv("PULSEGUARD_TOXIPROXY", str(tmp_path / "missing"))
    assert find_binary() is None


@pytest.mark.rule("REQ-CON-02", "REQ-CON-03")
def test_a_stay_works_through_both_links_with_nothing_injected(system: System) -> None:
    """The plumbing of every fault suite: sensor, link, monitor, link, backend. Each reading is
    stored once, in order, with no gap, and both processes talked through the proxies."""
    if find_binary() is None:
        pytest.skip("toxiproxy-server is not installed (PULSEGUARD_TOXIPROXY)")
    bed = system.equipped_bed(1, OXIMETER)
    to_monitor, to_backend = system.links(bed)
    assert system.sensor_port_for(bed) == to_monitor.port != bed.monitor_port
    assert system.backend_url_for(bed) == to_backend.url != system.base_url
    monitor = system.monitor(bed).start()
    eventually(lambda: system.connections(bed)[bed.monitor] == "CONNECTED", 20, "monitor shown")
    sensor = system.sensor(bed, "SN-PO-0001", "normal", seconds=10).start()
    # The only way to reach the monitor is link A's port and the only way to the backend is link
    # B's, so a path that works is a path through both.
    assert f"127.0.0.1:{to_monitor.port}" in sensor.args
    assert str(bed.monitor_port) not in " ".join(sensor.args)
    assert to_backend.url in monitor.args
    assert system.base_url not in monitor.args

    def stored() -> bool:
        return len(system.readings(bed, "PR")) == 10 and len(system.readings(bed, "SPO2")) == 10

    eventually(stored, 40, "10 readings of each parameter stored")
    every = sorted(r["seq"] for r in system.readings(bed, "PR") + system.readings(bed, "SPO2"))
    assert every == list(range(1, 21))
    assert not system.alarms(bed)
