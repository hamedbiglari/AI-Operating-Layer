"""Regression tests for update_knowledge_object metadata and category branches."""

from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services import knowledge_service as svc


def _snapshot_view(obj):
    return {
        "canonical_name": obj.canonical_name,
        "description": obj.description,
        "status": obj.status.value,
        "language": obj.language,
        "confidence": obj.confidence,
        "public_visibility": obj.public_visibility,
        "ai_visibility": obj.ai_visibility,
        "category_id": str(obj.category_id) if obj.category_id is not None else None,
    }


@pytest.fixture
def knowledge_object():
    return SimpleNamespace(
        canonical_name="Original name",
        description="Original description",
        status=SimpleNamespace(value="draft"),
        language="en",
        confidence=0.5,
        public_visibility=False,
        ai_visibility=True,
        category_id=None,
        organization_id=uuid4(),
        id=uuid4(),
    )


@pytest.fixture
def service_spies(monkeypatch):
    snapshot = MagicMock()
    audit = MagicMock()
    monkeypatch.setattr(svc, "_serialize_snapshot", _snapshot_view)
    monkeypatch.setattr(svc, "_snapshot_and_bump_version", snapshot)
    monkeypatch.setattr(svc, "record_audit_log", audit)
    return snapshot, audit


@pytest.mark.parametrize(
    ("field", "old_value", "new_value", "untouched_field", "untouched_value"),
    [
        ("language", "en", "fa", "confidence", 0.5),
        ("confidence", 0.5, 0.91, "language", "en"),
    ],
)
def test_update_knowledge_object_updates_language_and_confidence(
    knowledge_object,
    service_spies,
    field,
    old_value,
    new_value,
    untouched_field,
    untouched_value,
):
    db = MagicMock()
    actor_user_id = uuid4()
    snapshot, audit = service_spies
    updates = {"language": None, "confidence": None}
    updates[field] = new_value

    result = svc.update_knowledge_object(
        db,
        obj=knowledge_object,
        canonical_name=None,
        description=None,
        status=None,
        language=updates["language"],
        confidence=updates["confidence"],
        public_visibility=None,
        ai_visibility=None,
        change_summary="Refine metadata",
        actor_user_id=actor_user_id,
    )

    assert result is knowledge_object
    assert getattr(knowledge_object, field) == new_value
    assert getattr(knowledge_object, untouched_field) == untouched_value

    snapshot.assert_called_once_with(
        db,
        obj=knowledge_object,
        change_summary="Refine metadata",
        actor_user_id=actor_user_id,
    )
    audit.assert_called_once()
    audit_kwargs = audit.call_args.kwargs
    assert audit_kwargs["old_value"][field] == old_value
    assert audit_kwargs["new_value"][field] == new_value
    assert audit_kwargs["old_value"][untouched_field] == untouched_value
    assert audit_kwargs["new_value"][untouched_field] == untouched_value
    assert audit_kwargs["organization_id"] == knowledge_object.organization_id
    assert audit_kwargs["user_id"] == actor_user_id
    assert audit_kwargs["resource_id"] == knowledge_object.id
    db.execute.assert_not_called()
    db.commit.assert_called_once_with()
    db.refresh.assert_called_once_with(knowledge_object)


def test_update_knowledge_object_rejects_missing_category(
    knowledge_object,
    service_spies,
):
    db = MagicMock()
    db.execute.return_value.scalar_one_or_none.return_value = None
    snapshot, audit = service_spies
    actor_user_id = uuid4()
    category_id = uuid4()

    with pytest.raises(HTTPException) as exc_info:
        svc.update_knowledge_object(
            db,
            obj=knowledge_object,
            canonical_name=None,
            description=None,
            status=None,
            language=None,
            confidence=None,
            public_visibility=None,
            ai_visibility=None,
            change_summary="Assign category",
            actor_user_id=actor_user_id,
            category_id=category_id,
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Category not found."
    assert knowledge_object.category_id is None
    db.execute.assert_called_once()
    snapshot.assert_not_called()
    audit.assert_not_called()
    db.commit.assert_not_called()
    db.refresh.assert_not_called()


def test_update_knowledge_object_assigns_valid_tenant_category(
    knowledge_object,
    service_spies,
):
    db = MagicMock()
    category_id = uuid4()
    db.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace(
        id=category_id
    )
    snapshot, audit = service_spies
    actor_user_id = uuid4()

    result = svc.update_knowledge_object(
        db,
        obj=knowledge_object,
        canonical_name=None,
        description=None,
        status=None,
        language=None,
        confidence=None,
        public_visibility=None,
        ai_visibility=None,
        change_summary="Assign category",
        actor_user_id=actor_user_id,
        category_id=category_id,
    )

    assert result is knowledge_object
    assert knowledge_object.category_id == category_id
    db.execute.assert_called_once()
    snapshot.assert_called_once_with(
        db,
        obj=knowledge_object,
        change_summary="Assign category",
        actor_user_id=actor_user_id,
    )
    audit.assert_called_once()
    assert audit.call_args.kwargs["old_value"]["category_id"] is None
    assert audit.call_args.kwargs["new_value"]["category_id"] == str(category_id)
    db.commit.assert_called_once_with()
    db.refresh.assert_called_once_with(knowledge_object)
