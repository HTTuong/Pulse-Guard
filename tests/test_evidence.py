"""The logs of a failed Robot test are kept for whoever investigates it (13/02)."""

import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from robot.api import logger

from acceptance.libraries import Platform as platform
from tests.system import evidence

pytestmark = pytest.mark.meta


def test_an_event_is_one_json_line_with_a_time(tmp_path: Path) -> None:
    evidence.event(tmp_path, "link_cut", link="backend")
    evidence.event(tmp_path, "link_restored", link="backend")
    lines = [json.loads(x) for x in (tmp_path / evidence.EVENTS).read_text().splitlines()]
    assert [(x["event"], x["link"]) for x in lines] == [
        ("link_cut", "backend"),
        ("link_restored", "backend"),
    ]
    assert datetime.fromisoformat(lines[0]["ts"]).tzinfo is not None


def test_the_logs_are_copied_with_the_time_of_the_test(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    (work / "monitor.log").write_text("m\n")
    (work / "sensor.out").write_text("s\n")
    (work / "empty.log").write_text("")
    (work / "monitor.sqlite").write_text("data")
    start = datetime(2026, 1, 1, tzinfo=UTC)
    first = evidence.save(work, tmp_path / "out", "suite.test", start, start)
    second = evidence.save(work, tmp_path / "out", "suite.test", start, start)
    assert sorted(p.name for p in first.iterdir()) == ["meta.json", "monitor.log", "sensor.out"]
    assert second != first
    meta = json.loads((first / "meta.json").read_text())
    assert meta == {"test": "suite.test", "start": start.isoformat(), "end": start.isoformat()}


def listener(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str) -> Path:
    """Run the two Robot listener calls of one test, with the system's folder filled."""
    out = tmp_path / "out"
    monkeypatch.setattr(
        platform, "BuiltIn", lambda: SimpleNamespace(get_variable_value=lambda name: str(out))
    )
    library: Any = platform.Platform()
    library._workdir = tempfile.TemporaryDirectory(dir=tmp_path)
    (Path(library._workdir.name) / "monitor.log").write_text("m\n")
    library.start_test(None, None)
    library.end_test(None, SimpleNamespace(status=status, full_name="suite.test"))
    return out / "logs"


def test_a_failed_test_keeps_its_logs_and_a_passed_one_does_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not listener(tmp_path, monkeypatch, "PASS").exists()
    logs = listener(tmp_path, monkeypatch, "FAIL")
    assert (logs / "failure-1" / "monitor.log").read_text() == "m\n"


def test_a_problem_while_keeping_logs_only_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object) -> Path:
        raise OSError("disk full")

    warnings: list[str] = []
    monkeypatch.setattr(evidence, "save", broken)
    monkeypatch.setattr(logger, "warn", warnings.append)
    listener(tmp_path, monkeypatch, "FAIL")
    assert warnings == ["the logs of the failed test could not be kept: disk full"]
