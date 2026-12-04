"""Every answer the API gives in a test is checked against docs/openapi.yaml (d255).

`Ward.client` hangs `Contract.check` on each response, so the ~800 existing API tests double as
contract tests: the status code must be one the spec lists for that operation, the content type
one it lists for that status, and the JSON body must validate against its schema. A test that
fails here shows the operation, the status and the first schema error.

The check is stricter than the spec on one point: a field the spec does not declare fails it.
The spec stays open for clients (a v1 client ignores fields it does not know, so adding one is
not a breaking change); the server is held to sending only what is written down. `closed()`
adds `unevaluatedProperties: false` to each object the answer holds, at the place where it is
used, so a schema extended with allOf (Device plus `credential`) keeps its own fields.

What it cannot see: a field the spec marks optional and the code never sends, and answers no test
asks for. tests/test_openapi_contract.py covers what is served and the enums.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from jsonschema.exceptions import ValidationError
from openapi_schema_validator import OAS31Validator

PREFIX = "/api/v1"


@dataclass
class Contract:
    spec: dict[str, Any]
    routes: list[tuple[re.Pattern[str], str]] = field(default_factory=list)
    validators: dict[tuple[str, ...], OAS31Validator] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> Contract:
        contract = cls(yaml.safe_load(path.read_text(encoding="utf-8")))
        templates = sorted(contract.spec["paths"], key=lambda t: (t.count("{"), -len(t)))
        for template in templates:
            pattern = re.sub(r"\{[^}]+\}", "[^/]+", template)
            contract.routes.append((re.compile(f"^{pattern}$"), template))
        return contract

    def resolve(self, node: dict[str, Any], pointer: list[str]) -> tuple[dict[str, Any], list[str]]:
        while "$ref" in node:
            pointer = node["$ref"].removeprefix("#/").split("/")
            target: Any = self.spec
            for part in pointer:
                target = target[part]
            node = target
        return node, pointer

    def check(self, method: str, url_path: str, status: int, content_type: str,
              body: bytes) -> list[str]:  # fmt: skip
        path = url_path.removeprefix(PREFIX)
        where = f"{method} {path} -> {status}"
        template = next((t for pattern, t in self.routes if pattern.match(path)), None)
        if template is None:
            return [] if status == 404 else [f"{where}: path not in the spec"]
        operation = self.spec["paths"][template].get(method.lower())
        if operation is None:
            return [] if status == 405 else [f"{where}: method not in the spec for {template}"]
        responses = operation.get("responses", {})
        code = next((c for c in (str(status), f"{str(status)[0]}XX", "default") if c in responses),
                    None)  # fmt: skip
        if code is None:
            return [f"{where}: status not in the spec for {method} {template} "
                    f"(spec: {sorted(responses)})"]  # fmt: skip
        declared, pointer = self.resolve(
            responses[code], ["paths", template, method.lower(), "responses", code]
        )
        content = declared.get("content")
        if not content:
            return [] if not body else [f"{where}: a body where the spec has none"]
        media = content_type.split(";")[0].strip()
        if media not in content:
            return [f"{where}: content type {media!r}, spec has {sorted(content)}"]
        schema = content[media].get("schema")
        if schema is None or not media.endswith("json"):
            return []
        try:
            document = json.loads(body)
        except ValueError:
            return [f"{where}: body is not JSON"]
        key = (*pointer, media)
        validator = self.validators.get(key)
        if validator is None:
            validator = OAS31Validator(closed(self.inline(schema)))
            self.validators[key] = validator
        try:
            validator.validate(document)
        except ValidationError as error:
            at = "/".join(str(p) for p in error.absolute_path) or "(root)"
            return [f"{where}: body at {at}: {error.message[:200]}"]
        return []

    def inline(self, node: Any, seen: tuple[str, ...] = ()) -> Any:
        """A copy of a schema with every $ref replaced by what it points to."""
        if isinstance(node, list):
            return [self.inline(item, seen) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            ref = node["$ref"]
            if ref in seen:
                raise ValueError(f"recursive schema at {ref}; closed() cannot inline it")
            target, _ = self.resolve({"$ref": ref}, [])
            rest = {k: v for k, v in node.items() if k != "$ref"}
            merged = {**copy.deepcopy(target), **rest}
            return self.inline(merged, (*seen, ref))
        return {key: self.inline(value, seen) for key, value in node.items()}


CHILDREN = ("properties", "patternProperties")
IN_PLACE = ("allOf", "oneOf", "anyOf")


def closed(schema: Any) -> Any:
    """The schema of one value, with every object in it refusing fields the spec does not name."""
    if not isinstance(schema, dict):
        return schema
    node = in_place(schema)
    free_form = node.get("type") == "object" and not any(k in node for k in (*CHILDREN, *IN_PLACE))
    if not free_form and not {"additionalProperties", "unevaluatedProperties"} & set(node):
        node["unevaluatedProperties"] = False
    return node


def in_place(schema: dict[str, Any]) -> dict[str, Any]:
    """Close the values inside this one (properties, items), not this one: an allOf member must
    not refuse the fields its siblings add. unevaluatedProperties on the parent sees them all."""
    node = dict(schema)
    for key in CHILDREN:
        if isinstance(node.get(key), dict):
            node[key] = {name: closed(sub) for name, sub in node[key].items()}
    if isinstance(node.get("items"), dict):
        node["items"] = closed(node["items"])
    if isinstance(node.get("prefixItems"), list):
        node["prefixItems"] = [closed(sub) for sub in node["prefixItems"]]
    if isinstance(node.get("additionalProperties"), dict):
        node["additionalProperties"] = closed(node["additionalProperties"])
    for key in IN_PLACE:
        if isinstance(node.get(key), list):
            node[key] = [in_place(sub) if isinstance(sub, dict) else sub for sub in node[key]]
    return node
