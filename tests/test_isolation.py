"""One test cannot see what another left behind (d262).

Each run below does the same thing and expects to find the world as new: if the database, the
clock or the app were shared between tests, the second and third run would see the first one's
patient, time or override. The runs are the same test three times, so the order they run in does
not matter. The same goes for the whole suite: `PULSEGUARD_TEST_ORDER=reverse` or `random:SEED`
runs it in another order (docs/test-isolation.md)."""

import pytest

from tests.ward import NURSE_W1, Ward

pytestmark = [pytest.mark.db, pytest.mark.meta]


@pytest.mark.parametrize("run", [1, 2, 3])
def test_every_test_starts_with_an_empty_database_of_its_own(ward: Ward, run: int) -> None:
    assert ward.scalar("SELECT count(*) FROM patient") == 0
    assert ward.scalar("SELECT count(*) FROM measurement") == 0
    ward.new_patient(1)  # the same record number every time: a leftover would be a conflict
    assert ward.scalar("SELECT count(*) FROM patient") == 1


@pytest.mark.parametrize("run", [1, 2, 3])
def test_every_test_starts_at_the_same_time_and_moves_only_its_own_clock(
    ward: Ward, run: int
) -> None:
    start = ward.clock.now()
    assert start.isoformat() == "2026-11-12T18:52:03+00:00"
    ward.clock.current = start.replace(year=2030)


@pytest.mark.parametrize("run", [1, 2, 3])
def test_every_test_gets_an_app_with_no_user_override_left_from_another(
    ward: Ward, run: int
) -> None:
    assert ward.app.dependency_overrides == {}
    ward.client(NURSE_W1)
    assert len(ward.app.dependency_overrides) == 1
