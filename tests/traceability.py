"""Which tests check which requirement of docs/prd.md (d261).

A test says what it is about with `@pytest.mark.rule("REQ-ALM-01", "R-ALM-01")`, on the test, on
its class or, for a whole file, as `pytestmark = pytest.mark.rule(...)`. A test that is about no
requirement (the API's error format, the schema, CI, an experiment) says `@pytest.mark.meta`.
This module reads those marks from the source (without importing the tests, like
`tests/protocol/rulemap.py` does for the protocol rules); `tests/test_traceability.py` compares
them with the documents and with the table in `docs/traceability.md`.
"""

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRD = ROOT / "docs" / "prd.md"
RISKS = ROOT / "docs" / "risk-analysis.md"
REQ_LINE = re.compile(r"^\*\*(REQ-[A-Z]+-\d\d) \((Must|Should)\)\*\* (.+)$", re.MULTILINE)
RISK_LINE = re.compile(r"^\| (R-[A-Z]+-\d\d) \|", re.MULTILINE)


@dataclass
class TestMarks:
    """One test function with every id it is marked with (its own, its class's, its file's)."""

    __test__ = False  # not a test class, whatever pytest thinks of the name

    where: str  # "tests/access/test_login.py::test_name"
    ids: set[str] = field(default_factory=set)
    meta: bool = False
    db: bool = (
        False  # marked `db` (needs PostgreSQL): the api stage, not the unit stage (tests/rtm.py)
    )


def requirements_in_prd() -> dict[str, tuple[str, str]]:
    """Requirement id to (priority, first sentence)."""
    found = {}
    for req, priority, text in REQ_LINE.findall(PRD.read_text(encoding="utf-8")):
        sentence = re.split(r"(?<=[a-z0-9)`])\. ", text, maxsplit=1)[0].rstrip(".")
        if len(sentence) > 110:
            sentence = sentence[:107].rsplit(" ", 1)[0] + " ..."
        found[req] = (priority, sentence)
    return found


def risks_in_doc() -> set[str]:
    return set(RISK_LINE.findall(RISKS.read_text(encoding="utf-8")))


def _mark_of(node: ast.expr) -> tuple[list[str], bool]:
    """(ids, is_meta) of one `pytest.mark.rule(...)` or `pytest.mark.meta` expression."""
    call = node.func if isinstance(node, ast.Call) else node
    if not (
        isinstance(call, ast.Attribute)
        and isinstance(call.value, ast.Attribute)
        and call.value.attr == "mark"
    ):
        return [], False
    if call.attr == "meta":
        return [], True
    if call.attr == "rule" and isinstance(node, ast.Call):
        ids = [
            a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)
        ]
        return ids, False
    return [], False


def _has_db(expressions: list[ast.expr]) -> bool:
    for expression in expressions:
        parts = expression.elts if isinstance(expression, ast.List | ast.Tuple) else [expression]
        for part in parts:
            call = part.func if isinstance(part, ast.Call) else part
            if isinstance(call, ast.Attribute) and call.attr == "db":
                return True
    return False


def _marks_of(expressions: list[ast.expr]) -> tuple[set[str], bool]:
    ids: set[str] = set()
    meta = False
    for expression in expressions:
        # a list of marks, as in `pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-X-01")]`
        parts = expression.elts if isinstance(expression, ast.List | ast.Tuple) else [expression]
        for part in parts:
            found, is_meta = _mark_of(part)
            ids.update(found)
            meta = meta or is_meta
    return ids, meta


def _module_values(tree: ast.Module) -> list[ast.expr]:
    return [
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets)
    ]


def _module_marks(tree: ast.Module) -> tuple[set[str], bool]:
    return _marks_of(_module_values(tree))


def marks_in_source(source: str, name: str) -> list[TestMarks]:
    """The test functions of one file's text, with the marks that apply to each."""
    tree = ast.parse(source)
    file_ids, file_meta = _module_marks(tree)
    file_db = _has_db(_module_values(tree))
    scopes: list[tuple[list[ast.stmt], set[str], bool, bool, str]] = [
        (tree.body, file_ids, file_meta, file_db, name)
    ]
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            ids, meta = _marks_of(node.decorator_list)
            db = file_db or _has_db(node.decorator_list)
            scopes.append(
                (node.body, file_ids | ids, file_meta or meta, db, f"{name}::{node.name}")
            )
    found = []
    for body, inherited, inherited_meta, inherited_db, prefix in scopes:
        for node in body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith(
                "test_"
            ):
                ids, meta = _marks_of(node.decorator_list)
                found.append(
                    TestMarks(
                        f"{prefix}::{node.name}",
                        inherited | ids,
                        inherited_meta or meta,
                        inherited_db or _has_db(node.decorator_list),
                    )
                )
    return found


def all_tests() -> list[TestMarks]:
    """Every test function under tests/, with the marks that apply to it."""
    found = []
    for path in sorted((ROOT / "tests").rglob("test_*.py")):
        found += marks_in_source(
            path.read_text(encoding="utf-8"), path.relative_to(ROOT).as_posix()
        )
    return found


def requirement_ids(marks: set[str]) -> set[str]:
    return {m for m in marks if m.startswith("REQ-")}


def render_matrix() -> str:
    """The table of docs/traceability.md: requirement, priority, sentence, tests per file."""
    tests = all_tests()
    rows = [
        "| Requirement | | What it says | Test functions (count per file) |",
        "|---|---|---|---|",
    ]
    for req, (priority, sentence) in requirements_in_prd().items():
        per_file: dict[str, int] = {}
        for test in tests:
            if req in test.ids:
                file = test.where.split("::")[0].removeprefix("tests/")
                per_file[file] = per_file.get(file, 0) + 1
        where = ", ".join(f"`{f}` ({n})" for f, n in per_file.items()) or "**none**"
        rows.append(f"| {req} | {priority} | {sentence.replace('|', '/')} | {where} |")
    return "\n".join(rows)


DOC = ROOT / "docs" / "traceability.md"
MATRIX_START, MATRIX_END = "<!-- matrix:start -->", "<!-- matrix:end -->"


def matrix_in_doc() -> str:
    """The table as written in docs/traceability.md."""
    text = DOC.read_text(encoding="utf-8")
    return text.split(MATRIX_START, 1)[1].split(MATRIX_END, 1)[0].strip()


if __name__ == "__main__":
    # `python -m tests.traceability` prints the table; with --write it replaces the one in the doc.
    import sys

    if "--write" in sys.argv:
        text = DOC.read_text(encoding="utf-8")
        head, rest = text.split(MATRIX_START, 1)
        tail = rest.split(MATRIX_END, 1)[1]
        DOC.write_text(
            f"{head}{MATRIX_START}\n{render_matrix()}\n{MATRIX_END}{tail}", encoding="utf-8"
        )
    else:
        print(render_matrix())
