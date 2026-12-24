"""Failure analysis (lesson 13/02): which class a failed test is, and which log lines say so.

The model gets one failed Robot test: what its report says, the requirements the test names, and
the lines that the system wrote while the test ran (acceptance keeps them, tests/system/evidence).
It answers with a class and with quotes. Every quote is looked up in the lines that were sent: a
quote that is not there is taken out, and a class with no quote left becomes UNCLASSIFIED.

The result is a proposal in a review record. It changes no test result (ADR-007).
"""

import json
import re
import xml.etree.ElementTree as ET  # noqa: S405 - our own reports, as in qa.results
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from ai import llm, prd, review
from ai.redact import redact
from qa.classify import UNCLASSIFIED, classify
from qa.results import FAILED, parse_robot

KIND = "failure-analysis"
PROMPT_VERSION = "failure_analysis.v1"
PROMPT = Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md"
Category = Literal[
    "PRODUCT_DEFECT",
    "AUTOMATION_DEFECT",
    "INFRASTRUCTURE",
    "TIMING",
    "TEST_DATA",
    "UNCLASSIFIED",
]
REPORT, APP, DEVICE, NETWORK = "report", "app", "device", "network"
BEFORE, AFTER = timedelta(seconds=5), timedelta(seconds=1)  # around the time of the test
LOG_BUDGET = 30_000  # characters of log lines, so that the whole input also fits a local model
LONGEST_LINE = 500
SHORT_FILE = 10  # a file this small is sent whole, even if its lines carry no time
SHORTEST_QUOTE = 8
PROBLEM = re.compile(r"ERROR|CRITICAL|Traceback|Exception|\b\w+Error\b|\" [45]\d\d ")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Citation(Strict):
    line_id: str
    quote: str
    shows: str


class Diagnosis(Strict):
    """What the model has to return. There is no field for a verdict: it cannot give one."""

    category: Category
    confidence: Literal["low", "medium", "high"]
    summary: str
    evidence: list[Citation]
    ruled_out: list[str]
    next_checks: list[str]


@dataclass(frozen=True)
class Line:
    source: str  # REPORT, APP, DEVICE or NETWORK
    file: str
    number: int  # in the file, so that a person can open it there
    text: str  # redacted and cut: exactly what the model was given

    @property
    def id(self) -> str:
        return f"{self.file}:{self.number}"


@dataclass(frozen=True)
class Failure:
    test: str  # the full name Robot gives it
    requirements: tuple[str, ...]
    message: str
    started: str
    lines: tuple[Line, ...]
    left_out: tuple[str, ...]  # what was not sent, said to the model and to the reader
    rules_category: str  # what the word rules of qa.classify say
    rule: str


def line(source: str, file: str, number: int, text: str) -> Line:
    clean = redact(" ".join(text.split()))
    if len(clean) > LONGEST_LINE:
        clean = clean[:LONGEST_LINE] + " [cut]"
    return Line(source, file, number, clean)


# ---- the Robot report ------------------------------------------------------------------------


def _tests(element: ET.Element, trail: tuple[str, ...]) -> Iterator[tuple[str, ET.Element]]:
    for child in element:
        if child.tag == "suite":
            yield from _tests(child, (*trail, child.get("name", "")))
        elif child.tag == "test":
            yield ".".join((*trail, child.get("name", ""))), child


def _steps(element: ET.Element, depth: int = 0) -> Iterator[str]:
    """The keywords and messages of a test. Below a keyword that passed, nothing deeper."""
    for child in element:
        if child.tag == "msg":
            text = child.text or ""
            # html messages repeat the log tails, the requests are the polling of the test
            if child.get("html") != "true" and not text.startswith("HTTP Request:"):
                yield f"{child.get('level')}: {text}"
        elif child.tag in ("kw", "for", "iter", "while", "if", "try", "branch"):
            status = child.find("status")
            outcome = status.get("status", "") if status is not None else ""
            if outcome == "NOT RUN":
                continue
            if child.tag == "kw":
                args = ", ".join(a.text or "" for a in child.findall("arg"))
                yield f"{'  ' * depth}{child.get('name', '')}({args}) -> {outcome}"
            if depth < 1 or outcome == "FAIL":
                yield from _steps(child, depth + 1)


def report_lines(test: ET.Element) -> list[Line]:
    status = test.find("status")
    message = (status.text or "") if status is not None else ""
    texts = [f"failure message: {message}"]
    texts += [f"test documentation: {doc.text}" for doc in test.findall("doc")]
    texts += _steps(test)
    return [line(REPORT, REPORT, n, text) for n, text in enumerate(texts, start=1)]


# ---- the logs --------------------------------------------------------------------------------


def source_of(file: str) -> str:
    if file in ("events.log", "toxiproxy.out"):
        return NETWORK
    return DEVICE if file.startswith("sensor-") else APP


def _fields(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _time(fields: dict[str, Any]) -> datetime | None:
    stamp = fields.get("ts") or fields.get("time")
    if not isinstance(stamp, str):
        return None
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def read_log(path: Path, start: datetime, end: datetime) -> tuple[list[tuple[str, Line]], str]:
    """The lines of one file that belong to the test, each with the kind of thing it says.

    A line without a time takes the time of the line above it. A file with no time at all (the
    access log of the web server) may hold lines of earlier tests: only its problems are sent.
    """
    texts = path.read_text(encoding="utf-8", errors="replace").splitlines()
    parsed = [(n, t, _fields(t)) for n, t in enumerate(texts, start=1) if t.strip()]
    timed = any(_time(f) for _, _, f in parsed)
    source, chosen, moment, traceback = source_of(path.name), [], None, False
    for number, text, fields in parsed:
        moment = _time(fields) or moment
        if fields.get("level") in ("trace", "debug"):  # toxiproxy narrating its own work
            continue
        if timed:
            if moment is None or not start - BEFORE <= moment <= end + AFTER:
                continue
        elif len(parsed) > SHORT_FILE:
            inside = traceback and text[0] in " \t"
            last = traceback and not inside
            traceback = "Traceback" in text or inside
            if not (inside or last or PROBLEM.search(text)):
                continue
        said = fields.get("event") or fields.get("message")  # toxiproxy says "message"
        kind = f"{fields.get('level', '')} {said}".strip() if said else ""
        chosen.append((kind, line(source, path.name, number, text)))
    note = ""
    if not timed and len(parsed) > SHORT_FILE:
        note = f"{path.name} has no times: only {len(chosen)} problem line(s) of {len(parsed)}"
    return chosen, note


def collapse(chosen: list[tuple[str, Line]], keep: int) -> tuple[list[Line], list[str]]:
    """Of a long run of lines that say the same kind of thing, the first and last `keep`."""
    out: list[Line] = []
    notes: list[str] = []
    at = 0
    while at < len(chosen):
        kind, first = chosen[at]
        to = at + 1
        while kind and to < len(chosen) and chosen[to][0] == kind:
            if chosen[to][1].file != first.file:
                break
            to += 1
        run = [item for _, item in chosen[at:to]]
        if len(run) > 2 * keep + 1:
            left = run[keep:-keep]
            notes.append(
                f"{first.file}: {len(left)} more '{kind}' lines between line "
                f"{left[0].number} and line {left[-1].number}"
            )
            run = run[:keep] + run[-keep:]
        out += run
        at = to
    return out, notes


def size(lines: list[Line]) -> int:
    return sum(len(x.text) for x in lines)


def ends(lines: list[Line], budget: int) -> list[Line]:
    """The beginning and the end of a text that is too long; the end gets the larger part."""
    if size(lines) <= budget:
        return lines
    head, tail, used = [], [], 0
    for item in lines:
        if used + len(item.text) > budget // 3:
            break
        head.append(item)
        used += len(item.text)
    for item in reversed(lines[len(head) :]):
        if used + len(item.text) > budget:
            break
        tail.append(item)
        used += len(item.text)
    return head + tail[::-1]


def fit(lines: list[Line]) -> tuple[list[Line], list[str]]:
    """Share the budget between network, application and device, so that none of them is lost
    because another one talks a lot. What one does not need goes to the others."""
    groups = [[x for x in lines if x.source == source] for source in (NETWORK, APP, DEVICE)]
    kept: dict[str, Line] = {}
    notes, left = [], LOG_BUDGET
    for waiting, group in enumerate(sorted(groups, key=size)):
        chosen = ends(group, left // (len(groups) - waiting))
        left -= size(chosen)
        kept |= {x.id: x for x in chosen}
        if len(chosen) < len(group):
            source = group[0].source
            notes.append(f"{len(group) - len(chosen)} {source} lines from the middle did not fit")
    return [x for x in lines if x.id in kept], notes


def log_lines(folder: Path, start: datetime, end: datetime) -> tuple[list[Line], list[str]]:
    chosen: list[tuple[str, Line]] = []
    notes: list[str] = []
    for path in sorted(folder.iterdir()):
        if path.suffix not in (".log", ".out"):
            continue
        found, note = read_log(path, start, end)
        chosen += found
        notes += [note] if note else []
    for keep in (3, 1):
        lines, collapsed = collapse(chosen, keep)
        if size(lines) <= LOG_BUDGET:
            return lines, notes + collapsed
    lines, cut = fit(lines)
    return lines, notes + collapsed + cut


def find_logs(logs: Path, test: str) -> tuple[Path, dict[str, str]] | None:
    """The folder acceptance wrote for this test; the newest if there is more than one."""
    found = []
    for meta_file in logs.glob("*/meta.json"):
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        if meta.get("test") == test:
            found.append((meta["start"], meta_file.parent, meta))
    if not found:
        return None
    _, folder, meta = max(found)
    return folder, meta


def failures(output_xml: Path, logs: Path | None = None) -> list[Failure]:
    """Every failed test of a Robot output.xml with what is known about it."""
    logs = logs or output_xml.parent / "logs"
    root = ET.parse(output_xml).getroot()  # noqa: S314
    if root.tag != "robot":
        raise review.ReviewError(f"{output_xml.name} is not a Robot output.xml")
    results = parse_robot(output_xml)
    top = root.find("suite")
    if top is None:
        return []
    out = []
    for (test, element), result in zip(_tests(top, (top.get("name", ""),)), results, strict=True):
        if result.status != FAILED:
            continue
        lines = report_lines(element)
        started, left_out = "", []
        kept = find_logs(logs, test)
        if kept is None:
            left_out.append("no logs were kept for this test: only the report is here")
        else:
            folder, meta = kept
            started = meta["start"]
            start, end = datetime.fromisoformat(started), datetime.fromisoformat(meta["end"])
            found, left_out = log_lines(folder, start, end)
            lines += found
        rules = classify(result)
        out.append(
            Failure(
                test,
                tuple(r for r in result.rules if r.startswith("REQ-")),
                redact(result.message),
                started,
                tuple(lines),
                tuple(left_out),
                rules.category if rules else UNCLASSIFIED,
                rules.rule if rules else "none",
            )  # fmt: skip
        )
    return out


# ---- the model -------------------------------------------------------------------------------


def requirement_texts(ids: tuple[str, ...]) -> list[str]:
    texts = []
    for req_id in ids:
        try:
            texts.append(prd.requirement(req_id).text)
        except KeyError:
            texts.append(f"{req_id}: not found in docs/prd.md")
    return texts


def user_prompt(failure: Failure) -> str:
    out = [f"Analyse this failed test: {failure.test}", "", "<requirements>"]
    out += requirement_texts(failure.requirements)
    out.append("</requirements>")
    for source in (REPORT, NETWORK, APP, DEVICE):
        out += ["", f"<{source}>"]
        out += [f"[{x.id}] {x.text}" for x in failure.lines if x.source == source]
        out.append(f"</{source}>")
    out += ["", "<left_out>", *failure.left_out, "</left_out>", ""]
    return "\n".join(out)


def matched(citation: Citation, lines: dict[str, Line]) -> str:
    """Why this citation is not evidence, or "" when it is."""
    found = lines.get(citation.line_id.strip("[] "))
    if found is None:
        return "there is no such line in what was sent"
    quote = " ".join(citation.quote.split())
    if len(quote) < SHORTEST_QUOTE and quote != found.text:
        return "the quote is too short to show anything"
    if quote not in found.text:
        return "the quote is not in that line"
    return ""


def check(content: dict[str, Any]) -> list[str]:
    """What a reader must know before believing the content. Also run again after edits."""
    warnings = []
    evidence = content["evidence"]
    for item in evidence:
        if item["quote"] not in item["line"]:
            warnings.append(f"the quote for {item['line_id']} is not in the line")
    if content["removed"]:
        warnings.append(
            f"{len(content['removed'])} quote(s) of the model were not found in the logs: "
            "do not trust its summary without looking"
        )
    if content["category"] != UNCLASSIFIED and not evidence:
        warnings.append("a class with no evidence")
    if content["category"] != content["model_category"] and not evidence:
        warnings.append(
            f"the model said {content['model_category']} but showed no line that could be found"
        )
    if evidence and all(item["line_id"].startswith(f"{REPORT}:") for item in evidence):
        warnings.append("the evidence is only the report itself: no log line supports the class")
    rules = content["rules_category"]
    if rules != UNCLASSIFIED and content["category"] not in (rules, UNCLASSIFIED):
        warnings.append(f"the word rules say {rules} ({content['rule']}): look at both")
    return warnings


def to_record(answer: Diagnosis, failure: Failure, provenance: review.Provenance) -> review.Record:
    lines = {x.id: x for x in failure.lines}
    evidence, removed = [], []
    for citation in answer.evidence:
        why = matched(citation, lines)
        if why:
            removed.append({"line_id": citation.line_id, "quote": citation.quote, "why": why})
            continue
        found = lines[citation.line_id.strip("[] ")]
        evidence.append(
            {
                "line_id": found.id,
                "quote": " ".join(citation.quote.split()),
                "shows": citation.shows,
                "line": found.text,
            }
        )
    content = {
        "test": failure.test,
        "category": answer.category if evidence else UNCLASSIFIED,
        "model_category": answer.category,
        "confidence": answer.confidence,
        "summary": answer.summary,
        "evidence": evidence,
        "removed": removed,
        "ruled_out": answer.ruled_out,
        "next_checks": answer.next_checks,
        "rules_category": failure.rules_category,
        "rule": failure.rule,
    }
    item = review.Item(id="F1", content=content, warnings=check(content))
    return review.Record(
        kind=KIND,
        subject=failure.test,
        provenance=provenance,
        items=[item],
        notes=[f"left out: {note}" for note in failure.left_out],
    )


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


def propose(client: llm.Client, failure: Failure) -> review.Record:
    system = PROMPT.read_text(encoding="utf-8")
    answer = llm.ask(client, system, user_prompt(failure), Diagnosis)
    tokens = (answer.input_tokens, answer.output_tokens)
    return to_record(answer.data, failure, provenance(answer.provider, answer.model, tokens))


def slug(failure: Failure) -> str:
    name = re.sub(r"[^a-z0-9]+", "-", failure.test.lower()).strip("-")[:60].strip("-")
    when = re.sub(r"\D", "", failure.started)[:14]
    return f"{name}-{when}" if when else name
