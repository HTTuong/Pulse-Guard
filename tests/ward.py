"""A ward with fixed fake data, and a client that acts as a chosen user. The `ward` fixture is
registered in tests/conftest.py so every test package can use it."""

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from pulseguard.access import tokens
from pulseguard.access.actor import Actor, Role, current_actor
from pulseguard.api.app import create_app
from pulseguard.db import make_engine, make_sessionmaker
from tests.conftest import TEST_JWT_SECRET, FakeClock
from tests.contract import Contract
from tests.factories import device, patient

CONTRACT = Contract.load(Path(__file__).resolve().parent.parent / "docs" / "openapi.yaml")
CONTRACT_LOG = os.environ.get("PULSEGUARD_CONTRACT_LOG")  # record instead of failing (d255)


def check_contract(response: httpx2.Response) -> None:
    """Every answer a test gets is checked against openapi.yaml (tests/contract.py, d255)."""
    response.read()
    request = response.request
    media = response.headers.get("content-type", "")
    problems = CONTRACT.check(
        request.method, request.url.path, response.status_code, media, response.content
    )
    if problems and CONTRACT_LOG:
        with open(CONTRACT_LOG, "a", encoding="utf-8") as log:
            log.writelines(f"{problem}\n" for problem in problems)
    elif problems:
        raise AssertionError("answer does not match docs/openapi.yaml: " + "; ".join(problems))


W1 = uuid.UUID("10000000-0000-0000-0000-000000000001")
W2 = uuid.UUID("10000000-0000-0000-0000-000000000002")
NURSE_W1 = Actor(uuid.UUID("30000000-0000-0000-0000-000000000001"), Role.NURSE, frozenset({W1}))
NURSE_W2 = Actor(uuid.UUID("30000000-0000-0000-0000-000000000002"), Role.NURSE, frozenset({W2}))
PHYSICIAN_W1 = Actor(
    uuid.UUID("30000000-0000-0000-0000-000000000003"), Role.PHYSICIAN, frozenset({W1})
)
TECHNICIAN = Actor(
    uuid.UUID("30000000-0000-0000-0000-000000000004"), Role.TECHNICIAN, frozenset({W1, W2})
)
ADMIN = Actor(uuid.UUID("30000000-0000-0000-0000-000000000005"), Role.ADMIN, frozenset())


def bed(unit: int, number: int) -> uuid.UUID:
    return uuid.UUID(f"2000000{unit}-0000-0000-0000-{number:012d}")


SEED = """
INSERT INTO unit (id, code, name) VALUES
  ('10000000-0000-0000-0000-000000000001', 'W1', 'Ward 1'),
  ('10000000-0000-0000-0000-000000000002', 'W2', 'Ward 2');
INSERT INTO bed (id, unit_id, label)
  SELECT ('2000000' || u || '-0000-0000-0000-' || lpad(n::text, 12, '0'))::uuid,
         ('10000000-0000-0000-0000-00000000000' || u)::uuid, 'B' || n
  FROM generate_series(1, 2) u, generate_series(1, 12) n;
INSERT INTO app_user (id, email, display_name, role, password_hash) VALUES
  ('30000000-0000-0000-0000-000000000001', 'nurse1@example.com', 'Nurse One', 'NURSE', 'x'),
  ('30000000-0000-0000-0000-000000000002', 'nurse2@example.com', 'Nurse Two', 'NURSE', 'x'),
  ('30000000-0000-0000-0000-000000000003', 'doc1@example.com', 'Doctor One', 'PHYSICIAN', 'x'),
  ('30000000-0000-0000-0000-000000000004', 'tech1@example.com', 'Tech One', 'TECHNICIAN', 'x'),
  ('30000000-0000-0000-0000-000000000005', 'admin1@example.com', 'Admin One', 'ADMIN', 'x');
INSERT INTO user_unit (user_id, unit_id) VALUES
  ('30000000-0000-0000-0000-000000000001', '10000000-0000-0000-0000-000000000001'),
  ('30000000-0000-0000-0000-000000000002', '10000000-0000-0000-0000-000000000002'),
  ('30000000-0000-0000-0000-000000000003', '10000000-0000-0000-0000-000000000001'),
  ('30000000-0000-0000-0000-000000000004', '10000000-0000-0000-0000-000000000001'),
  ('30000000-0000-0000-0000-000000000004', '10000000-0000-0000-0000-000000000002');
"""


@dataclass
class Ward:
    app: FastAPI
    engine: Engine
    clock: FakeClock

    def client(self, actor: Actor | None) -> TestClient:
        """A client acting as `actor`; None means no authenticated user."""
        if actor is None:
            self.app.dependency_overrides.pop(current_actor, None)
        else:
            self.app.dependency_overrides[current_actor] = lambda: actor
        client = TestClient(self.app, raise_server_exceptions=False)
        client.event_hooks = {"request": [], "response": [check_contract]}
        return client

    def sessions(self) -> Session:
        """A database session for calling module functions directly."""
        return make_sessionmaker(self.engine)()

    def token(self, actor: Actor, version: int = 0) -> str:
        """A real staff token for a seeded user, signed with the test secret, issued now."""
        token, _ = tokens.issue(TEST_JWT_SECRET, actor.user_id, version, self.clock.now(),
                                timedelta(hours=8))  # fmt: skip
        return token

    def as_token(self, token: str | None) -> TestClient:
        """A client that authenticates for real: no override, the token in every request."""
        client = self.client(None)
        if token is not None:
            client.headers["Authorization"] = f"Bearer {token}"
        return client

    def scalar(self, sql: str, **params: object) -> object:
        """One value from the database, with bound parameters (never formatted into the SQL)."""
        with self.engine.connect() as connection:
            return connection.execute(text(sql), params).scalar()

    def new_patient(self, number: int) -> str:
        response = self.client(NURSE_W1).post(
            "/api/v1/patients",
            json=patient(number),
        )
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    def open_session(self, number: int, bed_number: int) -> str:
        """Register patient `number` and admit them to bed W1-B`bed_number`."""
        response = self.client(NURSE_W1).post(
            "/api/v1/sessions",
            json={"patient_id": self.new_patient(number), "bed_id": str(bed(1, bed_number))},
        )
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    def new_device(self, serial: str, kind: str) -> str:
        response = self.client(TECHNICIAN).post("/api/v1/devices", json=device(serial, kind))
        assert response.status_code == 201, response.text
        return str(response.json()["id"])


@pytest.fixture
def ward(
    migrated_database_url: str, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Ward]:
    # The tests that race requests on purpose (ten at once) check the rules, not the load
    # limits of api/load_shed.py, which have their own tests.
    for name in ("INGEST", "READS", "WRITES"):
        monkeypatch.setenv(f"PULSEGUARD_MAX_IN_FLIGHT_{name}", "0")
    engine = make_engine(migrated_database_url, 2)
    with engine.begin() as connection:
        connection.execute(text(SEED))
    yield Ward(create_app(engine=engine, clock=fake_clock), engine, fake_clock)
    engine.dispose()
