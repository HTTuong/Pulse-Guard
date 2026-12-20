"""docker-compose.yml against the project it starts (lesson 36/01).

Docker cannot pull images in every place these tests run (the sandbox of lesson 36 could not), so
a compose file is checked the way the CI workflow is (tests/test_ci_config.py): the file is read
and what it must agree on with the rest of the repository is compared. The first real
`docker compose up` is a slow way to learn that a service name has a typo.
"""

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from pulseguard.demo import BEDS

pytestmark = pytest.mark.meta

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "docker-compose.yml"


def compose() -> dict[str, Any]:
    loaded = yaml.safe_load(COMPOSE.read_text())
    assert isinstance(loaded, dict)
    return loaded


def services() -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = compose()["services"]
    return found


def command_of(name: str) -> str:
    command = services()[name]["command"]
    return command[-1] if command[0] == "sh" else " ".join(command)


def demo_services() -> dict[str, dict[str, Any]]:
    return {n: s for n, s in services().items() if s.get("profiles") == ["demo"]}


def dependencies(name: str) -> dict[str, str]:
    needs = services()[name].get("depends_on", {})
    return {target: spec["condition"] for target, spec in needs.items()}


def test_without_a_profile_only_the_database_the_backend_and_the_dashboard_start() -> None:
    plain = {n for n, s in services().items() if "profiles" not in s}
    assert plain == {"db", "backend", "web"}
    assert dependencies("db") == {}  # `docker compose up -d db` for Project 2 needs nothing else


def test_the_demo_and_the_tests_are_in_their_own_profiles() -> None:
    assert services()["tests"]["profiles"] == ["test"]
    assert set(demo_services()) == {
        "seed", "monitor-1", "monitor-2",
        "sensor-po-1", "sensor-re-1", "sensor-po-2", "sensor-re-2",
    }  # fmt: skip


def test_the_secret_may_be_empty_so_that_only_the_database_can_start_without_it() -> None:
    text = COMPOSE.read_text()
    assert "PULSEGUARD_JWT_SECRET: ${PULSEGUARD_JWT_SECRET:-}" in text
    assert "${PULSEGUARD_JWT_SECRET:?" not in text


def test_every_dependency_exists_and_the_order_is_database_backend_seed_monitor_sensor() -> None:
    names = set(services())
    for name in services():
        assert set(dependencies(name)) <= names, name
    assert dependencies("backend") == {"db": "service_healthy"}
    assert dependencies("web") == {"backend": "service_healthy"}
    assert dependencies("seed") == {"backend": "service_healthy"}
    assert dependencies("tests") == {"db": "service_healthy"}
    for monitor in ("monitor-1", "monitor-2"):
        assert dependencies(monitor) == {"seed": "service_completed_successfully"}
    for sensor, monitor in (
        ("sensor-po-1", "monitor-1"), ("sensor-re-1", "monitor-1"),
        ("sensor-po-2", "monitor-2"), ("sensor-re-2", "monitor-2"),
    ):  # fmt: skip
        assert dependencies(sensor) == {monitor: "service_healthy"}, sensor


def test_what_a_service_waits_for_has_a_healthcheck_and_the_others_do_not_show_the_wrong_one() -> (
    None
):
    dockerfile = (ROOT / "Dockerfile").read_text()
    # the backend's check is in the image: a request to its health endpoint
    assert re.search(r"^HEALTHCHECK .*\n.*/api/v1/health", dockerfile, re.M)
    for name in services():
        for target, condition in dependencies(name).items():
            if condition == "service_healthy":
                own = "healthcheck" in services()[target]
                assert own or target == "backend", f"{name} waits for {target}"
    # every other service of the app image has no port 8000, so the image's check would be wrong
    for name in ("seed", *(n for n in demo_services() if n.startswith("sensor"))):
        assert services()[name]["healthcheck"] == {"disable": True}, name
    for name in ("monitor-1", "monitor-2"):
        assert "7600" in " ".join(services()[name]["healthcheck"]["test"]), name
    assert services()["seed"]["restart"] == "no"  # it ends; a restart would run it again


def test_nothing_is_published_beyond_this_machine() -> None:
    for name, service in services().items():
        for port in service.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), f"{name}: {port}"


def test_the_ports_are_the_ones_the_readme_and_the_proxy_use() -> None:
    assert services()["backend"]["ports"] == ["127.0.0.1:8000:8000"]
    assert services()["web"]["ports"] == ["127.0.0.1:8080:80"]
    assert services()["db"]["ports"] == ["127.0.0.1:5434:5432"]  # next to Project 2 on 5433
    nginx = (ROOT / "web" / "nginx.conf").read_text()
    assert "proxy_pass http://backend:8000;" in nginx
    assert "try_files $uri /index.html;" in nginx  # a reload on any page of the app


def test_the_demo_beds_of_the_code_are_the_ones_the_compose_file_starts() -> None:
    seeded = {bed.monitor: bed for bed in BEDS}
    assert set(seeded) == {"SN-PM-0001", "SN-PM-0002"}
    for service, serial in (("monitor-1", "SN-PM-0001"), ("monitor-2", "SN-PM-0002")):
        command = command_of(service)
        assert f"--serial {serial} " in command
        assert f"/demo/{serial}.credential" in command  # where `seed` writes it
        assert f"--buffer /demo/{serial}.sqlite3" in command
    started = {}
    for name in ("sensor-po-1", "sensor-re-1", "sensor-po-2", "sensor-re-2"):
        command = command_of(name)
        found = [re.search(rf"{flag} (\S+)", command) for flag in ("--device", "--device-type")]
        target = re.search(r"--connect (\S+):7600", command)
        assert found[0] and found[1] and target, name
        serial, kind = found[0].group(1), found[1].group(1)
        started[serial] = (kind, target.group(1))
        assert f"--state /demo/{serial}.seq.json" in command  # P-14 across restarts
    expected = {
        serial: (kind, f"monitor-{1 if bed.monitor.endswith('1') else 2}")
        for bed in BEDS
        for serial, kind in bed.sensors.items()
    }
    assert started == expected


def test_no_credential_is_in_the_file_only_the_place_to_read_it_from() -> None:
    text = COMPOSE.read_text()
    for monitor in ("monitor-1", "monitor-2"):
        command = command_of(monitor)
        # `$$` is a `$` for the shell inside the container, so the value is read there, not here
        assert "PULSEGUARD_MONITOR_CREDENTIAL=$$(cat /demo/" in command
        assert command.count("exec python -m pulseguard.monitor") == 1
    assert not re.search(r"PASSWORD: [^$\s]", text), "a literal password"
    assert "PULSEGUARD_DEMO_PASSWORD: ${PULSEGUARD_DEMO_PASSWORD:-}" in text
    commands = [command_of(n) for n, s in services().items() if "command" in s]
    assert commands and "PULSEGUARD_DEMO_PASSWORD" not in " ".join(commands)


def test_every_service_that_writes_to_demo_mounts_the_one_volume() -> None:
    assert "demo" in compose()["volumes"] and "pgdata" in compose()["volumes"]
    for name in demo_services():
        assert services()[name]["volumes"] == ["demo:/demo"], name
    # the volume gets its owner from this directory of the image
    assert "mkdir /demo && chown app /demo" in (ROOT / "Dockerfile").read_text()


def test_the_app_image_is_what_compose_builds_and_the_test_stage_is_apart() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text()
    stages = re.findall(r"^FROM .* AS (\w+)$", dockerfile, re.M)
    assert stages == ["app", "test"]  # a plain `docker build` makes the LAST one
    for name in ("backend", "seed", "monitor-1", "sensor-po-1"):
        assert services()[name]["build"]["target"] == "app", name
    assert services()["tests"]["build"]["target"] == "test"
    assert 'CMD ["pytest", "-q"]' in dockerfile  # the same command as the CI job


def test_the_test_runner_uses_the_database_of_the_db_service() -> None:
    url = services()["tests"]["environment"]["PULSEGUARD_TEST_ADMIN_URL"]
    # the tests make and drop a database each: the user of the db service may (it is the owner)
    assert (
        url == "postgresql+psycopg://pulseguard:${POSTGRES_PASSWORD:-pulseguard}@db:5432/postgres"
    )
    assert services()["db"]["environment"]["POSTGRES_USER"] == "pulseguard"


def test_the_demo_script_is_executable_and_the_readme_names_it() -> None:
    script = ROOT / "scripts" / "demo.sh"
    assert script.stat().st_mode & 0o111
    text = script.read_text()
    assert text.startswith("#!/usr/bin/env bash") and "set -euo pipefail" in text
    assert "docker compose --profile demo up --build -d" in text
    assert "docker compose --profile test run --rm --build tests" in text
    assert "down -v" in text  # the credentials are shown once; a new database needs new ones
    assert "./scripts/demo.sh" in (ROOT / "README.md").read_text()


@pytest.mark.skipif(shutil.which("docker") is None, reason="no docker CLI")
def test_docker_compose_itself_accepts_the_file_with_and_without_an_env_file() -> None:
    for profiles in ([], ["--profile", "demo", "--profile", "test"]):
        done = subprocess.run(  # noqa: S603
            ["docker", "compose", *profiles, "-f", str(COMPOSE), "config", "-q"],  # noqa: S607
            capture_output=True, text=True, cwd="/", env={"PATH": "/usr/bin:/bin"}, check=False,
        )  # fmt: skip
        if "unknown shorthand flag" in done.stderr or "not a docker command" in done.stderr:
            pytest.skip("docker without the compose plugin")
        assert done.returncode == 0, done.stderr
