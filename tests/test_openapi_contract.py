"""docs/openapi.yaml against the app: what the spec promises exists, and the code allows no value
the spec does not.

F-09: seven operations were in the spec and answered 404, with nothing saying they were planned.
F-08 said a check compared the enums of the code with the spec; there was none until d252.
"""

from typing import Any

import pytest
import yaml

from pulseguard.api.app import create_app
from tests.conftest import ROOT

pytestmark = pytest.mark.meta

SPEC: dict[str, Any] = yaml.safe_load((ROOT / "docs" / "openapi.yaml").read_text(encoding="utf-8"))
METHODS = {"get", "post", "put", "patch", "delete"}
PREFIX = "/api/v1"


@pytest.fixture(scope="module")
def generated() -> dict[str, Any]:
    """The OpenAPI document FastAPI builds from the routes and models; no database is touched."""
    return create_app().openapi()


def operations(paths: dict[str, Any]) -> set[tuple[str, str]]:
    return {(method, path) for path, item in paths.items() for method in item if method in METHODS}


def served(generated: dict[str, Any]) -> set[tuple[str, str]]:
    return {(m, p.removeprefix(PREFIX)) for m, p in operations(generated["paths"])}


def planned() -> set[tuple[str, str]]:
    return {
        (method, path)
        for path, item in SPEC["paths"].items()
        for method, operation in item.items()
        if method in METHODS and operation.get("x-planned")
    }


def test_every_operation_in_the_spec_is_served_or_marked_planned(generated: dict[str, Any]) -> None:
    missing = operations(SPEC["paths"]) - served(generated) - planned()
    assert missing == set(), f"in openapi.yaml, answered 404, not marked x-planned: {missing}"


def test_an_operation_marked_planned_is_not_served_yet(generated: dict[str, Any]) -> None:
    """When it is built, the mark has to go, so the spec never says planned for a served route."""
    assert planned() & served(generated) == set()


def test_every_served_operation_is_in_the_spec(generated: dict[str, Any]) -> None:
    assert served(generated) - operations(SPEC["paths"]) == set()


def test_a_planned_mark_says_when_or_why() -> None:
    for path, item in SPEC["paths"].items():
        for method, operation in item.items():
            if method in METHODS and "x-planned" in operation:
                mark = operation["x-planned"]
                assert isinstance(mark, str) and mark.strip(), (method, path)


def enum_sets(node: Any) -> list[frozenset[str]]:
    found: list[frozenset[str]] = []
    if isinstance(node, dict):
        if "enum" in node:
            found.append(frozenset(str(v) for v in node["enum"] if v is not None))
        for value in node.values():
            found += enum_sets(value)
    elif isinstance(node, list):
        for value in node:
            found += enum_sets(value)
    return found


def test_every_enum_the_code_declares_is_an_enum_of_the_spec_with_the_same_values(
    generated: dict[str, Any],
) -> None:
    """A value the code accepts or returns that the spec does not name, or the reverse, fails here.

    Enums are matched by their values, because the code's model names differ from the spec's.
    A value set the code changed (one value added or removed) matches no spec enum and fails.
    Not covered: values the code types as plain `str`, such as the refusal codes of a batch;
    the API tests of d255 check those in the answers themselves.
    """
    in_spec = set(enum_sets(SPEC["components"]))
    in_code = set(enum_sets(generated["components"]))
    assert in_code - in_spec == set()


def test_the_spec_itself_is_valid_openapi_3_1() -> None:
    """d255 found a description with a comma that YAML split into a property named
    `shown once`; a valid spec is the floor under every other check here."""
    from openapi_spec_validator import validate

    validate(SPEC)
