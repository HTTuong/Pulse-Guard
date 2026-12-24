"""The "may not" rules of docs/ai-integration.md, held by tests (ADR-007, lesson 11/02)."""

import ast
import re
import time
from pathlib import Path

import pytest

from ai import review, store
from ai.redact import redact

pytestmark = pytest.mark.meta

ROOT = store.ROOT
AI_FILES = sorted((ROOT / "ai").rglob("*.py"))


def imports_of(path: Path) -> set[str]:
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module)
    return names


@pytest.mark.parametrize("folder", ["src", "qa", "acceptance", "tests"])
def test_nothing_that_decides_a_pass_or_a_fail_imports_the_ai_tools(folder: str) -> None:
    offenders = [
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / folder).rglob("*.py")
        if "tests/ai/" not in path.as_posix()
        and any(name == "ai" or name.startswith("ai.") for name in imports_of(path))
    ]
    assert offenders == []


def test_the_ai_tools_cannot_run_programs_so_they_cannot_commit_push_or_close_anything() -> None:
    banned = {"subprocess", "shutil", "os.system", "multiprocessing", "github"}
    for path in AI_FILES:
        assert not (imports_of(path) & banned), path.name


def writing_calls(path: Path) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name in {"write_bytes", "unlink", "rmdir", "rename", "mkdir", "touch"}:
            found.append(name)
        # `store.write_text(...)` is the guarded writer; any other `.write_text` is not.
        if name == "write_text" and not (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "store"
        ):
            found.append(name)
        if name == "open":
            modes = [a.value for a in node.args + [k.value for k in node.keywords]
                     if isinstance(a, ast.Constant) and isinstance(a.value, str)]  # fmt: skip
            found += [
                f"open({m})"
                for m in modes
                if re.fullmatch(r"[rwaxbt+]+", m) and set(m) & set("wax+")
            ]
    return found


def test_every_file_the_ai_tools_write_goes_through_the_guarded_writer() -> None:
    for path in AI_FILES:
        if path != ROOT / "ai" / "store.py":
            assert writing_calls(path) == [], path.name


@pytest.mark.parametrize(
    "path",
    [
        "tests/alarms/test_engine.py",
        "acceptance/suites/03_alarm_lifecycle.robot",
        "docs/prd.md",
        "docs/findings.md",
        "src/pulseguard/alarms/engine.py",
        "reports/junit.xml",
        "reports/ai/../../tests/conftest.py",
        "docs/ai/reviews_not_really/x.json",
    ],
)
def test_the_writer_refuses_tests_expected_results_defects_and_the_product(
    tmp_path: Path, path: str
) -> None:
    with pytest.raises(store.ForbiddenWrite):
        store.write_text(path, "x", root=tmp_path)
    assert not list(tmp_path.rglob("*"))  # nothing was made on the way


def test_the_writer_refuses_a_link_that_leads_out_of_its_folders(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "reports" / "ai").mkdir(parents=True)
    (tmp_path / "reports" / "ai" / "way_out").symlink_to(tmp_path / "tests")
    with pytest.raises(store.ForbiddenWrite):
        store.write_text("reports/ai/way_out/test_x.py", "x", root=tmp_path)


def test_the_writer_writes_inside_its_two_folders(tmp_path: Path) -> None:
    for path in ("reports/ai/a.md", "docs/ai/reviews/REQ-X.json"):
        assert store.write_text(path, "x", root=tmp_path).read_text() == "x"


def record(model: str = "claude-sonnet-5-6") -> review.Record:
    return review.Record(
        kind="test-scenarios",
        subject="REQ-ALM-01",
        provenance=review.Provenance(
            provider="import", model=model, made_at="2026-12-24T09:00:00+00:00", prompt_version="1"
        ),
        items=[review.Item(id="S1", content={"expected": "an alarm after 5 s"})],
    )


def test_a_proposal_counts_for_nothing_until_a_person_accepts_it() -> None:
    r = record()
    assert review.status(r.items[0]) == review.PROPOSED and review.accepted(r) == []
    review.decide(r, "S1", review.ACCEPTED, by="Tuong Hoang", reason="matches REQ-ALM-01")
    assert [i.id for i in review.accepted(r)] == ["S1"]
    review.decide(r, "S1", review.REJECTED, by="Tuong Hoang", reason="second look: no")
    assert review.status(r.items[0]) == review.REJECTED and review.accepted(r) == []


def test_editing_a_proposal_after_the_decision_makes_it_a_proposal_again() -> None:
    r = record()
    review.decide(r, "S1", review.ACCEPTED, by="Tuong", reason="ok")
    r.items[0].content["expected"] = "an alarm after 10 s"  # an expected result was changed
    assert review.status(r.items[0]) == review.PROPOSED and review.accepted(r) == []


@pytest.mark.parametrize(
    "name", ["", "  ", "AI", "claude", "claude-sonnet-5-6", "GPT-5", "llama3", "ci bot", "auto"]
)
def test_the_model_or_a_script_cannot_sign_off_its_own_proposal(name: str) -> None:
    r = record()
    with pytest.raises(review.ReviewError):
        review.decide(r, "S1", review.ACCEPTED, by=name, reason="looks fine")
    assert review.accepted(r) == []


def test_a_model_with_an_unusual_name_cannot_sign_either() -> None:
    with pytest.raises(review.ReviewError):
        review.decide(record("my-local-7b"), "S1", review.ACCEPTED, "my-local-7b", "fine")


@pytest.mark.parametrize(
    ("item", "verdict", "reason"),
    [("S1", review.ACCEPTED, "  "), ("S1", "maybe", "why"), ("S9", review.ACCEPTED, "why")],
)
def test_a_decision_needs_a_reason_a_known_verdict_and_a_known_item(
    item: str, verdict: str, reason: str
) -> None:
    with pytest.raises(review.ReviewError):
        review.decide(record(), item, verdict, "Tuong", reason)


def test_a_record_survives_the_disk_with_its_decision(tmp_path: Path) -> None:
    r = record()
    review.decide(r, "S1", review.ACCEPTED, by="Tuong", reason="ok")
    path = review.save(r, Path("docs/ai/reviews/REQ-ALM-01.json"), root=tmp_path)
    assert [i.id for i in review.accepted(review.load(path))] == ["S1"]


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJl end", "eyJhbGci"),
        ("Authorization: Bearer abc123def456ghi789", "abc123def456"),
        ("postgresql+psycopg://ward:hunter2@db:5432/ward", "hunter2"),
        ("key sk-ant-api03-aaaaaaaaaaaaaaaaaaaaaaaa", "sk-ant-api03"),
        ('{"password": "correct horse"}', "correct horse"),
        ("PULSEGUARD_JWT_SECRET=verysecretvalue1", "verysecretvalue1"),
        ("credential: mon-credential-771", "mon-credential-771"),
        ("login failed for nurse.anna@ward.example", "nurse.anna@ward.example"),
    ],
)
def test_secrets_and_addresses_are_taken_out_before_a_text_can_be_sent(
    text: str, secret: str
) -> None:
    assert secret not in redact(text)


def test_redacting_leaves_the_words_an_analysis_needs() -> None:
    line = '{"event": "monitor_lost", "device": "SEN-001", "seq": 41, "status": 503}'
    assert redact(line) == line


@pytest.mark.parametrize("piece", ["x", "a.", "a-", "token", "ab@", "h://a:"])
def test_a_long_run_of_text_in_a_log_does_not_make_redacting_crawl(piece: str) -> None:
    long = piece * (60_000 // len(piece))
    started = time.perf_counter()
    redact(long)
    assert time.perf_counter() - started < 2.0


def test_every_rule_in_the_design_names_a_test_that_exists() -> None:
    doc = (ROOT / "docs" / "ai-integration.md").read_text(encoding="utf-8")
    named = re.findall(r"`(test_[a-z0-9_]+)`", doc)
    assert len(named) >= 6
    source = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "tests" / "ai").glob("*.py"))
    assert [n for n in named if f"def {n}(" not in source] == []
