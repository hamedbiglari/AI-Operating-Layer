import re
from uuid import uuid4

from fastapi.testclient import TestClient


def _openapi(client: TestClient) -> dict:
    schema = client.app.openapi()
    assert schema and "paths" in schema
    return schema


def _resolve_schema(openapi: dict, schema: dict) -> dict:
    if "$ref" in schema:
        name = schema["$ref"].split("/")[-1]
        return openapi["components"]["schemas"][name]
    if "allOf" in schema:
        merged = {"type": "object", "properties": {}, "required": []}
        for part in schema["allOf"]:
            resolved = _resolve_schema(openapi, part)
            merged["properties"].update(resolved.get("properties", {}))
            merged["required"].extend(resolved.get("required", []))
        return merged
    return schema


def _property_schema(openapi: dict, prop: dict) -> dict:
    prop = _resolve_schema(openapi, prop)
    for key in ("anyOf", "oneOf"):
        if key in prop:
            for option in prop[key]:
                if option.get("type") == "null":
                    continue
                resolved = _resolve_schema(openapi, option)
                if resolved.get("enum") or resolved.get("type"):
                    return resolved
    return prop


def _default_for(openapi: dict, name: str, prop: dict):
    prop = _property_schema(openapi, prop)
    if "enum" in prop and prop["enum"]:
        return prop["enum"][0]
    if "default" in prop:
        return prop["default"]
    typ = prop.get("type")
    if typ == "string":
        if prop.get("format") == "uuid":
            return str(uuid4())
        if prop.get("format") == "date":
            return "2026-01-01"
        if prop.get("format") == "date-time":
            return "2026-01-01T00:00:00Z"
        if "url" in name or "uri" in name:
            return "https://example.com/regression"
        if "email" in name:
            return "regression@example.com"
        return "test"
    if typ == "integer":
        return 1
    if typ == "number":
        return 1.0
    if typ == "boolean":
        return False
    if typ == "array":
        return []
    if typ == "object":
        return {}
    return "test"


def _build_payload(openapi: dict, schema: dict, overrides: dict | None = None) -> dict:
    schema = _resolve_schema(openapi, schema)
    overrides = overrides or {}
    props = schema.get("properties", {})
    payload = {}
    for name in schema.get("required", []):
        if name in overrides:
            payload[name] = overrides[name]
        else:
            payload[name] = _default_for(openapi, name, props.get(name, {}))
    for name, value in overrides.items():
        if name in props:
            payload[name] = value
    return payload


def _find_path(openapi: dict, method: str, include: tuple[str, ...], exclude: tuple[str, ...] = ()) -> str:
    candidates = []
    for path, operations in openapi.get("paths", {}).items():
        if method not in operations:
            continue
        lower = path.lower()
        if all(token in lower for token in include) and not any(token in lower for token in exclude):
            candidates.append(path)
    assert candidates, f"No {method.upper()} route matching {include}"
    candidates.sort(key=lambda item: item.count("{"))
    return candidates[0]


def _request_schema(openapi: dict, path: str, method: str) -> dict:
    operation = openapi["paths"][path][method]
    content = operation.get("requestBody", {}).get("content", {})
    schema = content.get("application/json", {}).get("schema", {})
    assert schema, f"No JSON request schema for {method.upper()} {path}"
    return schema


def _format_path(path: str, **values) -> str:
    def replace(match):
        name = match.group(1)
        for key, value in values.items():
            if key in name:
                return str(value)
        raise AssertionError(f"No value supplied for path parameter {name}")

    return re.sub(r"{([^}]+)}", replace, path)


def _enum_values(openapi: dict, path: str, method: str, property_name: str) -> list:
    schema = _resolve_schema(openapi, _request_schema(openapi, path, method))
    prop = schema.get("properties", {}).get(property_name, {})
    resolved = _property_schema(openapi, prop)
    return list(resolved.get("enum", []))


def _setup_relationship(client: TestClient, headers: dict) -> dict:
    knowledge = client.post(
        "/api/v1/knowledge",
        json={"canonical_name": "Taranjabin", "object_type": "plant"},
        headers=headers,
    )
    assert knowledge.status_code in (200, 201), knowledge.text
    knowledge_id = knowledge.json()["id"]

    entity = client.post(
        "/api/v1/entities",
        json={
            "knowledge_object_id": knowledge_id,
            "entity_type": "plant",
            "canonical_name": "Taranjabin",
        },
        headers=headers,
    )
    assert entity.status_code in (200, 201), entity.text

    relationship = client.post(
        "/api/v1/relationships",
        headers=headers,
        json={
            "subject_type": "entity",
            "subject_id": entity.json()["id"],
            "object_type": "knowledge_object",
            "object_id": knowledge_id,
            "predicate": "part_of",
        },
    )
    assert relationship.status_code in (200, 201), relationship.text
    return relationship.json()


def _create_source_and_evidence(client: TestClient, headers: dict) -> tuple[dict, dict]:
    openapi = _openapi(client)

    source_path = _find_path(openapi, "post", ("source",), exclude=("relationship",))
    source_schema = _request_schema(openapi, source_path, "post")
    source_payload = _build_payload(
        openapi,
        source_schema,
        {"title": "Regression source", "name": "Regression source"},
    )
    source_response = client.post(source_path, headers=headers, json=source_payload)
    assert source_response.status_code in (200, 201), source_response.text
    source = source_response.json()

    evidence_path = _find_path(openapi, "post", ("evidence",), exclude=("relationship",))
    evidence_schema = _request_schema(openapi, evidence_path, "post")
    evidence_payload = _build_payload(
        openapi,
        evidence_schema,
        {
            "source_id": source["id"],
            "title": "Regression evidence",
            "name": "Regression evidence",
            "excerpt": "Evidence excerpt",
            "content": "Evidence content",
        },
    )
    formatted_evidence_path = _format_path(evidence_path, source_id=source["id"])
    evidence_response = client.post(formatted_evidence_path, headers=headers, json=evidence_payload)
    assert evidence_response.status_code in (200, 201), evidence_response.text
    return source, evidence_response.json()


def _attach_evidence(client: TestClient, headers: dict, relationship_id: str, evidence_id: str) -> dict:
    openapi = _openapi(client)
    attach_path = _find_path(openapi, "post", ("relationship", "evidence"), exclude=("view",))
    attach_schema = _request_schema(openapi, attach_path, "post")
    overrides = {
        "evidence_id": evidence_id,
        "evidence": evidence_id,
        "notes": "initial notes",
    }
    relations = _enum_values(openapi, attach_path, "post", "relation")
    if relations:
        overrides["relation"] = relations[0]
    payload = _build_payload(openapi, attach_schema, overrides)
    response = client.post(
        _format_path(attach_path, relationship_id=relationship_id),
        headers=headers,
        json=payload,
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def _update_route(client: TestClient) -> tuple[dict, str, str, dict]:
    openapi = _openapi(client)
    method = "patch"
    try:
        path = _find_path(openapi, method, ("relationship", "evidence"), exclude=("view",))
    except AssertionError:
        method = "put"
        path = _find_path(openapi, method, ("relationship", "evidence"), exclude=("view",))
    return openapi, method, path, _request_schema(openapi, path, method)


def test_update_relationship_evidence_missing_link_returns_404(client: TestClient, register_org) -> None:
    owner = register_org()
    headers = owner["headers"]
    relationship = _setup_relationship(client, headers)
    _create_source_and_evidence(client, headers)

    openapi, method, path, _ = _update_route(client)
    url = _format_path(
        path,
        relationship_id=relationship["id"],
        link_id=str(uuid4()),
    )
    response = client.request(method.upper(), url, headers=headers, json={"notes": "missing link"})
    assert response.status_code == 404, response.text
    assert "Relationship evidence link not found" in response.text


def test_update_relationship_evidence_noop_skips_reopen_and_preserves_link(client: TestClient, register_org) -> None:
    owner = register_org()
    headers = owner["headers"]
    relationship = _setup_relationship(client, headers)
    _, evidence = _create_source_and_evidence(client, headers)
    link = _attach_evidence(client, headers, relationship["id"], evidence["id"])

    openapi, method, path, _ = _update_route(client)
    url = _format_path(
        path,
        relationship_id=relationship["id"],
        link_id=link["id"],
    )
    response = client.request(
        method.upper(),
        url,
        headers=headers,
        json={"notes": link.get("notes")},
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["id"] == link["id"]
    assert updated["relation"] == link["relation"]
    assert updated.get("notes") == link.get("notes")


def test_update_relationship_evidence_changes_notes_and_relation(client: TestClient, register_org) -> None:
    owner = register_org()
    headers = owner["headers"]
    relationship = _setup_relationship(client, headers)
    _, evidence = _create_source_and_evidence(client, headers)
    link = _attach_evidence(client, headers, relationship["id"], evidence["id"])

    openapi, method, path, _ = _update_route(client)
    relations = _enum_values(openapi, path, method, "relation")
    payload = {"notes": "updated notes"}
    if len(relations) >= 2:
        payload["relation"] = relations[1]
    elif relations:
        payload["relation"] = relations[0]

    url = _format_path(
        path,
        relationship_id=relationship["id"],
        link_id=link["id"],
    )
    response = client.request(method.upper(), url, headers=headers, json=payload)
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["id"] == link["id"]
    assert updated["notes"] == "updated notes"
    if len(relations) >= 2:
        assert updated["relation"] == relations[1]
