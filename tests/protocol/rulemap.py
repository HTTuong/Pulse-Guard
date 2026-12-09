"""Which tests check which rule of docs/protocol.md (d258).

A test says which rules it checks with `@pytest.mark.rule("P-04", "REQ-CON-01")`. This module
reads the rule ids from the document and the marks from the test files (without importing them,
so it also works for a file that is not collected in this run), and the tests in
`test_rule_coverage.py` compare the two.
"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "protocol.md"
RULE_LINE = re.compile(r"^\*\*(P-\d\d)\*\* (.+)$", re.MULTILINE)
CODES_LINE = re.compile(r"Codes: (.+)\.$", re.MULTILINE)


def rules_in_doc() -> dict[str, str]:
    """Rule id to the first sentence of the rule."""
    found = {}
    for rule, text in RULE_LINE.findall(DOC.read_text(encoding="utf-8")):
        sentence = re.split(r"(?<=[a-z0-9)`])\. ", text, maxsplit=1)[0].rstrip(".")
        if len(sentence) > 120:  # the table is for finding a rule, not for reading it
            sentence = sentence[:117].rsplit(" ", 1)[0] + " ..."
        found[rule] = sentence
    return found


def error_codes_in_doc() -> set[str]:
    (line,) = CODES_LINE.findall(DOC.read_text(encoding="utf-8"))
    return set(re.findall(r"`([A-Z_]+)`", line))


def _rules_of(decorator: ast.expr) -> list[str]:
    """The `P-xx` arguments of `pytest.mark.rule(...)`, or nothing for any other decorator."""
    if not (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)):
        return []
    mark = decorator.func
    if (
        mark.attr != "rule"
        or not isinstance(mark.value, ast.Attribute)
        or mark.value.attr != "mark"
    ):
        return []
    return [
        a.value
        for a in decorator.args
        if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.startswith("P-")
    ]


def marked_tests() -> dict[str, list[str]]:
    """Rule id to the tests (`path::name`) marked with it."""
    found: dict[str, list[str]] = {}
    for path in sorted((ROOT / "tests").rglob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith(
                "test_"
            ):
                for decorator in node.decorator_list:
                    for rule in _rules_of(decorator):
                        found.setdefault(rule, []).append(f"{path.relative_to(ROOT)}::{node.name}")
    return found


def render_matrix() -> str:
    """The table in docs/protocol-tests.md: rule, its first sentence, and where it is tested."""
    tests = marked_tests()
    rows = ["| Rule | What it says | Tests (count per file) |", "|---|---|---|"]
    for rule, sentence in rules_in_doc().items():
        per_file: dict[str, int] = {}
        for test in tests.get(rule, []):
            name = test.split("::")[0].removeprefix("tests/")
            per_file[name] = per_file.get(name, 0) + 1
        where = ", ".join(f"`{f}` ({n})" for f, n in per_file.items()) or "**none yet**"
        rows.append(f"| {rule} | {sentence.replace('|', '/')} | {where} |")
    return "\n".join(rows)


if __name__ == "__main__":
    print(render_matrix())
