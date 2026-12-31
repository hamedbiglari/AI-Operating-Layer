from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog
from app.models.enums import IntentType, QueryPriority, UserRole
from app.models.organization import Organization
from app.models.query_group import QueryGroup
from app.models.user import User
from app.services.query_group_service import update_query_group


@pytest.fixture(autouse=True)
def _reset_signin_throttles() -> None:
    """Replace the Redis-backed fixture for these direct service tests."""


@pytest.fixture
def query_group_with_actor(db_session: Session) -> tuple[QueryGroup, User]:
    unique_key = uuid4().hex
    organization = Organization(name="Query Group Test", slug=f"query-group-{unique_key}")
    db_session.add(organization)
    db_session.flush()

    actor = User(
        organization_id=organization.id,
        email=f"query-group-{unique_key}@example.test",
        name="Query Group Owner",
        role=UserRole.OWNER,
    )
    group = QueryGroup(
        organization_id=organization.id,
        name="Original questions",
        primary_intent=IntentType.INFORMATION,
        priority=QueryPriority.MEDIUM,
    )
    db_session.add_all([actor, group])
    db_session.commit()
    return group, actor


@pytest.mark.parametrize(
    ("name", "priority", "expected_name", "expected_priority"),
    [
        pytest.param(
            "Renamed questions", None, "Renamed questions", QueryPriority.MEDIUM,
            id="name-only",
        ),
        pytest.param(
            None, QueryPriority.HIGH, "Original questions", QueryPriority.HIGH,
            id="priority-only",
        ),
        pytest.param(
            "Renamed questions", QueryPriority.HIGH, "Renamed questions", QueryPriority.HIGH,
            id="both-fields",
        ),
        pytest.param(
            None, None, "Original questions", QueryPriority.MEDIUM,
            id="neither-field",
        ),
    ],
)
def test_update_query_group_persists_fields_and_audit_snapshots(
    db_session: Session,
    query_group_with_actor: tuple[QueryGroup, User],
    name: str | None,
    priority: QueryPriority | None,
    expected_name: str,
    expected_priority: QueryPriority,
) -> None:
    group, actor = query_group_with_actor
    group_id = group.id
    organization_id = group.organization_id
    actor_id = actor.id

    updated = update_query_group(
        db_session, group=group, name=name, priority=priority, actor_user_id=actor_id
    )

    assert updated.id == group_id
    assert updated.name == expected_name
    assert updated.priority == expected_priority

    try:
        db_session.expunge_all()
        persisted = db_session.get(QueryGroup, group_id)
        assert persisted is not None
        assert persisted.name == expected_name
        assert persisted.priority == expected_priority
        assert persisted.organization_id == organization_id
        assert persisted.primary_intent == IntentType.INFORMATION

        audit = db_session.execute(
            select(AuditLog).where(
                AuditLog.resource_id == group_id,
                AuditLog.action == "query_group.updated",
            )
        ).scalar_one()
        assert audit.resource_type == "query_group"
        assert audit.organization_id == organization_id
        assert audit.user_id == actor_id
        assert audit.old_value == {"name": "Original questions", "priority": "medium"}
        assert audit.new_value == {"name": expected_name, "priority": expected_priority.value}
    finally:
        db_session.rollback()
