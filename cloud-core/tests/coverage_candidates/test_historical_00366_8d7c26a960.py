from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.api.v1.ai_center import account_usage

B = "/api/v1/ai-center"


@pytest.fixture()
def org(funded_register_org):
    return funded_register_org()


def _create_account(client, headers):
    provider = client.post(
        f"{B}/providers",
        headers=headers,
        json={
            "name": f"Usage Provider {uuid.uuid4().hex[:8]}",
            "adapter_key": "anthropic",
            "official_url": "https://example.com",
        },
    )
    assert provider.status_code == 201, provider.text

    account = client.post(
        f"{B}/accounts",
        headers=headers,
        json={"provider_id": provider.json()["id"], "label": "usage-test"},
    )
    assert account.status_code == 201, account.text
    return account.json()


@pytest.mark.parametrize("period", ["today", "7d", "30d", "all"])
def test_account_usage_hides_cost_for_non_admin(client, db_session, org, period):
    account = _create_account(client, org["headers"])
    user = SimpleNamespace(
        id=uuid.uuid4(),
        organization_id=uuid.UUID(str(org["organization"]["id"])),
        role="member",
    )

    result = account_usage(
        account_id=uuid.UUID(account["id"]),
        period=period,
        user=user,
        db=db_session,
    )

    assert result["period"] == period
    assert result["estimated_cost"] is None
    assert result["cost_visible"] is False
