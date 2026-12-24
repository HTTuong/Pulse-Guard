"""The human review gate: an AI proposal counts for nothing until a person has decided on it.

A *record* holds the proposals of one model call, each with its provenance. A decision names the
person, the reason and a fingerprint of exactly what was decided: if the proposal is edited later,
the decision no longer applies and the item is a proposal again.

The reviewer name is not authentication (anyone can type a name). The control is that the record
is committed: the git history and the pull request show who really made the change.
"""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ai import store

PROPOSED, ACCEPTED, REJECTED = "proposed", "accepted", "rejected"
# Names a script would use for itself. A guard against automation signing its own work.
NOT_A_PERSON = ("ai", "llm", "model", "bot", "ci", "auto", "claude", "gpt", "llama", "qwen")


class ReviewError(Exception):
    pass


class Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Provenance(Frozen):
    provider: str  # "anthropic", "ollama", "import" (written outside these tools)
    model: str
    made_at: str
    prompt_version: str
    input_tokens: int | None = None
    output_tokens: int | None = None


class Decision(Frozen):
    status: Literal["accepted", "rejected"]
    by: str
    reason: str
    at: str
    content_sha: str


class Item(Frozen):
    id: str
    content: dict[str, Any]
    warnings: list[str] = Field(default_factory=list)  # what the automatic checks noticed
    decision: Decision | None = None


class Record(Frozen):
    kind: str  # "test-scenarios", "failure-analysis"
    subject: str  # a requirement id, or a run
    provenance: Provenance
    items: list[Item]
    notes: list[str] = Field(default_factory=list)


def fingerprint(content: dict[str, Any]) -> str:
    canonical = json.dumps(content, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def status(item: Item) -> str:
    """accepted or rejected only while the decision is about the content as it is now."""
    if item.decision is None or item.decision.content_sha != fingerprint(item.content):
        return PROPOSED
    return item.decision.status


def is_person(name: str, provenance: Provenance) -> bool:
    words = name.lower().replace("-", " ").replace("_", " ").split()
    if not words or name.strip().lower() == provenance.model.lower():
        return False
    return not any(word.rstrip("0123456789.") in NOT_A_PERSON for word in words)


def decide(
    record: Record,
    item_id: str,
    verdict: str,
    by: str,
    reason: str,
    seen_warnings: bool = False,
) -> None:
    if verdict not in (ACCEPTED, REJECTED):
        raise ReviewError(f"a decision is '{ACCEPTED}' or '{REJECTED}', not '{verdict}'")
    if not is_person(by, record.provenance):
        raise ReviewError(f"'{by}' is not a person's name: a person has to decide")
    if not reason.strip():
        raise ReviewError("say why: a decision without a reason cannot be checked later")
    for item in record.items:
        if item.id == item_id:
            if verdict == ACCEPTED and item.warnings and not seen_warnings:
                raise ReviewError(
                    f"{item_id} has warnings; read them, fix the content or say you have seen "
                    f"them: {'; '.join(item.warnings)}"
                )
            item.decision = Decision(
                status="accepted" if verdict == ACCEPTED else "rejected",
                by=by.strip(),
                reason=reason.strip(),
                at=datetime.now(UTC).isoformat(timespec="seconds"),
                content_sha=fingerprint(item.content),
            )
            return
    raise ReviewError(f"no item '{item_id}' in {record.subject}")


def accepted(record: Record) -> list[Item]:
    """The only way an AI proposal is allowed to go any further."""
    return [item for item in record.items if status(item) == ACCEPTED]


def save(record: Record, path: Path, root: Path | None = None) -> Path:
    return store.write_text(path, record.model_dump_json(indent=2) + "\n", root)


def load(path: Path) -> Record:
    return Record.model_validate_json(path.read_text(encoding="utf-8"))
