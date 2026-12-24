"""The AI tools from the command line (docs/ai-integration.md).

    python -m ai design REQ-ALM-01                    ask the configured model
    python -m ai design REQ-ALM-01 --prompt-only      write the prompt and schema to paste anywhere
    python -m ai design REQ-ALM-01 --answer a.json --model NAME    check an answer made elsewhere
    python -m ai show FILE
    python -m ai accept FILE S1 --by NAME --reason WHY [--seen-warnings]
    python -m ai reject FILE S1 --by NAME --reason WHY
    python -m ai export FILE                          accepted scenarios -> work list with stubs

Exit code 0 means the command did its work. It never says anything about a test or the product.
"""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ValidationError

from ai import design, llm, prd, review, store
from ai.redact import redact

REVIEWS = store.ROOT / "docs" / "ai" / "reviews"
OUT = store.ROOT / "reports" / "ai"


def record_path(subject: str) -> Path:
    return REVIEWS / f"{design.KIND}-{subject}.json"


def write_prompt(name: str, system: str, user: str, schema: type[BaseModel]) -> Path:
    text = (
        f"{system}\n{redact(user)}\nAnswer with JSON only, fitting this JSON schema:\n"
        f"{json.dumps(schema.model_json_schema(), indent=1)}\n"
    )
    return store.write_text(OUT / f"{name}.prompt.md", text)


def show(record: review.Record) -> str:
    p = record.provenance
    out = [f"{record.kind} {record.subject}  [{p.provider}: {p.model}, {p.made_at}]"]
    for item in record.items:
        c = item.content
        out.append(
            f"\n{item.id} [{review.status(item)}] {c.get('category', '')}: {c.get('title', '')}"
        )
        out += [f"    steps: {'; '.join(c['steps'])}"] if "steps" in c else []
        out += [f"    expected: {c['expected_result']}"] if "expected_result" in c else []
        out += [f'    source: "{c["requirement_quote"]}"'] if "requirement_quote" in c else []
        out += [f"    WARNING: {w}" for w in item.warnings]
        if item.decision and review.status(item) != review.PROPOSED:
            out.append(f"    {item.decision.by}: {item.decision.reason}")
    out += ["", *record.notes]
    return "\n".join(out)


def cmd_design(args: argparse.Namespace) -> int:
    req = prd.requirement(args.req)
    system = design.PROMPT.read_text(encoding="utf-8")
    if args.prompt_only:
        print(write_prompt(f"design-{req.id}", system, design.user_prompt(req), design.ScenarioSet))
        return 0
    path = record_path(req.id)
    if path.exists():
        old = review.load(path)
        if any(item.decision for item in old.items):
            raise review.ReviewError(f"{path.name} holds decisions of a person: move it away first")
        if not args.replace:
            raise review.ReviewError(f"{path.name} exists: --replace to write over it")
    if args.answer:
        if not args.model:
            raise review.ReviewError("--answer needs --model: say who wrote it")
        answer = design.ScenarioSet.model_validate_json(args.answer.read_text(encoding="utf-8"))
        record = design.to_record(
            answer, req, design.provenance("import", args.model, (None, None))
        )
    else:
        record = design.propose(llm.client_from_env(os.environ), req)
    review.save(record, path)
    print(show(record))
    print(f"\nsaved {path.relative_to(store.ROOT)}: every scenario is a proposal until you decide")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    print(show(review.load(args.file)))
    return 0


def cmd_decide(args: argparse.Namespace) -> int:
    record = review.load(args.file)
    if record.kind == design.KIND:  # a person may have edited the text: look at it again
        req = prd.requirement(record.subject)
        for item in record.items:
            if item.id == args.item:
                item.warnings = design.check(design.Scenario.model_validate(item.content), req)
    verdict = review.ACCEPTED if args.command == "accept" else review.REJECTED
    review.decide(
        record, args.item, verdict, args.by, args.reason, getattr(args, "seen_warnings", False)
    )
    review.save(record, args.file)
    print(f"{args.item} {verdict} by {args.by}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    record = review.load(args.file)
    count = len(review.accepted(record))
    path = store.write_text(OUT / f"{record.subject}-accepted.md", design.stubs(record))
    print(f"{path.relative_to(store.ROOT)}: {count} accepted scenario(s)")
    return 0


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="python -m ai")
    sub = top.add_subparsers(dest="command", required=True)
    p = sub.add_parser("design")
    p.add_argument("req")
    p.add_argument("--prompt-only", action="store_true")
    p.add_argument("--answer", type=Path)
    p.add_argument("--model", default="")
    p.add_argument("--replace", action="store_true")
    p = sub.add_parser("show")
    p.add_argument("file", type=Path)
    for name in ("accept", "reject"):
        p = sub.add_parser(name)
        p.add_argument("file", type=Path)
        p.add_argument("item")
        p.add_argument("--by", required=True)
        p.add_argument("--reason", required=True)
        if name == "accept":
            p.add_argument("--seen-warnings", action="store_true")
    p = sub.add_parser("export")
    p.add_argument("file", type=Path)
    return top


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    commands = {
        "design": cmd_design,
        "show": cmd_show,
        "accept": cmd_decide,
        "reject": cmd_decide,
        "export": cmd_export,
    }
    try:
        return commands[args.command](args)
    except (review.ReviewError, llm.ModelError, store.ForbiddenWrite, KeyError) as error:
        print(f"error: {error}", file=sys.stderr)
    except (ValidationError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
