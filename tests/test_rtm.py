"""The requirement-by-layer matrix reads every place a test names a requirement, and says so when
the document, the PRD and the tests disagree (lesson 10/02)."""

import csv
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests import rtm
from tests.rtm import (
    Item,
    all_items,
    counts,
    robot_items,
    single_layer,
    uncovered,
    unknown_ids,
    web_items,
)
from tests.traceability import ROOT, requirements_in_prd

pytestmark = pytest.mark.meta

ROBOT = """\
*** Settings ***
Documentation     Not a test.
Force Tags        smoke    REQ-SES-01
Default Tags      REQ-DEV-01

*** Variables ***
${X}    REQ-ALM-01

*** Test Cases ***
Own tags win over the default ones
    [Tags]    REQ-ALM-01    REQ-ALM-02    slow
    Log    nothing

Tags that go on a second line
    [Tags]    REQ-CON-01
    ...    REQ-CON-02    not-a-requirement
    Log    nothing

Has no tags and gets the default
    Log    REQ-ALM-03 in a log message is not a tag

*** Keywords ***
A keyword
    [Tags]    REQ-ALM-04
    Log    nothing
"""


def test_robot_tags_follow_the_rules_of_robot_force_own_default_continuation_and_sections() -> None:
    found = {i.where.split("::")[1]: i.ids for i in robot_items(ROBOT, "s.robot")}
    assert found == {
        "Own tags win over the default ones": {"REQ-SES-01", "REQ-ALM-01", "REQ-ALM-02"},
        "Tags that go on a second line": {"REQ-SES-01", "REQ-CON-01", "REQ-CON-02"},
        "Has no tags and gets the default": {"REQ-SES-01", "REQ-DEV-01"},
    }
    assert {i.layer for i in robot_items(ROBOT, "s.robot")} == {"Robot"}


def test_the_robot_reader_agrees_with_robot_itself_on_every_test_and_every_tag() -> None:
    from robot.api import TestSuite

    mine = {
        i.where: i.ids
        for path in sorted((ROOT / "acceptance" / "suites").glob("*.robot"))
        for i in robot_items(path.read_text(encoding="utf-8"), path.name)
    }
    theirs = {}
    for path in sorted((ROOT / "acceptance" / "suites").glob("*.robot")):
        for test in TestSuite.from_file_system(path).all_tests:
            theirs[f"{path.name}::{test.name}"] = {
                t for t in map(str, test.tags) if re.fullmatch(r"REQ-[A-Z]+-\d\d", t)
            }
    assert mine == theirs
    assert len(theirs) >= 30


WEB = """\
import { test, expect } from "@playwright/test";

test.describe("values and silence (REQ-VIEW-01, REQ-VIEW-04)", () => {
  test("a plain title", async () => {});

  test.describe("inner (REQ-ACC-02)", () => {
    test("deep (REQ-ALM-01)", async () => {});
  });

  test("after the inner one", async () => {});
});

test("outside every describe", async () => {});

describe.skip("a vitest block (REQ-DEV-01)", () => {
  it("the 10 s rule", () => {});
  it.only('single quotes (REQ-DEV-02)', () => {});
});

test(`template (REQ-SES-01)`, async () => {});
test.describe.configure({ mode: "serial" });
test.beforeAll(async () => {});
"""


def test_a_web_test_has_the_ids_of_its_title_and_of_every_describe_around_it_and_no_others() -> (
    None
):
    found = {i.where.split("::", 1)[1]: i.ids for i in web_items(WEB, "w.spec.ts", "browser")}
    assert found == {
        "a plain title": {"REQ-VIEW-01", "REQ-VIEW-04"},
        "deep (REQ-ALM-01)": {"REQ-VIEW-01", "REQ-VIEW-04", "REQ-ACC-02", "REQ-ALM-01"},
        "after the inner one": {"REQ-VIEW-01", "REQ-VIEW-04"},  # not REQ-ACC-02: that block ended
        "outside every describe": set(),  # not the first describe's ids: that block ended
        "the 10 s rule": {"REQ-DEV-01"},
        "single quotes (REQ-DEV-02)": {"REQ-DEV-01", "REQ-DEV-02"},
        "template (REQ-SES-01)": {"REQ-SES-01"},
    }  # configure, beforeAll and the like are not tests


def test_the_web_files_of_the_project_give_the_tests_playwright_and_vitest_count() -> None:
    items = all_items()
    assert sum(i.layer == "vitest" for i in items) == 38  # `it(` in web/src/*.test.ts
    assert (
        sum(i.layer == "browser" for i in items) >= 25
    )  # loops write 3 more (docs/traceability.md)


def test_a_pytest_test_is_in_the_layer_of_the_ci_stage_that_runs_it() -> None:
    layer = rtm.pytest_layer
    assert layer("tests/system/test_stay.py::test_a", False) == "system"
    assert layer("tests/monitor/test_server.py::test_a", True) == "protocol"
    assert layer("tests/protocol/test_x.py::TestC::test_a", False) == "protocol"
    assert layer("tests/ingest/test_batches.py::test_a", True) == "api"
    assert layer("tests/alarms/test_engine.py::test_a", False) == "unit"
    assert layer("tests/test_traceability.py::test_a", False) == "unit"


def stage_nodes(args: list[str]) -> set[str]:
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
         "--junitxml=", *args],
        capture_output=True, text=True, cwd=ROOT, check=False,
    )  # fmt: skip
    return {re.sub(r"\[.*\]$", "", line) for line in done.stdout.splitlines() if "::" in line}


IGNORED = [
    "--ignore=tests/protocol",
    "--ignore=tests/monitor",
    "--ignore=tests/sensor",
    "--ignore=tests/simulator",
]


@pytest.mark.parametrize(
    ("layer", "args"),
    [
        ("unit", ["-m", "not db and not system", *IGNORED]),
        ("api", ["-m", "db and not system", *IGNORED]),
        (
            "protocol",
            [
                "-m",
                "not system",
                "tests/protocol",
                "tests/monitor",
                "tests/sensor",
                "tests/simulator",
            ],
        ),
    ],
)
def test_the_layers_hold_the_same_tests_as_the_ci_stages_that_run_them(
    layer: str, args: list[str]
) -> None:
    mine = {i.where for i in all_items() if i.layer == layer}
    assert mine == stage_nodes(args)


def item(layer: str, *ids: str, where: str = "x") -> Item:
    return Item(layer, where, set(ids))


def test_the_matrix_counts_per_requirement_and_layer_with_a_row_for_every_requirement() -> None:
    table = counts(
        [
            item("unit", "REQ-SES-01"),
            item("unit", "REQ-SES-01", "REQ-SES-02"),
            item("Robot", "REQ-SES-01"),
            item("browser", "REQ-NOT-99"),  # not a requirement of the PRD: no row for it
            item("api"),
        ]
    )
    assert set(table) == set(requirements_in_prd())
    assert table["REQ-SES-01"]["unit"] == 2 and table["REQ-SES-01"]["Robot"] == 1
    assert table["REQ-SES-02"]["unit"] == 1 and sum(table["REQ-SES-03"].values()) == 0


def test_a_requirement_with_no_test_and_a_requirement_with_one_layer_are_told_apart() -> None:
    table = counts(
        [item("unit", "REQ-SES-01"), item("unit", "REQ-SES-02"), item("api", "REQ-SES-02")]
    )
    assert "REQ-SES-03" in uncovered(table) and "REQ-SES-01" not in uncovered(table)
    assert single_layer(table)["REQ-SES-01"] == "unit"
    assert "REQ-SES-02" not in single_layer(table)  # two layers
    assert "REQ-SES-03" not in single_layer(table)  # none


def test_an_id_that_the_prd_does_not_have_is_reported_with_the_test_that_names_it() -> None:
    found = unknown_ids([item("Robot", "REQ-SES-01", "REQ-SES-99", where="a.robot::t")])
    assert found == {"REQ-SES-99": ["a.robot::t"]}


def test_no_test_names_a_requirement_that_is_not_in_the_prd() -> None:
    assert unknown_ids(all_items()) == {}


def test_a_requirement_with_no_test_in_any_layer_has_a_reason_and_the_list_only_shrinks() -> None:
    table = counts(all_items())
    assert sorted(uncovered(table)) == sorted(rtm.NO_TEST_REASON)
    assert set(rtm.NO_TEST_REASON) <= set(requirements_in_prd())


def test_the_ten_second_rule_is_covered_by_the_web_tests_though_no_pytest_test_has_it() -> None:
    row = counts(all_items())["REQ-VIEW-04"]
    assert row["vitest"] >= 1 and row["browser"] >= 1
    assert row["unit"] == row["api"] == row["protocol"] == row["system"] == 0


def test_the_matrix_in_the_traceability_document_is_the_one_the_tests_give() -> None:
    assert rtm.rtm_in_doc() == rtm.render(all_items()), "run `python -m tests.rtm --write`"


def test_the_matrix_says_none_for_an_uncovered_requirement_and_lists_the_single_layer_ones() -> (
    None
):
    text = rtm.render([item("unit", "REQ-SES-01")])
    assert re.search(r"\| REQ-SES-02 \| Must \| · \| · \|.*\*\*none\*\* \|", text)
    assert "- REQ-SES-01: only unit" in text
    assert "- REQ-ALM-06: not built" in text
    assert "REQ-SES-03: **no reason written**" in text


def test_a_test_that_names_no_requirement_does_not_change_the_document() -> None:
    named = [item("unit", "REQ-SES-01")]
    assert rtm.render(named) == rtm.render([*named, item("unit"), item("vitest")])
    assert "| **Tests that name a requirement** | | 1 | 0 |" in rtm.render(named)


def test_the_csv_has_one_row_per_requirement_with_a_count_per_layer(tmp_path: Path) -> None:
    out = tmp_path / "sub" / "rtm.csv"
    rtm.write_csv(out, [item("unit", "REQ-SES-01"), item("Robot", "REQ-SES-01")])
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert len(rows) == len(requirements_in_prd())
    first = rows[0]
    assert first["requirement"] == "REQ-SES-01" and first["unit"] == "1" and first["Robot"] == "1"
    assert first["layers"] == "2" and first["api"] == "0"
