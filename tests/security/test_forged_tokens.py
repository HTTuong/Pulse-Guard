"""Forged, stale and borrowed credentials against every route (REQ-ACC-01).

`tests/access/test_tokens.py` checks the token code and `test_login.py` a few routes. Here each bad
token is tried on every route of the matrix, because a check that is right in `/auth/me` and
missing in one route is the failure that matters. A refused request must also change nothing."""

import base64
import json
from datetime import timedelta

import jwt
import pytest

from pulseguard.access import tokens
from tests.access.test_matrix import Scene, probes, snapshot
from tests.conftest import TEST_JWT_SECRET
from tests.ward import ADMIN, NURSE_W1

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-ACC-01")]

OTHER_SECRET = "another-secret-that-is-long-enough-0123456789"


def b64(data: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


def good_claims(scene: Scene, **changes: object) -> dict[str, object]:
    now = scene.ward.clock.now()
    claims: dict[str, object] = {
        "sub": str(NURSE_W1.user_id),
        "ver": 0,
        "iss": tokens.ISSUER,
        "aud": tokens.AUDIENCE,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=8)).timestamp()),
    }
    return claims | changes


def sign(claims: dict[str, object], secret: str = TEST_JWT_SECRET) -> str:
    return jwt.encode(claims, secret, algorithm="HS256")


def bad_tokens(scene: Scene) -> dict[str, str]:
    now = scene.ward.clock.now()
    valid = sign(good_claims(scene))
    head, body, signature = valid.split(".")
    sig = signature
    admin_claims = good_claims(scene, sub=str(ADMIN.user_id))
    return {
        "signed with another secret": sign(good_claims(scene), OTHER_SECRET),
        "alg none": f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64(good_claims(scene))}.",
        "alg none with a signature": f"{b64({'alg': 'none'})}.{b64(good_claims(scene))}.{sig}",
        "HS512 with the right secret": jwt.encode(good_claims(scene), TEST_JWT_SECRET, "HS512"),
        "another user's id, same signature": f"{head}.{b64(admin_claims)}.{signature}",
        "version raised, same signature": f"{head}.{b64(good_claims(scene, ver=5))}.{signature}",
        "cut short": valid[:-5],
        "signature removed": f"{head}.{body}.",
        "only the header": head,
        "expired a second ago": sign(
            good_claims(
                scene,
                iat=int((now - timedelta(hours=8, seconds=1)).timestamp()),
                exp=int((now - timedelta(seconds=1)).timestamp()),
            )
        ),
        "issued in the future": sign(
            good_claims(
                scene,
                iat=int((now + timedelta(hours=1)).timestamp()),
                exp=int((now + timedelta(hours=9)).timestamp()),
            )
        ),
        "lifetime of a year": sign(
            good_claims(scene, exp=int((now + timedelta(days=365)).timestamp()))
        ),
        "wrong audience": sign(good_claims(scene, aud="pulseguard-device")),
        "wrong issuer": sign(good_claims(scene, iss="someone-else")),
        "no expiry": sign({k: v for k, v in good_claims(scene).items() if k != "exp"}),
        "user that does not exist": sign(
            good_claims(scene, sub="30000000-0000-0000-0000-0000000000ff")
        ),
        "subject that is not an id": sign(good_claims(scene, sub="admin")),
        "version as text": sign(good_claims(scene, ver="0")),
        "a sensor serial": "SN-PO-0001",
        "the word null": "null",
    }


def test_every_bad_token_is_401_on_every_route_and_changes_nothing(scene: Scene) -> None:
    ward = scene.ward
    before = snapshot(ward)
    wrong: list[str] = []
    for name, token in bad_tokens(scene).items():
        client = ward.as_token(token)
        for method, path, body, _expected in probes(scene):
            if path == "/health":
                continue
            response = client.request(method, f"/api/v1{path}", json=body)
            # On ingest a token that is correctly signed but names nobody is told "this is a staff
            # token" (403) before anyone is looked up; either way it is refused.
            refused = (401, 403) if path.startswith("/ingest") else (401,)
            if response.status_code not in refused:
                wrong.append(f"{name}: {method} {path} -> {response.status_code}")
    assert wrong == []
    assert snapshot(ward) == before


def test_a_claim_of_a_role_in_the_token_is_not_believed(scene: Scene) -> None:
    """A nurse's token that says it is an admin (signed correctly, as if the secret had leaked into
    a bug that copies claims): the role comes from the database, so /users is still 403."""
    token = sign(good_claims(scene, role="ADMIN", unit_ids=["x"], roles=["ADMIN"]))
    client = scene.ward.as_token(token)
    assert client.get("/api/v1/auth/me").json()["role"] == "NURSE"
    response = client.post(
        "/api/v1/users",
        json={
            "email": "intruder@example.com",
            "display_name": "X",
            "role": "ADMIN",
            "password": "long enough password",
            "unit_codes": [],
        },
    )
    assert response.status_code == 403
