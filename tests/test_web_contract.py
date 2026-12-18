"""The TypeScript types of the central view (web/src/api.ts) are written by hand. Lesson 28/01's
first run in a real browser found that `Me` had the wrong fields (the backend sends `user_id` and
`unit_ids`); this check makes that kind of mistake fail without a browser: every field the view
reads must exist in docs/openapi.yaml, and a field the view takes as always there must be required
there."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.meta

ROOT = Path(__file__).resolve().parents[1]
API_TS = (ROOT / "web" / "src" / "api.ts").read_text("utf-8")
SPEC = yaml.safe_load((ROOT / "docs" / "openapi.yaml").read_text("utf-8"))
SCHEMAS = SPEC["components"]["schemas"]


def ts_fields(interface: str) -> dict[str, bool]:
    """Field name -> True when it is optional (`name?:`), for the top level of an interface."""
    body = re.search(rf"export interface {interface} \{{\n(.*?)\n\}}", API_TS, re.S)
    assert body, f"interface {interface} not found in web/src/api.ts"
    fields: dict[str, bool] = {}
    depth = 0
    for line in body.group(1).splitlines():
        if depth == 0:
            found = re.match(r"  (\w+)(\??):", line)
            if found:
                fields[found.group(1)] = found.group(2) == "?"
        depth += line.count("{") - line.count("}")
    return fields


def resolve(schema: dict[str, Any]) -> dict[str, Any]:
    if "$ref" in schema:
        return resolve(SCHEMAS[schema["$ref"].rsplit("/", 1)[1]])
    if "allOf" in schema:
        merged: dict[str, Any] = {"properties": {}, "required": []}
        for part in schema["allOf"]:
            part = resolve(part)
            merged["properties"] |= part.get("properties", {})
            merged["required"] += part.get("required", [])
        return merged
    return schema


def response(path: str, method: str = "get") -> dict[str, Any]:
    ok = SPEC["paths"][path][method]["responses"]["200"]
    return resolve(ok["content"]["application/json"]["schema"])


OVERVIEW = response("/overview")
SESSION = OVERVIEW["properties"]["sessions"]["items"]
VITAL = SESSION["properties"]["vitals"]["items"]

HISTORY = response("/sessions/{session_id}/measurements")

CASES = {
    "History": HISTORY,
    "Measurement": resolve(SCHEMAS["Measurement"]),
    "Bucket": resolve(SCHEMAS["Bucket"]),
    "Me": response("/auth/me"),
    "Overview": OVERVIEW,
    "OverviewSession": SESSION,
    "Vital": VITAL,
    "Alarm": resolve(SCHEMAS["Alarm"]),
    "SessionDevice": resolve(SCHEMAS["SessionDevice"]),
    "Unit": resolve(SCHEMAS["Unit"]),
}


@pytest.mark.parametrize("interface", sorted(CASES))
def test_a_field_the_view_reads_exists_in_the_api_and_is_there_when_the_view_counts_on_it(
    interface: str,
) -> None:
    schema = resolve(CASES[interface])
    properties, required = set(schema["properties"]), set(schema.get("required", []))
    for name, optional in ts_fields(interface).items():
        assert name in properties, f"{interface}.{name} is not a field of the API"
        if not optional:
            assert name in required, f"{interface}.{name} is optional in the API but not here"
