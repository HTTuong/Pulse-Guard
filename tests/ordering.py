"""Running the tests in another order (d262), to find a test that only passes because of the one
that ran before it. `PULSEGUARD_TEST_ORDER=reverse` or `=random:SEED` (any whole number); unset
keeps pytest's order. The seed is printed in the report header, so a failure can be run again."""

import random


def reorder[T](items: list[T], setting: str | None) -> list[T]:
    """`items` in the order `setting` asks for; a new list, `items` itself is not changed."""
    if not setting:
        return list(items)
    if setting == "reverse":
        return items[::-1]
    kind, _, seed = setting.partition(":")
    if kind == "random" and seed.lstrip("-").isdigit():
        shuffled = list(items)
        random.Random(int(seed)).shuffle(shuffled)
        return shuffled
    raise ValueError(f"PULSEGUARD_TEST_ORDER must be 'reverse' or 'random:SEED', not {setting!r}")
