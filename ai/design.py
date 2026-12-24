"""AI-assisted test design (lesson 12/02): one requirement -> proposed scenarios.

The model fills `ScenarioSet`. Then checks that need no model look for what a model gets wrong:
another requirement's id, a quote the text does not contain, a number that comes from nowhere, a
category nobody looked at. A scenario is a proposal until a person accepts it (ai/review.py).
"""

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from ai import llm, review
from ai.prd import Requirement

KIND = "test-scenarios"
PROMPT_VERSION = "test_design.v1"
PROMPT = Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md"
CATEGORIES = ("positive", "negative", "boundary", "timing", "recovery", "security")
Category = Literal["positive", "negative", "boundary", "timing", "recovery", "security"]
Level = Literal["unit", "api", "protocol", "system", "ui"]
SHORTEST_QUOTE = 15


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Scenario(Strict):
    req_id: str
    category: Category
    title: str
    preconditions: list[str]
    steps: list[str]
    expected_result: str
    requirement_quote: str
    level: Level
    assumptions: list[str]


class NotApplicable(Strict):
    category: Category
    reason: str


class ScenarioSet(Strict):
    """What the model has to return. There is no field for a result of a test: it cannot say."""

    scenarios: list[Scenario]
    not_applicable: list[NotApplicable]
    open_questions: list[str]


def user_prompt(req: Requirement) -> str:
    referenced = "\n\n".join(req.referenced.values())
    return (
        f"Propose test scenarios for {req.id}.\n\n"
        f"<requirement>\n{req.text}\n</requirement>\n\n"
        f"<referenced>\n{referenced}\n</referenced>\n\n"
        f"<context>\n{req.context}\n</context>\n"
    )


def plain(text: str) -> str:
    """For comparing a quote with the source: no markdown marks, one space, no case."""
    return " ".join(re.sub(r"[*`|]", " ", text).split()).casefold()


def numbers(text: str) -> set[str]:
    without_ids = re.sub(r"\b(?:REQ-[A-Z]+|[PRF])-\d+\b", " ", text)
    return set(re.findall(r"\d+(?:\.\d+)?", without_ids))


def check(scenario: Scenario, req: Requirement) -> list[str]:
    warnings = []
    quote = plain(scenario.requirement_quote)
    source = plain(f"{req.own_words}\n{req.context}")
    grounded = len(quote) >= SHORTEST_QUOTE and quote in source
    if not grounded:
        warnings.append(
            "the quote is not in the requirement text: the expected result has no source"
        )
    allowed = numbers(req.own_words) | (numbers(scenario.requirement_quote) if grounded else set())
    for number in sorted(numbers(scenario.expected_result) - allowed, key=float):
        warnings.append(
            f"the expected result has the number {number}, which the text does not give"
        )
    if not scenario.steps:
        warnings.append("no steps")
    return warnings


def to_record(
    answer: ScenarioSet, req: Requirement, provenance: review.Provenance
) -> review.Record:
    items: list[review.Item] = []
    notes: list[str] = []
    titles: set[str] = set()
    for scenario in answer.scenarios:
        if scenario.req_id != req.id:
            notes.append(f"dropped '{scenario.title}': it names {scenario.req_id}, not {req.id}")
            continue
        warnings = check(scenario, req)
        if plain(scenario.title) in titles:
            warnings.append("the same title as an earlier scenario")
        titles.add(plain(scenario.title))
        items.append(
            review.Item(id=f"S{len(items) + 1}", content=scenario.model_dump(), warnings=warnings)
        )
    covered = {item.content["category"] for item in items}
    excused = {n.category: n.reason for n in answer.not_applicable}
    notes += [f"not applicable, {c}: {excused[c]}" for c in CATEGORIES if c in excused]
    notes += [
        f"no scenario and no reason for: {c}"
        for c in CATEGORIES
        if c not in covered and c not in excused
    ]
    notes += [f"open question: {q}" for q in answer.open_questions]
    return review.Record(kind=KIND, subject=req.id, provenance=provenance, items=items, notes=notes)


def provenance(
    provider: str, model: str, tokens: tuple[int | None, int | None]
) -> review.Provenance:
    return review.Provenance(
        provider=provider,
        model=model,
        made_at=datetime.now(UTC).isoformat(timespec="seconds"),
        prompt_version=PROMPT_VERSION,
        input_tokens=tokens[0],
        output_tokens=tokens[1],
    )


def propose(client: llm.Client, req: Requirement) -> review.Record:
    system = PROMPT.read_text(encoding="utf-8")
    answer = llm.ask(client, system, user_prompt(req), ScenarioSet)
    tokens = (answer.input_tokens, answer.output_tokens)
    return to_record(answer.data, req, provenance(answer.provider, answer.model, tokens))


def stubs(record: review.Record) -> str:
    """The accepted scenarios as a work list with pytest stubs for a person to move into tests/.

    It is written outside tests/ on purpose: an unwritten test must not count as coverage."""
    out = [f"# Accepted scenarios for {record.subject}", ""]
    for item in review.accepted(record):
        s = item.content
        name = re.sub(r"[^a-z0-9]+", "_", s["title"].lower()).strip("_")[:80]
        out += [
            f"## {item.id} ({s['category']}, {s['level']}): {s['title']}",
            "",
            *[f"- Given {p}" for p in s["preconditions"]],
            *[f"{n}. {step}" for n, step in enumerate(s["steps"], start=1)],
            "",
            f"Expected: {s['expected_result']}",
            f'Source: "{s["requirement_quote"]}"',
            "",
            "```python",
            f'@pytest.mark.rule("{s["req_id"]}")',
            f"def test_{name}() -> None:",
            f'    pytest.fail("not written yet: {item.id}")',
            "```",
            "",
        ]
    return "\n".join(out)
