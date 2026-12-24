"""The text of one requirement, as docs/prd.md has it, with what it refers to."""

import re
from dataclasses import dataclass
from pathlib import Path

from ai import store

PRD = store.ROOT / "docs" / "prd.md"
START = re.compile(r"^\*\*(REQ-[A-Z]+-\d\d) \((Must|Should)\)\*\*", re.MULTILINE)
REF = re.compile(r"REQ-[A-Z]+-\d\d")
CONTEXT_SECTIONS = ("Conventions", "Decisions on the open questions", "Default alarm limits")


@dataclass(frozen=True)
class Requirement:
    id: str
    priority: str
    text: str  # the requirement with its sub-points
    referenced: dict[str, str]  # requirements the text names
    context: str  # conventions, decisions, default limits

    @property
    def own_words(self) -> str:
        return "\n".join([self.text, *self.referenced.values()])


def blocks(document: str) -> dict[str, tuple[str, str]]:
    """id -> (priority, text). A block ends at the next requirement or heading."""
    found = {}
    for match in START.finditer(document):
        rest = document[match.start() :]
        end = re.search(r"\n(?=\*\*REQ-|## )", rest)
        found[match.group(1)] = (match.group(2), rest[: end.start() if end else None].strip())
    return found


def sections(document: str) -> str:
    parts = []
    for name in CONTEXT_SECTIONS:
        match = re.search(rf"^## {re.escape(name)}\n(.*?)(?=^## |\Z)", document, re.M | re.S)
        if match:
            parts.append(f"## {name}\n{match.group(1).strip()}")
    return "\n\n".join(parts)


def requirement(req_id: str, path: Path = PRD) -> Requirement:
    document = path.read_text(encoding="utf-8")
    all_blocks = blocks(document)
    if req_id not in all_blocks:
        raise KeyError(f"{req_id} is not a requirement in {path.name}")
    priority, text = all_blocks[req_id]
    referenced = {
        other: all_blocks[other][1]
        for other in sorted(set(REF.findall(text)) - {req_id})
        if other in all_blocks
    }
    return Requirement(req_id, priority, text, referenced, sections(document))
