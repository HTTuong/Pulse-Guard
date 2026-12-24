"""The one place where the AI tools write files, and only into their own two folders.

`reports/ai/` is scratch output (ignored by git). `docs/ai/reviews/` holds the proposals that a
person decides on (committed, so the history shows who decided what). Everything else, above all
`tests/`, `acceptance/`, `src/` and `docs/prd.md`, is refused.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = ("reports/ai", "docs/ai/reviews")


class ForbiddenWrite(Exception):
    """An AI tool tried to write outside its own folders."""


def write_text(path: Path | str, text: str, root: Path | None = None) -> Path:
    base = (root or ROOT).resolve()
    target = Path(path)
    target = (target if target.is_absolute() else base / target).resolve()  # no "..", no symlink
    if not any(target.is_relative_to(base / folder) for folder in ALLOWED):
        raise ForbiddenWrite(f"{path}: the AI tools write only under {', '.join(ALLOWED)}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target
