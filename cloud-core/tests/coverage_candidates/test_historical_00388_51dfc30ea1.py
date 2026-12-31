"""Regression tests for revoked-consent handling in chat research execution."""
import uuid
from datetime import datetime, timezone

import pytest

from app.models.conversation import (
    ChatSettings, Conversation, ConversationMessage, ConversationResearchRequest,
)
from app.models.user import User
from app.services import chat_research_service


@pytest.fixture()
def org(register_org):
    return register_org()


def _user(db_session, org) -> User:
    return db_session.get(User, uuid.UUID(org["user"]["id"]))


def _seed_conversation_with_revoked_research(db_session, org):
    org_id = uuid.UUID(org["organization"]["id"])
    user = _user(db_session, org)
    conversation = Conversation(
        organization_id=org_id,
        user_id=user.id,
        title="research revocation",
        state="active",
    )
    db_session.add(conversation)
    db_session.flush()
    message = ConversationMessage(
        organization_id=org_id,
        conversation_id=conversation.id,
        position=1,
        role="assistant",
        text="not enough evidence",
        answer_state="NEEDS_WEB_RESEARCH",
    )
    db_session.add(message)
    db_session.add(ChatSettings(
        organization_id=org_id,
        enabled=True,
        online_research="disabled",
    ))
    db_session.commit()
    return org_id, user.id, conversation.id, message.id


def _transient_approved_request(
    *, request_id, organization_id, user_id, conversation_id, message_id,
):
    return ConversationResearchRequest(
        id=request_id,
        organization_id=organization_id,
        user_id=user_id,
        conversation_id=conversation_id,
        message_id=message_id,
        question="what does the evidence say about x?",
        proposed_scope={"terms": ["evidence", "about"]},
        state="approved",
        authorization_basis="user_approved",
        decided_at=datetime.now(timezone.utc),
    )


def test_run_returns_none_when_revoked_request_has_disappeared(db_session, org):
    org_id, user_id, conversation_id, message_id = _seed_conversation_with_revoked_research(
        db_session, org
    )
    request_id = uuid.uuid4()
    req = _transient_approved_request(
        request_id=request_id,
        organization_id=org_id,
        user_id=user_id,
        conversation_id=conversation_id,
        message_id=message_id,
    )

    result = chat_research_service.run(db_session, req=req)

    assert result is None
    assert db_session.get(ConversationResearchRequest, request_id) is None


def test_run_returns_existing_non_actionable_request_after_revocation(db_session, org):
    org_id, user_id, conversation_id, message_id = _seed_conversation_with_revoked_research(
        db_session, org
    )
    decided_at = datetime.now(timezone.utc)
    current_id = uuid.uuid4()
    current = ConversationResearchRequest(
        id=current_id,
        organization_id=org_id,
        user_id=user_id,
        conversation_id=conversation_id,
        message_id=message_id,
        question="what does the evidence say about x?",
        proposed_scope={"terms": ["evidence", "about"]},
        state="completed",
        authorization_basis="user_approved",
        decided_at=decided_at,
    )
    db_session.add(current)
    db_session.commit()

    req = _transient_approved_request(
        request_id=current_id,
        organization_id=org_id,
        user_id=user_id,
        conversation_id=conversation_id,
        message_id=message_id,
    )

    result = chat_research_service.run(db_session, req=req)

    assert result is not None
    assert result.id == current_id
    assert result.state == "completed"
    assert result.decided_at.replace(tzinfo=None) == decided_at.replace(tzinfo=None)
