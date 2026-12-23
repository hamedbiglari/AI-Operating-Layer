"""Focused restore validation and failure-contract tests."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.services import knowledge_restore_service as svc


@pytest.fixture
def scope():
    return {
        "organization_id": uuid4(),
        "user_id": uuid4(),
        "knowledge_object_id": uuid4(),
    }


@pytest.mark.parametrize(
    "kind,answers,error",
    [
        ("evidence", [None], "evidence source"),
        ("evidence", [True], None),
        ("relationship", [None], "relationship endpoint"),
        ("relationship", [True, None], "relationship endpoint"),
        ("relationship", [True, True, None], "relationship source"),
        ("relationship", [True, True, True, None], "source claim"),
        ("relationship", [True, True, True, True], None),
        ("claim", [None], "claim endpoint"),
        ("claim", [True, None], "claim endpoint"),
        ("claim_evidence", [None, True], "claim-evidence"),
        ("claim_evidence", [True, None], "claim-evidence"),
        ("claim_evidence", [True, True], None),
        ("relationship_evidence", [None, True], "relationship-evidence"),
        ("relationship_evidence", [True, None], "relationship-evidence"),
        ("relationship_evidence", [True, True], None),
        ("evidence_conflict", [None, True, True], "conflict"),
        ("evidence_conflict", [True, None, True], "conflict"),
        ("evidence_conflict", [True, True, None], "conflict"),
        ("evidence_conflict", [True, True, True], None),
        ("knowledge_gap", [None], "gap's conflict"),
        ("knowledge_gap", [True], None),
    ],
)
def test_historical_reference_validation(
    monkeypatch, scope, kind, answers, error
):
    db = MagicMock()
    db.scalar.side_effect = answers

    values = {
        "source_id": uuid4(),
        "source_claim_id": uuid4(),
        "subject_type": "knowledge_object",
        "subject_id": scope["knowledge_object_id"],
        "object_type": "entity",
        "object_id": uuid4(),
        "subject_entity_id": uuid4(),
        "object_entity_id": uuid4(),
        "claim_id": uuid4(),
        "evidence_id": uuid4(),
        "relationship_id": uuid4(),
        "supporting_evidence_id": uuid4(),
        "contradicting_evidence_id": uuid4(),
        "source_evidence_conflict_id": uuid4(),
    }

    monkeypatch.setattr(
        svc.graph_history,
        "relationship_topic_ids",
        lambda *args: {scope["knowledge_object_id"]},
    )

    if error is None:
        assert svc._validate_references(
            db, kind=kind, values=values, **scope
        ) is None
    else:
        with pytest.raises(HTTPException) as exc:
            svc._validate_references(
                db, kind=kind, values=values, **scope
            )

        assert exc.value.status_code == 409
        assert error in exc.value.detail

    assert db.scalar.call_count == len(answers)
    db.commit.assert_not_called()


def test_relationship_without_optional_references(scope):
    db = MagicMock()
    db.scalar.side_effect = [True, True]

    svc._validate_references(
        db,
        kind="relationship",
        values={
            "subject_type": "entity",
            "subject_id": uuid4(),
            "object_type": "entity",
            "object_id": uuid4(),
            "source_id": None,
            "source_claim_id": None,
        },
        **scope,
    )

    assert db.scalar.call_count == 2


def test_relationship_evidence_outside_topic(monkeypatch, scope):
    db = MagicMock()
    db.scalar.side_effect = [object(), object()]

    monkeypatch.setattr(
        svc.graph_history,
        "relationship_topic_ids",
        lambda *args: {uuid4()},
    )

    with pytest.raises(HTTPException) as exc:
        svc._validate_references(
            db,
            kind="relationship_evidence",
            values={
                "relationship_id": uuid4(),
                "evidence_id": uuid4(),
            },
            **scope,
        )

    assert exc.value.status_code == 409
    assert "relationship-evidence" in exc.value.detail


def test_conflict_requires_both_evidence_records(scope):
    db = MagicMock()
    db.scalar.side_effect = [object(), object()]

    with pytest.raises(HTTPException) as exc:
        svc._validate_references(
            db,
            kind="evidence_conflict",
            values={
                "claim_id": uuid4(),
                "supporting_evidence_id": uuid4(),
                "contradicting_evidence_id": None,
            },
            **scope,
        )

    assert exc.value.status_code == 409
    assert "conflict" in exc.value.detail
    assert db.scalar.call_count == 2


def test_gap_without_conflict_needs_no_lookup(scope):
    db = MagicMock()

    svc._validate_references(
        db,
        kind="knowledge_gap",
        values={"source_evidence_conflict_id": None},
        **scope,
    )

    db.scalar.assert_not_called()


@pytest.mark.parametrize(
    "target_version", [0, 1]
)
def test_unsupported_history_kind_rejected(target_version):
    revision = SimpleNamespace(
        version=1,
        changes=[{
            "kind": "unsupported_record",
            "record_id": str(uuid4()),
            "before": None,
            "after": {"name": "historical"},
        }],
    )

    with pytest.raises(HTTPException) as exc:
        svc._target_graph_state([revision], target_version)

    assert exc.value.status_code == 409
    assert "unsupported_record" in exc.value.detail


@pytest.mark.parametrize(
    "kind,required",
    [
        ("entity", "merged_by_user_id"),
        ("claim", "confidence"),
        ("relationship", "owner_user_id"),
        ("claim_evidence", "notes"),
        ("relationship_evidence", "notes"),
        ("evidence", "subject_tested"),
        ("evidence_conflict", "comparison"),
        ("knowledge_gap", "privacy_state"),
    ],
)
def test_incomplete_legacy_snapshot_rejected(kind, required):
    with pytest.raises(HTTPException) as exc:
        svc._ensure_complete_snapshot(kind, {})

    assert exc.value.status_code == 409
    assert required in exc.value.detail
    assert "missing historical fields" in exc.value.detail


@pytest.mark.parametrize(
    "failure,expected_status",
    [
        (HTTPException(404, "missing"), 404),
        (IntegrityError("INSERT", {}, Exception("constraint")), 409),
        (RuntimeError("unexpected failure"), None),
    ],
)
def test_restore_rolls_back_on_failure(
    monkeypatch, scope, failure, expected_status
):
    db = MagicMock()

    implementation = MagicMock(side_effect=failure)

    monkeypatch.setattr(
        svc, "_restore_knowledge_point_impl", implementation
    )

    arguments = {
        **scope,
        "target_knowledge_version": 1,
        "target_graph_version": 0,
        "expected_knowledge_version": 2,
        "expected_graph_version": 1,
    }

    if expected_status is None:
        with pytest.raises(RuntimeError) as exc:
            svc.restore_knowledge_point(db, **arguments)

        assert exc.value is failure
    else:
        with pytest.raises(HTTPException) as exc:
            svc.restore_knowledge_point(db, **arguments)

        assert exc.value.status_code == expected_status

        if isinstance(failure, IntegrityError):
            assert exc.value.__cause__ is failure
            assert "no changes were saved" in exc.value.detail

    db.rollback.assert_called_once_with()
    db.commit.assert_not_called()
    implementation.assert_called_once_with(db, **arguments)