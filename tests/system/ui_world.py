"""A running PulseGuard for a browser to look at (lesson 28/01), driven line by line.

    python -m tests.system.ui_world

It makes a database, starts the backend (the real processes of tests/system/harness.py), creates
the users of every role and a second unit, and prints one line of JSON: `{"ready": {...}}` with the
backend's address and each user's email and password. After that it reads one JSON command a line
from standard input and answers each with one line, `{"ok": ...}` or `{"error": "..."}`, so that a
test written in any language (the Playwright suite is TypeScript) can start sensors, kill a monitor
or stop the backend while a page is open. It ends, and removes its database, when standard input
closes or on `{"op": "stop"}`.

Commands (`bed` is the number a previous `admit` was given):

    admit        number, given_name, family_name?, sensors? {serial: type}   -> bed
    admit_other  given_name, family_name                                    -> a patient in W2
    monitor      bed                                       start the patient monitor of the bed
    sensor       bed, serial, scenario, seconds, seed?     start a simulator run
    kill         process                                   SIGKILL a process by name
    backend      action: "stop" | "start"
    alarms       bed                                       the alarms of the session, by API
    stop
"""

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from tests.system.harness import PASSWORD, Bed, System

USERS = {
    "nurse": ("nurse@example.com", "NURSE"),
    "physician": ("physician@example.com", "PHYSICIAN"),
    "technician": ("tech@example.com", "TECHNICIAN"),
    "admin": ("admin@example.com", "ADMIN"),
    "nurse2": ("nurse2@example.com", "NURSE"),
}


def build(workdir: Path) -> System:
    admin_url = os.environ.get(
        "PULSEGUARD_TEST_ADMIN_URL",
        "postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres",
    )
    system = System(admin_url, workdir)
    system.up()
    system.run_cli(["pulseguard.access.cli", "create-unit", "W2", "Ward 2", "--beds", "4"])
    system.call("admin", "POST", "/users", {
        "email": "physician@example.com", "display_name": "Physician", "role": "PHYSICIAN",
        "password": PASSWORD, "unit_codes": ["W1"],
    }, expect=201)  # fmt: skip
    system.call("admin", "POST", "/users", {
        "email": "nurse2@example.com", "display_name": "Nurse Two", "role": "NURSE",
        "password": PASSWORD, "unit_codes": ["W2"],
    }, expect=201)  # fmt: skip
    for name, (email, _) in USERS.items():
        system.tokens.setdefault(name, system.login(email))
    return system


class World:
    def __init__(self, system: System) -> None:
        self.system = system
        self.beds: dict[int, Bed] = {}

    def handle(self, command: dict[str, Any]) -> Any:
        system = self.system
        op = command["op"]
        if op == "admit":
            number = int(command["number"])
            sensors = command.get("sensors", {f"SN-PO-{number:04d}": "PULSE_OXIMETER"})
            bed = system.equipped_bed(number, sensors, command.get("given_name", "Test"))
            self.beds[number] = bed
            return {"session_id": bed.session_id, "monitor": bed.monitor, "sensors": sensors}
        if op == "admit_other":
            patient = system.call("nurse2", "POST", "/patients", {
                "mrn": "TEST-9001", "given_name": command["given_name"],
                "family_name": command["family_name"],
            }, 201).json()  # fmt: skip
            (unit,) = system.call("nurse2", "GET", "/units").json()
            bed_id = next(b["id"] for b in unit["beds"] if not b["occupied"])
            admission = {"patient_id": patient["id"], "bed_id": bed_id}
            session = system.call("nurse2", "POST", "/sessions", admission, 201).json()
            return {"session_id": session["id"]}
        if op == "monitor":
            system.monitor(self.beds[int(command["bed"])]).start()
            return "started"
        if op == "sensor":
            bed = self.beds[int(command["bed"])]
            system.sensor(bed, command["serial"], command["scenario"], int(command["seconds"]),
                          int(command.get("seed", 1))).start()  # fmt: skip
            return "started"
        if op == "kill":
            system.processes[command["process"]].kill()
            return "killed"
        if op == "backend":
            if command["action"] == "stop":
                system.processes["backend"].kill()
            else:
                system.start_backend()
            return command["action"]
        if op == "alarms":
            return system.alarms(self.beds[int(command["bed"])])
        raise ValueError(f"unknown command {op!r}")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pulseguard-ui-") as folder:
        system = build(Path(folder))
        world = World(system)
        try:
            ready = {
                "base_url": system.base_url,
                "users": {name: {"email": email, "password": PASSWORD, "role": role}
                          for name, (email, role) in USERS.items()},
            }  # fmt: skip
            print(json.dumps({"ready": ready}), flush=True)
            for line in sys.stdin:
                if not line.strip():
                    continue
                try:
                    command = json.loads(line)
                    if command.get("op") == "stop":
                        print(json.dumps({"ok": "stopped"}), flush=True)
                        break
                    print(json.dumps({"ok": world.handle(command)}, default=str), flush=True)
                except Exception as problem:  # noqa: BLE001 - the caller is told, the world goes on
                    print(json.dumps({"error": f"{type(problem).__name__}: {problem}"}), flush=True)
        finally:
            system.down()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
