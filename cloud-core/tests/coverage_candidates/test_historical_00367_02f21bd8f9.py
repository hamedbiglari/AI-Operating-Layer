"""Regression tests for AI Center model registration conflict handling.

Covers V2-TASK-00367: the IntegrityError branch in
``app.api.v1.ai_center.create_model`` (rollback + HTTP 409).
"""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models.ai_center import AIModel

B = "/api/v1/ai-center"


def _resolve_ref(spec, ref):
    node = spec
    for part in ref.lstrip("#/").split("/"):
        node = node[part]
    return node


def _find_model_in_schema(spec):
    schemas = spec.get("components", {}).get("schemas", {})
    for key, sch in schemas.items():
        if key == "ModelIn" or sch.get("title") == "ModelIn":
            return sch
    op = spec.get("paths", {}).get(B + "/models", {}).get("post", {})
    ref = (
        op.get("requestBody", {})
        .get("content", {})
        .get("application/json", {})
        .get("schema", {})
        .get("$ref")
    )
    return _resolve_ref(spec, ref) if ref else None


def _example_value(spec, name, provider_id, root_spec, depth=0):
    if depth > 5:
        return None
    if "$ref" in spec:
        spec = _resolve_ref(root_spec, spec["$ref"])
    if "allOf" in spec:
        merged = {}
        for sub in spec["allOf"]:
            merged.update(_resolve_ref(root_spec, sub["$ref"]) if "$ref" in sub else sub)
        spec = merged
    if "anyOf" in spec:
        options = [s for s in spec["anyOf"] if s.get("type") != "null"]
        if options:
            return _example_value(options[0], name, provider_id, root_spec, depth + 1)
    if spec.get("enum"):
        return spec["enum"][0]
    if "const" in spec:
        return spec["const"]

    if name == "provider_id":
        return str(provider_id)

    kind = spec.get("type")
    if isinstance(kind, list):
        non_null = [k for k in kind if k != "null"]
        kind = non_null[0] if non_null else None
    if kind is None and "properties" in spec:
        kind = "object"

    if kind == "string":
        if spec.get("format") == "uuid":
            return str(uuid.uuid4())
        if "url" in name:
            return "https://example.com"
        if any(token in name for token in ("name", "key", "slug", "label", "title")):
            return f"regression-model-{uuid.uuid4().hex[:8]}"
        return "value"
    if kind == "integer":
        return 1
    if kind == "number":
        return 1.0
    if kind == "boolean":
        return False
    if kind == "array":
        items = spec.get("items", {})
        return [_example_value(items, name, provider_id, root_spec, depth + 1)] if items else []
    if kind == "object":
        props = spec.get("properties", {})
        required = spec.get("required", [])
        return {
            k: _example_value(props.get(k, {}), k, provider_id, root_spec, depth + 1)
            for k in required
        }
    return "value"


def _build_model_payload(client, provider_id):
    spec = client.get("/openapi.json").json()
    schema = _find_model_in_schema(spec)
    if not schema:
        return {
            "provider_id": str(provider_id),
            "name": f"regression-model-{uuid.uuid4().hex[:8]}",
        }
    props = schema.get("properties", {})
    required = list(schema.get("required", []))
    identity_names = {
        "name", "model_key", "model_id", "slug", "identifier", "key",
        "display_name", "model_name", "external_name",
    }
    fields = list(dict.fromkeys(required + [k for k in props if k in identity_names]))
    payload = {
        field: _example_value(props.get(field, {}), field, provider_id, spec)
        for field in fields
    }
    payload.setdefault("provider_id", str(provider_id))
    return payload


def test_create_model_duplicate_conflict_rolls_back_and_returns_409(
    client, db_session, funded_register_org
):
    org = funded_register_org()
    headers = org["headers"]

    provider_resp = client.post(
        f"{B}/providers",
        headers=headers,
        json={
            "name": f"Regression Provider {uuid.uuid4().hex[:8]}",
            "adapter_key": "anthropic",
            "official_url": "https://example.com",
        },
    )
    assert provider_resp.status_code == 201, provider_resp.text
    provider_id = provider_resp.json()["id"]

    payload = _build_model_payload(client, provider_id)

    created_resp = client.post(f"{B}/models", headers=headers, json=payload)
    assert created_resp.status_code == 201, created_resp.text
    created = created_resp.json()
    assert created["id"]
    assert created["status"] == "discovered"

    duplicate_resp = client.post(f"{B}/models", headers=headers, json=payload)
    assert duplicate_resp.status_code == 409
    assert "Model already registered for this provider" in duplicate_resp.text

    # The rollback must leave the session usable and only one row persisted.
    db_session.expire_all()
    rows = db_session.execute(
        select(AIModel).where(AIModel.provider_id == uuid.UUID(provider_id))
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].status == "discovered"

    # A distinct model can still be registered after the handled conflict.
    other_payload = dict(payload)
    for field, value in list(other_payload.items()):
        if isinstance(value, str) and value.startswith("regression-model-"):
            other_payload[field] = f"{value}-other"
    other_resp = client.post(f"{B}/models", headers=headers, json=other_payload)
    assert other_resp.status_code == 201, other_resp.text

    db_session.expire_all()
    rows = db_session.execute(
        select(AIModel).where(AIModel.provider_id == uuid.UUID(provider_id))
    ).scalars().all()
    assert len(rows) == 2
