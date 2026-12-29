"""DB-backed tests: publication-integrity eligibility gate (master prompt section 20.5).

Retracted findings must never be created, verified, synthesised, graphed or retrieved
as scientific evidence.
"""
import uuid

import pytest
from fastapi import HTTPException

from app.ai.context_assembly import Budgets
from app.integrations.publication_integrity.base import ProviderOutcome
from app.models.claim import Claim
from app.models.enums import ClaimEvidenceStrength, GraphNodeType
from app.models.publication_integrity import PublicationIntegrityStatus as S
from app.models.relationship import Relationship
from app.models.source import Source
from app.services import claim_evidence_service, knowledge_query_service, publication_integrity_service, relationship_service, synthesis_service


class _RetractedProvider:
    name = "fake_retracted"

    def verify(self, query):
        return ProviderOutcome(
            provider="fake_retracted", available=True, status=S.RETRACTED,
            retraction_reason="unreliable results",
            retraction_notice_url="https://example.org/notice",
        )


def _make_source(client, headers, *, title="Paper"):
    r = client.post("/api/v1/sources", json={"source_type": "scientific_paper", "title": title}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _retract(db_session, source_id):
    source = db_session.get(Source, uuid.UUID(str(source_id)))
    publication_integrity_service.verify_source_integrity(
        db_session, source=source, providers=[_RetractedProvider()], commit=False)
    assert source.scientific_evidence_eligible is False
    return source


def _claim_with_evidence(client, headers):
    ko = client.post("/api/v1/knowledge", json={"canonical_name": "Taranjabin", "object_type": "plant"},
                     headers=headers).json()
    e1 = client.post("/api/v1/entities", json={"knowledge_object_id": ko["id"], "entity_type": "plant",
                                               "canonical_name": "Taranjabin"}, headers=headers).json()
    e2 = client.post("/api/v1/entities", json={"knowledge_object_id": ko["id"], "entity_type": "compound",
                                               "canonical_name": "Mannitol"}, headers=headers).json()
    claim = client.post("/api/v1/claims", json={
        "knowledge_object_id": ko["id"], "subject_entity_id": e1["id"],
        "predicate": "has_taste", "object_value": "sweet"}, headers=headers).json()
    source_id = _make_source(client, headers)
    ev = client.post("/api/v1/evidence", json={
        "source_id": source_id, "evidence_strength": "high", "summary": "Sweet taste finding."},
        headers=headers)
    assert ev.status_code == 201, ev.text
    evidence = ev.json()
    link = client.post("/api/v1/claim-evidence", json={
        "claim_id": claim["id"], "evidence_id": evidence["id"], "relation": "supports"}, headers=headers)
    assert link.status_code == 201, link.text
    return {"ko": ko, "e1": e1, "e2": e2, "claim": claim, "evidence": evidence, "source_id": source_id}


def test_evidence_creation_blocked_for_retracted_source(client, register_org, db_session):
    org = register_org()
    source_id = _make_source(client, org["headers"])
    _retract(db_session, source_id)

    r = client.post("/api/v1/evidence", json={
        "source_id": source_id, "evidence_strength": "high", "summary": "Finding."}, headers=org["headers"])
    assert r.status_code == 422, r.text
    assert "retracted" in r.text.lower()


def test_evidence_verification_blocked_when_source_retracted(client, register_org, db_session):
    org = register_org()
    ctx = _claim_with_evidence(client, org["headers"])
    _retract(db_session, ctx["source_id"])

    r = client.post(f"/api/v1/evidence/{ctx['evidence']['id']}/review",
                    json={"status": "verified"}, headers=org["headers"])
    assert r.status_code == 422, r.text
    assert "retracted" in r.text.lower()


def test_synthesis_excludes_retracted_evidence(client, register_org, db_session):
    org = register_org()
    ctx = _claim_with_evidence(client, org["headers"])
    org_id = uuid.UUID(org["organization"]["id"])
    ko_id = uuid.UUID(ctx["ko"]["id"])

    units, scope = synthesis_service.collect_units(db_session, organization_id=org_id, knowledge_object_id=ko_id)
    assert any(u.evidence for u in units), "precondition: evidence is visible before retraction"

    _retract(db_session, ctx["source_id"])

    for include_unverified in (True, False):
        units, scope = synthesis_service.collect_units(
            db_session, organization_id=org_id, knowledge_object_id=ko_id, include_unverified=include_unverified)
        assert units == [], "the unsupported claim text must also stay out of synthesis prompts"
        assert scope["claims_excluded_by_filters"]["by_publication_integrity"] == 1


def test_synthesis_cannot_resume_or_publish_after_input_retraction(client, register_org, db_session):
    org = register_org()
    ctx = _claim_with_evidence(client, org["headers"])
    run = synthesis_service.create_run(
        db_session, organization_id=uuid.UUID(org["organization"]["id"]), user_id=uuid.UUID(org["user"]["id"]),
        knowledge_object_id=uuid.UUID(ctx["ko"]["id"]), task="Summarize the supporting evidence",
        budgets=Budgets(), plan_only=True)
    assert run.input_units == 1
    _retract(db_session, ctx["source_id"])

    run.status = "completed_with_gaps"
    run.result_text = "An earlier model output. [[U1]]"
    with pytest.raises(HTTPException) as error:
        synthesis_service.to_publication(db_session, run)
    assert error.value.status_code == 409
    assert run.publication_id is None

    run.status = "queued"
    assert synthesis_service.advance(db_session, run).status == "failed"
    assert run.failure_reason == synthesis_service.INTEGRITY_CHANGED


def test_retrieval_excludes_retracted_evidence(client, register_org, db_session):
    org = register_org()
    ctx = _claim_with_evidence(client, org["headers"])
    org_id = uuid.UUID(org["organization"]["id"])
    claim_id = uuid.UUID(ctx["claim"]["id"])

    before = knowledge_query_service.claim_evidence(db_session, organization_id=org_id, claim_id=claim_id)
    assert len(before["evidence"]) == 1

    _retract(db_session, ctx["source_id"])

    after = knowledge_query_service.claim_evidence(db_session, organization_id=org_id, claim_id=claim_id)
    assert after["evidence"] == []
    assert after["verified_direct_support"] == 0


def test_graph_rollup_excludes_retracted_evidence(client, register_org, db_session):
    org = register_org()
    ctx = _claim_with_evidence(client, org["headers"])
    org_id = uuid.UUID(org["organization"]["id"])
    user_id = uuid.UUID(org["user"]["id"])
    rel = Relationship(
        organization_id=org_id, owner_user_id=user_id,
        subject_type=GraphNodeType.ENTITY, subject_id=uuid.UUID(ctx["e1"]["id"]),
        predicate="related_to",
        object_type=GraphNodeType.ENTITY, object_id=uuid.UUID(ctx["e2"]["id"]),
        source_claim_id=uuid.UUID(ctx["claim"]["id"]),
    )
    db_session.add(rel)
    db_session.flush()

    from sqlalchemy import select

    def _rollup_evidence_ids():
        links = relationship_service._relationship_evidence_rollup_query(
            organization_id=org_id, user_id=user_id)
        return {str(r) for r in db_session.execute(select(links.c.evidence_id)).scalars().all()}

    assert ctx["evidence"]["id"] in _rollup_evidence_ids()
    _retract(db_session, ctx["source_id"])
    assert ctx["evidence"]["id"] not in _rollup_evidence_ids()

def test_claim_aggregate_excludes_retracted_evidence(client, register_org, db_session):
    """Section 24: a claim supported only by retracted findings must not stay valid."""
    org = register_org()
    ctx = _claim_with_evidence(client, org["headers"])
    r = client.post(f"/api/v1/evidence/{ctx['evidence']['id']}/review",
                    json={"status": "verified"}, headers=org["headers"])
    assert r.status_code == 200, r.text
    claim_id = uuid.UUID(ctx["claim"]["id"])
    before = db_session.get(Claim, claim_id)
    assert before.evidence_strength != ClaimEvidenceStrength.UNVERIFIED

    _retract(db_session, ctx["source_id"])
    claim_evidence_service.recompute_claim_aggregate(db_session, claim_id=claim_id, actor_user_id=None)
    db_session.expire_all()
    after = db_session.get(Claim, claim_id)
    assert after.evidence_strength == ClaimEvidenceStrength.UNVERIFIED
