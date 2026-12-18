"""F-22 (lesson 32/01): the pool of database connections must not be smaller than the pool of
threads that FastAPI runs requests in, or requests that hold a connection wait for threads held by
requests that wait for a connection, and the backend stops answering."""

import anyio
import pytest

from pulseguard.db import POOL_OVERFLOW, REQUEST_THREADS, make_engine
from tests.ward import Ward

pytestmark = pytest.mark.meta


def test_the_constant_is_the_size_of_the_thread_pool_fastapi_uses() -> None:
    async def total() -> float:
        return anyio.to_thread.current_default_thread_limiter().total_tokens

    assert anyio.run(total) == REQUEST_THREADS


def test_every_thread_can_have_a_connection_and_the_default_postgresql_limit_still_holds() -> None:
    pool = make_engine("postgresql+psycopg://u:p@127.0.0.1:1/x", 1).pool
    assert pool.size() >= REQUEST_THREADS  # type: ignore[attr-defined]
    most = pool.size() + POOL_OVERFLOW  # type: ignore[attr-defined]
    assert 2 * most <= 100  # two backend processes within PostgreSQL's default max_connections


def test_the_connection_is_given_back_after_the_caller_is_known_before_the_route_runs() -> None:
    """A request waits for a thread between its dependencies and its route. If it holds a
    connection meanwhile, enough requests together hold the whole pool (F-22). A refusal and a
    success must both leave no transaction open."""
    from datetime import UTC, datetime
    from unittest.mock import MagicMock

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    from pulseguard.access.actor import current_actor
    from pulseguard.errors import ApiError
    from pulseguard.ingest.auth import current_monitor

    engine = create_engine("sqlite://", poolclass=StaticPool)
    request = MagicMock()
    request.app.state.clock.now.return_value = datetime(2026, 1, 1, tzinfo=UTC)
    with Session(engine) as db:
        for call in (current_actor, current_monitor):
            db.connection()  # a transaction is open when the dependency is called
            with pytest.raises(ApiError):
                call(request, db, None)
            assert not db.in_transaction(), call.__name__


@pytest.mark.db
def test_a_request_checks_out_a_connection_again_for_its_route_after_giving_one_back(
    ward: Ward,
) -> None:
    """The success path of the test above (a monitor's batch; the Ward fake replaces the staff
    check): who is calling is read, the connection goes back, the
    route takes one again. With one checkout for the whole request the pool can be held by
    requests that wait for a thread."""
    from datetime import timedelta

    from sqlalchemy import event

    from tests.factories import reading
    from tests.ingest.bed import equipped_bed

    bed = equipped_bed(ward, 1)
    ward.clock.current += timedelta(minutes=1)
    checkouts: list[int] = []
    event.listen(ward.engine, "checkout", lambda *_: checkouts.append(1))
    sent = bed.send([reading("SN-PO-0001", 1, ward.clock.now(), "PR", 70)])
    assert sent.status_code == 200
    assert len(checkouts) >= 2
