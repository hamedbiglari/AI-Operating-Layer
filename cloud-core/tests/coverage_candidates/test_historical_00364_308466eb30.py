from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.models.ai_center import AIProvider

B = "/api/v1/ai-center"


@pytest.fixture
def org(funded_register_org):
    return funded_register_org()


def _provider_payload(name: str) -> dict:
    return {
        "name": name,
        "adapter_key": "anthropic",
        "official_url": "https://example.com",
    }


def test_create_provider_duplicate_name_rolls_back_and_returns_conflict(client, db_session, org):
    headers = org["headers"]
    name = f"provider-{uuid.uuid4().hex}"
    payload = _provider_payload(name)

    first = client.post(f"{B}/providers", headers=headers, json=payload)
    assert first.status_code == 201, first.text
    first_id = first.json()["id"]

    duplicate = client.post(f"{B}/providers", headers=headers, json=payload)
    assert duplicate.status_code == 409, duplicate.text
    error = duplicate.json()["error"]
    assert error["code"] == "CONFLICT"
    assert error["message"] == "A provider with this name already exists"

    db_session.expire_all()
    org_id = uuid.UUID(str(org["organization"]["id"]))
    count = db_session.execute(
        select(func.count()).select_from(AIProvider).where(AIProvider.organization_id == org_id)
    ).scalar_one()
    assert count == 1

    stored = db_session.execute(
        select(AIProvider).where(AIProvider.organization_id == org_id)
    ).scalar_one()
    assert str(stored.id) == first_id

    other = client.post(
        f"{B}/providers",
        headers=headers,
        json=_provider_payload(f"provider-{uuid.uuid4().hex}"),
    )
    assert other.status_code == 201, other.text
