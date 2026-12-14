"""The API over a real socket, with httpx (d265, lesson 12/01).

`TestClient` calls the app in process; these tests send HTTP through a socket to a server in a
thread, the way a monitor or a browser does. Every operation of `docs/openapi.yaml` is asked the
questions an API has to answer well whoever asks: no token, a token of the wrong kind, an id that
does not exist, a body that is not what it wants. The answers come from the spec and from
docs/api.md ("order of checks", "Errors"), not from the code, and each one is also checked against
the spec like every other answer in the tests (tests/contract.py).
"""

import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from sqlalchemy import text

from tests.api.server import serving
from tests.ingest.bed import register_monitor
from tests.ward import NURSE_W1, Ward, check_contract

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-ACC-01", "REQ-ACC-02", "REQ-ACC-03")]

SPEC = yaml.safe_load((Path(__file__).parents[2] / "docs" / "openapi.yaml").read_text("utf-8"))
METHODS = ("get", "post", "put", "patch", "delete")
PROBLEM = "application/problem+json"
LEAKS = ("Traceback", 'File "', "sqlalchemy", "psycopg", "SELECT ", "INSERT ", "UPDATE ", "/home/")


@dataclass(frozen=True)
class Operation:
    method: str
    template: str  # as in the spec, such as /sessions/{session_id}/move
    audience: str  # "public", "user" or "device"
    has_body: bool

    @property
    def name(self) -> str:
        return f"{self.method.upper()} {self.template}"

    def url(self, id_: str | None = None) -> str:
        """A path with every id replaced by `id_` (a random uuid) and parameter names by PR."""
        fill = id_ or str(uuid.uuid4())
        return re.sub(
            r"\{(\w+)\}", lambda m: "PR" if m.group(1) == "parameter" else fill, self.template
        )


def operations() -> list[Operation]:
    found = []
    for template, item in SPEC["paths"].items():
        for method in METHODS:
            op = item.get(method)
            if op is None or op.get("x-planned"):
                continue  # not built yet: the spec says so, and they are not asked here
            security = op.get("security", SPEC.get("security", []))
            names = {name for entry in security for name in entry}
            audience = "public" if not names else "device" if "deviceToken" in names else "user"
            found.append(Operation(method, template, audience, "requestBody" in op))
    return found


OPERATIONS = operations()
PROTECTED = [o for o in OPERATIONS if o.audience != "public"]
USER_OPERATIONS = [o for o in OPERATIONS if o.audience == "user"]
DEVICE_OPERATIONS = [o for o in OPERATIONS if o.audience == "device"]


@dataclass
class Wire:
    base_url: str
    staff_token: str
    device_token: str

    def client(self, token: str | None = None, **headers: str) -> httpx.Client:
        if token:
            headers["Authorization"] = f"Bearer {token}"
        client = httpx.Client(base_url=f"{self.base_url}/api/v1", headers=headers, timeout=10)
        client.event_hooks = {"response": [check_contract]}
        return client


@pytest.fixture
def wire(ward: Ward) -> Iterator[Wire]:
    ward.app.state.settings.watchdog_seconds = 0  # no timer of its own in these tests
    _, credential = register_monitor(ward, "SN-PM-0001")  # sets up as a technician
    ward.client(None)  # no user override: the server authenticates by token, like in real life
    with serving(ward.app) as base_url:
        yield Wire(base_url, ward.token(NURSE_W1), credential)


def ask(
    client: httpx.Client, op: Operation, id_: str | None = None, /, **kw: Any
) -> httpx.Response:
    return client.request(op.method.upper(), op.url(id_), **kw)


def assert_a_problem(response: httpx.Response, status: int, code: str | None = None) -> None:
    assert response.status_code == status, response.text
    assert response.headers["content-type"].split(";")[0] == PROBLEM
    body = response.json()
    assert body["status"] == status and (code is None or body["code"] == code)
    assert not any(leak in response.text for leak in LEAKS), response.text


def test_the_spec_has_operations_of_each_audience_to_ask() -> None:
    """The sweeps below are only as wide as this: a spec that changes must not empty them."""
    assert len(USER_OPERATIONS) >= 20 and len(DEVICE_OPERATIONS) == 2
    assert {o.name for o in OPERATIONS if o.audience == "public"} == {
        "GET /health",
        "POST /auth/login",
    }


# 401: who are you? Asked before anything else, so before the body is even read


@pytest.mark.parametrize("op", PROTECTED, ids=lambda o: o.name)
def test_without_a_token_every_protected_operation_is_401(wire: Wire, op: Operation) -> None:
    body: dict[str, Any] = {"json": {}} if op.has_body else {}
    assert_a_problem(ask(wire.client(), op, **body), 401, "UNAUTHENTICATED")


@pytest.mark.parametrize("op", PROTECTED, ids=lambda o: o.name)
def test_with_garbage_in_place_of_a_token_it_is_401_and_the_body_is_not_judged(
    wire: Wire, op: Operation
) -> None:
    garbage = wire.client("not.a.token")
    assert_a_problem(ask(garbage, op, content=b"{not json" if op.has_body else None), 401)


HEADERS = [
    "Bearer",
    "Bearer",
    "Basic dXNlcjpwYXNz",
    "Token abc",
    "Bearer one two",
    "Bearer  TOKEN",  # two spaces
    "bearer TOKEN",
    "BEARER TOKEN",
    "TOKEN",
]


@pytest.mark.parametrize("header", HEADERS)
@pytest.mark.parametrize("path", ["/auth/me", "/overview"])
def test_only_the_exact_bearer_form_is_accepted(wire: Wire, path: str, header: str) -> None:
    value = header.replace("TOKEN", wire.staff_token)
    with wire.client(Authorization=value) as client:
        assert_a_problem(client.get(path), 401, "UNAUTHENTICATED")


def test_a_token_from_before_a_version_bump_is_refused_over_the_wire(
    wire: Wire, ward: Ward
) -> None:
    """The token is valid by signature and age; only the user's token_version says it is old."""
    with ward.engine.begin() as connection:
        connection.execute(
            text("UPDATE app_user SET token_version = token_version + 1 WHERE id = :id"),
            {"id": NURSE_W1.user_id},
        )
    with wire.client(wire.staff_token) as client:
        assert_a_problem(client.get("/auth/me"), 401, "UNAUTHENTICATED")
    with wire.client(ward.token(NURSE_W1, version=1)) as client:
        assert client.get("/auth/me").status_code == 200


@pytest.mark.parametrize("path", ["/auth/me", "/overview"])
def test_the_exact_bearer_form_is_accepted(wire: Wire, path: str) -> None:
    with wire.client(wire.staff_token) as client:
        assert client.get(path).status_code == 200


# 403: a token of the wrong kind. A monitor's credential is for /ingest and nothing else


@pytest.mark.parametrize("op", USER_OPERATIONS, ids=lambda o: o.name)
def test_a_monitor_credential_is_403_on_every_staff_operation(wire: Wire, op: Operation) -> None:
    body: dict[str, Any] = {"json": {}} if op.has_body else {}
    assert_a_problem(ask(wire.client(wire.device_token), op, **body), 403, "FORBIDDEN")


@pytest.mark.parametrize("op", DEVICE_OPERATIONS, ids=lambda o: o.name)
def test_a_staff_token_is_403_on_every_ingest_operation(wire: Wire, op: Operation) -> None:
    body: dict[str, Any] = {"json": {}} if op.has_body else {}
    assert_a_problem(ask(wire.client(wire.staff_token), op, **body), 403, "FORBIDDEN")


# Whatever a signed in user sends, the answer is one the spec lists and nothing leaks


BODIES: dict[str, dict[str, Any]] = {
    "no body": {},
    "empty object": {"json": {}},
    "a list": {"json": [1, 2, 3]},
    "null": {"json": None},
    "text": {"content": b"just text", "headers": {"content-type": "text/plain"}},
    "broken json": {"content": b'{"a":', "headers": {"content-type": "application/json"}},
    "unknown fields": {"json": {"nope": 1, "also": [True]}},
    "deep nesting": {"json": {"a": {"b": {"c": {"d": {"e": [[[[1]]]]}}}}}},
    "huge string": {"json": {"mrn": "x" * 100_000, "name": "y" * 100_000}},
    "wrong types": {"json": {"mrn": 5, "bed_id": [], "serial": {}, "kind": 1.5}},
}


@pytest.mark.parametrize("body", BODIES)
@pytest.mark.parametrize("op", USER_OPERATIONS, ids=lambda o: o.name)
def test_nothing_a_user_sends_gives_a_500_a_stack_trace_or_an_answer_the_spec_lacks(
    wire: Wire, op: Operation, body: str
) -> None:
    """Existing ids are not needed: a request that is wrong in any way must be refused cleanly
    before it gets anywhere that could fail (api.md: the order of checks is fixed)."""
    response = ask(wire.client(wire.staff_token), op, **BODIES[body])
    assert response.status_code < 500, response.text
    assert not any(leak in response.text for leak in LEAKS), response.text
    if response.status_code >= 400:
        assert response.headers["content-type"].split(";")[0] == PROBLEM


WITH_AN_ID = [o for o in USER_OPERATIONS if "{" in o.template]


@pytest.mark.parametrize("op", WITH_AN_ID, ids=lambda o: o.name)
def test_an_id_that_does_not_exist_is_404_or_a_refusal_never_a_success(
    wire: Wire, op: Operation
) -> None:
    body: dict[str, Any] = {"json": {"patient_id": str(uuid.uuid4()), "bed_id": str(uuid.uuid4())}}
    response = ask(wire.client(wire.staff_token), op, **(body if op.has_body else {}))
    assert response.status_code in (400, 403, 404, 409), response.text


# The transport: what only a real connection can show


def test_a_path_that_is_not_in_the_spec_is_404_as_a_problem(wire: Wire) -> None:
    with wire.client(wire.staff_token) as client:
        assert_a_problem(client.get("/no-such-thing"), 404, "NOT_FOUND")
        assert_a_problem(client.get("/sessions/"), 404)


def test_a_method_the_path_does_not_have_is_405_as_a_problem_with_an_allow_header(
    wire: Wire,
) -> None:
    with wire.client(wire.staff_token) as client:
        response = client.request("DELETE", "/overview")
        assert_a_problem(response, 405, "METHOD_NOT_ALLOWED")
        assert "GET" in response.headers["allow"]


def test_one_connection_serves_many_requests_one_after_the_other(wire: Wire) -> None:
    with wire.client(wire.staff_token) as client:
        statuses = [client.get("/health").status_code for _ in range(60)]
        assert statuses == [200] * 60
        assert client.get("/auth/me").status_code == 200


def test_a_batch_over_1_mb_is_413_before_it_is_read_and_the_connection_still_works(
    wire: Wire,
) -> None:
    with wire.client(wire.device_token) as client:
        too_big = client.post("/ingest/batches", content=b"x" * 1_100_000)
        assert_a_problem(too_big, 413, "BATCH_TOO_LARGE")
    with wire.client(wire.device_token) as fresh:
        assert fresh.get("/ingest/pairings").status_code == 200


def test_a_header_value_of_100_kb_is_refused_by_the_server_not_answered_with_a_500(
    wire: Wire,
) -> None:
    with wire.client(wire.staff_token, **{"X-Junk": "j" * 100_000}) as client:
        try:
            status = client.get("/overview").status_code
        except httpx.HTTPError:  # the server may also just close the connection
            return
        assert status < 500


def test_every_answer_has_a_content_type_and_no_server_version_in_the_headers(wire: Wire) -> None:
    with wire.client(wire.staff_token) as client:
        for path in ("/health", "/overview", "/no-such-thing"):
            response = client.get(path)
            assert response.headers["content-type"].startswith("application/")
            assert not re.search(r"\d+\.\d+", response.headers.get("server", ""))
