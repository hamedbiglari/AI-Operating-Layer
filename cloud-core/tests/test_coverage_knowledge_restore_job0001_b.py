from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services import knowledge_restore_service as svc


@pytest.fixture
def scope():
    return {
        "organization_id": uuid4(),
        "knowledge_object_id": uuid4(),
        "user_id": uuid4(),
    }


def test_history_without_change_summary(scope):
    db = MagicMock()
    now = datetime.now(timezone.utc)
    db.scalars.side_effect = [
        SimpleNamespace(all=lambda: [
            SimpleNamespace(
                created_at=now,
                version=1,
                change_summary=None,
            )
        ]),
        SimpleNamespace(all=lambda: []),
    ]
    result = svc.list_history_points(
        db,
        organization_id=scope["organization_id"],
        knowledge_object_id=scope["knowledge_object_id"],
        limit=10,
        offset=0,
    )
    assert result["total"] == 1
    assert result["items"][0]["knowledge_version"] == 1
    assert result["items"][0]["graph_version"] == 0
    assert result["items"][0]["change_summary"] == "Saved knowledge state"


def test_evidence_topics_include_existing_relationships(monkeypatch):
    db = MagicMock()
    claim_topic, relation_topic = uuid4(), uuid4()
    existing_id, missing_id = uuid4(), uuid4()
    relation = object()

    db.scalars.side_effect = [
        SimpleNamespace(all=lambda: [claim_topic]),
        SimpleNamespace(all=lambda: [existing_id, missing_id]),
    ]
    db.get.side_effect = [relation, None]
    resolver = MagicMock(return_value={relation_topic})
    monkeypatch.setattr(
        svc.graph_history, "relationship_topic_ids", resolver
    )

    assert svc._evidence_topic_ids(db, uuid4()) == {
        claim_topic, relation_topic
    }
    resolver.assert_called_once_with(db, relation)
    assert db.get.call_count == 2


def test_entity_topics_include_relationships_without_entity(monkeypatch):
    db = MagicMock()
    claim_topic, relation_topic = uuid4(), uuid4()
    relation = object()

    db.scalars.side_effect = [
        SimpleNamespace(all=lambda: [claim_topic]),
        SimpleNamespace(all=lambda: [relation]),
    ]
    db.get.return_value = None
    resolver = MagicMock(return_value={relation_topic})
    monkeypatch.setattr(
        svc.graph_history, "relationship_topic_ids", resolver
    )

    assert svc._entity_topic_ids(db, uuid4()) == {
        claim_topic, relation_topic
    }
    resolver.assert_called_once_with(db, relation)


@pytest.mark.parametrize("kind", ["relationship", "claim"])
@pytest.mark.parametrize("shared", [False, True])
def test_shared_graph_records_protected(
    monkeypatch, scope, kind, shared
):
    db = MagicMock()
    row = SimpleNamespace(id=uuid4())
    relation = row if kind == "relationship" else object()
    topic = scope["knowledge_object_id"]
    topics = {topic, uuid4()} if shared else {topic}

    db.scalars.return_value.all.return_value = [relation]
    resolver = MagicMock(return_value=topics)
    monkeypatch.setattr(
        svc.graph_history, "relationship_topic_ids", resolver
    )

    args = {
        "kind": kind,
        "row": row,
        "knowledge_object_id": topic,
    }

    if shared:
        with pytest.raises(HTTPException) as exc:
            svc._assert_not_shared(db, **args)
        assert exc.value.status_code == 409
        assert "shared with another" in exc.value.detail
    else:
        assert svc._assert_not_shared(db, **args) is None

    resolver.assert_called_once_with(db, relation)
    db.delete.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.parametrize(
    "kind",
    ["entity", "claim", "knowledge_gap", "evidence_conflict"],
)
def test_scoped_row_rejects_other_knowledge(scope, kind):
    db = MagicMock()
    db.scalar.return_value = SimpleNamespace(
        knowledge_object_id=uuid4()
    )
    with pytest.raises(HTTPException) as exc:
        svc._get_scoped_row(
            db,
            kind=kind,
            record_id=uuid4(),
            organization_id=scope["organization_id"],
            knowledge_object_id=scope["knowledge_object_id"],
        )
    assert exc.value.status_code == 409
    assert "knowledge-object boundary" in exc.value.detail
    db.commit.assert_not_called()


@pytest.mark.parametrize("kind", [
    "relationship",
    "claim_evidence",
    "relationship_evidence",
])
@pytest.mark.parametrize("allowed", [False, True])
def test_scoped_graph_membership(
    monkeypatch, scope, kind, allowed
):
    db = MagicMock()
    topic = scope["knowledge_object_id"]
    actual_topic = topic if allowed else uuid4()
    row = SimpleNamespace(
        id=uuid4(),
        claim_id=uuid4(),
        relationship_id=uuid4(),
    )
    db.scalar.side_effect = (
        [row, actual_topic] if kind == "claim_evidence"
        else [row]
    )
    db.get.return_value = object()

    monkeypatch.setattr(
        svc.graph_history,
        "relationship_topic_ids",
        lambda *args: {actual_topic},
    )

    args = {
        "kind": kind,
        "record_id": row.id,
        "organization_id": scope["organization_id"],
        "knowledge_object_id": topic,
    }

    if allowed:
        assert svc._get_scoped_row(db, **args) is row
    else:
        with pytest.raises(HTTPException) as exc:
            svc._get_scoped_row(db, **args)
        assert exc.value.status_code == 409

    db.commit.assert_not_called()


def test_relationship_evidence_missing_parent(scope):
    db = MagicMock()
    db.scalar.return_value = SimpleNamespace(
        relationship_id=uuid4()
    )
    db.get.return_value = None

    with pytest.raises(HTTPException) as exc:
        svc._get_scoped_row(
            db,
            kind="relationship_evidence",
            record_id=uuid4(),
            organization_id=scope["organization_id"],
            knowledge_object_id=scope["knowledge_object_id"],
        )

    assert exc.value.status_code == 409
    assert "relationship evidence" in exc.value.detail


def test_relationship_other_endpoint_type(scope):
    db = MagicMock()
    svc._validate_references(
        db,
        kind="relationship",
        values={
            "subject_type": "knowledge_object",
            "subject_id": scope["knowledge_object_id"],
            "object_type": "source",
            "object_id": uuid4(),
        },
        **scope,
    )
    assert db.scalar.call_count == 1
    db.commit.assert_not_called()