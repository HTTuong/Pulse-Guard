"""Failed logins slow the guesser down and never lock the nurse out (F-30)."""

from datetime import timedelta

import pytest
from httpx2 import Response
from sqlalchemy import text

from pulseguard.access import throttle
from pulseguard.access.passwords import hash_password
from tests.ward import Ward

pytestmark = pytest.mark.rule("REQ-ACC-01")
PASSWORD = "a long enough fake password"
NURSE = "nurse1@example.com"


def test_the_delay_is_nothing_for_the_free_tries_then_doubles_up_to_the_cap() -> None:
    free = 5
    assert [throttle.delay_after(n, free).total_seconds() for n in (1, 5, 6, 7, 8, 9)] == [
        0, 0, 1, 2, 4, 8,
    ]  # fmt: skip
    assert throttle.delay_after(5 + 30, free) == throttle.MAX_DELAY
    assert throttle.delay_after(10_000, free) == throttle.MAX_DELAY


@pytest.mark.db
class TestAgainstTheApi:
    @pytest.fixture(autouse=True)
    def passwords(self, ward: Ward) -> None:
        self.ward = ward
        with ward.engine.begin() as connection:
            connection.execute(
                text("UPDATE app_user SET password_hash = :h"), {"h": hash_password(PASSWORD)}
            )

    def login(self, email: str = NURSE, password: str = PASSWORD) -> Response:
        response: Response = self.ward.client(None).post(
            "/api/v1/auth/login", json={"email": email, "password": password}
        )
        return response

    def fail(self, times: int, email: str = NURSE) -> list[int]:
        return [self.login(email, "wrong password!!").status_code for _ in range(times)]

    def wait(self, seconds: float) -> None:
        self.ward.clock.current += timedelta(seconds=seconds)

    def test_the_free_tries_are_plain_401s_and_the_next_one_still_is_one(self) -> None:
        assert self.fail(throttle.FREE_TRIES_EMAIL + 1) == [401] * 6

    def test_then_every_try_is_refused_with_how_long_to_wait_even_the_right_password(self) -> None:
        self.fail(throttle.FREE_TRIES_EMAIL + 1)
        refused = self.login()  # the right password, during the delay
        assert refused.status_code == 429
        assert refused.json()["code"] == "TOO_MANY_ATTEMPTS"
        assert refused.headers["Retry-After"] == "1"

    def test_a_nurse_is_back_in_after_the_delay_and_the_count_starts_again(self) -> None:
        self.fail(throttle.FREE_TRIES_EMAIL + 1)
        self.wait(1)
        assert self.login().status_code == 200
        assert self.fail(throttle.FREE_TRIES_EMAIL) == [401] * 5

    def test_the_delay_grows_with_each_failure_and_stops_at_a_minute(self) -> None:
        self.fail(throttle.FREE_TRIES_EMAIL)
        waits: list[int] = []
        for _ in range(9):
            self.wait(waits[-1] if waits else 0)  # the shortest wait that is enough
            assert self.login(password="wrong password!!").status_code == 401
            refused = self.login()
            waits.append(int(refused.headers["Retry-After"]))
        assert waits == [1, 2, 4, 8, 16, 32, 60, 60, 60]

    def test_an_unknown_email_is_slowed_in_the_same_way_so_no_email_is_given_away(self) -> None:
        self.fail(throttle.FREE_TRIES_EMAIL + 1, email="nobody@example.com")
        assert self.login("nobody@example.com").status_code == 429

    def test_another_email_is_not_slowed_by_the_failures_of_this_one(self) -> None:
        self.fail(throttle.FREE_TRIES_EMAIL + 3)
        assert self.login("nurse2@example.com").status_code == 200

    def test_one_address_trying_many_emails_is_slowed_whatever_the_emails(self) -> None:
        for n in range(throttle.FREE_TRIES_ADDRESS + 1):
            assert self.login(f"guess{n}@example.com", "wrong password!!").status_code == 401
        assert self.login("another@example.com").status_code == 429
        assert self.login(NURSE).status_code == 429  # even a real nurse from this address, 1 s

    def test_a_success_clears_the_count_of_the_email(self) -> None:
        self.fail(throttle.FREE_TRIES_EMAIL - 1)
        assert self.login().status_code == 200
        assert self.fail(throttle.FREE_TRIES_EMAIL) == [401] * 5

    def test_failures_are_remembered_for_fifteen_minutes(self) -> None:
        self.fail(throttle.FREE_TRIES_EMAIL)
        self.wait(14 * 60)
        assert self.fail(1) == [401]  # the sixth failure counts: a delay starts
        assert self.login().status_code == 429

    def test_failures_older_than_fifteen_minutes_are_forgotten(self) -> None:
        self.fail(throttle.FREE_TRIES_EMAIL)
        self.wait(16 * 60)
        assert self.fail(throttle.FREE_TRIES_EMAIL) == [401] * 5
