"""The requirement traceability matrix: which requirement is checked in which layer (lesson 10/02).

`tests/traceability.py` reads the pytest marks. This module adds the other two places where a test
names a requirement and puts all of them in one table, requirement by layer:

| Layer | Where | How a test names its requirement |
|---|---|---|
| unit, api, protocol, system | `tests/` (pytest) | `@pytest.mark.rule("REQ-..")`; CI stage |
| Robot | `acceptance/suites/*.robot` | `[Tags]  REQ-..` (or `Test Tags`, `Force Tags`) |
| vitest | `web/src/*.test.ts(x)` | the id in the title of the test or of a `describe` around it |
| browser | `web/tests/**/*.spec.ts` (Playwright, mocked and real) | the same |

Everything is read from the source text, nothing is imported or run. The matrix is generated into
`docs/traceability.md`; `tests/test_rtm.py` fails when the document is out of date, when a test
names a requirement that is not in `docs/prd.md` (a typo), or when a requirement has no test in
any layer and no written reason.

    python -m tests.rtm                 print the matrix
    python -m tests.rtm --write         put it into docs/traceability.md
    python -m tests.rtm --csv FILE      one row per requirement, for a spreadsheet
"""

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

from tests.traceability import DOC, ROOT, all_tests, requirements_in_prd

LAYERS = ("unit", "api", "protocol", "system", "Robot", "vitest", "browser")
PROTOCOL_DIRS = ("protocol", "monitor", "sensor", "simulator")  # the CI stage of the same name
REQ = re.compile(r"REQ-[A-Z]+-\d\d")
RTM_START, RTM_END = "<!-- rtm:start -->", "<!-- rtm:end -->"

# A requirement with no test in any layer needs a reason in writing; the list may only shrink
# (`tests/test_rtm.py` fails when one of them gets a test).
NO_TEST_REASON = {
    "REQ-ALM-06": "not built: changing a session's limits (docs/api.md, 'Not built yet')",
    "REQ-ALM-07": "not built: escalation after 120 s (docs/api.md, 'Not built yet')",
    "REQ-NFR-01": "not measured: alarm within 5 s plus debounce at 50 sessions (needs a load run)",
    "REQ-NFR-02": "not measured: 50 sessions for 1 hour without loss (needs a load run)",
}


@dataclass
class Item:
    """One test in any layer with the requirement ids it names."""

    layer: str
    where: str
    ids: set[str] = field(default_factory=set)


def pytest_layer(where: str, db: bool) -> str:
    folder = where.split("/")[1] if where.count("/") >= 2 else ""
    if folder == "system":
        return "system"
    if folder in PROTOCOL_DIRS:
        return "protocol"
    return "api" if db else "unit"


def pytest_items() -> list[Item]:
    return [
        Item(pytest_layer(t.where, t.db), t.where, {i for i in t.ids if i.startswith("REQ-")})
        for t in all_tests()
    ]


def split_cells(line: str) -> list[str]:
    """Robot separates cells by two or more spaces or a tab."""
    return [c for c in re.split(r"\s{2,}|\t", line.strip()) if c]


def robot_items(source: str, name: str) -> list[Item]:
    """The tests of one .robot file with their REQ tags.

    `Force Tags` and `Test Tags` (settings) go to every test; `Default Tags` only to a test with no
    `[Tags]` of its own. A `...` line continues the line before it."""
    section = ""
    forced: set[str] = set()
    default: set[str] = set()
    items: list[tuple[str, set[str], bool]] = []  # name, own ids, has its own [Tags]
    target: set[str] | None = None  # where a `...` line goes
    for raw in source.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("***"):
            section = stripped.strip("* ").lower()
            target = None
            continue
        cells = split_cells(stripped)
        if cells[0] == "...":
            if target is not None:
                target.update(c for c in cells[1:] if REQ.fullmatch(c))
            continue
        target = None
        if section == "settings":
            if cells[0] in ("Force Tags", "Test Tags"):
                target = forced
            elif cells[0] == "Default Tags":
                target = default
            if target is not None:
                target.update(c for c in cells[1:] if REQ.fullmatch(c))
        elif section in ("test cases", "tasks"):
            if not raw[0].isspace():
                items.append((stripped, set(), False))
            elif cells[0].lower() == "[tags]" and items:
                title, ids, _ = items[-1]
                ids.update(c for c in cells[1:] if REQ.fullmatch(c))
                items[-1] = (title, ids, True)
                target = ids
    return [
        Item("Robot", f"{name}::{title}", forced | (own if has_tags else default))
        for title, own, has_tags in items
    ]


WEB_CALL = re.compile(
    r"^([ \t]*)(test\.describe|describe|test|it)(?:\.(?:only|skip|fixme|serial|parallel))*"
    r"\(\s*([\"'`])(.*?)\3",
    re.MULTILINE,
)


def web_items(source: str, name: str, layer: str) -> list[Item]:
    """The tests of one vitest or Playwright file, with the ids of their title and of every
    `describe` around them. The files are formatted with one indent per level, so a `describe`
    ends when a later test or describe starts at the same indent or less."""
    scopes: list[tuple[int, set[str]]] = []
    items = []
    for match in WEB_CALL.finditer(source):
        indent = len(match.group(1).replace("\t", "    "))
        while scopes and scopes[-1][0] >= indent:
            scopes.pop()
        ids = set(REQ.findall(match.group(4)))
        around = set().union(*(s[1] for s in scopes)) if scopes else set()
        if match.group(2).endswith("describe"):
            scopes.append((indent, ids))
        else:
            items.append(Item(layer, f"{name}::{match.group(4)}", ids | around))
    return items


def all_items() -> list[Item]:
    items = pytest_items()
    for path in sorted((ROOT / "acceptance" / "suites").glob("*.robot")):
        items += robot_items(path.read_text(encoding="utf-8"), path.relative_to(ROOT).as_posix())
    web = ROOT / "web"
    for path in sorted((web / "src").rglob("*.test.ts*")):
        items += web_items(
            path.read_text(encoding="utf-8"), path.relative_to(ROOT).as_posix(), "vitest"
        )
    for path in sorted((web / "tests").rglob("*.spec.ts")):
        items += web_items(
            path.read_text(encoding="utf-8"), path.relative_to(ROOT).as_posix(), "browser"
        )
    return items


def counts(items: list[Item]) -> dict[str, dict[str, int]]:
    """requirement -> layer -> number of tests. Every requirement of the PRD is in it."""
    table = {req: dict.fromkeys(LAYERS, 0) for req in requirements_in_prd()}
    for item in items:
        for req in item.ids:
            if req in table:
                table[req][item.layer] += 1
    return table


def unknown_ids(items: list[Item]) -> dict[str, list[str]]:
    """Ids that a test names but docs/prd.md does not have, with where: a typo or a stale id."""
    known = set(requirements_in_prd())
    found: dict[str, list[str]] = {}
    for item in items:
        for req in sorted(item.ids - known):
            found.setdefault(req, []).append(item.where)
    return found


def uncovered(table: dict[str, dict[str, int]]) -> list[str]:
    return [req for req, row in table.items() if not any(row.values())]


def single_layer(table: dict[str, dict[str, int]]) -> dict[str, str]:
    """Requirements that only one layer checks: requirement -> that layer."""
    return {
        req: next(layer for layer, n in row.items() if n)
        for req, row in table.items()
        if sum(1 for n in row.values() if n) == 1
    }


def render(items: list[Item] | None = None) -> str:
    items = all_items() if items is None else items
    table = counts(items)
    prd = requirements_in_prd()
    head = (
        "| Requirement | | "
        + " | ".join(LAYERS)
        + " | Layers |\n|---|---|"
        + "---|" * len(LAYERS)
        + "---|"
    )
    rows = [head]
    for req, row in table.items():
        cells = " | ".join(str(n) if n else "·" for n in row.values())
        layers = sum(1 for n in row.values() if n)
        rows.append(f"| {req} | {prd[req][0]} | {cells} | {layers if layers else '**none**'} |")
    # Only tests that name a requirement are counted: adding any other test must not make the
    # document out of date.
    named = {
        layer: sum(1 for item in items if item.layer == layer and item.ids) for layer in LAYERS
    }
    rows.append(
        "| **Tests that name a requirement** | | "
        + " | ".join(str(named[layer]) for layer in LAYERS)
        + " | |"
    )
    lines = ["\n".join(rows), ""]
    lines.append("Requirements with no test in any layer:\n")
    none = uncovered(table)
    lines += (
        [f"- {req}: {NO_TEST_REASON.get(req, '**no reason written**')}" for req in none]
        if none
        else ["- none"]
    )
    lines.append("\nRequirements that one layer alone checks:\n")
    one = single_layer(table)
    lines += [f"- {req}: only {layer}" for req, layer in one.items()] or ["- none"]
    return "\n".join(lines)


def write_doc(text: str) -> None:
    doc = DOC.read_text(encoding="utf-8")
    head, rest = doc.split(RTM_START, 1)
    tail = rest.split(RTM_END, 1)[1]
    DOC.write_text(f"{head}{RTM_START}\n{text}\n{RTM_END}{tail}", encoding="utf-8")


def rtm_in_doc() -> str:
    doc = DOC.read_text(encoding="utf-8")
    return doc.split(RTM_START, 1)[1].split(RTM_END, 1)[0].strip()


def write_csv(path: Path, items: list[Item]) -> None:
    table = counts(items)
    prd = requirements_in_prd()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["requirement", "priority", "text", *LAYERS, "layers"])
        for req, row in table.items():
            writer.writerow(
                [req, prd[req][0], prd[req][1], *row.values(), sum(1 for n in row.values() if n)]
            )


if __name__ == "__main__":
    import sys

    found = all_items()
    if "--write" in sys.argv:
        write_doc(render(found))
    elif "--csv" in sys.argv:
        write_csv(Path(sys.argv[sys.argv.index("--csv") + 1]), found)
    else:
        print(render(found))
