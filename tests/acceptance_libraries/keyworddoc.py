"""docs/acceptance-keywords.md, written from the libraries so it cannot drift from them.

python -m tests.acceptance_libraries.keyworddoc --write
"""

import sys
from pathlib import Path

from acceptance.libraries.AlarmLibrary import AlarmLibrary
from acceptance.libraries.ConsistencyLibrary import ConsistencyLibrary
from acceptance.libraries.DeviceLibrary import DeviceLibrary
from acceptance.libraries.FaultLibrary import FaultLibrary
from acceptance.libraries.MonitorLibrary import MonitorLibrary
from acceptance.libraries.Platform import Platform
from acceptance.libraries.WardLibrary import WardLibrary

DOC = Path(__file__).resolve().parents[2] / "docs" / "acceptance-keywords.md"
LIBRARIES = (
    Platform,
    WardLibrary,
    DeviceLibrary,
    MonitorLibrary,
    AlarmLibrary,
    FaultLibrary,
    ConsistencyLibrary,
)
HEAD = (
    "# Keywords of the acceptance suites\n\n"
    "Written from the libraries in `acceptance/libraries/` "
    "(`python -m tests.acceptance_libraries.keyworddoc --write`); a test checks that this file "
    "is up to date. A patient is named in the test (`Anna`) and every keyword finds her bed, "
    "devices and processes by that name. `${...}` is a word of the test.\n\n"
)


def render() -> str:
    parts = [HEAD]
    for library in LIBRARIES:
        about = (sys.modules[library.__module__].__doc__ or "").strip().splitlines()[0]
        parts.append(f"## {library.__name__}\n\n{about}\n\n")
        parts.append("| Keyword | What it does |\n|---|---|\n")
        rows = []
        for name in dir(library):
            method = getattr(library, name)
            if hasattr(method, "robot_name"):
                doc = " ".join((method.__doc__ or "").split())
                rows.append((method.robot_name, doc.replace("|", "\\|")))
        parts.extend(f"| `{name}` | {doc} |\n" for name, doc in sorted(rows))
        parts.append("\n")
    return "".join(parts).rstrip("\n") + "\n"


if __name__ == "__main__":
    if "--write" in sys.argv:
        DOC.write_text(render(), encoding="utf-8")
    else:
        sys.stdout.write(render())
