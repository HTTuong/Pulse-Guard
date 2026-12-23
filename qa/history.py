"""The record of runs, one JSON line per run, kept by `python -m qa record` (08/02, 09/02).

A line: when, which commit, which tool wrote it, and every result with its duration, status,
message and the attempt number. The file grows by appending and is read as a whole; it is the one
place where "over time" is known. CI keeps one per night as an artifact, and `reports/qa/` holds
the local one. No database: a line is easy to look at, to diff and to throw away.
"""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from qa.results import Result


@dataclass(frozen=True)
class Run:
    run_id: str  # the CI run number, or any label
    commit: str
    at: str  # ISO time of the run
    event: str  # "push", "schedule", "manual", "rerun"
    results: tuple[Result, ...]


def append(path: Path, run: Run) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({**asdict(run), "results": [asdict(r) for r in run.results]}, sort_keys=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(line + "\n")


def load(path: Path) -> list[Run]:
    if not path.exists():
        return []
    runs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        data = json.loads(line)
        results = tuple(
            Result(**{**r, "rules": tuple(r.get("rules", ()))}) for r in data.pop("results")
        )
        runs.append(Run(**data, results=results))
    return sorted(runs, key=lambda run: run.at)
