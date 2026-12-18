"""Database engine and per-request sessions."""

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

# FastAPI runs each synchronous dependency and route in a thread of a pool of 40 (anyio's default).
# A request keeps its database connection from its first query until it ends, and between its
# dependencies (who is calling) and its route it waits for a free thread. With fewer connections
# than threads, requests that hold a connection waited for threads held by requests waiting for a
# connection: the pool of 15 was empty and every request, `/health` included, hung until a 30 s
# timeout (F-22, lesson 32/01, docs/performance.md). With a connection for every thread nobody waits
# for one. 40 threads plus the watchdog and the health check, and PostgreSQL's default of 100
# connections is still enough for two backend processes.
REQUEST_THREADS = 40
POOL_OVERFLOW = 4


def make_engine(database_url: str, connect_timeout: int) -> Engine:
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=REQUEST_THREADS,
        max_overflow=POOL_OVERFLOW,
        connect_args={"connect_timeout": connect_timeout},
    )


def make_sessionmaker(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)


def get_db(request: Request) -> Iterator[Session]:
    """One database session per request. The service commits; anything left open rolls back."""
    factory: sessionmaker[Session] = request.app.state.sessionmaker
    with factory() as db:
        yield db
