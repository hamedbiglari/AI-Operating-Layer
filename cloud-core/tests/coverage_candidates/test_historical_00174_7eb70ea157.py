"""Database regressions for workspace draft autosave (ADR-125)."""

from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.models.organization import Organization
from app.models.user import User
from app.services import workspace_service as workspace


@pytest.fixture
def draft_command(db_session):
    unique = uuid4().hex
    organization = Organization(name="Workspace draft tests", slug=f"draft-{unique}")
    db_session.add(organization)
    db_session.flush()
    user = User(
        organization_id=organization.id,
        name="Draft author",
        email=f"draft-{unique}@example.invalid",
    )
    db_session.add(user)
    db_session.flush()
    return workspace.create(
        db_session,
        organization_id=organization.id,
        user_id=user.id,
        text="Summarize the original findings",
        scope={"terms": ["original"]},
    )


def test_save_draft_rejects_unknown_intent_without_changing_draft(db_session, draft_command):
    with pytest.raises(HTTPException) as error:
        workspace.save_draft(
            db_session,
            draft_command,
            text="Replacement text",
            base_revision=1,
            scope={"terms": ["replacement"]},
            intent="unsupported_intent_name",
        )

    assert error.value.status_code == 422
    assert error.value.detail == "Unknown intent 'unsupported_intent_name'."
    db_session.expire_all()
    persisted = workspace.get_version(db_session, draft_command)
    assert draft_command.current_version == 1
    assert persisted.text == "Summarize the original findings"
    assert persisted.draft_revision == 1
    assert persisted.intent == "synthesis"
    assert persisted.scope == {"terms": ["original"]}


def test_save_draft_persists_scope_and_reference_updates(db_session, draft_command):
    original = workspace.get_version(db_session, draft_command)
    version_id = original.id
    original.plan = {"intent": "synthesis"}
    db_session.flush()
    source_ids = [uuid4(), uuid4()]
    attachment_ids = [uuid4()]
    scope = {"terms": ["updated"]}

    saved = workspace.save_draft(
        db_session,
        draft_command,
        text="Find contradictions in the updated findings",
        base_revision=1,
        scope=scope,
        selected_source_ids=source_ids,
        attachments=attachment_ids,
    )

    assert saved.id == version_id
    db_session.expire_all()
    persisted = workspace.get_version(db_session, draft_command)
    assert persisted.id == version_id
    assert persisted.version == 1
    assert persisted.draft_revision == 2
    assert persisted.text == "Find contradictions in the updated findings"
    assert persisted.intent == "contradictions"
    assert persisted.plan is None
    assert persisted.scope == scope
    assert persisted.selected_source_ids == [str(source_id) for source_id in source_ids]
    assert persisted.attachments == [str(attachment_id) for attachment_id in attachment_ids]

    workspace.save_draft(db_session, draft_command, text="Updated wording", base_revision=2)
    db_session.expire_all()
    persisted = workspace.get_version(db_session, draft_command)
    assert persisted.draft_revision == 3
    assert persisted.scope == scope
    assert persisted.selected_source_ids == [str(source_id) for source_id in source_ids]
    assert persisted.attachments == [str(attachment_id) for attachment_id in attachment_ids]

    workspace.save_draft(
        db_session,
        draft_command,
        text="Updated wording",
        base_revision=3,
        scope={},
        selected_source_ids=[],
        attachments=[],
    )
    db_session.expire_all()
    persisted = workspace.get_version(db_session, draft_command)
    assert persisted.id == version_id
    assert persisted.draft_revision == 4
    assert persisted.scope == {}
    assert persisted.selected_source_ids == []
    assert persisted.attachments == []
