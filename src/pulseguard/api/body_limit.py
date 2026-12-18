"""A request body over 1 MB is refused before anything reads or parses it (lesson 33/01, F-26).

The earlier check looked at the Content-Length header only. A request sent in chunks has none, and
the framework had already read the whole body when a route dependency ran, so neither stopped a
large body. Here the body is counted as it arrives: the limit holds with or without the header, and
a client that lies about its length is stopped at the limit, not at the length it claimed."""

from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from pulseguard.errors import ApiError, problem
from pulseguard.inputs import MAX_BODY_BYTES

INGEST_BATCHES = "/ingest/batches"


def too_large(path: str) -> Response:
    if path.endswith(INGEST_BATCHES):
        return problem(ApiError(413, "BATCH_TOO_LARGE", "Batch over 1 MB"))
    return problem(ApiError(413, "BODY_TOO_LARGE", "Request body over 1 MB"))


class BodyLimit:
    def __init__(self, app: ASGIApp, limit: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope["path"])
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > self.limit:
            await too_large(path)(scope, receive, send)
            return
        messages: list[Message] = []
        size = 0
        while True:
            message = await receive()
            messages.append(message)
            if message["type"] != "http.request":  # the client went away
                break
            size += len(message.get("body", b""))
            if size > self.limit:
                await too_large(path)(scope, receive, send)
                return
            if not message.get("more_body", False):
                break

        async def replay() -> Message:
            return messages.pop(0) if messages else await receive()

        await self.app(scope, replay, send)
