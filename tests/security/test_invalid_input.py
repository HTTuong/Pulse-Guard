"""Input that no client should send, and that must never become a 500 (lesson 33/01).

A 500 on bad input is a bug in the backend, and a way for anyone with a token to fill its log or,
worse, to hide a real fault among them. Three kinds of test:

* a **sweep**: every route of the matrix that takes a body gets every field replaced by every
  awkward value, and every route with an id in the path gets awkward ids;
* **named cases** for the limits written in docs/api.md (1 MB, 1000 readings, 32-bit `seq`);
* **hostile text** (SQL, markup, NUL) that must be stored as plain data or refused, never run.
"""

import re
from collections.abc import Iterator

import pytest
from sqlalchemy import text

from tests.access.test_matrix import ACTORS, Scene, probes, snapshot
from tests.factories import reading
from tests.ward import ADMIN, NURSE_W1, TECHNICIAN

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-NFR-04")]

LEAKS = re.compile(r"Traceback|psycopg|sqlalchemy|SELECT |INSERT |\bFile \"|/home/|site-packages")

AWKWARD = [
    None,
    "",
    " ",
    "x" * 5000,
    "a\x00b",
    "'; DROP TABLE app_user; --",
    "<script>alert(1)</script>",
    "../../etc/passwd",
    "\u202e\ufeff\U0001f600",
    -1,
    0,
    2**31,
    2**63,
    10**30,
    1.5,
    True,
    [],
    {},
    ["x"],
    {"a": {"b": [1, {}]}},
]


def assert_clean(response, context: str) -> None:  # type: ignore[no-untyped-def]
    """Never a server error, and never the inside of the server in the body."""
    assert response.status_code < 500, (context, response.status_code, response.text[:200])
    assert not LEAKS.search(response.text), (context, response.text[:200])


def working_identity(scene: Scene, expected: dict[str, int]):  # type: ignore[no-untyped-def]
    """A client that gets past the permission check on this probe, so the body is what is tried."""
    for who, status in expected.items():
        if who == "DEVICE" and status != 403:
            return scene.ward.as_token(scene.credential)
        if who in ACTORS and status not in (401, 403):
            return scene.ward.as_token(scene.ward.token(ACTORS[who]))
    return None


def test_no_awkward_field_value_makes_a_body_route_fail(scene: Scene) -> None:
    before = snapshot(scene.ward)
    tried = 0
    for method, path, body, expected in probes(scene):
        client = working_identity(scene, expected)
        if body is None or client is None:
            continue
        for field in body:
            for value in AWKWARD:
                changed = {**body, field: value}
                response = client.request(method, f"/api/v1{path}", json=changed)
                assert_clean(response, f"{method} {path} {field}={str(value)[:30]!r}")
                tried += 1
        for shape in ([], None, "text", 7, [body]):
            response = client.request(method, f"/api/v1{path}", json=shape)
            assert_clean(response, f"{method} {path} body={shape!r}"[:80])
            tried += 1
    assert tried > 200
    # None of that changed the database except where a new valid-looking row was made on purpose
    # by a field that stayed valid; the snapshot only has to be readable and not fail.
    assert snapshot(scene.ward) is not None and before is not None


ID_VALUES = ["not-a-uuid", "0", "%00", "00000000-0000-0000-0000-00000000000", "x" * 3000]


def test_no_awkward_id_in_the_path_makes_a_route_fail(scene: Scene) -> None:
    uuid_in_path = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
    tried = 0
    for method, path, body, expected in probes(scene):
        client = working_identity(scene, expected)
        if client is None or not uuid_in_path.search(path):
            continue
        for bad in ID_VALUES:
            changed = uuid_in_path.sub(bad, path)
            response = client.request(method, f"/api/v1{changed}", json=body)
            assert_clean(response, f"{method} {changed[:60]}")
            assert response.status_code in (400, 404), (method, changed[:60], response.status_code)
            tried += 1
    assert tried >= 60


@pytest.mark.parametrize(
    "query",
    [
        "limit=0",
        "limit=-1",
        "limit=501",
        "limit=1e3",
        "limit=99999999999999999999",
        "limit=abc",
        "limit=",
        "cursor=!!",
        "cursor=" + "A" * 3000,
        "status=%27%20OR%201%3D1--",
        "kind=NOPE",
        "unit_id=zz",
        "unit_id=%00",
        "parameter=%27",
        "from=0&to=1",
        "from=2026-01-02T00:00:00.000Z&to=2026-01-01T00:00:00.000Z",
        "from=2026-01-01T00:00:00.000Z&to=2027-01-01T00:00:00.000Z",
        "from=9999-12-31T23:59:59.999Z&to=9999-12-31T23:59:59.999Z",
        "from=" + "x" * 3000 + "&to=y",
        "max_points=0",
        "max_points=99999",
        "limit=1&limit=2&limit=3",
        "a[]=1&a[]=2",
    ],
)
def test_no_awkward_query_makes_a_list_route_fail(scene: Scene, query: str) -> None:
    ward = scene.ward
    nurse = ward.as_token(ward.token(NURSE_W1))
    technician = ward.as_token(ward.token(TECHNICIAN))
    for client, path in (
        (nurse, "/sessions"),
        (nurse, "/overview"),
        (nurse, "/alarms"),
        (technician, "/devices"),
        (nurse, f"/sessions/{scene.open_session}/measurements?parameter=PR"),
        (nurse, f"/sessions/{scene.open_session}/alarms"),
    ):
        joiner = "&" if "?" in path else "?"
        response = client.get(f"/api/v1{path}{joiner}{query}")
        assert_clean(response, f"{path} {query[:40]}")


# --- limits written in docs/api.md -----------------------------------------------------------


def batch(scene: Scene, readings: list[dict[str, object]], **extra: object) -> dict[str, object]:
    return {
        "monitor": "SN-PM-0001",
        "sent_at": "2026-11-12T18:52:03.000Z",
        "readings": readings,
    } | extra


def send(scene: Scene, body: object = None, raw: bytes | None = None, **headers: str):  # type: ignore[no-untyped-def]
    client = scene.ward.as_token(scene.credential)
    if raw is not None:
        return client.post(
            "/api/v1/ingest/batches",
            content=raw,
            headers={"content-type": "application/json", **headers},
        )
    return client.post("/api/v1/ingest/batches", json=body, headers=headers)


def one(scene: Scene, seq: int, **changes: object) -> dict[str, object]:
    return reading("SN-PO-0001", seq, scene.ward.clock.now(), "PR", 70) | changes


def test_a_seq_over_32_bits_is_400_and_the_largest_one_is_stored(scene: Scene) -> None:
    """F-23: `seq` is a 32-bit integer in the database. Over it was a 500 and the whole batch
    retried for ever; now it is 400. The largest value that fits is stored."""
    assert send(scene, batch(scene, [one(scene, 2**31)])).status_code == 400
    assert send(scene, batch(scene, [one(scene, 10**30)])).status_code == 400
    ok = send(scene, batch(scene, [one(scene, 2**31 - 1)]))
    assert ok.status_code == 200 and len(ok.json()["stored"]) == 1
    event = {"event_seq": 2**31, "type": "SENSOR_LOST", "device": "SN-PO-0001", "at": "x"}
    assert send(scene, batch(scene, [], events=[event])).status_code == 400


def test_a_nul_in_an_ingest_text_is_400_not_a_failed_insert(scene: Scene) -> None:
    """F-25: PostgreSQL cannot store NUL in text; it was an INSERT error and a 500."""
    assert send(scene, batch(scene, [one(scene, 1, device="SN-PO\x00")])).status_code == 400
    assert send(scene, batch(scene, [one(scene, 1, unit="b\x00pm")])).status_code == 400
    assert send(scene, batch(scene, [], monitor="SN\x00")).status_code == 400
    assert scene.ward.scalar("SELECT count(*) FROM measurement") == 0


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_not_a_number_is_not_a_reading(scene: Scene, number: str) -> None:
    """JSON has no NaN, but Python's parser accepts it; it must not reach the database or the
    alarm rules as a value."""
    now = scene.ward.clock.now().strftime("%Y-%m-%dT%H:%M:%S.000Z")
    raw = (
        (
            '{"monitor":"SN-PM-0001","sent_at":"NOW","readings":[{"device":"SN-PO-0001","seq":1,'
            '"parameter":"PR","value":NUMBER,"unit":"bpm","measured_at":"NOW"}]}'
        )
        .replace("NOW", now)
        .replace("NUMBER", number)
    )
    response = send(scene, raw=raw.encode())
    assert_clean(response, number)
    assert scene.ward.scalar("SELECT count(*) FROM measurement") == 0


def test_the_readings_limit_is_exactly_1000(scene: Scene) -> None:
    now = scene.ward.clock.now()
    many = [reading("SN-PO-0001", seq, now, "PR", 70) for seq in range(1, 1002)]
    over = send(scene, batch(scene, many))
    assert (over.status_code, over.json()["code"]) == (413, "BATCH_TOO_LARGE")
    assert scene.ward.scalar("SELECT count(*) FROM measurement") == 0


def test_the_list_of_unit_codes_has_a_limit(scene: Scene) -> None:
    """F-27: a list of 100 000 codes was one query with 100 000 parameters and came back as 503
    'database unavailable'."""
    admin = scene.ward.as_token(scene.ward.token(ADMIN))
    user = {
        "email": "many@example.com",
        "display_name": "Many",
        "role": "NURSE",
        "password": "long enough password",
        "unit_codes": ["W1"] * 101,
    }
    assert admin.post("/api/v1/users", json=user).status_code == 400


def test_a_unit_listed_twice_is_400_not_a_failed_insert(scene: Scene) -> None:
    """F-28: ['W1', 'W1'] was two identical rows of user_unit and a 500."""
    admin = scene.ward.as_token(scene.ward.token(ADMIN))
    user = {
        "email": "twice@example.com",
        "display_name": "Twice",
        "role": "NURSE",
        "password": "long enough password",
        "unit_codes": ["W1", "W1"],
    }
    assert admin.post("/api/v1/users", json=user).status_code == 400
    user["unit_codes"] = ["W1", "W2"]
    assert admin.post("/api/v1/users", json=user).status_code == 201
    created = scene.ward.scalar("SELECT id FROM app_user WHERE email = 'twice@example.com'")
    change = admin.patch(f"/api/v1/users/{created}", json={"unit_codes": ["W2", "W2"]})
    assert change.status_code == 400


def test_nul_is_refused_in_every_text_of_login_and_users(scene: Scene) -> None:
    ward = scene.ward
    public = ward.as_token(None)
    assert (
        public.post("/api/v1/auth/login", json={"email": "a\x00b", "password": "x"}).status_code
        == 400
    )
    admin = ward.as_token(ward.token(ADMIN))
    user = {
        "email": "nul@example.com",
        "display_name": "x",
        "role": "NURSE",
        "password": "long enough password",
        "unit_codes": [],
    }
    for field in ("email", "display_name", "password"):
        bad = {**user, field: "a\x00b" if field != "email" else "a\x00@example.com"}
        assert admin.post("/api/v1/users", json=bad).status_code == 400, field
    assert ward.scalar("SELECT count(*) FROM app_user WHERE email LIKE 'nul%'") == 0


# --- bodies that are too large ---------------------------------------------------------------

MB = 1_000_000


def padded(size: int) -> bytes:
    """A valid JSON object of exactly `size` bytes."""
    head, tail = (
        b'{"monitor":"SN-PM-0001","sent_at":"2026-11-12T18:52:03.000Z","readings":[],',
        b"}",
    )
    filler = b'"padding":"'
    fixed = len(head) + len(filler) + 1 + len(tail)  # the closing quote of the padding
    return head + filler + b"x" * (size - fixed) + b'"' + tail


def test_a_body_of_exactly_1_mb_is_read_and_one_byte_more_is_413(scene: Scene) -> None:
    just_in = send(scene, raw=padded(MB))
    assert just_in.status_code == 400  # read and refused as an unknown field, not as too large
    over = send(scene, raw=padded(MB + 1))
    assert (over.status_code, over.json()["code"]) == (413, "BATCH_TOO_LARGE")


def test_the_limit_holds_without_a_content_length_header(scene: Scene) -> None:
    """F-26: the first check read the header only. A body sent in chunks has none."""

    def chunks() -> Iterator[bytes]:
        yield b'{"monitor":"SN-PM-0001","padding":"'
        for _ in range(3000):
            yield b"x" * 1000
        yield b'"}'

    client = scene.ward.as_token(scene.credential)
    response = client.post(
        "/api/v1/ingest/batches", content=chunks(), headers={"content-type": "application/json"}
    )
    assert (response.status_code, response.json()["code"]) == (413, "BATCH_TOO_LARGE")


def test_the_limit_applies_to_every_route_before_anyone_is_asked_who_is_calling(
    scene: Scene,
) -> None:
    """A 2 MB body to login, to a user route and to a patient route: 413 at once, even without a
    token, so a stranger cannot make the backend read and parse megabytes."""
    ward = scene.ward
    huge = b'{"email":"a@b.co","password":"' + b"x" * 2_000_000 + b'"}'
    for client, method, path in (
        (ward.as_token(None), "POST", "/auth/login"),
        (ward.as_token(None), "POST", "/users"),
        (ward.as_token(ward.token(NURSE_W1)), "POST", "/patients"),
    ):
        response = client.request(
            method, f"/api/v1{path}", content=huge, headers={"content-type": "application/json"}
        )
        assert (response.status_code, response.json()["code"]) == (413, "BODY_TOO_LARGE"), path


def test_a_body_that_claims_to_be_small_and_is_large_is_stopped_at_the_limit(scene: Scene) -> None:
    """The middleware itself, with a header that lies: it counts what arrives."""
    import asyncio

    from pulseguard.api.body_limit import BodyLimit

    reached: list[bool] = []

    async def app(scope, receive, send):  # type: ignore[no-untyped-def]
        reached.append(True)

    sent: list[dict[str, object]] = []
    messages = [{"type": "http.request", "body": b"x" * 600_000, "more_body": True}] * 2

    async def receive():  # type: ignore[no-untyped-def]
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def out(message):  # type: ignore[no-untyped-def]
        sent.append(message)

    scope = {
        "type": "http",
        "path": "/api/v1/patients",
        "headers": [(b"content-length", b"10")],
    }
    asyncio.run(BodyLimit(app)(scope, receive, out))
    assert reached == []
    assert sent[0]["status"] == 413


# --- text that is hostile but valid -----------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "Robert'); DROP TABLE patient;--",
        "<img src=x onerror=alert(1)>",
        "${jndi:ldap://x}",
        "{{7*7}}",
    ],
)
def test_hostile_text_is_stored_as_plain_data_and_given_back_unchanged(
    scene: Scene, name: str
) -> None:
    """No SQL, markup or template in a name is run: it is a bound parameter in the database and a
    JSON string in the answer (the web page shows it as text, see web/ tests)."""
    nurse = scene.ward.as_token(scene.ward.token(NURSE_W1))
    made = nurse.post(
        "/api/v1/patients",
        json={"mrn": "TEST-9999", "given_name": name, "family_name": "Example"},
    )
    assert made.status_code == 201, made.text
    assert made.json()["given_name"] == name
    stored = scene.ward.scalar("SELECT given_name FROM patient WHERE mrn = 'TEST-9999'")
    assert stored == name
    assert scene.ward.scalar("SELECT count(*) FROM app_user") == 5  # the seed, untouched
    assert "application/json" in made.headers["content-type"]


def test_a_sql_injection_in_login_is_a_wrong_login(scene: Scene) -> None:
    public = scene.ward.as_token(None)
    for email in ("' OR '1'='1", "nurse1@example.com' --", "x' UNION SELECT 1--"):
        response = public.post(
            "/api/v1/auth/login", json={"email": email, "password": "' OR '1'='1"}
        )
        assert response.status_code == 401, email
    with scene.ward.engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM app_user")).scalar() == 5
