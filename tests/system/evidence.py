"""What is kept from a failed test, for whoever investigates it (lesson 13/02).

`events.log` holds what the test did to the system (processes started and killed, links cut,
slowed and restored), one JSON object per line like the application logs, so the two can be read
side by side. When a test fails, `save` copies every process log to the output folder together
with the start and end of the test in UTC, before the temporary folder of the suite is deleted.
"""

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

EVENTS = "events.log"
META = "meta.json"


def event(folder: Path, name: str, **fields: Any) -> None:
    line = {"ts": datetime.now(UTC).isoformat(timespec="milliseconds"), "event": name} | fields
    with open(folder / EVENTS, "a", encoding="utf-8") as out:
        out.write(json.dumps(line) + "\n")


def save(workdir: Path, out: Path, test: str, start: datetime, end: datetime) -> Path:
    """Copy `*.log` and `*.out` of the suite into a new folder under `out`."""
    out.mkdir(parents=True, exist_ok=True)
    number = 1 + sum(1 for p in out.iterdir() if p.is_dir())
    folder = out / f"failure-{number}"
    folder.mkdir()
    for path in sorted(workdir.iterdir()):
        if path.suffix in (".log", ".out") and path.stat().st_size:
            shutil.copyfile(path, folder / path.name)
    meta = {"test": test, "start": start.isoformat(), "end": end.isoformat()}
    (folder / META).write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    return folder
