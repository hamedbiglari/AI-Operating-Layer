from types import SimpleNamespace
from uuid import uuid4

from app.services.conflict_service import _sync_conflict_gap


def test_sync_conflict_gap_returns_early_without_knowledge_object_id(db_session) -> None:
    conflict = SimpleNamespace(
        id=uuid4(),
        organization_id=uuid4(),
        knowledge_object_id=None,
        status="unreviewed",
        claim_id=uuid4(),
    )

    result = _sync_conflict_gap(db_session, conflict=conflict, actor_user_id=None)

    assert result == (None, None, None)


def test_sync_conflict_gap_returns_early_when_knowledge_object_is_missing(db_session) -> None:
    conflict = SimpleNamespace(
        id=uuid4(),
        organization_id=uuid4(),
        knowledge_object_id=uuid4(),
        status="unreviewed",
        claim_id=uuid4(),
    )

    result = _sync_conflict_gap(db_session, conflict=conflict, actor_user_id=None)

    assert result == (None, None, None)
