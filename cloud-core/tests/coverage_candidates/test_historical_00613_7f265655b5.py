"""Verify private and shared gap creation using the current chat authorization contract."""

from uuid import UUID

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.enums import GapPriority, GapType
from app.models.knowledge_gap import KnowledgeGap
from app.services import knowledge_gap_service
from tests.test_chat import _enable


@pytest.mark.parametrize("owner", ["shared", "self", "different-user"])
def test_create_knowledge_gap_enforces_private_actor_scope(client, db_session, register_org, owner):
    account = register_org()
    headers = account["headers"]
    _enable(client, headers)
    organization_id = UUID(account["organization"]["id"])
    user_id = UUID(account["user"]["id"])
    created = client.post("/api/v1/knowledge", headers=headers, json={
        "canonical_name": "Scoped gap evidence", "object_type": "topic",
    })
    assert created.status_code == 201
    topic_id = UUID(created.json()["id"])
    gaps = select(KnowledgeGap).where(KnowledgeGap.organization_id == organization_id,
                                      KnowledgeGap.knowledge_object_id == topic_id)
    audit = select(AuditLog).where(AuditLog.organization_id == organization_id,
                                   AuditLog.action == "knowledge_gap.created")
    params = {
        "organization_id": organization_id, "actor_user_id": user_id, "knowledge_object_id": topic_id,
        "gap_type": GapType.EVIDENCE_GAP, "priority": GapPriority.MEDIUM,
        "description": "Missing supporting evidence", "recommended_action": None,
    }
    if owner == "different-user":
        other_user_id = UUID(register_org()["user"]["id"])
        with pytest.raises(HTTPException, match="Knowledge object not found") as error:
            knowledge_gap_service.create_knowledge_gap(db_session, **params, owner_user_id=other_user_id)
        assert error.value.status_code == 404
        assert db_session.scalars(gaps).all() == []
        assert db_session.scalars(audit).all() == []
        return

    owner_user_id = user_id if owner == "self" else None
    row = knowledge_gap_service.create_knowledge_gap(db_session, **params, owner_user_id=owner_user_id)
    assert db_session.scalars(gaps).one().id == row.id
    assert row.owner_user_id == owner_user_id
    assert row.privacy_state == ("private" if owner == "self" else "shared")
    assert db_session.scalars(audit).one().resource_id == row.id
