"""Database regressions for Knowledge Transfer Package reconciliation."""

from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.enums import EvidenceStatus
from app.models.evidence import Evidence
from app.models.evidence_conflict import EvidenceConflict
from app.models.knowledge_object import KnowledgeObject
from app.models.knowledge_transfer import KnowledgeTransferRecord
from app.services.knowledge_reconciliation_service import EntityResolutionOverride, ingest
from tests.test_v5_knowledge_reconstruction import (
    S1,
    S3,
    _contains,
    _ev,
    _pkg,
    org,  # noqa: F401
    world,  # noqa: F401
)


@pytest.fixture
def topic(db_session, world):
    return db_session.get(KnowledgeObject, UUID(world["ko"]["id"]))


def _ingest(db, topic, raw, **options):
    options.setdefault("actor_user_id", topic.owner_user_id)
    return ingest(
        db,
        organization_id=topic.organization_id,
        knowledge_object_id=topic.id,
        submitted_by="test:reconciliation",
        raw=raw,
        **options,
    )


def _entity_claim(name, *, evidence=()):
    return {
        "local_id": "c1",
        "subject": "Toranjebin",
        "predicate": "contains",
        "object_entity": name,
        "evidence": list(evidence),
    }


def test_ingest_requires_actor_identity(db_session, topic):
    with pytest.raises(HTTPException) as exc:
        _ingest(db_session, topic, _pkg(), actor_user_id=None)

    assert exc.value.status_code == 403
    assert exc.value.detail == "A user identity is required to update private knowledge"
    assert db_session.scalar(
        select(KnowledgeTransferRecord.id).where(KnowledgeTransferRecord.knowledge_object_id == topic.id)
    ) is None


@pytest.mark.parametrize(
    ("role", "unknown_name", "target", "detail"),
    [
        pytest.param(
            "object_entity", "Sucrose", "man",
            "Confirmed Entity match no longer matches the KTP claim",
            id="stale-package-name",
        ),
        pytest.param(
            "object_entity", "Mannitol", None,
            "Confirmed Entity match is no longer active in this topic",
            id="missing-target-entity",
        ),
        pytest.param(
            "subject", "Toranjebin", "man",
            "Confirmed Entity match conflicts with current name resolution",
            id="conflicting-subject",
        ),
        pytest.param(
            "object_entity", "Mannitol", "tor",
            "Confirmed Entity match conflicts with current name resolution",
            id="conflicting-object",
        ),
    ],
)
def test_ingest_rejects_stale_entity_override(db_session, topic, world, role, unknown_name, target, detail):
    original = "tor" if role == "subject" else "man"
    override = EntityResolutionOverride(
        decision_id=uuid4(),
        original_entity_id=UUID(world[original]["id"]),
        resolved_entity_id=UUID(world[target]["id"]) if target is not None else uuid4(),
        unknown_name=unknown_name,
    )
    raw = _pkg(_entity_claim("Mannitol", evidence=[_ev(world, "s1", S1)]))

    with pytest.raises(HTTPException) as exc:
        _ingest(db_session, topic, raw, entity_resolution_overrides={("c1", role): override})

    assert exc.value.status_code == 409
    assert exc.value.detail == detail
    assert db_session.scalar(select(Claim.id).where(Claim.knowledge_object_id == topic.id)) is None


def test_ingest_applies_confirmed_object_entity(db_session, topic, world):
    unknown_name = "Mannitoll"
    mannitol_id = UUID(world["man"]["id"])
    override = EntityResolutionOverride(
        decision_id=uuid4(),
        original_entity_id=mannitol_id,
        resolved_entity_id=mannitol_id,
        unknown_name=unknown_name,
    )
    raw = _pkg(_entity_claim(unknown_name, evidence=[_ev(world, "s1", S1)]))

    record = _ingest(db_session, topic, raw, entity_resolution_overrides={("c1", "object_entity"): override})

    assert record.status == "reconciled"
    assert record.validation["claims"] == [{
        "local_id": "c1",
        "accepted": True,
        "reason": None,
        "rejected_evidence": [],
        "entity_resolution_applied": [{
            "role": "object_entity",
            "unknown_name": unknown_name,
            "decision_id": str(override.decision_id),
            "original_entity_id": str(mannitol_id),
            "resolved_entity_id": str(mannitol_id),
        }],
    }]
    outcome, = record.reconciliation["claims"]
    assert outcome["outcome"] == "new_claim"
    assert outcome["links_created"] == 1
    claim = db_session.get(Claim, UUID(outcome["claim_id"]))
    assert claim.subject_entity_id == UUID(world["tor"]["id"])
    assert claim.object_entity_id == mannitol_id
    assert claim.object_value is None


@pytest.mark.parametrize(("name", "has_suggestion"), [("Xy", False), ("Mannitoll", True)])
def test_unknown_object_entity_is_rejected_with_only_matching_suggestions(
    db_session, topic, world, name, has_suggestion
):
    record = _ingest(db_session, topic, _pkg(_entity_claim(name)))

    assert record.status == "nothing_accepted"
    verdict, = record.validation["claims"]
    assert verdict["accepted"] is False
    assert verdict["reason"] == "UNKNOWN_OBJECT_ENTITY"
    assert record.reconciliation["claims"] == []
    assert record.reconciliation["entity_candidates"] == [name]
    if has_suggestion:
        suggestion, = verdict["entity_resolution_suggestions"]
        assert suggestion["role"] == "object_entity"
        assert suggestion["unknown_name"] == name
        assert suggestion["candidates"][0]["entity_id"] == world["man"]["id"]
    else:
        assert "entity_resolution_suggestions" not in verdict


@pytest.mark.parametrize("object_fields", [{}, {"object_entity": "Mannitol", "object_value": "mannitol"}])
def test_ingest_requires_exactly_one_claim_object(db_session, topic, object_fields):
    claim = {"local_id": "c1", "subject": "Toranjebin", "predicate": "contains", **object_fields}

    record = _ingest(db_session, topic, _pkg(claim))

    assert record.status == "nothing_accepted"
    assert record.validation["claims"] == [{
        "local_id": "c1", "accepted": False, "reason": "OBJECT_REQUIRED", "rejected_evidence": [],
    }]
    assert record.reconciliation["claims"] == []
    assert db_session.scalar(select(Claim.id).where(Claim.knowledge_object_id == topic.id)) is None


def test_repeated_links_and_conflict_state(db_session, topic, world):
    support = _ev(world, "s1", S1)
    contradiction = _ev(world, "s3", S3, relation="contradicts")
    initial = _ingest(db_session, topic, _pkg(_contains("initial", [support, contradiction])))
    initial_outcome, = initial.reconciliation["claims"]
    claim_id = UUID(initial_outcome["claim_id"])

    def conflicts():
        return db_session.scalars(select(EvidenceConflict).where(EvidenceConflict.claim_id == claim_id)).all()

    def links_by_relation():
        links = db_session.scalars(select(ClaimEvidence).where(ClaimEvidence.claim_id == claim_id)).all()
        return {link.relation.value: link.evidence_id for link in links}

    assert initial.status == "reconciled"
    assert initial_outcome["outcome"] == "new_claim"
    assert initial_outcome["links_created"] == 2
    assert "conflicts_recorded" not in initial.reconciliation
    assert conflicts() == []
    evidence_ids = links_by_relation()
    assert set(evidence_ids) == {"supports", "contradicts"}

    # Seed human review directly so ingest is the operation that detects the pair.
    for evidence_id in evidence_ids.values():
        evidence = db_session.get(Evidence, evidence_id)
        assert evidence.status == EvidenceStatus.DRAFT
        assert evidence.human_reviewed is False
        evidence.status = EvidenceStatus.VERIFIED
        evidence.human_reviewed = True
    db_session.commit()
    assert conflicts() == []

    repeated = _ingest(db_session, topic, _pkg(_contains("repeat", [support])))
    outcome, = repeated.reconciliation["claims"]
    assert repeated.id != initial.id
    assert repeated.status == "reconciled"
    assert outcome["outcome"] == "no_new_evidence"
    assert outcome["claim_id"] == str(claim_id)
    assert outcome["evidence_created"] == outcome["links_created"] == 0
    assert links_by_relation() == evidence_ids

    conflict, = conflicts()
    assert conflict.status == "unreviewed"
    assert conflict.supporting_evidence_id == evidence_ids["supports"]
    assert conflict.contradicting_evidence_id == evidence_ids["contradicts"]
    assert repeated.reconciliation["conflicts_recorded"] == [str(conflict.id)]

    later = _ingest(db_session, topic, _pkg(_contains("repeat-again", [support])))
    later_outcome, = later.reconciliation["claims"]
    assert later_outcome["outcome"] == "no_new_evidence"
    assert "conflicts_recorded" not in later.reconciliation
    assert [row.id for row in conflicts()] == [conflict.id]
