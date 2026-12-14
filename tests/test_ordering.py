"""The switch that runs the tests in another order (tests/ordering.py)."""

import pytest

from tests.ordering import reorder

pytestmark = pytest.mark.meta
ITEMS = list(range(30))


def test_without_a_setting_the_order_is_kept() -> None:
    assert reorder(ITEMS, None) == ITEMS
    assert reorder(ITEMS, "") == ITEMS


def test_reverse_reverses_and_leaves_the_list_it_was_given_alone() -> None:
    given = list(ITEMS)
    assert reorder(given, "reverse") == ITEMS[::-1]
    assert given == ITEMS


def test_random_with_a_seed_is_the_same_every_time_and_has_every_item_once() -> None:
    first = reorder(ITEMS, "random:7")
    assert first == reorder(ITEMS, "random:7")
    assert first != ITEMS
    assert sorted(first) == ITEMS


def test_another_seed_gives_another_order() -> None:
    assert reorder(ITEMS, "random:7") != reorder(ITEMS, "random:8")


@pytest.mark.parametrize(
    "setting", ["shuffle", "random", "random:", "random:x", "random:1.5", "Reverse"]
)
def test_a_setting_it_does_not_know_is_an_error_not_the_normal_order(setting: str) -> None:
    with pytest.raises(ValueError, match="PULSEGUARD_TEST_ORDER"):
        reorder(ITEMS, setting)
