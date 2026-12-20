# The whole system in Docker Compose

Lesson 36/01. One command starts the database, the backend, the dashboard, a demo ward with two beds (two patient monitors, four sensors) and, on request, the tests.

```bash
./scripts/demo.sh          # build, start, seed; prints the address and the password
./scripts/demo.sh test     # pytest -q in a container
./scripts/demo.sh down     # stop and delete the data
```

## 1. The services

| Service | Profile | What it is | Waits for |
|---|---|---|---|
| `db` | none | PostgreSQL 17, port 5434 on the host | nothing |
| `backend` | none | the API, applies the migrations at start, port 8000 | `db` healthy |
| `web` | none | the dashboard: Vite build served by nginx, which also forwards `/api/` to the backend, port 8080 | `backend` healthy |
| `seed` | `demo` | runs once: unit W1, three users, two beds with fake patients and devices (`python -m pulseguard.demo`) | `backend` healthy |
| `monitor-1`, `monitor-2` | `demo` | the patient monitors SN-PM-0001 and SN-PM-0002; each reads its credential from `/demo` | `seed` finished with exit 0 |
| `sensor-po-1`, `sensor-re-1`, `sensor-po-2`, `sensor-re-2` | `demo` | the simulator, one run of 300 s after another | its monitor healthy |
| `tests` | `test` | `pytest -q`, the same command as the CI job | `db` healthy |

Without a profile, `docker compose up` starts the first three and `docker compose up -d db` only the database, as before (Project 2 needs that; so the secret stays `${...:-}` and not `:?`).

```
db ──healthy──> backend ──healthy──> web
                   └──healthy──> seed ──exit 0──> monitor-1 ──healthy──> sensor-po-1, sensor-re-1
                                              └─> monitor-2 ──healthy──> sensor-po-2, sensor-re-2
```

The demo: bed 1 has SpO2 falling to 88 within the first minute of each 5-minute run, bed 2 has a pulse rising to 140; the respiration sensors are normal. The runs start again, so the alarms come back, and the sensor keeps its `seq` in `/demo` (`--state`), so a restart goes on where it was (P-14).

## 2. Choices, and what each one prevents

- **One image for Python.** The backend, the seed, the monitors and the sensors are the same image with a different command. One build, and the monitor and the simulator are always the version of the backend next to them.
- **Credentials in a volume, read inside the shell.** The API shows a monitor's credential once, when the device is registered. `seed` writes it to `/demo/<serial>.credential` (mode 600) and the monitor does `PULSEGUARD_MONITOR_CREDENTIAL=$(cat ...) exec python -m ...`. It is in no command line shown by `ps` or `docker inspect`, and not in the compose file (`$$` is a `$` for the shell in the container).
- **Everything is published on `127.0.0.1`.** The old file published the backend and the database on every interface. The monitors' port 7600 is not published at all: only the sensors in the compose network reach it.
- **Random secrets in `.env`.** `demo.sh` makes the database password, the JWT secret and the demo password the first time, with `chmod 600`, and never overwrites a value that is there. `.env` is not committed.
- **`target: app`.** The Dockerfile has a second stage, `test`. A plain `docker build .` builds the last stage, which would be the test image; every service of the app says `target: app`.
- **The image's healthcheck asks port 8000.** The seed and the sensors do not have one, so they would show as `unhealthy`; they have `healthcheck: disable`. The monitors have their own (a connection to 7600). A check is a connection the monitor logs, so it runs every 15 s, quickly at the start.
- **`seed` is safe to run again, and refuses when it cannot be.** A second run leaves existing beds alone. If a monitor exists but its credential file does not (the database volume stayed, the demo volume went), it stops and says `docker compose down -v`: a credential cannot be shown again.
- **The test runner makes databases in the `db` service.** The tests create and drop one each; the user `pulseguard` is the owner of the cluster, so it may.

## 3. What was run, and what was not

Be exact about this: **the sandbox of this lesson could start a Docker daemon but could not pull any image** (Docker Hub is not reachable from it). So `docker compose up` was never run, and no image was built.

Run, and the result:

| What | Result |
|---|---|
| `docker compose config -q`, with and without profiles, with no `.env` | accepted |
| `pulseguard.demo` against a real backend and a real PostgreSQL 16: first run, second run, wrong password | first run made a unit with 12 beds, 3 users, 2 patients, 6 devices; second left all as it was; wrong password stopped with a message |
| the `monitor` and `simulator` command lines of the compose file, started by hand against that backend | 40 readings STORED, 0 refused, the overview showed the patient with PR 70 and SpO2 97 |
| `scripts/demo.sh` with a stand-in `docker` | `.env` made with 600 and the three secrets; a blank value is filled; a second run changes nothing; a wrong argument returns 2 |
| `tests/test_compose_config.py` (14) and `tests/test_demo.py` (3) | pass. 15 changes to the compose file, the Dockerfile, nginx and the script were tried one at a time (a secret with `:?`, a port on all interfaces, `service_started` instead of `service_completed_successfully`, a wrong serial, a missing `--state`, a literal credential, `target` of the tests, a wrong proxy host, a script that is not executable, ...) and each fails a test. 3 changes to `demo.py` fail `test_demo.py` |

Not run, so not known:

- the build of either Dockerfile (`pip install .[dev]` in the test stage, `npm ci` and `npm run build` in `web/`, the nginx image);
- the start order with real healthchecks (`start_interval` needs Docker Engine 25 or newer);
- `pytest -q` inside the `test` image. The suite reads `.github/`, `docs/`, `README.md` and `docker-compose.yml`, which `COPY . .` brings, but a test that needs something else on the machine (a browser, `tcpdump`, root) skips or fails there, and nobody has seen which;
- nginx forwarding to the backend, and the dashboard in a browser through port 8080.

The first run on a machine with Docker is the real test. If one thing breaks, it is most likely one of the four above.

## 4. Traps found while writing it

1. The default target of a multi-stage Dockerfile is the last stage (see `target: app`).
2. The credential of a monitor is shown once, so a partly failed seed cannot be repeated; `seed` creates the patient and the session first, then the devices, so that the usual failure (a rejected record number: it must match `TEST-` and digits) happens before anything that cannot be redone.
3. A volume takes its owner from the directory in the image (`mkdir /demo && chown app`); without it the monitor, which runs as user 10001, cannot write its buffer.
