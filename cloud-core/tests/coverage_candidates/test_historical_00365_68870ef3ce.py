from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.ai_center import AIProviderAccount

B = "/api/v1/ai-center"


@pytest.fixture()
def org(funded_register_org):
    return funded_register_org()


def _create_provider(client, headers, name="Anthropic"):
    response = client.post(
        f"{B}/providers",
        headers=headers,
        json={
            "name": name,
            "adapter_key": "anthropic",
            "official_url": "https://example.com",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_create_account_duplicate_label_returns_409_and_rolls_back(client, db_session, org):
    headers = org["headers"]
    provider = _create_provider(client, headers)
    provider_id = provider["id"]

    first = client.post(
        f"{B}/accounts",
        headers=headers,
        json={"provider_id": provider_id, "label": "Primary"},
    )
    assert first.status_code == 201, first.text
    assert first.json()["label"] == "Primary"
    assert first.json()["provider_id"] == provider_id

    duplicate = client.post(
        f"{B}/accounts",
        headers=headers,
        json={"provider_id": provider_id, "label": "Primary"},
    )
    assert duplicate.status_code == 409
    assert "already has an account with that label" in duplicate.text

    listed = client.get(f"{B}/accounts", headers=headers)
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    assert [item["label"] for item in listed.json()["items"]] == ["Primary"]

    db_session.expire_all()
    rows = db_session.execute(
        select(AIProviderAccount).where(
            AIProviderAccount.provider_id == uuid.UUID(provider_id)
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].label == "Primary"

    follow_up = client.post(
        f"{B}/accounts",
        headers=headers,
        json={"provider_id": provider_id, "label": "Backup"},
    )
    assert follow_up.status_code == 201, follow_up.text
    assert client.get(f"{B}/accounts", headers=headers).json()["total"] == 2
