"""The real processes of PulseGuard, started and stopped the way a person runs them (d252).

Nothing here imports the code under test. Everything goes through what a user or a device has:
the CLI, the HTTP API, and the processes `uvicorn`, `pulseguard.monitor` and
`pulseguard.simulator`. Since d253 there is no exception: the bed id comes from `GET /units`.

Waiting is always on a real signal (an API answer, a log line, a process ending), polled with a
deadline. A fixed sleep appears only where the test means a duration, such as how long the backend
stays down.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from tests.system import evidence

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "a long fake password for system tests"
JWT_SECRET = "system-test-only-secret-not-for-production-01234"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


def eventually[T](
    check: Callable[[], T | None], timeout: float, what: str, every: float = 0.2
) -> T:
    """Poll `check` until it returns something truthy; an AssertionError counts as not yet."""
    deadline = time.monotonic() + timeout
    last: object = None
    while True:
        try:
            result = check()
            if result:
                return result
            last = result
        except AssertionError as problem:
            last = problem
        if time.monotonic() > deadline:
            raise AssertionError(f"{what}: not within {timeout} s; last seen: {last!r}")
        time.sleep(every)


def wire(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z"


def parse(text_: str) -> datetime:
    return datetime.strptime(text_, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


class Process:
    """One OS process with its output in files, so a failed test can show what each part said."""

    def __init__(self, name: str, args: list[str], env: dict[str, str], logs: Path) -> None:
        self.name, self.args, self.env = name, args, env
        self.out = logs / f"{name}.out"
        self.log = logs / f"{name}.log"
        self.popen: subprocess.Popen[bytes] | None = None
        self.starts = 0

    def start(self) -> Process:
        self.starts += 1
        with open(self.out, "ab") as out, open(self.log, "ab") as log:
            self.popen = subprocess.Popen(  # noqa: S603 - our own module, fixed arguments
                self.args, stdout=out, stderr=log, env=self.env, cwd=ROOT
            )
        evidence.event(self.log.parent, "process_started", process=self.name, start=self.starts)
        return self

    @property
    def alive(self) -> bool:
        return self.popen is not None and self.popen.poll() is None

    def stop(self, timeout: float = 10) -> None:
        """SIGTERM, as a service manager would; SIGKILL if it does not end."""
        if self.alive:
            assert self.popen is not None
            evidence.event(self.log.parent, "process_stop_asked", process=self.name)
            self.popen.terminate()
            try:
                self.popen.wait(timeout)
            except subprocess.TimeoutExpired:
                self.kill()

    def kill(self) -> None:
        """SIGKILL: no cleanup runs, as when the power goes."""
        if self.alive:
            assert self.popen is not None
            evidence.event(self.log.parent, "process_killed", process=self.name)
            self.popen.send_signal(signal.SIGKILL)
            self.popen.wait(10)

    def wait(self, timeout: float) -> int:
        assert self.popen is not None
        return self.popen.wait(timeout)

    def log_lines(self) -> list[dict[str, Any]]:
        lines = []
        for line in self.log.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("{"):
                lines.append(json.loads(line))
        return lines

    def logged(self, event: str, **fields: Any) -> list[dict[str, Any]]:
        return [
            line
            for line in self.log_lines()
            if line.get("event") == event and all(line.get(k) == v for k, v in fields.items())
        ]

    def tail(self, lines: int = 30) -> str:
        parts = []
        for path in (self.log, self.out):
            if path.exists() and path.stat().st_size:
                text_ = path.read_text(encoding="utf-8", errors="replace").splitlines()
                parts.append(f"--- {path.name} (last {lines} lines)\n" + "\n".join(text_[-lines:]))
        return "\n".join(parts)


@dataclass
class Bed:
    session_id: str
    monitor: str
    monitor_port: int
    credential: str
    sensors: dict[str, str]  # serial -> device type
    device_ids: dict[str, str]  # serial -> id


@dataclass
class System:
    admin_url: str
    workdir: Path
    database_url: str = ""
    base_url: str = ""
    port: int = 0
    processes: dict[str, Process] = field(default_factory=dict)
    tokens: dict[str, str] = field(default_factory=dict)
    toxiproxy: Any = None  # a tests.system.toxiproxy.Toxiproxy, once a test asks for links
    database_proxied: bool = False  # the backend reaches PostgreSQL through a link (26/01)
    backend_workers: int = 1  # uvicorn worker processes; the load tests (perf/) try more
    ward_beds: int = 12  # beds of W1; the load tests (perf/) ask for more

    # ---- start and stop -----------------------------------------------------------------

    def env(self, **extra: str) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith("PULSEGUARD_")}
        env |= {"PULSEGUARD_DATABASE_URL": self.database_url, "PULSEGUARD_JWT_SECRET": JWT_SECRET}
        return env | extra

    def run_cli(self, args: list[str], **extra: str) -> str:
        done = subprocess.run(  # noqa: S603 - our own CLI, fixed arguments
            [sys.executable, "-m", *args], env=self.env(**extra), cwd=ROOT,
            capture_output=True, text=True, timeout=60, check=False,
        )  # fmt: skip
        assert done.returncode == 0, f"{args}: {done.stdout}{done.stderr}"
        return done.stdout

    def up(self, database_proxy: bool = False) -> None:
        """Make the database and start the backend. With `database_proxy` the backend reaches
        PostgreSQL through a Toxiproxy link named "database" (lesson 26/01), so that the database
        can be made unreachable without stopping the PostgreSQL server other tests share."""
        base = make_url(self.admin_url)
        name = f"pulseguard_system_{uuid.uuid4().hex[:12]}"
        admin = create_engine(base, isolation_level="AUTOCOMMIT")
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        admin.dispose()
        self.database_url = base.set(database=name).render_as_string(hide_password=False)
        self.run_cli(["alembic", "upgrade", "head"])
        self.run_cli(
            ["pulseguard.access.cli", "create-unit", "W1", "Ward 1", "--beds", str(self.ward_beds)]
        )
        self.run_cli(
            ["pulseguard.access.cli", "create-user", "admin@example.com", "Admin", "ADMIN",
             "--units", "W1"],
            PULSEGUARD_NEW_PASSWORD=PASSWORD,
        )  # fmt: skip
        self.port = free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        backend_env = self.env()
        if database_proxy:
            link = self.database_link(base.port or 5432)
            through = make_url(self.database_url).set(host="127.0.0.1", port=link.port)
            backend_env["PULSEGUARD_DATABASE_URL"] = through.render_as_string(hide_password=False)
        self.processes["backend"] = Process(
            "backend",
            [sys.executable, "-m", "uvicorn", "pulseguard.main:app", "--port", str(self.port),
             "--workers", str(self.backend_workers)],
            backend_env, self.workdir,
        )  # fmt: skip
        self.start_backend()
        self.tokens["admin"] = self.login("admin@example.com")
        for role, email in (("NURSE", "nurse@example.com"), ("TECHNICIAN", "tech@example.com")):
            units = ["W1"] if role == "NURSE" else []
            body = {"email": email, "display_name": role.title(), "role": role,
                    "password": PASSWORD, "unit_codes": units}  # fmt: skip
            self.call("admin", "POST", "/users", body, expect=201)
            self.tokens[role.lower()] = self.login(email)

    def start_backend(self) -> None:
        self.processes["backend"].start()
        eventually(self.healthy, 30, "backend healthy")

    def healthy(self) -> bool:
        try:
            response = httpx.get(f"{self.base_url}/api/v1/health", timeout=2)
        except httpx.HTTPError:
            return False
        return response.status_code == 200 and response.json()["database"] == "ok"

    def down(self) -> None:
        for process in self.processes.values():
            process.kill()
        if self.toxiproxy is not None:
            self.toxiproxy.stop()
        if self.database_url:
            base = make_url(self.admin_url)
            admin = create_engine(base, isolation_level="AUTOCOMMIT")
            with admin.connect() as connection:
                name = make_url(self.database_url).database
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            admin.dispose()

    # ---- the API, as each role ----------------------------------------------------------

    def login(self, email: str) -> str:
        response = httpx.post(
            f"{self.base_url}/api/v1/auth/login",
            json={"email": email, "password": PASSWORD}, timeout=10,
        )  # fmt: skip
        assert response.status_code == 200, response.text
        token: str = response.json()["access_token"]
        return token

    def call(
        self, who: str, method: str, path: str, body: Any = None, expect: int | None = 200
    ) -> httpx.Response:
        response = httpx.request(
            method, f"{self.base_url}/api/v1{path}", json=body, timeout=10,
            headers={"Authorization": f"Bearer {self.tokens[who]}"},
        )  # fmt: skip
        if expect is not None:
            assert response.status_code == expect, f"{method} {path}: {response.text}"
        return response

    def free_bed(self) -> str:
        """A free bed of W1, as a nurse finds one: GET /units (F-09, d253; read from the
        database before)."""
        (unit,) = self.call("nurse", "GET", "/units").json()
        return str(next(b["id"] for b in unit["beds"] if not b["occupied"]))

    def register(self, serial: str, kind: str) -> dict[str, Any]:
        body = {"serial": serial, "kind": kind}
        result: dict[str, Any] = self.call("technician", "POST", "/devices", body, 201).json()
        return result

    def equipped_bed(self, number: int, sensors: dict[str, str], given_name: str = "Test") -> Bed:
        """Register devices, a patient, admit them to a free bed, assign everything: all by API.
        `given_name` is for a reader of a Robot log (acceptance/); the tests keep "Test"."""
        monitor = f"SN-PM-{number:04d}"
        registered = {monitor: self.register(monitor, "PATIENT_MONITOR")}
        for serial, device_type in sensors.items():
            registered[serial] = self.register(serial, device_type)
        patient = self.call("nurse", "POST", "/patients", {
            "mrn": f"TEST-{number:04d}", "given_name": given_name,
            "family_name": f"Patient {number}",
        }, 201).json()  # fmt: skip
        session = self.call("nurse", "POST", "/sessions", {
            "patient_id": patient["id"], "bed_id": self.free_bed(),
        }, 201).json()  # fmt: skip
        for device in registered.values():
            self.call("nurse", "POST", f"/sessions/{session['id']}/devices",
                      {"device_id": device["id"]}, 201)  # fmt: skip
        return Bed(
            session["id"], monitor, free_port(), registered[monitor]["credential"], sensors,
            {serial: device["id"] for serial, device in registered.items()},
        )  # fmt: skip

    # ---- the devices ----------------------------------------------------------------------

    def links(self, bed: Bed) -> tuple[Any, Any]:
        """Put Toxiproxy on both links of a bed (lesson 22/01): sensor to monitor, and monitor
        to backend. Call it before `monitor` and `sensor`, which then use the proxies' ports.
        Returns (sensor_to_monitor, monitor_to_backend)."""
        from tests.system.toxiproxy import Toxiproxy

        if self.toxiproxy is None:
            self.toxiproxy = Toxiproxy(self.workdir).start()
        return (
            self.toxiproxy.link(f"sensor-{bed.monitor}", bed.monitor_port),
            self.toxiproxy.link(f"backend-{bed.monitor}", self.port),
        )

    def database_link(self, postgres_port: int) -> Any:
        """The link between the backend and PostgreSQL (lesson 26/01). Only the backend uses it:
        the migrations, the CLI and the checks of a test go to the database directly."""
        from tests.system.toxiproxy import Toxiproxy

        if self.toxiproxy is None:
            self.toxiproxy = Toxiproxy(self.workdir).start()
        self.database_proxied = True
        return self.toxiproxy.link("database", postgres_port)

    def link(self, name: str) -> Any:
        if self.toxiproxy is None or name not in self.toxiproxy.links:
            raise KeyError(f"no link {name!r}: call System.links(bed) first")
        return self.toxiproxy.links[name]

    def backend_url_for(self, bed: Bed) -> str:
        """What a monitor is told is the backend: the proxy if the bed has one."""
        if self.toxiproxy is not None and f"backend-{bed.monitor}" in self.toxiproxy.links:
            return str(self.toxiproxy.links[f"backend-{bed.monitor}"].url)
        return self.base_url

    def sensor_port_for(self, bed: Bed) -> int:
        """The port a sensor connects to: the proxy's if the bed has one."""
        if self.toxiproxy is not None and f"sensor-{bed.monitor}" in self.toxiproxy.links:
            return int(self.toxiproxy.links[f"sensor-{bed.monitor}"].port)
        return bed.monitor_port

    def monitor(self, bed: Bed) -> Process:
        name = f"monitor-{bed.monitor}"
        if name not in self.processes:
            self.processes[name] = Process(
                name,
                [sys.executable, "-m", "pulseguard.monitor", "--port", str(bed.monitor_port),
                 "--serial", bed.monitor, "--backend", self.backend_url_for(bed),
                 "--buffer", str(self.workdir / f"{bed.monitor}.sqlite3")],
                self.env(PULSEGUARD_MONITOR_CREDENTIAL=bed.credential), self.workdir,
            )  # fmt: skip
        return self.processes[name]

    def ledger_of(self, serial: str) -> Path:
        """What a sensor wrote down as it measured (`--ledger`), kept across its runs."""
        return self.workdir / f"{serial}.ledger.jsonl"

    def sensor(
        self, bed: Bed, serial: str, scenario: str, seconds: int, seed: int = 1,
        state: bool = True,
    ) -> Process:  # fmt: skip
        """A new run of the simulator; its seq state file is kept between runs (P-14, F-10).
        state=False starts it as d251 did: from seq 1 again."""
        run = sum(1 for name in self.processes if name.startswith(f"sensor-{serial}"))
        process = Process(
            f"sensor-{serial}-{run + 1}",
            [sys.executable, "-m", "pulseguard.simulator", "--connect",
             f"127.0.0.1:{self.sensor_port_for(bed)}", "--device", serial,
             "--device-type", bed.sensors[serial], "--scenario", scenario,
             "--seconds", str(seconds), "--seed", str(seed),
             "--ledger", str(self.ledger_of(serial)),
             *(["--state", str(self.workdir / f"{serial}.seq.json")] if state else [])],
            self.env(), self.workdir,
        )  # fmt: skip
        self.processes[process.name] = process
        return process

    # ---- what a nurse sees ----------------------------------------------------------------

    def connections(self, bed: Bed) -> dict[str, str]:
        devices = self.call("technician", "GET", "/devices?limit=100").json()["items"]
        return {d["serial"]: d["connection"]["state"] for d in devices if d["serial"] in
                bed.device_ids}  # fmt: skip

    def readings(self, bed: Bed, parameter: str, minutes: int = 15) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        query = (f"parameter={parameter}&from={wire(now - timedelta(minutes=minutes))}"
                 f"&to={wire(now + timedelta(seconds=5))}&max_points=2000")  # fmt: skip
        items: list[dict[str, Any]] = []
        cursor = None
        while True:  # pages of at most `limit` (api.md, pagination); a first draft read one page
            more = f"&limit=500&cursor={cursor}" if cursor else "&limit=500"
            page = self.call(
                "nurse", "GET", f"/sessions/{bed.session_id}/measurements?{query}{more}"
            ).json()
            items += page["items"]
            cursor = page.get("next_cursor")
            if not cursor:
                break
        assert all("seq" in item for item in items), "downsampled: widen max_points"
        return items

    def technical(self, bed: Bed, code: str, serial: str) -> list[dict[str, Any]]:
        return [a for a in self.alarms(bed)
                if a["code"] == code and a["device_id"] == bed.device_ids[serial]]  # fmt: skip

    def alarms(self, bed: Bed) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        query = f"from={wire(now - timedelta(hours=1))}&to={wire(now + timedelta(minutes=1))}"
        items: list[dict[str, Any]] = self.call(
            "nurse", "GET", f"/sessions/{bed.session_id}/alarms?{query}"
        ).json()["items"]
        return items
