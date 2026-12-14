"""A real HTTP server for the tests that need the wire (d265): the app on a socket of its own, in
a thread of the test process, with the same database and clock the test made. A client such as
`httpx.Client(base_url=...)` then goes through TCP, HTTP/1.1 parsing and keep-alive like a real one,
which `TestClient` (it calls the app directly) does not."""

import contextlib
import threading
import time
from collections.abc import Iterator

import uvicorn
from fastapi import FastAPI

from tests.system.harness import free_port


@contextlib.contextmanager
def serving(app: FastAPI) -> Iterator[str]:
    """The base URL of `app` served on a free local port until the block ends."""
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=free_port(), log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("the test server did not start")
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(10)
