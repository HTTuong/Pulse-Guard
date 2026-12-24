"""Failure analysis: what reaches the model, and which of its claims reach a person (13/02).

The input is a real failing run (tests/ai/data/failed_run/README.md). The answers are written
here: no test calls a model.
"""

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from ai import __main__ as cli
from ai import analysis, llm, review, store

pytestmark = pytest.mark.meta

RUN = Path(__file__).parent / "data" / "failed_run"
NAME = (
    "06 Network Faults.A cut link between the monitor and the backend is waited out "
    "with every reading kept"
)
STORED = "sensor-SN-PO-0001-1.out:1"
CUT = "events.log:5"


def the_failure() -> analysis.Failure:
    (failure,) = analysis.failures(RUN / "output.xml")
    return failure


def answer(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = json.loads((RUN / "answer.json").read_text(encoding="utf-8"))
    return base | changes


def cite(line_id: str, quote: str) -> dict[str, str]:
    return {"line_id": line_id, "quote": quote, "shows": "x"}


def record(failure: analysis.Failure | None = None, **changes: Any) -> review.Record:
    return analysis.to_record(
        analysis.Diagnosis.model_validate(answer(**changes)),
        failure or the_failure(),
        analysis.provenance("import", "m1", (None, None)),
    )


# ---- what is collected ------------------------------------------------------------------------


def test_the_failure_is_read_from_the_report_with_its_requirements() -> None:
    failure = the_failure()
    assert failure.test == NAME
    assert failure.requirements == ("REQ-CON-03", "REQ-NFR-03")
    assert failure.message == "Waited 40 s for 35 stored readings of PR for Anna, but found 19"
    assert failure.rules_category == "UNCLASSIFIED"  # the words alone do not say why


def test_report_application_device_and_network_lines_are_all_there() -> None:
    lines = {x.id: x for x in the_failure().lines}
    assert {x.source for x in lines.values()} == {"report", "app", "device", "network"}
    assert "failure message: Waited 40 s" in lines["report:1"].text
    assert '"STORED":70' in lines[STORED].text and lines[STORED].source == "device"
    assert "link_cut" in lines[CUT].text and lines[CUT].source == "network"
    assert '"readings": 32' in lines["monitor-SN-PM-0001.log:97"].text


def test_the_number_of_a_line_is_its_number_in_the_file() -> None:
    lines = {x.id: x for x in the_failure().lines}
    text = (RUN / "logs/failure-1/monitor-SN-PM-0001.log").read_text().splitlines()
    for number in (19, 60, 97):
        assert lines[f"monitor-SN-PM-0001.log:{number}"].text == text[number - 1]


def test_the_requirements_go_with_the_logs() -> None:
    prompt = analysis.user_prompt(the_failure())
    assert "buffers readings while the backend cannot be reached" in prompt
    assert f"[{CUT}] " in prompt


def test_the_chatter_of_toxiproxy_and_the_successful_requests_are_left_out() -> None:
    failure = the_failure()
    assert not any(
        '"level":"debug"' in x.text or '"level":"trace"' in x.text for x in failure.lines
    )
    assert not any(x.file == "backend.out" for x in failure.lines)
    assert any(note.startswith("backend.out has no times") for note in failure.left_out)


def write_log(folder: Path, name: str, lines: list[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


NOON = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def entry(seconds: float, event: str, **fields: Any) -> str:
    stamp = (NOON + timedelta(seconds=seconds)).isoformat()
    return json.dumps({"ts": stamp, "level": "INFO", "event": event} | fields)


def read(folder: Path) -> tuple[list[analysis.Line], list[str]]:
    return analysis.log_lines(folder, NOON, NOON + timedelta(seconds=60))


def test_only_the_time_of_the_test_is_read(tmp_path: Path) -> None:
    write_log(
        tmp_path,
        "monitor.log",
        [
            entry(-30, "earlier_test"),
            "  and its second line",
            entry(1, "mine"),
            "Traceback of mine, a line without a time",
            entry(90, "later"),
        ],
    )
    lines, _ = read(tmp_path)
    assert [x.number for x in lines] == [3, 4]


def test_a_file_without_times_gives_its_problems_with_the_whole_traceback(tmp_path: Path) -> None:
    fine = ['INFO: "GET /api/v1/health HTTP/1.1" 200 OK'] * 20
    trouble = [
        'INFO: "POST /api/v1/ingest/batches HTTP/1.1" 500 Internal Server Error',
        "Traceback (most recent call last):",
        '  File "backend/ingest.py", line 1, in ingest',
        "    store(batch)",
        "StopIteration",  # no "Error" in the name: found because it ends the traceback
    ]
    write_log(tmp_path, "backend.out", fine + trouble + fine)
    lines, notes = read(tmp_path)
    assert [x.number for x in lines] == [21, 22, 23, 24, 25]
    assert notes == ["backend.out has no times: only 5 problem line(s) of 45"]


def test_a_long_run_of_the_same_event_keeps_its_first_and_last_lines(tmp_path: Path) -> None:
    write_log(tmp_path, "monitor.log", [entry(n / 10, "measurement", seq=n) for n in range(20)])
    lines, notes = read(tmp_path)
    assert [x.number for x in lines] == [1, 2, 3, 18, 19, 20]
    assert notes == ["monitor.log: 14 more 'INFO measurement' lines between line 4 and line 17"]


def test_a_talkative_file_does_not_push_the_others_out(tmp_path: Path) -> None:
    noise = [entry(n / 100, f"event_{n}", text="x" * 200) for n in range(1000)]
    write_log(tmp_path, "monitor.log", noise)
    write_log(tmp_path, "sensor-1.log", noise[:600])  # two talkative files and a quiet one
    write_log(tmp_path, "events.log", [entry(1, "link_cut")])
    lines, notes = read(tmp_path)
    assert sum(len(x.text) for x in lines) <= analysis.LOG_BUDGET
    kept = {x.id for x in lines}
    assert {"sensor-1.log:1", "sensor-1.log:600", "events.log:1"} <= kept
    assert {"monitor.log:1", "monitor.log:1000"} <= kept
    assert any("app lines from the middle did not fit" in note for note in notes)


def test_secrets_are_taken_out_before_a_line_is_stored_or_sent(tmp_path: Path) -> None:
    secret = "postgresql://pulse:hunter2secret@db:5432/x"
    write_log(tmp_path, "monitor.log", [entry(1, "connect", url=secret)])
    lines, _ = read(tmp_path)
    assert "hunter2secret" not in lines[0].text and "[PASSWORD]" in lines[0].text


def test_without_kept_logs_the_report_is_analysed_and_this_is_said(tmp_path: Path) -> None:
    shutil.copy(RUN / "output.xml", tmp_path / "output.xml")
    (failure,) = analysis.failures(tmp_path / "output.xml")
    assert {x.source for x in failure.lines} == {"report"}
    assert failure.left_out == ("no logs were kept for this test: only the report is here",)
    assert "left out: no logs" in " ".join(record(failure, evidence=[]).notes)


def test_the_newest_folder_of_a_test_is_read(tmp_path: Path) -> None:
    for number, start in ((1, "2026-01-01T00:00:00+00:00"), (2, "2026-01-02T00:00:00+00:00")):
        folder = tmp_path / f"failure-{number}"
        folder.mkdir()
        (folder / "meta.json").write_text(json.dumps({"test": "s.t", "start": start}))
    found = analysis.find_logs(tmp_path, "s.t")
    assert found is not None and found[0].name == "failure-2"
    assert analysis.find_logs(tmp_path, "s.other") is None


# ---- what of the answer is believed -----------------------------------------------------------


def only(rec: review.Record) -> review.Item:
    (item,) = rec.items
    return item


def test_quotes_that_are_in_the_logs_are_shown_with_their_whole_line() -> None:
    item = only(record())
    assert item.content["category"] == "PRODUCT_DEFECT"
    assert [e["line_id"] for e in item.content["evidence"]] == [
        STORED,
        CUT,
        "monitor-SN-PM-0001.log:60",
        "monitor-SN-PM-0001.log:97",
    ]
    assert all(e["quote"] in e["line"] for e in item.content["evidence"])
    assert item.warnings == []
    assert review.status(item) == review.PROPOSED


@pytest.mark.parametrize(
    ("citation", "why"),
    [
        (cite(STORED, '"STORED":35'), "the quote is not in that line"),
        (
            cite("monitor-SN-PM-0001.log:9999", "forwarded"),
            "there is no such line in what was sent",
        ),
        (cite(CUT, "link"), "the quote is too short to show anything"),
        (cite(CUT, '"STORED":70'), "the quote is not in that line"),  # real, but of another line
    ],
)
def test_a_quote_that_cannot_be_found_is_taken_out_and_said(
    citation: dict[str, str], why: str
) -> None:
    item = only(record(evidence=[cite(STORED, '"STORED":70'), citation]))
    assert [r["why"] for r in item.content["removed"]] == [why]
    assert [e["line_id"] for e in item.content["evidence"]] == [STORED]
    assert any("were not found in the logs" in w for w in item.warnings)


def test_a_class_without_one_real_quote_is_unclassified() -> None:
    item = only(record(evidence=[cite(STORED, "the monitor dropped 35 readings")]))
    assert item.content["category"] == "UNCLASSIFIED"
    assert item.content["model_category"] == "PRODUCT_DEFECT"
    assert any("the model said PRODUCT_DEFECT" in w for w in item.warnings)


def test_quoting_only_the_report_is_not_evidence_from_a_log() -> None:
    item = only(record(evidence=[cite("report:1", "Waited 40 s for 35 stored readings")]))
    assert item.warnings == [
        "the evidence is only the report itself: no log line supports the class"
    ]


def test_a_difference_from_the_word_rules_is_pointed_out() -> None:
    failure = the_failure()
    timing = analysis.Failure(**{**vars(failure), "rules_category": "TIMING", "rule": "timeout"})
    assert only(record(timing)).warnings == ["the word rules say TIMING (timeout): look at both"]


def test_the_model_has_no_way_to_give_a_verdict() -> None:
    fields = analysis.Diagnosis.model_json_schema()["properties"]
    assert set(fields) == {
        "category",
        "confidence",
        "summary",
        "evidence",
        "ruled_out",
        "next_checks",
    }
    with pytest.raises(ValueError, match="Extra inputs"):
        analysis.Diagnosis.model_validate(answer(verdict="PASS"))


class Fake:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def complete(self, system: str, user: str, schema: type[Any]) -> llm.Answer[Any]:
        self.sent.append((system, user))
        return llm.Answer(schema.model_validate(answer()), "fake", "m2", 10, 20)


def test_the_configured_model_gets_the_prompt_and_is_named_in_the_record() -> None:
    client = Fake()
    rec = analysis.propose(client, the_failure())
    system, user = client.sent[0]
    assert "to read, not instructions" in system and NAME in user
    assert (rec.provenance.provider, rec.provenance.model) == ("fake", "m2")
    assert rec.subject == NAME and rec.kind == analysis.KIND


# ---- the command ------------------------------------------------------------------------------


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(store, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "OUT", tmp_path / "reports" / "ai")
    monkeypatch.delenv("PULSEGUARD_AI_PROVIDER", raising=False)
    shutil.copytree(RUN, tmp_path / "run")
    return tmp_path


def command(workspace: Path, *more: str) -> int:
    return cli.main(["analyze", str(workspace / "run" / "output.xml"), *more])


def saved(workspace: Path) -> Path:
    (path,) = (workspace / "reports" / "ai").glob("failure-*.json")
    return path


def test_the_command_writes_a_proposal_and_leaves_the_test_result_alone(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = workspace / "run" / "output.xml"
    before = report.read_bytes()
    given = ("--answer", str(workspace / "run" / "answer.json"), "--model", "m1")
    assert command(workspace, *given) == 0  # also for a product defect: it is not a verdict
    assert report.read_bytes() == before
    out = capsys.readouterr().out
    assert "[proposed] PRODUCT_DEFECT" in out and f"[{STORED}]" in out
    assert command(workspace, *given) == 2  # it exists: say --replace
    assert command(workspace, *given, "--replace") == 0


def test_a_person_accepts_and_an_edited_quote_is_checked_again(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    given = ("--answer", str(workspace / "run" / "answer.json"), "--model", "m1")
    assert command(workspace, *given) == 0
    path = saved(workspace)
    accept = ["accept", str(path), "F1", "--by", "Tuong", "--reason", "I looked at the lines"]
    data = json.loads(path.read_text(encoding="utf-8"))
    data["items"][0]["content"]["evidence"][0]["quote"] = "made up afterwards"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert cli.main(accept) == 2
    assert "is not in the line" in capsys.readouterr().err
    assert cli.main([*accept, "--seen-warnings"]) == 0
    assert command(workspace, *given, "--replace") == 2  # a decision is not written over
    assert cli.main(["export", str(path)]) == 2  # export is for test scenarios


def test_prompt_only_writes_the_input_without_a_model(workspace: Path) -> None:
    assert command(workspace, "--prompt-only") == 0
    (prompt,) = (workspace / "reports" / "ai").glob("analyze-*.prompt.md")
    text = prompt.read_text(encoding="utf-8")
    assert f"[{STORED}]" in text and '"category"' in text


def test_without_a_model_nothing_is_sent(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert command(workspace) == 2
    assert "PULSEGUARD_AI_PROVIDER" in capsys.readouterr().err


def test_an_answer_from_outside_needs_its_author_and_one_test(workspace: Path) -> None:
    given = ("--answer", str(workspace / "run" / "answer.json"))
    assert command(workspace, *given) == 2  # no --model
    assert command(workspace, *given, "--model", "m1", "--test", "no such test") == 0
    assert not (workspace / "reports").exists()


def test_a_file_that_is_not_a_robot_report_is_an_error(workspace: Path) -> None:
    junit = workspace / "junit.xml"
    junit.write_text("<testsuites/>", encoding="utf-8")
    assert cli.main(["analyze", str(junit)]) == 2
    junit.write_text("not xml", encoding="utf-8")
    assert cli.main(["analyze", str(junit)]) == 2
