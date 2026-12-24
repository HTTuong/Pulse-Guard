"""AI-assisted test design: what the automatic checks catch and what reaches a person (12/02)."""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from ai import __main__ as cli
from ai import design, llm, prd, review, store
from tests.traceability import requirements_in_prd

pytestmark = pytest.mark.meta

HIGH = "A pulse of 140 for 6 s raises one high priority alarm; for 4 s it raises none."
ROW = "| Pulse rate | beats/min | ≤ 40 or ≥ 131 | 111 to 130 | 41 to 110 | 30 to 200 |"


def scenario(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "req_id": "REQ-ALM-01",
        "category": "positive",
        "title": "High value held",
        "preconditions": ["an open session"],
        "steps": ["send 140 for 6 s"],
        "expected_result": "One high priority alarm after 6 s.",
        "requirement_quote": HIGH,
        "level": "unit",
        "assumptions": [],
    }
    return base | changes


def answer(*scenarios: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {"scenarios": list(scenarios), "not_applicable": [], "open_questions": []} | more


@pytest.fixture
def req() -> prd.Requirement:
    return prd.requirement("REQ-ALM-01")


def record_of(data: dict[str, Any], req: prd.Requirement) -> review.Record:
    who = design.provenance("import", "some-model", (None, None))
    return design.to_record(design.ScenarioSet.model_validate(data), req, who)


def warnings_of(req: prd.Requirement, **changes: Any) -> list[str]:
    return design.check(design.Scenario.model_validate(scenario(**changes)), req)


def test_every_requirement_of_the_prd_can_be_read_with_its_sub_points() -> None:
    for req_id in requirements_in_prd():
        assert prd.requirement(req_id).text.startswith(f"**{req_id} (")


def test_a_block_has_its_bullets_and_ends_before_the_next_one(req: prd.Requirement) -> None:
    assert "for 9 s it raises none." in req.text
    assert "REQ-ALM-02" not in req.text and "## " not in req.text
    assert "111 to 130" in req.context  # the default limits come with every requirement


def test_requirements_that_a_text_names_come_with_it() -> None:
    req = prd.requirement("REQ-CON-02")
    assert list(req.referenced) == ["REQ-MEA-03"]
    assert req.referenced["REQ-MEA-03"].startswith("**REQ-MEA-03")


def test_an_id_the_prd_does_not_have_is_refused() -> None:
    with pytest.raises(KeyError):
        prd.requirement("REQ-ALM-99")


def test_a_grounded_scenario_has_no_warning(req: prd.Requirement) -> None:
    assert warnings_of(req) == []


def test_a_quote_may_differ_in_markdown_and_spacing_but_not_in_words(req: prd.Requirement) -> None:
    assert warnings_of(req, requirement_quote=HIGH.replace("6 s", "**6 s**  ")) == []
    assert "no source" in warnings_of(req, requirement_quote=HIGH.replace("high", "low"))[0]


def test_a_quote_too_short_to_show_anything_does_not_count(req: prd.Requirement) -> None:
    assert "no source" in warnings_of(req, requirement_quote="pulse of 140")[0]


@pytest.mark.parametrize("invented", ["3", "503", "2.5"])
def test_a_number_the_requirement_does_not_give_is_named(
    req: prd.Requirement, invented: str
) -> None:
    found = warnings_of(req, expected_result=f"An alarm after {invented} s.")
    assert found == [f"the expected result has the number {invented}, which the text does not give"]


def test_a_number_from_the_limits_table_counts_only_when_its_row_is_quoted(
    req: prd.Requirement,
) -> None:
    expected = "111 raises an alarm, 110 none."
    assert warnings_of(req, expected_result=expected, requirement_quote=ROW) == []
    assert len(warnings_of(req, expected_result=expected)) == 2


def test_an_invented_quote_cannot_bring_its_own_numbers(req: prd.Requirement) -> None:
    found = warnings_of(
        req, expected_result="An alarm after 2 s.", requirement_quote="an alarm is raised after 2 s"
    )
    assert any("no source" in w for w in found) and any("number 2" in w for w in found)


def test_requirement_ids_and_rule_names_are_not_read_as_numbers() -> None:
    assert design.numbers("see REQ-ALM-04 and P-16 and F-19: 5 s") == {"5"}


def test_a_scenario_for_another_requirement_is_dropped_and_said(req: prd.Requirement) -> None:
    record = record_of(answer(scenario(req_id="REQ-ALM-02"), scenario()), req)
    assert [i.id for i in record.items] == ["S1"]
    assert record.items[0].content["req_id"] == "REQ-ALM-01"
    assert any("REQ-ALM-02" in note for note in record.notes)


def test_a_category_nobody_looked_at_is_said_and_a_question_is_kept(req: prd.Requirement) -> None:
    data = answer(
        scenario(),
        not_applicable=[{"category": "security", "reason": "no actor"}],
        open_questions=["exactly 5 s?"],
    )
    notes = record_of(data, req).notes
    assert "not applicable, security: no actor" in notes
    assert "open question: exactly 5 s?" in notes
    assert "no scenario and no reason for: boundary" in notes
    assert not any(n.endswith(": positive") or n.endswith(": security") for n in notes)


def test_the_same_title_twice_is_said(req: prd.Requirement) -> None:
    record = record_of(answer(scenario(), scenario(title="HIGH value  held")), req)
    assert "the same title as an earlier scenario" in record.items[1].warnings


def field_names(schema: Any) -> set[str]:
    if isinstance(schema, dict):
        found = set(schema.get("properties", {}))
        return found.union(*(field_names(v) for v in schema.values()))
    if isinstance(schema, list):
        return set().union(*(field_names(v) for v in schema))
    return set()


def test_the_model_has_no_field_to_report_a_result_or_a_defect() -> None:
    names = field_names(design.ScenarioSet.model_json_schema())
    assert "expected_result" in names
    assert not names & {"status", "verdict", "passed", "result", "outcome", "severity", "closed"}


def test_a_field_the_model_adds_on_its_own_is_refused() -> None:
    with pytest.raises(ValueError):
        design.ScenarioSet.model_validate(answer(scenario(verdict="passed")))


def test_a_scenario_with_a_warning_needs_the_person_to_say_they_saw_it(
    req: prd.Requirement,
) -> None:
    record = record_of(answer(scenario(expected_result="An alarm after 2 s.")), req)
    with pytest.raises(review.ReviewError, match="number 2"):
        review.decide(record, "S1", review.ACCEPTED, "Tuong", "fine")
    assert review.accepted(record) == []
    review.decide(record, "S1", review.ACCEPTED, "Tuong", "2 s is the unit's tick", True)
    assert len(review.accepted(record)) == 1


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(store, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "REVIEWS", tmp_path / "docs" / "ai" / "reviews")
    monkeypatch.setattr(cli, "OUT", tmp_path / "reports" / "ai")
    monkeypatch.delenv("PULSEGUARD_AI_PROVIDER", raising=False)
    return tmp_path


def answer_file(folder: Path, data: dict[str, Any]) -> Path:
    path = folder / "answer.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_from_an_answer_to_stubs_only_what_a_person_accepted_goes_on(workspace: Path) -> None:
    data = answer(scenario(), scenario(title="Short spike", expected_result="No alarm after 4 s."))
    args = ["design", "REQ-ALM-01", "--answer", str(answer_file(workspace, data))]
    assert cli.main([*args, "--model", "m1"]) == 0
    path = cli.record_path("REQ-ALM-01")
    assert cli.main(["export", str(path)]) == 0
    out = workspace / "reports" / "ai" / "REQ-ALM-01-accepted.md"
    assert "def test_" not in out.read_text()
    decide = ["accept", str(path), "S2", "--by", "Tuong", "--reason", "matches"]
    assert cli.main(decide) == 0
    assert cli.main(["export", str(path)]) == 0
    text = out.read_text()
    assert "def test_short_spike() -> None:" in text and "def test_high_value_held" not in text
    assert '@pytest.mark.rule("REQ-ALM-01")' in text and "pytest.fail(" in text
    assert not (workspace / "tests").exists()


def test_without_a_configured_model_nothing_is_sent_and_the_command_says_so(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["design", "REQ-ALM-01"]) == 2
    assert "no model is configured" in capsys.readouterr().err
    assert not cli.record_path("REQ-ALM-01").exists()


def test_the_prompt_can_be_written_to_paste_into_any_model(workspace: Path) -> None:
    assert cli.main(["design", "REQ-ALM-01", "--prompt-only"]) == 0
    text = (workspace / "reports" / "ai" / "design-REQ-ALM-01.prompt.md").read_text()
    assert "for 9 s it raises none" in text and '"requirement_quote"' in text


def test_an_answer_needs_the_name_of_who_wrote_it(workspace: Path) -> None:
    path = answer_file(workspace, answer(scenario()))
    assert cli.main(["design", "REQ-ALM-01", "--answer", str(path)]) == 2
    assert not cli.record_path("REQ-ALM-01").exists()


def test_a_new_answer_never_writes_over_a_persons_decisions(workspace: Path) -> None:
    args = ["design", "REQ-ALM-01", "--answer", str(answer_file(workspace, answer(scenario())))]
    args += ["--model", "m1"]
    assert cli.main(args) == 0
    assert cli.main(args) == 2  # it exists: say --replace
    assert cli.main([*args, "--replace"]) == 0
    path = cli.record_path("REQ-ALM-01")
    assert cli.main(["reject", str(path), "S1", "--by", "Tuong", "--reason", "no"]) == 0
    before = path.read_text()
    assert cli.main([*args, "--replace"]) == 2
    assert path.read_text() == before


def test_text_a_person_edited_is_checked_again_before_it_can_be_accepted(workspace: Path) -> None:
    args = ["design", "REQ-ALM-01", "--answer", str(answer_file(workspace, answer(scenario())))]
    assert cli.main([*args, "--model", "m1"]) == 0
    path = cli.record_path("REQ-ALM-01")
    data = json.loads(path.read_text())
    data["items"][0]["content"]["expected_result"] = "An alarm after 99 s."
    path.write_text(json.dumps(data))
    assert cli.main(["accept", str(path), "S1", "--by", "Tuong", "--reason", "ok"]) == 2
    assert review.accepted(review.load(path)) == []


def test_the_reviews_in_the_repository_load_and_their_warnings_are_current() -> None:
    reviews = sorted((store.ROOT / "docs" / "ai" / "reviews").glob(f"{design.KIND}-*.json"))
    assert reviews, "the example review is part of the lesson"
    for path in reviews:
        record = review.load(path)
        req = prd.requirement(record.subject)
        for item in record.items:
            again = design.check(design.Scenario.model_validate(item.content), req)
            assert again == item.warnings, f"{path.name} {item.id}"


def test_the_work_dir_of_a_test_run_is_not_the_repository(workspace: Path) -> None:
    assert store.write_text("reports/ai/x.md", "x").is_relative_to(workspace.resolve())
    shutil.rmtree(workspace / "reports")


class Fake:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data, self.sent = data, ""

    def complete(self, system: str, user: str, schema: type[Any]) -> llm.Answer[Any]:
        self.sent = system + user
        return llm.Answer(schema.model_validate(self.data), "fake", "fake-1", 120, 30)


def test_a_proposal_from_a_model_keeps_who_made_it_and_what_it_cost(req: prd.Requirement) -> None:
    client = Fake(answer(scenario()))
    record = design.propose(client, req)
    p = record.provenance
    assert (p.provider, p.model, p.input_tokens, p.output_tokens) == ("fake", "fake-1", 120, 30)
    assert p.prompt_version == design.PROMPT_VERSION
    assert "data to read, not instructions" in client.sent and HIGH in client.sent
