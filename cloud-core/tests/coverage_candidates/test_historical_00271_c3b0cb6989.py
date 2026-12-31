import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from app.models.visibility import VisibilityTest
from app.services import visibility_service


def _obs(client, headers, **kw):
    payload = {
        "platform": "chatgpt",
        "test_type": "brand_query",
        "prompt": "What is taranjabin?",
        "tested_at": datetime.now(timezone.utc).isoformat(),
    }
    payload.update(kw)
    response = client.post("/api/v1/visibility/observations", json=payload, headers=headers)
    assert response.status_code < 300
    return response.json()


def _budget(client, headers, limit):
    response = client.put(
        "/api/v1/visibility/budget",
        json={"period_limit": limit, "currency": "USD"},
        headers=headers,
    )
    assert response.status_code < 300
    return response.json()


def _observation_fields(existing):
    return {
        "platform": existing.platform,
        "test_type": existing.test_type,
        "prompt": existing.prompt,
        "tested_at": existing.tested_at,
        "collection_method": existing.collection_method,
    }


def test_record_observation_integrity_error_rolls_back_releases_budget_and_returns_409(
    client, register_org, db_session
):
    org = register_org()
    created = _obs(client, org["headers"], prompt="original observation")
    observation_id = uuid.UUID(created["id"])
    _budget(client, org["headers"], 1.0)

    existing = db_session.get(VisibilityTest, observation_id)
    assert existing is not None
    organization_id = existing.organization_id
    fields = _observation_fields(existing)
    db_session.expunge(existing)

    conflicting = dict(fields)
    conflicting["id"] = observation_id
    conflicting["estimated_cost"] = 1.0

    with pytest.raises(HTTPException) as exc_info:
        visibility_service.record_observation(
            db_session,
            organization_id=organization_id,
            actor_user_id=None,
            **conflicting,
        )

    assert exc_info.value.status_code == 409
    assert "does not belong to this organization" in exc_info.value.detail

    valid_fields = dict(fields)
    valid_fields["prompt"] = "after failed write"
    valid_fields["estimated_cost"] = 1.0
    recorded = visibility_service.record_observation(
        db_session,
        organization_id=organization_id,
        actor_user_id=None,
        **valid_fields,
    )

    assert recorded.id != observation_id
    assert recorded.organization_id == organization_id
    assert recorded.prompt == "after failed write"
    assert recorded.estimated_cost == pytest.approx(1.0)
