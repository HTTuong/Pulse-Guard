# PulseGuard

[![CI](https://github.com/HTTuong/Pulse-Guard/actions/workflows/ci.yml/badge.svg)](https://github.com/HTTuong/Pulse-Guard/actions/workflows/ci.yml)

A simulated wireless patient monitoring system for hospital wards, built to practise testing of device communication, alarm logic and patient safety risks.

> PulseGuard is not a medical device and must never be used to monitor a real patient. All data is synthetic. It is not affiliated with or endorsed by any manufacturer.

Status: backend with the health endpoint, the sessions module (register patients, admit, discharge), the device module (register, list, assign, unassign, retire, pairing), measurement ingestion for patient monitors, which authenticate with their own credential, the alarm engine (NEWS2 default limits, debounce, escalation, latching, acknowledgement), staff login with roles and units, and trends and alarm history over a time range, and the central view's API (`GET /overview`, `GET /alarms`, `GET /sessions`, d256). Staff log in with email and password and get a token for 8 hours; patient monitors use their own credential. Technical alarms when a sensor or monitor goes silent (part of d243 in the plan) come with the monitor pipeline in d250. Design documents: [`docs/product-research.md`](docs/product-research.md), [`docs/prd.md`](docs/prd.md), [`docs/risk-analysis.md`](docs/risk-analysis.md), [`docs/architecture.md`](docs/architecture.md), [`docs/protocol.md`](docs/protocol.md), [`docs/database.md`](docs/database.md), [`docs/api.md`](docs/api.md) with [`docs/openapi.yaml`](docs/openapi.yaml), the decisions in [`docs/adr/`](docs/adr/), the learning labs in [`labs/`](labs/), the defects found in [`docs/findings.md`](docs/findings.md), the manual system test sessions in [`docs/system-test/`](docs/system-test/) and the checkpoint after the device part, [`docs/checkpoint-d251.md`](docs/checkpoint-d251.md).

## Run with Docker

Needs Docker with Compose v2. One command builds and starts everything with a demo ward (fake data
only, everything listens on `127.0.0.1`):

```bash
./scripts/demo.sh          # database, backend, dashboard, two beds with monitors and sensors
./scripts/demo.sh test     # the Python tests, in a container
./scripts/demo.sh down     # stop and delete the data
```

It makes `.env` with random secrets the first time, then prints the address of the dashboard
(http://localhost:8080), the users (`nurse@example.com`, `admin@example.com`, `tech@example.com`)
and the password. How the services depend on each other, what is in the volumes and what was not
tried is in [`docs/docker.md`](docs/docker.md).

Without the script, by hand:

```bash
cp .env.example .env                    # then set POSTGRES_PASSWORD and PULSEGUARD_JWT_SECRET
docker compose up --build -d            # database, backend, dashboard
curl http://localhost:8000/api/v1/health
```

The backend applies the migrations when it starts, then serves the API on port 8000. PostgreSQL 17 listens on port 5434 on the host.

A fresh database has no users. Create a unit and the first admin (fake data only):

```bash
docker compose exec backend python -m pulseguard.access.cli create-unit W1 "Ward 1" --beds 12
docker compose exec -e PULSEGUARD_NEW_PASSWORD='a long fake password' backend \
  python -m pulseguard.access.cli create-user admin@example.com "Admin" ADMIN --units W1
curl -s -X POST http://localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"email": "admin@example.com", "password": "a long fake password"}'
```

## Develop locally

Needs Python 3.12 or newer and a PostgreSQL server, for example the `db` service above.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
docker compose up -d db
export PULSEGUARD_DATABASE_URL=postgresql+psycopg://pulseguard:change-me@localhost:5434/pulseguard
alembic upgrade head
uvicorn pulseguard.main:app --reload
```

Checks:

```bash
ruff check . && ruff format --check .
mypy
export PULSEGUARD_TEST_ADMIN_URL=postgresql+psycopg://pulseguard:change-me@localhost:5434/postgres
pytest
```

The same checks run on GitHub for every push and pull request, and the system tests every night: [`docs/ci.md`](docs/ci.md).

Tests marked `db` create and drop their own databases through `PULSEGUARD_TEST_ADMIN_URL` and are skipped when it is not set.

Every test says what it checks with `@pytest.mark.rule("REQ-...")`, or `@pytest.mark.meta` when it is about no requirement; a test without either fails. Each run writes `reports/junit.xml` with the ids on every case. Which requirement has which tests: [`docs/traceability.md`](docs/traceability.md).

Every API answer in the tests is also checked against `docs/openapi.yaml` (`tests/contract.py`); a mismatch fails the test. To list every mismatch in one run instead of stopping at the first: `PULSEGUARD_CONTRACT_LOG=contract.log pytest`.

System tests start the backend, patient monitors and simulated sensors as real processes and take about 5 minutes: `PULSEGUARD_SYSTEM_TESTS=1 pytest tests/system`. Without the flag they are skipped. See [`docs/system-test/`](docs/system-test/). The acceptance suites in Robot Framework (a nurse admits, a sensor measures, an alarm rises) are in [`acceptance/`](acceptance/README.md); the line between them and pytest is [ADR-003](docs/adr/ADR-003-pytest-and-robot-framework.md). The fault tests break the links between sensor, monitor and backend on purpose with [Toxiproxy](https://github.com/Shopify/toxiproxy) (`toxiproxy-server` on PATH or in `PULSEGUARD_TOXIPROXY`; the tests that need it are skipped without it): what is broken and what must hold is in [`docs/fault-injection.md`](docs/fault-injection.md), why a reading is sent again and made harmless in [ADR-004](docs/adr/ADR-004-retry-strategy.md).
