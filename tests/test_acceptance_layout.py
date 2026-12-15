"""The acceptance suites are well formed (lesson 16/01, ADR-003).

They run at night, so a typo in a keyword would be found a day later. These checks run on every
push and need no process: a dry run of Robot resolves every keyword, and the rest reads the files.
"""

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest
from robot.api import TestSuite as RobotSuite  # not `TestSuite`: pytest would collect it

ROOT = Path(__file__).resolve().parents[1]
ACCEPTANCE = ROOT / "acceptance"
SUITES = sorted((ACCEPTANCE / "suites").glob("*.robot"))
REQUIREMENT = re.compile(r"^REQ-[A-Z]+-\d\d$")

pytestmark = pytest.mark.meta


def requirements_in_prd() -> set[str]:
    return set(re.findall(r"\*\*(REQ-[A-Z]+-\d\d)", (ROOT / "docs" / "prd.md").read_text("utf-8")))


def variables_of(name: str) -> dict[str, object]:
    spec = importlib.util.spec_from_file_location(
        f"variables_{name}", ACCEPTANCE / f"variables/{name}.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    import os

    saved = os.environ.get("PULSEGUARD_TEST_ADMIN_URL")
    os.environ["PULSEGUARD_TEST_ADMIN_URL"] = saved or "postgresql+psycopg://x:y@127.0.0.1/z"
    try:
        spec.loader.exec_module(module)
    finally:
        if saved is None:
            del os.environ["PULSEGUARD_TEST_ADMIN_URL"]
    return {k: v for k, v in vars(module).items() if k.isupper()}


def test_there_is_a_suite_and_the_folders_of_the_structure_exist() -> None:
    assert SUITES, "no .robot file in acceptance/suites"
    for folder in ("resources", "libraries", "variables", "suites"):
        assert (ACCEPTANCE / folder).is_dir(), folder
    assert (ACCEPTANCE / "resources" / "common.resource").is_file()
    assert (ACCEPTANCE / "robot.args").is_file() and (ACCEPTANCE / "README.md").is_file()


def test_the_suites_are_numbered_so_they_read_in_the_order_they_depend_on_each_other() -> None:
    numbers = [int(path.name.split("_")[0]) for path in SUITES]
    assert numbers == sorted(set(numbers)), [p.name for p in SUITES]


def test_every_suite_uses_the_shared_resource_and_sets_up_and_tears_down_the_system() -> None:
    for path in SUITES:
        suite = RobotSuite.from_file_system(path)
        assert [i.name for i in suite.resource.imports] == ["../resources/common.resource"], path
        assert suite.setup.name == "Start The System For This Suite", path
        assert suite.teardown.name == "Stop The System", path


def test_every_test_case_says_what_it_shows_and_names_a_requirement_that_exists() -> None:
    known = requirements_in_prd()
    for path in SUITES:
        for case in RobotSuite.from_file_system(path).tests:
            where = f"{path.name}: {case.name}"
            assert case.doc.strip(), f"{where}: no [Documentation]"
            own = {str(t) for t in case.tags}
            requirements = {t for t in own if t.startswith("REQ-")}
            assert requirements or "meta" in own, f"{where}: no requirement tag and not 'meta'"
            assert requirements <= known, f"{where}: {sorted(requirements - known)} not in prd.md"
            assert all(REQUIREMENT.match(t) for t in requirements), where


def test_no_suite_waits_with_a_fixed_sleep() -> None:
    for path in [*SUITES, *(ACCEPTANCE / "resources").glob("*.resource")]:
        for number, line in enumerate(path.read_text("utf-8").splitlines(), 1):
            assert not re.match(r"^\s+(BuiltIn\.)?Sleep(\s|$)", line, re.I), f"{path.name}:{number}"


def test_the_two_environments_define_the_same_settings_of_the_same_kind() -> None:
    local, ci = variables_of("local"), variables_of("ci")
    assert local.keys() == ci.keys() and local, (sorted(local), sorted(ci))
    assert {k: type(v) for k, v in local.items()} == {k: type(v) for k, v in ci.items()}
    waits = [k for k in local if k.endswith("_TIMEOUT")]
    assert waits and all(ci[k] >= local[k] for k in waits), "CI is not allowed less time"  # type: ignore[operator]


def test_a_dry_run_resolves_every_keyword_of_every_suite_without_starting_anything() -> None:
    done = subprocess.run(  # noqa: S603 - our own command line
        [sys.executable, "-m", "robot", "-A", "acceptance/robot.args", "--dryrun",
         "--outputdir", str(ROOT / "reports" / "robot-dryrun"), "acceptance/suites"],
        cwd=ROOT, capture_output=True, text=True, timeout=120, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-1000:]


def test_the_adr_names_its_status_the_options_and_the_decision() -> None:
    text = (ROOT / "docs" / "adr" / "ADR-003-pytest-and-robot-framework.md").read_text("utf-8")
    assert "Status: Accepted." in text
    for heading in ("## Context", "## Options", "## Decision", "## Consequences"):
        assert heading in text, heading
    assert "pytest" in text and "Robot Framework" in text
