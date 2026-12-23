"""Small result files in the two formats, written the way pytest and Robot write them."""

from pathlib import Path
from xml.sax.saxutils import escape, quoteattr


def junit(
    path: Path, cases: list[tuple[str, str, str, str]], timestamp: str = "2026-12-22"
) -> Path:
    """cases: (file, name, outcome, message) with outcome pass, fail, error or skip."""
    body = []
    for file, name, outcome, message in cases:
        classname = file[:-3].replace("/", ".")
        head = f'<testcase classname="{classname}" name={quoteattr(name)} file="{file}" time="0.5"'
        if outcome == "pass":
            body.append(head + "/>")
        elif outcome == "skip":
            body.append(head + '><skipped message="skip"/></testcase>')
        else:
            tag = "failure" if outcome == "fail" else "error"
            body.append(
                f"{head}><{tag} message={quoteattr(message)}>{escape(message)}</{tag}></testcase>"
            )
    path.write_text(
        f'<?xml version="1.0"?><testsuites><testsuite name="pulseguard" timestamp="{timestamp}">'
        + "".join(body)
        + "</testsuite></testsuites>",
        encoding="utf-8",
    )
    return path


def robot(path: Path, tests: list[tuple[str, str, str, list[str]]]) -> Path:
    """tests: (name, status PASS/FAIL, message, tags) in one suite 'Suites > 09 Database'."""
    inner = []
    for name, status, message, tags in tests:
        tag_xml = "".join(f"<tag>{t}</tag>" for t in tags)
        inner.append(
            f'<test id="s1-s1-t1" name={quoteattr(name)} line="1">'
            f"{tag_xml}"
            f'<status status="{status}" start="2026-12-22T19:00:00" elapsed="2.5">'
            f"{escape(message)}</status></test>"
        )
    path.write_text(
        '<?xml version="1.0"?><robot generator="Robot 7.5.1" schemaversion="5">'
        '<suite id="s1" name="Suites"><suite id="s1-s1" name="09 Database">'
        + "".join(inner)
        + "</suite></suite></robot>",
        encoding="utf-8",
    )
    return path
