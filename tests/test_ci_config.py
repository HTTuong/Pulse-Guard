"""The CI workflow against the project it runs (d260).

A workflow cannot be run here, and the first run on GitHub is a slow way to learn that a command
has a typo or that the database is not the one the project is built for. These tests read the
file and check what it must agree on with the rest of the repository.
"""

import re
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.meta

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def workflow() -> dict[Any, Any]:
    loaded = yaml.safe_load(WORKFLOW.read_text())
    assert isinstance(loaded, dict)
    return loaded


def triggers() -> dict[str, Any]:
    # YAML 1.1 reads the key `on` as the boolean True.
    loaded = workflow()
    found = loaded.get("on", loaded.get(True))
    assert isinstance(found, dict)
    return found


def jobs() -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = workflow()["jobs"]
    return found


def commands(job: str) -> list[str]:
    return [step["run"] for step in jobs()[job]["steps"] if "run" in step]


def python_versions(job: str) -> list[str]:
    matrix = jobs()[job].get("strategy", {}).get("matrix", {}).get("python")
    if matrix is not None:
        return [str(v) for v in matrix]
    setups = [
        s for s in jobs()[job]["steps"] if s.get("uses", "").startswith("actions/setup-python")
    ]
    return [str(setups[0]["with"]["python-version"])]


def project_floor() -> str:
    needs = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["requires-python"]
    match = re.fullmatch(r">=\s*(3\.\d+)", needs)
    assert match, needs
    return match.group(1)


def test_the_workflow_has_its_jobs_and_runs_on_push_pull_request_night_and_request() -> None:
    assert set(jobs()) == {
        "lint",
        "unit",
        "api",
        "protocol",
        "web",
        "system",
        "web-real",
        "quality",
    }
    found = triggers()
    assert found["push"]["branches"] == ["main"]
    assert {"pull_request", "schedule", "workflow_dispatch"} <= set(found)
    assert re.fullmatch(r"\d+ \d+ \* \* \*", found["schedule"][0]["cron"])  # once a day


def test_the_lint_job_runs_the_checks_the_readme_tells_a_developer_to_run() -> None:
    readme = (ROOT / "README.md").read_text()
    for command in ("ruff check .", "ruff format --check .", "mypy"):
        assert command in commands("lint")
        assert command in readme


def test_every_job_installs_the_project_with_its_dev_extras() -> None:
    for name in jobs():
        if name == "web":  # the page's own checks need Node, not Python (docs/ui-testing.md)
            assert "npm ci" in commands(name)
            continue
        if name == "quality":  # qa/ uses only the standard library (tests/qa), nothing to install
            assert not any("pip install" in c for c in commands(name))
            continue
        assert 'pip install -e ".[dev]"' in commands(name), name


def test_the_python_versions_start_at_the_one_the_project_needs_and_the_checks_use_it() -> None:
    floor = project_floor()
    for job in ("unit", "api"):
        assert python_versions(job)[0] == floor and len(python_versions(job)) == 2, job
    for job in ("lint", "protocol", "system"):
        assert python_versions(job) == [floor], job
    assert floor in (ROOT / "pyproject.toml").read_text()  # target-version and mypy agree below
    assert f"py{floor.replace('.', '')}" in (ROOT / "pyproject.toml").read_text()


@pytest.mark.parametrize("job", ["api", "protocol", "system", "web-real"])
def test_the_database_is_the_one_of_docker_compose_and_the_url_points_at_it(job: str) -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    service = jobs()[job]["services"]["postgres"]
    assert service["image"] == compose["services"]["db"]["image"]
    assert service["ports"] == ["5432:5432"]
    url = jobs()[job]["env"]["PULSEGUARD_TEST_ADMIN_URL"]
    password = service["env"]["POSTGRES_PASSWORD"]
    # A user that may create databases: the tests make and drop one each.
    assert url == f"postgresql+psycopg://postgres:{password}@127.0.0.1:5432/postgres"
    assert "pg_isready" in service["options"]  # the tests do not start before the server is up


def test_the_system_tests_run_only_at_night_or_when_asked_and_no_other_job_starts_them() -> None:
    condition = jobs()["system"]["if"]
    assert "schedule" in condition and "workflow_dispatch" in condition
    assert "push" not in condition and "pull_request" not in condition
    assert jobs()["system"]["env"]["PULSEGUARD_SYSTEM_TESTS"] == "1"
    system_commands = commands("system")
    pytest_at = next(
        n for n, c in enumerate(system_commands) if c.startswith("pytest tests/system -q")
    )
    assert system_commands[pytest_at + 1].startswith(
        "python -m qa classify"
    )  # what kind of failure
    assert "robot -A acceptance/robot.args acceptance/suites" in system_commands
    night = jobs()["web-real"]["if"]  # the slow browser run goes with the night job
    assert "schedule" in night and "workflow_dispatch" in night
    assert "push" not in night and "pull_request" not in night
    assert commands("web-real")[-1] == "npm run test:e2e:real"
    assert "e2e:real" not in " ".join(commands("web"))  # a push does not wait for it
    assert commands("web")[-1] == "npm run test:e2e:mocked"
    for job in ("unit", "api", "protocol"):
        assert "PULSEGUARD_SYSTEM_TESTS" not in jobs()[job].get("env", {}), job
        assert "robot" not in " ".join(commands(job)), job


def needs(job: str) -> list[str]:
    found = jobs()[job].get("needs", [])
    return [found] if isinstance(found, str) else list(found)


def test_the_stages_wait_for_each_other_cheapest_first_and_a_red_stage_stops_the_rest() -> None:
    assert needs("lint") == []
    assert needs("unit") == ["lint"] and needs("web") == ["lint"]
    assert needs("api") == ["unit"]
    assert needs("protocol") == ["api"]
    assert needs("system") == ["protocol"]
    assert sorted(needs("web-real")) == ["system", "web"]
    # a red system stage must not hide the browser run, but a red mocked browser suite must
    condition = jobs()["web-real"]["if"]
    assert "!cancelled()" in condition and "needs.web.result == 'success'" in condition
    assert "needs.system" not in condition


def stage_selection(job: str) -> list[str]:
    command = next(c for c in commands(job) if c.startswith("pytest"))
    return [a for a in shlex.split(command)[1:] if a != "-q"]  # one -q lists the tests, two do not


def collected(arguments: list[str]) -> set[str]:
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
         "--junitxml=", *[a for a in arguments if not a.startswith("--junitxml")]],
        capture_output=True, text=True, cwd=ROOT, check=False,
    )  # fmt: skip
    return {line for line in done.stdout.splitlines() if "::" in line}


def test_the_three_test_stages_and_the_system_stage_run_every_test_exactly_once() -> None:
    """A test that belongs to no stage would never run in CI; one in two would run twice. The
    stages are chosen by marker and path, so this collects each of them and compares with all."""
    everything = collected([])
    unit, api, protocol = (collected(stage_selection(job)) for job in ("unit", "api", "protocol"))
    system = collected(["tests/system"])
    assert unit and api and protocol and system
    assert not (unit & api) and not (unit & protocol) and not (api & protocol)
    assert not (system & (unit | api | protocol))
    assert unit | api | protocol | system == everything


def test_every_action_is_pinned_to_a_version() -> None:
    used = [step["uses"] for job in jobs().values() for step in job["steps"] if "uses" in step]
    assert used
    for action in used:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@(v\d+(\.\d+){0,2}|[0-9a-f]{40})", action), action


def test_the_workflow_can_only_read_the_repository_and_no_job_asks_for_more() -> None:
    assert workflow()["permissions"] == {"contents": "read"}
    assert all("permissions" not in job for job in jobs().values())


def test_every_job_has_a_time_limit_so_a_hung_test_cannot_run_for_six_hours() -> None:
    for name, job in jobs().items():
        assert 1 <= job["timeout-minutes"] <= 45, name


def test_a_new_push_to_the_same_branch_cancels_the_run_before_it() -> None:
    assert workflow()["concurrency"]["cancel-in-progress"] is True
    assert "github.ref" in workflow()["concurrency"]["group"]


@pytest.mark.parametrize("job", ["unit", "api", "protocol", "system"])
def test_a_job_that_runs_tests_keeps_the_junit_report_even_when_a_test_fails(job: str) -> None:
    """Each stage writes its own report (`--junitxml=reports/junit-<stage>.xml`, which wins over the
    default of pyproject.toml) and uploads it after the tests, also after a failure, because a
    report of a red run is the one somebody opens."""
    options = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"][
        "pytest"
    ]["ini_options"]
    assert "--junitxml=reports/junit.xml" in options["addopts"]
    # xunit2 drops the properties (and warns on every test); xunit1 keeps them
    assert options["junit_family"] == "xunit1"
    path = f"reports/junit-{job}.xml"
    pytest_steps = [c for c in commands(job) if c.startswith("pytest")]
    assert pytest_steps and all(f"--junitxml={path}" in c for c in pytest_steps)
    uploads = [
        s
        for s in jobs()[job]["steps"]
        if s.get("uses", "").startswith("actions/upload-") and s["with"]["path"] == path
    ]
    assert len(uploads) == 1
    upload = uploads[0]
    assert upload["if"] == "always()"
    assert upload["with"]["if-no-files-found"] == "error"
    assert upload["with"]["name"].startswith(f"junit-{job}")  # a matrix adds its version
    steps = jobs()[job]["steps"]
    assert steps.index(upload) > max(i for i, s in enumerate(steps) if "pytest" in s.get("run", ""))


def test_the_report_names_of_the_matrix_jobs_differ_so_that_no_upload_overwrites_another() -> None:
    for job in ("unit", "api"):
        (upload,) = [
            s for s in jobs()[job]["steps"] if s.get("uses", "").startswith("actions/upload-")
        ]
        assert "${{ matrix.python }}" in upload["with"]["name"], job


def test_the_acceptance_suites_run_in_the_system_job_with_ci_settings_and_keep_the_report() -> None:
    steps = jobs()["system"]["steps"]
    step = next(s for s in steps if s.get("run", "").startswith("robot "))
    assert step["env"] == {"PULSEGUARD_ENV": "ci"}  # acceptance/variables/ci.py, not local.py
    assert "--pythonpath ." in (ROOT / "acceptance" / "robot.args").read_text(encoding="utf-8")
    upload = jobs()["system"]["steps"][-1]
    assert upload["uses"].startswith("actions/upload-artifact@")
    # The report and the rerun of the failed tests (qa/flaky.py) travel together.
    assert upload["if"] == "always()"
    assert upload["with"]["path"].split() == ["reports/robot", "reports/robot-rerun"]
    assert upload["with"]["if-no-files-found"] == "error"


def test_the_system_job_installs_a_pinned_toxiproxy_and_checks_its_hash_before_using_it() -> None:
    steps = jobs()["system"]["steps"]
    install = next(s for s in steps if "toxiproxy" in s.get("name", "").lower())
    script = install["run"]
    version = re.search(r"/download/(v\d+\.\d+\.\d+)/toxiproxy-server-linux-amd64", script)
    assert version, "the download must name a version, never `latest`"
    digest = re.search(r"([0-9a-f]{64})\s+toxiproxy-server", script)
    assert digest, "the binary must be checked against a sha256"
    assert script.index("sha256sum --check") < script.index("chmod +x")  # check, then allow to run
    assert (
        "PULSEGUARD_TOXIPROXY=$PWD/toxiproxy-server" in script
    )  # what tests/system/toxiproxy.py reads
    ci = (ROOT / "docs" / "ci.md").read_text("utf-8")
    assert version.group(1) in ci and digest.group(1) in ci  # the document says what the file does
    assert steps.index(install) < max(
        i for i, s in enumerate(steps) if "pytest" in s.get("run", "")
    )
    for job in ("unit", "api", "protocol"):
        assert "toxiproxy" not in " ".join(commands(job)).lower()  # a push does not need it


def test_debugging_guide_matches_workflow() -> None:
    """The commands in docs/ci-debugging.md are the ones the workflow runs."""
    guide = (ROOT / "docs" / "ci-debugging.md").read_text()
    quoted = re.findall(r"^((?:pytest|robot) [^#\n]*?)\s*(?:#.*)?$", guide, re.MULTILINE)
    assert len(quoted) == 5
    runs = [run for job in jobs() for run in commands(job)]
    for command in quoted:
        assert any(run.startswith(command.strip()) for run in runs), command


def test_a_failed_acceptance_test_is_run_again_only_when_robot_itself_failed() -> None:
    steps = jobs()["system"]["steps"]
    robot = next(s for s in steps if s.get("run", "").startswith("robot -A"))
    assert robot["id"] == "robot"
    again = next(s for s in steps if "--rerunfailed" in s.get("run", ""))
    # Not after a red pytest step: then Robot never ran and there is no output.xml to rerun.
    assert again["if"] == "failure() && steps.robot.conclusion == 'failure'"
    assert "reports/robot/output.xml" in again["run"]
    assert "python -m qa judge reports/robot/output.xml reports/robot-rerun/rerun.xml" in re.sub(
        r"\\\n\s*", "", again["run"]
    )


def test_the_night_run_is_recorded_and_drawn_after_the_stages_even_when_one_is_red() -> None:
    quality = jobs()["quality"]
    assert sorted(needs("quality")) == ["api", "protocol", "system", "unit"]
    condition = quality["if"]
    assert "!cancelled()" in condition  # a red night must reach the history
    assert "schedule" in condition and "workflow_dispatch" in condition
    assert "push" not in condition and "pull_request" not in condition  # only comparable runs
    steps = quality["steps"]
    cache = next(s for s in steps if s.get("uses", "").startswith("actions/cache@"))
    assert cache["with"]["path"] == "reports/qa/history.jsonl"
    assert cache["with"]["restore-keys"] == "qa-history-"  # the newest history comes back
    assert cache["with"]["key"].startswith("qa-history-") and "run_id" in cache["with"]["key"]
    record = next(s for s in steps if "qa record" in s.get("run", ""))["run"]
    assert "qa dashboard" in record and "output.xml" in record and "junit-*.xml" in record
    assert quality["env"]["EVENT"] == "${{ github.event_name }}"  # never pasted into the script
    assert "${{" not in record  # values reach the script as environment variables
    matrix = next(s for s in steps if "tests.rtm" in s.get("run", ""))["run"]
    assert "GITHUB_STEP_SUMMARY" in matrix and "--csv reports/qa/rtm.csv" in matrix
    upload = steps[-1]
    assert upload["with"]["name"] == "quality-dashboard"
    assert "reports/qa/dashboard.html" in upload["with"]["path"]
    assert "reports/qa/rtm.csv" in upload["with"]["path"]
