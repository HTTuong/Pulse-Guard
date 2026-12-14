"""Properties of the cursors of the list endpoints (docs/api.md, Pagination)."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from pulseguard.errors import ApiError
from pulseguard.paging import Filters, decode_cursor, encode_cursor

pytestmark = pytest.mark.meta

KEYS = ("at", "id")
afters = st.fixed_dictionaries({"at": st.text(max_size=30), "id": st.text(max_size=40)})
filters = st.dictionaries(
    st.text(max_size=10), st.one_of(st.none(), st.integers(), st.text(max_size=20)), max_size=5
)


@given(afters, filters)
def test_a_cursor_gives_back_the_position_it_was_made_for(
    after: dict[str, str], made_for: Filters
) -> None:
    cursor = encode_cursor(after, made_for)
    assert decode_cursor(cursor, made_for, KEYS) == after
    assert cursor.isascii() and "=" not in cursor and "+" not in cursor and "/" not in cursor


@given(afters, filters, filters)
def test_a_cursor_is_refused_for_any_other_filters(
    after: dict[str, str], made_for: Filters, asked_with: Filters
) -> None:
    cursor = encode_cursor(after, made_for)
    if asked_with == made_for:
        assert decode_cursor(cursor, asked_with, KEYS) == after
    else:
        with pytest.raises(ApiError) as refused:
            decode_cursor(cursor, asked_with, KEYS)
        assert refused.value.code == "INVALID_CURSOR"


@given(st.text(max_size=200), filters)
def test_whatever_text_is_sent_as_a_cursor_is_an_invalid_cursor_and_nothing_else(
    text: str, asked_with: Filters
) -> None:
    try:
        decode_cursor(text, asked_with, KEYS)
    except ApiError as refused:
        assert refused.status == 400 and refused.code == "INVALID_CURSOR"


other_afters = st.dictionaries(st.sampled_from(["at", "id", "extra"]), st.text(max_size=10))


@given(other_afters, filters)
def test_a_cursor_with_other_keys_than_the_list_sorts_by_is_refused(
    after: dict[str, str], made_for: Filters
) -> None:
    cursor = encode_cursor(after, made_for)
    if set(after) == set(KEYS):
        assert decode_cursor(cursor, made_for, KEYS) == after
    else:
        with pytest.raises(ApiError):
            decode_cursor(cursor, made_for, KEYS)
