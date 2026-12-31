import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from app.services import conflict_service


class _FakeResult:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _FakeSession:
    def __init__(self, conflict):
        self.conflict = conflict
        self.commits = 0
        self.flushes = 0
        self.refreshed = []
        self.executed = []

    def execute(self, stmt):
        self.executed.append(stmt)
        return _FakeResult(self.conflict)

    def commit(self):
        self.commits += 1

    def flush(self):
        self.flushes += 1

    def refresh(self, obj):
        self.refreshed.append(obj)


class _FakeConflict:
    def __init__(self, *, conflict_id, organization_id, knowledge_object_id=None):
        self.id = conflict_id
        self.organization_id = organization_id
        self.knowledge_object_id = knowledge_object_id
        self.status = "unreviewed"
        self.resolution_note = None
        self.reviewed_by_user_id = None
        self.reviewed_at = None


class _FakeGap:
    def __init__(self, gap_id):
        self.id = gap_id


def _install_review_doubles(monkeypatch, *, gap=None):
    calls = {"audit": [], "sync": [], "revision": []}
    fixed_now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)

    monkeypatch.setattr(conflict_service, "_now", lambda: fixed_now)

    def record_audit(db, **kwargs):
        calls["audit"].append(kwargs)

    monkeypatch.setattr(conflict_service, "record_audit_log", record_audit)

    def sync_gap(db, *, conflict, actor_user_id):
        calls["sync"].append((conflict, actor_user_id))
        if gap is None:
            return None, None, None
        return gap, {"gap": "before"}, {"gap": "after"}

    monkeypatch.setattr(conflict_service, "_sync_conflict_gap", sync_gap)
    monkeypatch.setattr(
        conflict_service.knowledge_graph_version_service,
        "snapshot_conflict",
        lambda conflict: {
            "status": conflict.status,
            "note": conflict.resolution_note,
        },
    )

    def change(kind, object_id, before, after):
        return {"kind": kind, "id": object_id, "before": before, "after": after}

    monkeypatch.setattr(conflict_service.knowledge_graph_version_service, "change", change)

    def record_revision(db, **kwargs):
        calls["revision"].append(kwargs)

    monkeypatch.setattr(
        conflict_service.knowledge_graph_version_service,
        "record_graph_revision",
        record_revision,
    )
    monkeypatch.setattr(
        conflict_service,
        "out",
        lambda conflict: {
            "id": conflict.id,
            "status": conflict.status,
            "resolution_note": conflict.resolution_note,
            "reviewed_by_user_id": conflict.reviewed_by_user_id,
            "reviewed_at": conflict.reviewed_at,
        },
    )
    return calls, fixed_now


@pytest.mark.parametrize("bad_status", ["", "open", "done"])
def test_review_rejects_unknown_status_before_database_access(db_session, bad_status):
    with pytest.raises(HTTPException) as exc:
        conflict_service.review(
            db_session,
            organization_id=uuid.uuid4(),
            conflict_id=uuid.uuid4(),
            status=bad_status,
            note=None,
            actor_user_id=uuid.uuid4(),
            commit=False,
        )

    assert exc.value.status_code == 422
    assert "status must be one of" in exc.value.detail


def test_review_updates_conflict_and_flushes_when_commit_is_false(monkeypatch):
    organization_id = uuid.uuid4()
    conflict_id = uuid.uuid4()
    actor_user_id = uuid.uuid4()
    knowledge_object_id = uuid.uuid4()
    conflict = _FakeConflict(
        conflict_id=conflict_id,
        organization_id=organization_id,
        knowledge_object_id=knowledge_object_id,
    )
    db = _FakeSession(conflict)
    calls, fixed_now = _install_review_doubles(monkeypatch)

    result = conflict_service.review(
        db,
        organization_id=organization_id,
        conflict_id=conflict_id,
        status="under_review",
        note="  contextual note  ",
        actor_user_id=actor_user_id,
        commit=False,
    )

    assert result == {
        "id": conflict_id,
        "status": "under_review",
        "resolution_note": "contextual note",
        "reviewed_by_user_id": actor_user_id,
        "reviewed_at": fixed_now,
    }
    assert db.commits == 0
    assert db.flushes == 1
    assert db.refreshed == [conflict]
    assert len(db.executed) == 1
    assert calls["sync"] == [(conflict, actor_user_id)]
    assert calls["audit"] == [
        {
            "organization_id": organization_id,
            "user_id": actor_user_id,
            "action": "evidence_conflict.reviewed",
            "resource_type": "evidence_conflict",
            "resource_id": conflict_id,
            "new_value": {"status": "under_review"},
        }
    ]
    assert len(calls["revision"]) == 1
    revision = calls["revision"][0]
    assert revision["organization_id"] == organization_id
    assert revision["knowledge_object_ids"] == {knowledge_object_id}
    assert revision["actor_user_id"] == actor_user_id
    assert revision["change_summary"] == "Evidence conflict review updated"
    assert revision["changes"] == [
        {
            "kind": "evidence_conflict",
            "id": conflict_id,
            "before": {"status": "unreviewed", "note": None},
            "after": {"status": "under_review", "note": "contextual note"},
        }
    ]


def test_review_includes_synced_gap_change_and_commits(monkeypatch):
    organization_id = uuid.uuid4()
    conflict_id = uuid.uuid4()
    actor_user_id = uuid.uuid4()
    gap = _FakeGap(uuid.uuid4())
    conflict = _FakeConflict(conflict_id=conflict_id, organization_id=organization_id)
    db = _FakeSession(conflict)
    calls, _ = _install_review_doubles(monkeypatch, gap=gap)

    result = conflict_service.review(
        db,
        organization_id=organization_id,
        conflict_id=conflict_id,
        status="resolved",
        note="  because the evidence is clearer  ",
        actor_user_id=actor_user_id,
        commit=True,
    )

    assert result["status"] == "resolved"
    assert result["resolution_note"] == "because the evidence is clearer"
    assert db.commits == 1
    assert db.flushes == 0
    revision = calls["revision"][0]
    assert revision["knowledge_object_ids"] == set()
    assert revision["changes"] == [
        {
            "kind": "evidence_conflict",
            "id": conflict_id,
            "before": {"status": "unreviewed", "note": None},
            "after": {"status": "resolved", "note": "because the evidence is clearer"},
        },
        {
            "kind": "knowledge_gap",
            "id": gap.id,
            "before": {"gap": "before"},
            "after": {"gap": "after"},
        },
    ]


def test_review_requires_written_reason_for_resolution(monkeypatch):
    organization_id = uuid.uuid4()
    conflict_id = uuid.uuid4()
    conflict = _FakeConflict(conflict_id=conflict_id, organization_id=organization_id)
    db = _FakeSession(conflict)
    _install_review_doubles(monkeypatch)

    with pytest.raises(HTTPException) as exc:
        conflict_service.review(
            db,
            organization_id=organization_id,
            conflict_id=conflict_id,
            status="resolved",
            note="   ",
            actor_user_id=uuid.uuid4(),
            commit=False,
        )

    assert exc.value.status_code == 422
    assert "written reason" in exc.value.detail
    assert db.commits == 0
    assert db.flushes == 0


def test_review_returns_404_when_conflict_is_not_visible(monkeypatch):
    organization_id = uuid.uuid4()
    db = _FakeSession(None)
    _install_review_doubles(monkeypatch)

    with pytest.raises(HTTPException) as exc:
        conflict_service.review(
            db,
            organization_id=organization_id,
            conflict_id=uuid.uuid4(),
            status="under_review",
            note=None,
            actor_user_id=uuid.uuid4(),
            commit=False,
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == "Conflict not found."
