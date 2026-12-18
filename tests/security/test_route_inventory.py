"""No route can be added without a row in the authorization matrix (REQ-ACC-01, REQ-ACC-02).

`tests/access/test_matrix.py` tries every route as every kind of caller. It can only protect the
routes it lists, so this test compares its list with the routes the application really has: a new
route with no row fails here, before anyone has to remember the matrix."""

import re

import pytest

from pulseguard.api.app import API_PREFIX
from tests.access.test_matrix import Scene, probes

pytestmark = [pytest.mark.db, pytest.mark.rule("REQ-ACC-02")]

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


# The one operation that needs no token because it is how a token is obtained. Its own tests are
# in tests/access/test_login.py and tests/security/test_invalid_input.py. Adding to this set is
# the decision "this route is public" and belongs in a review.
PUBLIC = {("POST", "/auth/login")}


def template(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


def app_routes(scene: Scene) -> set[tuple[str, str]]:
    """Every operation the application serves, from the schema FastAPI builds out of its routes
    (the router objects are included lazily, so `app.routes` does not list them)."""
    found = set()
    for path, operations in scene.ward.app.openapi()["paths"].items():
        for method in operations:
            found.add((method.upper(), template(path.removeprefix(API_PREFIX))))
    return found


def probed_routes(scene: Scene) -> set[tuple[str, str]]:
    return {
        (method, UUID.sub("{}", path.split("?")[0]))
        for method, path, _body, _expected in probes(scene)
    }


def test_every_route_of_the_application_is_in_the_matrix(scene: Scene) -> None:
    missing = sorted(app_routes(scene) - probed_routes(scene) - PUBLIC)
    assert missing == [], f"routes with no row in tests/access/test_matrix.py: {missing}"


def test_every_row_of_the_matrix_is_a_route_of_the_application(scene: Scene) -> None:
    """The other way round: a row for a route that was renamed or removed tests nothing."""
    extra = sorted(probed_routes(scene) - app_routes(scene))
    assert extra == [], f"rows of the matrix that match no route: {extra}"


def test_the_inventory_notices_a_route_it_does_not_know(scene: Scene) -> None:
    """The check itself works: an extra route is reported."""

    @scene.ward.app.get(f"{API_PREFIX}/secret-report")
    def secret() -> dict[str, str]:  # pragma: no cover - never called
        return {}

    scene.ward.app.openapi_schema = None  # the schema is built once; build it again
    assert ("GET", "/secret-report") in app_routes(scene) - probed_routes(scene)
