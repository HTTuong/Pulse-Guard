"""The marks, the requirements and the table agree (d261): every test says what it is about, every
requirement has a test or a written reason why not, and `docs/traceability.md` is the table the
marks give. Same idea as `tests/protocol/test_rule_coverage.py`, for the whole of `prd.md`."""

import pytest

from tests.traceability import (
    all_tests,
    marks_in_source,
    matrix_in_doc,
    render_matrix,
    requirement_ids,
    requirements_in_prd,
    risks_in_doc,
)

pytestmark = pytest.mark.meta

# Requirements no test names, and why. A line may only leave this list: the second test fails when
# a requirement in it gets a test, so the list cannot go stale.
PENDING = {
    "REQ-ALM-06": "not built: changing a session's limits (docs/api.md, 'Not built yet')",
    "REQ-ALM-07": "not built: escalation after 120 s (docs/api.md, 'Not built yet')",
    "REQ-VIEW-04": "no pytest test: the web tests have it (vitest, Playwright), see tests/rtm.py",
    "REQ-NFR-01": "not measured: alarm within 5 s plus debounce at 50 sessions (needs a load run)",
    "REQ-NFR-02": "not measured: 50 sessions for 1 hour without loss (needs a load run)",
}


def test_the_prd_has_forty_requirements() -> None:
    assert len(requirements_in_prd()) == 40


def test_every_test_is_marked_with_a_requirement_or_as_meta() -> None:
    unmarked = [t.where for t in all_tests() if not t.ids and not t.meta]
    assert not unmarked, f"{len(unmarked)} tests say nothing about what they check: {unmarked[:5]}"


def test_a_meta_test_names_no_requirement_of_its_own() -> None:
    """`meta` means the test is about no requirement; a test that has both says two things."""
    both = [t.where for t in all_tests() if t.meta and requirement_ids(t.ids)]
    assert not both, both


def test_no_test_names_a_requirement_or_risk_the_documents_do_not_have() -> None:
    requirements = set(requirements_in_prd())
    risks = risks_in_doc()
    unknown = sorted(
        {
            i
            for t in all_tests()
            for i in t.ids
            if (i.startswith("REQ-") and i not in requirements)
            or (i.startswith("R-") and i not in risks)
        }
    )
    assert not unknown, f"marks that point at nothing: {unknown}"


def test_every_requirement_has_a_test_unless_it_is_in_the_pending_list() -> None:
    named = {i for t in all_tests() for i in t.ids}
    missing = [r for r in requirements_in_prd() if r not in named and r not in PENDING]
    assert not missing, f"requirements with no test and no reason: {missing}"


def test_a_pending_requirement_that_got_a_test_is_taken_off_the_list() -> None:
    named = {i for t in all_tests() for i in t.ids}
    assert sorted(set(PENDING) & named) == []
    assert set(PENDING) <= set(requirements_in_prd())


def test_the_table_in_the_traceability_document_is_the_one_the_marks_give() -> None:
    assert matrix_in_doc() == render_matrix(), "run `python -m tests.traceability --write`"


SOURCE = """
import pytest

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-A-01")]


def test_plain(): ...


@pytest.mark.rule("REQ-B-01", "R-X-01")
async def test_async_with_its_own_mark(): ...


@pytest.mark.meta
def test_meta(): ...


def helper_not_a_test(): ...


@pytest.mark.rule("REQ-C-01")
class TestGroup:
    def test_in_the_class(self): ...

    @pytest.mark.rule("REQ-D-01")
    def test_in_the_class_with_its_own_mark(self): ...

    def not_a_test(self): ...


class NotCollected:
    def test_in_a_class_pytest_does_not_collect(self): ...
"""


def test_the_reader_finds_file_class_and_function_marks_and_meta() -> None:
    found = {t.where: (t.ids, t.meta) for t in marks_in_source(SOURCE, "f.py")}
    assert found == {
        "f.py::test_plain": ({"REQ-A-01"}, False),
        "f.py::test_async_with_its_own_mark": ({"REQ-A-01", "REQ-B-01", "R-X-01"}, False),
        "f.py::test_meta": ({"REQ-A-01"}, True),
        "f.py::TestGroup::test_in_the_class": ({"REQ-A-01", "REQ-C-01"}, False),
        "f.py::TestGroup::test_in_the_class_with_its_own_mark": (
            {"REQ-A-01", "REQ-C-01", "REQ-D-01"},
            False,
        ),
    }
