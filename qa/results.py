"""One test result, read from pytest's JUnit XML or from Robot Framework's output.xml.

Both formats are turned into the same `Result`, so the rest of the tools do not care which tool
ran the test. Reading is by the standard library's XML parser from files that our own test runs
wrote; a file from anywhere else should not be given to it.
"""

import re
import xml.etree.ElementTree as ET  # noqa: S405 - our own reports, see the module text
from dataclasses import dataclass, field
from pathlib import Path

PASSED, FAILED, SKIPPED = "PASSED", "FAILED", "SKIPPED"
REQ_OR_RISK = re.compile(r"^(REQ|R)-[A-Z]+-\d\d$")


@dataclass(frozen=True)
class Result:
    test_id: str  # pytest: "tests/x.py::name" (as pytest takes it back); Robot: "Suite.Sub::name"
    source: str  # "pytest" or "robot"
    status: str  # PASSED, FAILED or SKIPPED (a pytest error counts as FAILED)
    duration: float  # seconds
    message: str = ""  # what the tool said about the failure, first lines
    kind: str = ""  # the exception type or failure type, when the tool says it
    rules: tuple[str, ...] = field(default_factory=tuple)  # REQ-/R- ids of the test
    attempt: int = 1  # 1 for the run itself, 2 and up for the reruns of this lesson (08/02)


def _text(element: ET.Element | None) -> str:
    return (element.text or "").strip() if element is not None else ""


def parse_junit(path: Path, attempt: int = 1) -> list[Result]:
    """Every testcase of a JUnit file as written by pytest (xunit1: classname, file, name)."""
    results = []
    for case in ET.parse(path).getroot().iter("testcase"):  # noqa: S314
        name = case.get("name", "")
        file = case.get("file") or case.get("classname", "").replace(".", "/") + ".py"
        failure = case.find("failure")
        error = case.find("error")
        problem = failure if failure is not None else error
        status = (
            FAILED
            if problem is not None
            else SKIPPED
            if case.find("skipped") is not None
            else PASSED
        )
        message = ""
        kind = ""
        if problem is not None:
            kind = problem.get("type", "")
            body = (problem.get("message") or "") + "\n" + (problem.text or "")
            message = "\n".join(line for line in body.splitlines() if line.strip())[:2000]
        rules: tuple[str, ...] = ()
        for prop in case.iter("property"):
            if prop.get("name") == "rules":
                rules = tuple(sorted(x for x in (prop.get("value") or "").split(",") if x))
        results.append(
            Result(
                f"{file}::{name}",
                "pytest",
                status,
                float(case.get("time", "0")),
                message,
                kind,
                rules,
                attempt,
            )  # fmt: skip
        )
    return results


def parse_robot(path: Path, attempt: int = 1) -> list[Result]:
    """Every test of a Robot output.xml (schema 5, Robot 7): its suite path, tags and status."""
    results: list[Result] = []

    def walk(suite: ET.Element, trail: list[str]) -> None:
        here = [*trail, suite.get("name", "")]
        for child in suite:
            if child.tag == "suite":
                walk(child, here)
            elif child.tag == "test":
                status = child.find("status")
                state = {"PASS": PASSED, "FAIL": FAILED, "SKIP": SKIPPED}.get(
                    status.get("status", "") if status is not None else "", FAILED
                )
                tags = [_text(t) for t in child.findall("tag")]
                results.append(
                    Result(
                        f"{'.'.join(here[1:])}::{child.get('name', '')}",
                        "robot",
                        state,
                        float(status.get("elapsed", "0")) if status is not None else 0.0,
                        _text(status) if state == FAILED else "",
                        "",
                        tuple(sorted(t for t in tags if REQ_OR_RISK.match(t))),
                        attempt,
                    )  # fmt: skip
                )

    root = ET.parse(path).getroot()  # noqa: S314
    top = root.find("suite")
    if top is not None:
        walk(top, [])
    return results


def parse(path: Path, attempt: int = 1) -> list[Result]:
    """JUnit or Robot, told apart by the root element."""
    root = ET.parse(path).getroot().tag  # noqa: S314
    if root == "robot":
        return parse_robot(path, attempt)
    return parse_junit(path, attempt)
