"""Set up the demo ward for `docker compose --profile demo up` (lesson 36/01).

    python -m pulseguard.demo --backend http://backend:8000 --out /demo

It does what a person would do by hand, once, and can be run again without harm:

1. a unit W1 with 12 beds and an admin, straight in the database (the CLI of lesson d246; there
   is no other way to make the first user);
2. a nurse and a technician, through the API as the admin;
3. two beds, each with a fake patient, a patient monitor and two sensors, registered and
   assigned through the API;
4. the credential of each monitor, written once to `<out>/<serial>.credential` (the API shows it
   only at registration, so a second run cannot write it again).

Passwords come from PULSEGUARD_DEMO_PASSWORD, never from the command line. Fake data only
(REQ-NFR-04): record numbers TEST-xxxx, patients "Demo Patient 1" and "Demo Patient 2".
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from pulseguard.access.cli import create_unit, create_user
from pulseguard.config import Settings
from pulseguard.db import make_engine
from pulseguard.models import Unit

UNIT = "W1"
ADMIN = "admin@example.com"
NURSE = "nurse@example.com"
TECHNICIAN = "tech@example.com"
PASSWORD_VARIABLE = "PULSEGUARD_DEMO_PASSWORD"  # noqa: S105 (the name of a variable)


@dataclass(frozen=True)
class DemoBed:
    monitor: str
    sensors: dict[str, str]  # serial -> device type
    mrn: str
    family_name: str


# The same four serials as docker-compose.yml starts simulators for; a test keeps them together.
BEDS = (
    DemoBed(
        "SN-PM-0001",
        {"SN-PO-0001": "PULSE_OXIMETER", "SN-RE-0001": "RESPIRATION"},
        "TEST-0001",
        "Demo Patient 1",
    ),
    DemoBed(
        "SN-PM-0002",
        {"SN-PO-0002": "PULSE_OXIMETER", "SN-RE-0002": "RESPIRATION"},
        "TEST-0002",
        "Demo Patient 2",
    ),
)


class Api:
    def __init__(self, base_url: str) -> None:
        self.client = httpx.Client(base_url=f"{base_url.rstrip('/')}/api/v1", timeout=10)
        self.tokens: dict[str, str] = {}

    def login(self, who: str, email: str, password: str) -> bool:
        response = self.client.post("/auth/login", json={"email": email, "password": password})
        if response.status_code != 200:
            return False
        self.tokens[who] = response.json()["access_token"]
        return True

    def call(self, who: str, method: str, path: str, body: Any = None, ok: int = 200) -> Any:
        response = self.client.request(
            method, path, json=body, headers={"Authorization": f"Bearer {self.tokens[who]}"}
        )
        if response.status_code != ok:
            raise SystemExit(f"{method} {path}: {response.status_code} {response.text}")
        return response.json()


def wait_for_backend(base_url: str, seconds: float = 60) -> None:
    deadline = time.monotonic() + seconds
    while True:
        try:
            if httpx.get(f"{base_url.rstrip('/')}/api/v1/health", timeout=3).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline:
            raise SystemExit(f"the backend at {base_url} did not answer in {seconds:.0f} s")
        time.sleep(1)


def make_first_users(password: str) -> None:
    """The unit and the admin, in the database. Nothing is done if the unit exists."""
    settings = Settings()
    with Session(make_engine(settings.database_url, settings.db_check_timeout)) as db:
        if db.scalar(select(Unit).where(Unit.code == UNIT)) is not None:
            return
        print(create_unit(db, UNIT, "Ward 1", 12))
        print(create_user(db, ADMIN, "Admin", "ADMIN", [UNIT], password))


def make_staff(api: Api, password: str) -> None:
    for who, email, role, units in (
        ("nurse", NURSE, "NURSE", [UNIT]),
        ("technician", TECHNICIAN, "TECHNICIAN", []),
    ):
        if api.login(who, email, password):
            continue
        body = {
            "email": email, "display_name": role.title(), "role": role,
            "password": password, "unit_codes": units,
        }  # fmt: skip
        api.call("admin", "POST", "/users", body, ok=201)
        if not api.login(who, email, password):
            raise SystemExit(f"{email} was made but cannot log in")
        print(f"created {email} ({role})")


def free_bed(api: Api) -> str:
    (unit,) = [u for u in api.call("nurse", "GET", "/units") if u["code"] == UNIT]
    return str(next(b["id"] for b in unit["beds"] if not b["occupied"]))


def register(api: Api, serial: str, kind: str) -> dict[str, Any]:
    body = {"serial": serial, "kind": kind}
    result: dict[str, Any] = api.call("technician", "POST", "/devices", body, ok=201)
    return result


def make_bed(api: Api, bed: DemoBed, out: Path) -> None:
    """Register, admit and assign one bed, unless its monitor exists already."""
    known = {d["serial"] for d in api.call("technician", "GET", "/devices?limit=500")["items"]}
    if bed.monitor in known:
        if not (out / f"{bed.monitor}.credential").exists():
            raise SystemExit(
                f"{bed.monitor} exists but its credential is gone (shown once): "
                "run `docker compose down -v` and start again"
            )
        print(f"{bed.monitor} exists, left as it is")
        return
    patient = api.call(
        "nurse", "POST", "/patients",
        {"mrn": bed.mrn, "given_name": "Demo", "family_name": bed.family_name}, ok=201,
    )  # fmt: skip
    session = api.call(
        "nurse", "POST", "/sessions", {"patient_id": patient["id"], "bed_id": free_bed(api)}, ok=201
    )
    registered = {bed.monitor: register(api, bed.monitor, "PATIENT_MONITOR")}
    for serial, kind in bed.sensors.items():
        registered[serial] = register(api, serial, kind)
    for device in registered.values():
        api.call(
            "nurse", "POST", f"/sessions/{session['id']}/devices", {"device_id": device["id"]},
            ok=201,
        )  # fmt: skip
    file = out / f"{bed.monitor}.credential"
    file.write_text(registered[bed.monitor]["credential"])
    file.chmod(0o600)
    print(f"{bed.family_name}: {bed.monitor} with {', '.join(bed.sensors)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pulseguard.demo")
    parser.add_argument("--backend", default="http://127.0.0.1:8000")
    parser.add_argument("--out", type=Path, default=Path("."), help="where the credentials go")
    args = parser.parse_args(argv)
    password = os.environ.get(PASSWORD_VARIABLE, "")
    if not password:
        sys.exit(f"{PASSWORD_VARIABLE} is not set")

    wait_for_backend(args.backend)
    make_first_users(password)
    api = Api(args.backend)
    if not api.login("admin", ADMIN, password):
        sys.exit(f"{ADMIN} cannot log in: is {PASSWORD_VARIABLE} the one used the first time?")
    make_staff(api, password)
    args.out.mkdir(parents=True, exist_ok=True)
    for bed in BEDS:
        make_bed(api, bed, args.out)
    print("demo ward ready")
    return 0


if __name__ == "__main__":
    sys.exit(main())
