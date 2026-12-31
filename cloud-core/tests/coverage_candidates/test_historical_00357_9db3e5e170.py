"""Database regression tests for restoring workspace command versions."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.workspace import WorkspaceCommandVersion
from app.services import auth_service, workspace_service


@pytest.mark.parametrize(
    ("current_kind", "expected_version", "expected_revision"),
    [
        pytest.param("executed", 2, 1, id="executed-current-creates-version"),
        pytest.param("source_draft", 2, 1, id="restoring-current-draft-creates-version"),
        pytest.param("later_draft", 2, 2, id="restoring-history-reuses-later-draft"),
    ],
)
def test_restore_preserves_history_and_persists_draft(
    db_session, current_kind, expected_version, expected_revision
):
    organization, owner = auth_service.register_organization(
        db_session,
        organization_name="Workspace restore regression",
        owner_email=f"restore-{uuid4().hex}@example.test",
        owner_name="Workspace owner",
        owner_password=None,
    )
    command = workspace_service.create(
        db_session, organization_id=organization.id, user_id=owner.id
    )
    source_text = "Find contradictions between these studies."
    source_scope = {"population": "human"}
    source_ids = [str(uuid4())]
    attachments = [str(uuid4())]
    model_config = {"temperature": 0}
    budget = {"max_tokens": 240}
    source_plan = {"intent": "contradictions"}
    source = workspace_service.save_draft(
        db_session,
        command,
        text=source_text,
        base_revision=1,
        scope=source_scope,
        selected_source_ids=source_ids,
        attachments=attachments,
        model_config=model_config,
        budget=budget,
        intent="contradictions",
    )
    source_id = source.id
    source_revision = source.draft_revision
    source.plan = source_plan
    executed_at = None
    if current_kind != "source_draft":
        executed_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
        source.executed_at = executed_at
        source.execution_state = "completed"
        source.result = {"finding_count": 3}
        command.state = "completed"
        command.last_executed_version = 1
    db_session.commit()

    later_draft_id = None
    if current_kind == "later_draft":
        later_draft = workspace_service.save_draft(
            db_session,
            command,
            text="Summarize the newer studies.",
            base_revision=source_revision,
            scope={"population": "animal"},
        )
        later_draft_id = later_draft.id
        later_draft.plan = {"intent": "synthesis"}

    previous_activity = datetime(2026, 1, 2, tzinfo=timezone.utc)
    command.last_activity_at = previous_activity
    db_session.commit()
    command_id = command.id

    restored = workspace_service.restore(db_session, command, version=1)
    restored_id = restored.id

    db_session.expire_all()
    versions = db_session.scalars(
        select(WorkspaceCommandVersion)
        .where(WorkspaceCommandVersion.command_id == command_id)
        .order_by(WorkspaceCommandVersion.version)
    ).all()
    assert [version.version for version in versions] == [1, 2]
    original, draft = versions
    assert original.id == source_id
    assert draft.id == restored_id
    assert draft.id != original.id
    if later_draft_id is not None:
        assert draft.id == later_draft_id

    for version in (original, draft):
        assert version.text == source_text
        assert version.scope == source_scope
        assert version.intent == "contradictions"
        assert version.selected_source_ids == source_ids
        assert version.attachments == attachments
        assert version.model_config_ == model_config
        assert version.budget == budget

    assert original.draft_revision == source_revision
    assert original.plan == source_plan
    assert original.executed_at == executed_at
    assert original.execution_state == ("completed" if executed_at else "draft")
    assert original.result == ({"finding_count": 3} if executed_at else None)
    assert draft.organization_id == organization.id
    assert draft.draft_revision == expected_revision
    assert draft.execution_state == "draft"
    assert draft.executed_at is None
    assert draft.result is None
    assert draft.plan is None
    assert command.current_version == draft.version == expected_version
    assert command.last_executed_version == (1 if executed_at else None)
    assert command.state == "draft"
    assert command.last_activity_at > previous_activity
