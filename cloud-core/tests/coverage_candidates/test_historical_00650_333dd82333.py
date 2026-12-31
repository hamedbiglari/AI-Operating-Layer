"""Regression coverage for research query-set lookup and tenant isolation."""
import uuid

import pytest
from fastapi import HTTPException

from app.services.research_planning_service import get_set
from tests.test_federated_research import _ko


QS = "/api/v1/research/query-sets"


def test_get_set_raises_404_when_query_set_does_not_exist(db_session, register_org) -> None:
    org = register_org()

    with pytest.raises(HTTPException) as exc_info:
        get_set(db_session, uuid.UUID(org["organization"]["id"]), uuid.uuid4())

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Query set not found."


def test_get_set_raises_404_for_another_tenants_query_set(client, db_session, register_org) -> None:
    owner = register_org()
    other = register_org()
    ko, _ = _ko(client, owner)

    response = client.post(
        QS,
        headers=owner["headers"],
        json={
            "knowledge_object_id": ko["id"],
            "name": "Tenant-scoped query set",
            "keyword_ids": [],
        },
    )
    assert response.status_code == 201, response.text
    set_id = uuid.UUID(response.json()["id"])

    with pytest.raises(HTTPException) as exc_info:
        get_set(db_session, uuid.UUID(other["organization"]["id"]), set_id)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Query set not found."

    row = get_set(db_session, uuid.UUID(owner["organization"]["id"]), set_id)
    assert row.id == set_id
