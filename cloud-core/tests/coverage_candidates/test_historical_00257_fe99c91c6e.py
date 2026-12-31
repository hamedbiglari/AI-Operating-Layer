from uuid import uuid4
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.models.enums import GapPriority, GapRecommendedAction, GapStatus
from app.models.knowledge_gap import KnowledgeGap
from app.services import knowledge_gap_service as svc
from app.services import knowledge_graph_version_service as graph_versions


def _different(enum_cls, current):
    for member in enum_cls:
        if member != current:
            return member
    raise AssertionError('enum must contain at least two members')


def _make_gap():
    return KnowledgeGap(
        id=uuid4(),
        organization_id=uuid4(),
        knowledge_object_id=uuid4(),
        description='old description',
        priority=list(GapPriority)[0],
        status=list(GapStatus)[0],
        recommended_action=list(GapRecommendedAction)[0],
        source_evidence_conflict_id=None,
        privacy_state='shared',
    )


@pytest.fixture
def db():
    session = MagicMock()
    session.scalar.return_value = None
    return session


@pytest.fixture
def actor_user_id():
    return uuid4()


def _install_graph_version_stubs(monkeypatch, before, after):
    snapshot = MagicMock(side_effect=[before, after])
    change_marker = object()
    change = MagicMock(return_value=change_marker)
    record_revision = MagicMock()
    monkeypatch.setattr(graph_versions, 'snapshot_gap', snapshot)
    monkeypatch.setattr(graph_versions, 'change', change)
    monkeypatch.setattr(graph_versions, 'record_graph_revision', record_revision)
    return snapshot, change, record_revision, change_marker


def test_update_knowledge_gap_applies_all_editable_fields(
    monkeypatch, db, actor_user_id
):
    gap = _make_gap()
    old_status = gap.status
    old_priority = gap.priority
    old_action = gap.recommended_action
    new_priority = _different(GapPriority, old_priority)
    new_status = _different(GapStatus, old_status)
    new_action = _different(GapRecommendedAction, old_action)
    before = {'status': old_status.value, 'priority': old_priority.value}
    after = {'status': new_status.value, 'priority': new_priority.value}
    snapshot, change, record_revision, change_marker = (
        _install_graph_version_stubs(monkeypatch, before, after)
    )
    audit = MagicMock()
    monkeypatch.setattr(svc, 'record_audit_log', audit)

    result = svc.update_knowledge_gap(
        db,
        gap=gap,
        description='new description',
        priority=new_priority,
        status=new_status,
        recommended_action=new_action,
        actor_user_id=actor_user_id,
    )

    assert result is gap
    assert gap.description == 'new description'
    assert gap.priority == new_priority
    assert gap.status == new_status
    assert gap.recommended_action == new_action
    db.flush.assert_called_once_with()
    db.commit.assert_called_once_with()
    db.refresh.assert_called_once_with(gap)
    audit.assert_called_once_with(
        db,
        organization_id=gap.organization_id,
        user_id=actor_user_id,
        action='knowledge_gap.updated',
        resource_type='knowledge_gap',
        resource_id=gap.id,
        old_value=before,
        new_value=after,
    )
    change.assert_called_once_with('knowledge_gap', gap.id, before, after)
    record_revision.assert_called_once_with(
        db,
        organization_id=gap.organization_id,
        knowledge_object_ids={gap.knowledge_object_id},
        actor_user_id=actor_user_id,
        change_summary='Knowledge gap updated',
        changes=[change_marker],
    )
    assert snapshot.call_count == 2


def test_update_knowledge_gap_recommended_action_without_status(
    monkeypatch, db, actor_user_id
):
    gap = _make_gap()
    old_status = gap.status
    old_priority = gap.priority
    old_action = gap.recommended_action
    new_action = _different(GapRecommendedAction, old_action)
    before = {'status': old_status.value, 'priority': old_priority.value}
    after = dict(before)
    _install_graph_version_stubs(monkeypatch, before, after)
    monkeypatch.setattr(svc, 'record_audit_log', MagicMock())

    result = svc.update_knowledge_gap(
        db,
        gap=gap,
        description=None,
        priority=None,
        status=None,
        recommended_action=new_action,
        actor_user_id=actor_user_id,
    )

    assert result is gap
    assert gap.description == 'old description'
    assert gap.priority == old_priority
    assert gap.status == old_status
    assert gap.recommended_action == new_action
    db.flush.assert_called_once_with()
    db.commit.assert_called_once_with()
    db.refresh.assert_called_once_with(gap)


@pytest.mark.parametrize('change_kind', ['status', 'recommended_action'])
def test_conflict_linked_gap_rejects_review_state_changes(
    db, actor_user_id, change_kind
):
    gap = _make_gap()
    gap.source_evidence_conflict_id = uuid4()
    status = (
        _different(GapStatus, gap.status)
        if change_kind == 'status'
        else None
    )
    action = (
        _different(GapRecommendedAction, gap.recommended_action)
        if change_kind == 'recommended_action'
        else None
    )

    with pytest.raises(HTTPException) as exc:
        svc.update_knowledge_gap(
            db,
            gap=gap,
            description='changed',
            priority=None,
            status=status,
            recommended_action=action,
            actor_user_id=actor_user_id,
        )

    assert exc.value.status_code == 409
    assert 'conflict-linked' in exc.value.detail
    assert gap.description == 'old description'
    db.flush.assert_not_called()
    db.commit.assert_not_called()


def test_update_knowledge_gap_commit_false_flushes_without_commit(
    monkeypatch, db, actor_user_id
):
    gap = _make_gap()
    before = {'status': gap.status.value, 'priority': gap.priority.value}
    after = dict(before)
    _install_graph_version_stubs(monkeypatch, before, after)
    monkeypatch.setattr(svc, 'record_audit_log', MagicMock())

    result = svc.update_knowledge_gap(
        db,
        gap=gap,
        description='changed',
        priority=None,
        status=None,
        recommended_action=None,
        actor_user_id=actor_user_id,
        commit=False,
    )

    assert result is gap
    assert db.flush.call_count == 2
    db.commit.assert_not_called()
    db.refresh.assert_called_once_with(gap)
