"""§23: knowledge gap detail fields, retraction gaps, and semantic internal linking."""
from __future__ import annotations

import uuid

from sqlalchemy import func, select

from app.integrations.publication_integrity.base import ProviderOutcome
from app.models.ai_center import AIJob, AIJobItem, AIRoutingPolicy
from app.models.knowledge_gap import KnowledgeGap
from app.models.knowledge_object import KnowledgeObject
from app.models.publication import PublicationReference
from app.models.publication_integrity import PublicationIntegrityStatus as S
from app.services import knowledge_update_service


class _RetractedProvider:
    name = "fake_retracted"

    def verify(self, query):
        return ProviderOutcome(
            provider="fake_retracted", available=True, status=S.RETRACTED,
            retraction_reason="unreliable results",
            retraction_notice_url="https://example.org/notice",
        )


def _create_ko(client, headers, name="Taranjabin"):
    response = client.post("/api/v1/knowledge", json={"canonical_name": name, "object_type": "plant"},
                           headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_gap_records_reason_evidence_suggested_resolution_and_resolution_history(client, register_org):
    org = register_org()
    ko = _create_ko(client, org["headers"])
    created = client.post("/api/v1/knowledge-gaps", headers=org["headers"], json={
        "knowledge_object_id": ko["id"], "gap_type": "evidence_gap",
        "description": "No clinical evidence yet.",
        "reason": "only in-vitro studies found",
        "existing_evidence": "Two in-vitro studies.",
        "missing_evidence": "A randomised human trial.",
        "suggested_resolution": "Search clinical trial registries.",
        "priority": "high", "recommended_action": "search_clinical_database",
    })
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["reason"] == "only in-vitro studies found"
    assert body["existing_evidence"] == "Two in-vitro studies."
    assert body["missing_evidence"] == "A randomised human trial."
    assert body["suggested_resolution"] == "Search clinical trial registries."
    assert body["resolution_history"][0]["to"] == "open"
    assert body["resolution_history"][0]["from"] is None

    resolved = client.patch(f"/api/v1/knowledge-gaps/{body['id']}", headers=org["headers"], json={
        "status": "resolved", "resolution_note": "trial found",
    }).json()
    assert resolved["status"] == "resolved"
    assert len(resolved["resolution_history"]) == 2
    assert resolved["resolution_history"][1]["from"] == "open"
    assert resolved["resolution_history"][1]["to"] == "resolved"
    assert resolved["resolution_history"][1]["note"] == "trial found"

    reopened = client.patch(f"/api/v1/knowledge-gaps/{body['id']}", headers=org["headers"],
                            json={"status": "open"}).json()
    assert reopened["status"] == "open"
    assert len(reopened["resolution_history"]) == 3
    assert reopened["resolution_history"][2]["note"] == "reopened"


def _claim_with_evidence(client, headers):
    ko = _create_ko(client, headers, name="Taranjabin retraction")
    entity = client.post("/api/v1/entities", json={
        "knowledge_object_id": ko["id"], "entity_type": "plant", "canonical_name": "Taranjabin",
    }, headers=headers).json()
    claim = client.post("/api/v1/claims", json={
        "knowledge_object_id": ko["id"], "subject_entity_id": entity["id"],
        "predicate": "has_taste", "object_value": "sweet",
    }, headers=headers).json()
    source = client.post("/api/v1/sources", json={"source_type": "scientific_paper", "title": "Paper"},
                         headers=headers).json()
    evidence = client.post("/api/v1/evidence", json={
        "source_id": source["id"], "evidence_strength": "high", "summary": "Sweet taste finding.",
    }, headers=headers).json()
    link = client.post("/api/v1/claim-evidence", json={
        "claim_id": claim["id"], "evidence_id": evidence["id"], "relation": "supports",
    }, headers=headers)
    assert link.status_code == 201, link.text
    return {"ko": ko, "claim": claim, "source": source, "evidence": evidence}


def _refresh_job(db_session, org, ko_id, source_id):
    user_id = uuid.UUID(org["user"]["id"])
    policy = AIRoutingPolicy(organization_id=uuid.UUID(org["organization"]["id"]),
                             name=f"refresh-{uuid.uuid4()}", mode="manual_single")
    db_session.add(policy)
    db_session.flush()
    job = AIJob(
        organization_id=uuid.UUID(org["organization"]["id"]), job_key=f"update-{uuid.uuid4()}",
        goal="extract source claims", policy_id=policy.id, status="completed", output_contract="ktp_v1",
        stage="claim_extraction", knowledge_object_id=uuid.UUID(ko_id), created_by_user_id=user_id,
    )
    db_session.add(job)
    db_session.flush()
    db_session.add(AIJobItem(
        organization_id=job.organization_id, job_id=job.id, item_key="source-1", position=0,
        prompt="Extract all source-grounded claims", source_id=uuid.UUID(source_id), status="completed",
    ))
    db_session.flush()
    return job


def test_retraction_creates_evidence_gap_once(client, register_org, db_session):
    org = register_org()
    ctx = _claim_with_evidence(client, org["headers"])
    job = _refresh_job(db_session, org, ctx["ko"]["id"], ctx["source"]["id"])
    revalidation = knowledge_update_service.revalidate_source_integrity(
        db_session, job=job, providers=[_RetractedProvider()])
    impact = knowledge_update_service.assess_retraction_impact(
        db_session, organization_id=job.organization_id, knowledge_object_id=job.knowledge_object_id,
        retracted_source_ids=[uuid.UUID(s) for s in revalidation["retracted"]],
    )
    knowledge_update_service.record_retraction_correction(
        db_session, job=job, impact=impact, revalidation=revalidation)

    gaps = db_session.scalars(select(KnowledgeGap).where(
        KnowledgeGap.knowledge_object_id == uuid.UUID(ctx["ko"]["id"]))).all()
    assert len(gaps) == 1
    gap = gaps[0]
    assert gap.gap_type.value == "evidence_gap"
    assert gap.reason == "subsequent_retraction"
    assert gap.status.value == "open"
    assert gap.metadata_["retracted_source_ids"] == [ctx["source"]["id"]]
    assert gap.metadata_["affected_claim_ids"] == [ctx["claim"]["id"]]
    assert gap.missing_evidence and gap.suggested_resolution

    # The same refresh never records a duplicate gap.
    knowledge_update_service.record_retraction_correction(
        db_session, job=job, impact=impact, revalidation=revalidation)
    assert db_session.scalar(select(func.count()).select_from(KnowledgeGap).where(
        KnowledgeGap.knowledge_object_id == uuid.UUID(ctx["ko"]["id"]))) == 1


def test_internal_link_suggest_approve_edit_reject(client, register_org):
    org = register_org()
    source = client.post("/api/v1/knowledge", headers=org["headers"], json={
        "canonical_name": "Saffron", "object_type": "plant",
        "description": "Saffron contains safranal and crocin.",
    }).json()
    target = client.post("/api/v1/knowledge", headers=org["headers"], json={
        "canonical_name": "Safranal", "object_type": "compound",
    }).json()

    suggested = client.post("/api/v1/knowledge-links/suggest", headers=org["headers"],
                            json={"knowledge_object_id": source["id"]})
    assert suggested.status_code == 200, suggested.text
    items = suggested.json()["items"]
    assert suggested.json()["created"] == 1
    link = items[0]
    assert link["target_knowledge_object_id"] == target["id"]
    assert link["status"] == "suggested"
    assert link["match_method"] == "canonical_name"
    assert link["is_external_citation"] is False
    assert link["link_kind"] == "internal_knowledge_link"

    # Suggesting again does not duplicate the candidate.
    again = client.post("/api/v1/knowledge-links/suggest", headers=org["headers"],
                        json={"knowledge_object_id": source["id"]})
    assert again.json()["created"] == 0

    approved = client.post(f"/api/v1/knowledge-links/{link['id']}/approve", headers=org["headers"])
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    edited = client.patch(f"/api/v1/knowledge-links/{link['id']}", headers=org["headers"],
                          json={"surface_term": "safranal (crocin)", "matched_alias": "safranal"})
    assert edited.json()["surface_term"] == "safranal (crocin)"

    rejected = client.post(f"/api/v1/knowledge-links/{link['id']}/reject", headers=org["headers"],
                           json={"reason": "not relevant"})
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["rejection_reason"] == "not relevant"

    listed = client.get(f"/api/v1/knowledge-links?knowledge_object_id={source['id']}",
                        headers=org["headers"]).json()
    assert listed["total"] == 1


def test_internal_link_alias_and_multilingual_matching(client, register_org):
    org = register_org()
    source = client.post("/api/v1/knowledge", headers=org["headers"], json={
        "canonical_name": "Saffron chemistry", "object_type": "topic",
        "description": "We study Safranal and زعفرانی compounds.",
    }).json()
    alias_target = client.post("/api/v1/knowledge", headers=org["headers"], json={
        "canonical_name": "Safranal compound", "object_type": "compound",
    }).json()
    client.post("/api/v1/entities", headers=org["headers"], json={
        "knowledge_object_id": alias_target["id"], "entity_type": "compound",
        "canonical_name": "Safranal compound", "aliases": ["Safranal"],
    })
    multilingual_target = client.post("/api/v1/knowledge", headers=org["headers"], json={
        "canonical_name": "زعفراني", "object_type": "compound", "language": "fa",
    }).json()

    suggested = client.post("/api/v1/knowledge-links/suggest", headers=org["headers"],
                            json={"knowledge_object_id": source["id"]}).json()
    by_target = {item["target_knowledge_object_id"]: item for item in suggested["items"]}
    assert by_target[alias_target["id"]]["match_method"] == "alias"
    assert by_target[multilingual_target["id"]]["match_method"] == "multilingual"


def test_internal_link_broken_link_prevention_and_new_page_proposal(client, register_org):
    org = register_org()
    source = client.post("/api/v1/knowledge", headers=org["headers"], json={
        "canonical_name": "Saffron", "object_type": "plant",
    }).json()
    other = client.post("/api/v1/knowledge", headers=org["headers"], json={
        "canonical_name": "Crocin", "object_type": "compound",
    }).json()

    proposed = client.post("/api/v1/knowledge-links/propose-new-page", headers=org["headers"],
                           json={"source_knowledge_object_id": source["id"], "term": "Picrocrocin"})
    assert proposed.status_code == 201, proposed.text
    proposal = proposed.json()
    assert proposal["proposed_new_page"] is True
    assert proposal["target_knowledge_object_id"] is None
    assert proposal["proposed_page_name"] == "Picrocrocin"

    # A new-page proposal cannot be approved before the page exists.
    blocked = client.post(f"/api/v1/knowledge-links/{proposal['id']}/approve", headers=org["headers"])
    assert blocked.status_code == 422

    # A link to a page in another organization is refused.
    other_org = register_org()
    foreign = client.post("/api/v1/knowledge", headers=other_org["headers"], json={
        "canonical_name": "Foreign page", "object_type": "topic",
    }).json()
    refused = client.post("/api/v1/knowledge-links", headers=org["headers"], json={
        "source_knowledge_object_id": source["id"], "target_knowledge_object_id": foreign["id"],
        "surface_term": "foreign",
    })
    assert refused.status_code == 422

    # A page cannot link to itself.
    self_link = client.post("/api/v1/knowledge-links", headers=org["headers"], json={
        "source_knowledge_object_id": source["id"], "target_knowledge_object_id": source["id"],
        "surface_term": "saffron",
    })
    assert self_link.status_code == 422

    # Editing the proposal onto a real page clears the new-page flag and can be approved.
    edited = client.patch(f"/api/v1/knowledge-links/{proposal['id']}", headers=org["headers"],
                          json={"target_knowledge_object_id": other["id"]})
    assert edited.json()["target_knowledge_object_id"] == other["id"]
    assert edited.json()["proposed_new_page"] is False
    approved = client.post(f"/api/v1/knowledge-links/{proposal['id']}/approve", headers=org["headers"])
    assert approved.json()["status"] == "approved"


def test_internal_links_never_create_external_citations(client, register_org, db_session):
    org = register_org()
    source = client.post("/api/v1/knowledge", headers=org["headers"], json={
        "canonical_name": "Saffron", "object_type": "plant", "description": "Contains safranal.",
    }).json()
    target = client.post("/api/v1/knowledge", headers=org["headers"], json={
        "canonical_name": "Safranal", "object_type": "compound",
    }).json()
    suggested = client.post("/api/v1/knowledge-links/suggest", headers=org["headers"],
                            json={"knowledge_object_id": source["id"]}).json()
    link = suggested["items"][0]
    client.post(f"/api/v1/knowledge-links/{link['id']}/approve", headers=org["headers"])
    assert db_session.scalar(select(func.count()).select_from(PublicationReference)) == 0

def test_internal_link_validation_leaves_existing_proposal_intact(client, register_org):
    org = register_org()
    headers = org["headers"]
    source = client.post("/api/v1/knowledge", headers=headers, json={
        "canonical_name": "Saffron", "object_type": "plant",
    })
    assert source.status_code == 201, source.text
    source_id = source.json()["id"]
    base = {"source_knowledge_object_id": source_id, "surface_term": "Crocin"}

    invalid_links = [
        ({"match_method": "unknown"}, "Unknown internal link match method"),
        ({"status": "unknown"}, "Unknown internal link status"),
        ({"surface_term": "   "}, "A surface term is required for an internal link"),
        ({"status": "approved"}, "An approved internal link needs an existing target page"),
        ({}, "A link without a target must propose a new page"),
    ]
    for overrides, detail in invalid_links:
        response = client.post("/api/v1/knowledge-links", headers=headers, json={**base, **overrides})
        assert response.status_code == 422, response.text
        body = response.json()
        assert body["error"]["code"] == "VALIDATION_ERROR", body
        assert body["error"]["message"] == detail, body
        assert body["request_id"], body

    proposal = client.post("/api/v1/knowledge-links", headers=headers, json={
        **base, "proposed_page_name": "Crocin",
    })
    assert proposal.status_code == 201, proposal.text
    saved = proposal.json()
    assert saved["proposed_new_page"] is True
    assert saved["status"] == "suggested"
    assert saved["target_knowledge_object_id"] is None
    assert saved["reviewed_by_user_id"] is None

    path = f"/api/v1/knowledge-links/{saved['id']}"
    invalid_edits = [
        ({"surface_term": "  "}, "A surface term cannot be empty"),
        ({"surface_term": "Changed term", "matched_alias": "Changed alias",
          "target_knowledge_object_id": source_id},
         "A knowledge page cannot link to itself"),
        ({"surface_term": "Changed term", "matched_alias": "Changed alias",
          "target_knowledge_object_id": "00000000-0000-0000-0000-000000000001"},
         "Target knowledge page does not exist in this organization"),
    ]
    for payload, detail in invalid_edits:
        response = client.patch(path, headers=headers, json=payload)
        assert response.status_code == 422, response.text
        body = response.json()
        assert body["error"]["code"] == "VALIDATION_ERROR", body
        assert body["error"]["message"] == detail, body
        assert body["request_id"], body

    listed = client.get("/api/v1/knowledge-links", headers=headers,
                        params={"knowledge_object_id": source_id, "status": "suggested"})
    assert listed.status_code == 200, listed.text
    assert listed.json() == {"items": [saved], "total": 1}
