"""DB-backed tests: scientific evidence synthesis (master prompt section 19).

Covers the synthesis-method vocabulary, the systematic-review protocol with PRISMA
records derived from the live knowledge base, screening decisions, and the evidence
eligibility gate that keeps review-required sources out of scientific conclusions.
"""
import uuid

from app.integrations.publication_integrity.base import ProviderOutcome
from app.models.publication_integrity import PublicationIntegrityStatus as S
from app.models.source import Source
from app.services import publication_integrity_service, synthesis_service

BASE = "/api/v1/synthesis"


class _Provider:
    def __init__(self, status, name="fake"):
        self.status = status
        self.name = name

    def verify(self, query):
        return ProviderOutcome(provider=self.name, available=True, status=self.status)


def _set_integrity(db_session, source_id, status):
    source = db_session.get(Source, uuid.UUID(str(source_id)))
    publication_integrity_service.verify_source_integrity(
        db_session, source=source, providers=[_Provider(status)], commit=False)
    db_session.flush()
    return source


def _topic(client, headers, *, name="Taranjabin"):
    ko = client.post("/api/v1/knowledge", json={"canonical_name": name, "object_type": "plant"},
                     headers=headers).json()
    ent = client.post("/api/v1/entities", json={"knowledge_object_id": ko["id"], "entity_type": "plant",
                                                "canonical_name": name}, headers=headers).json()
    claim = client.post("/api/v1/claims", json={
        "knowledge_object_id": ko["id"], "subject_entity_id": ent["id"],
        "predicate": "contains", "object_value": "mannitol"}, headers=headers).json()
    return ko, claim


def _add_evidence(client, headers, claim, *, title="Study", doi=None, summary="finding"):
    payload = {"title": title, "source_type": "scientific_paper"}
    if doi:
        payload["doi"] = doi
    src = client.post("/api/v1/sources", json=payload, headers=headers).json()
    ev = client.post("/api/v1/evidence", json={
        "source_id": src["id"], "evidence_strength": "moderate", "summary": summary}, headers=headers)
    assert ev.status_code == 201, ev.text
    link = client.post("/api/v1/claim-evidence", json={
        "claim_id": claim["id"], "evidence_id": ev.json()["id"], "relation": "supports"}, headers=headers)
    assert link.status_code == 201, link.text
    return src, ev.json()


def test_synthesis_methods_endpoint_lists_supported_methods(client, register_org):
    org = register_org()
    r = client.get(f"{BASE}/methods", headers=org["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    keys = [m["key"] for m in body["methods"]]
    assert keys == ["narrative_review", "systematic_review", "umbrella_review", "meta_analysis", "other"]
    assert "systematic_review" in body["systematic_methods"]
    assert body["screening_decisions"] == ["include", "exclude"]


def test_systematic_review_requires_protocol_fields(client, register_org):
    org = register_org()
    r = client.post(f"{BASE}/protocols", headers=org["headers"], json={"method": "systematic_review"})
    assert r.status_code == 422, r.text
    assert r.json()["error"]["reason"] == "incomplete_systematic_protocol"
    assert "search_strategy" in r.json()["error"]["message"]


def test_meta_analysis_requires_statistical_method(client, register_org):
    org = register_org()
    r = client.post(f"{BASE}/protocols", headers=org["headers"], json={
        "method": "meta_analysis",
        "search_strategy": {"databases": ["PubMed"], "query": "taranjabin"},
        "inclusion_criteria": ["human study"], "exclusion_criteria": ["retracted"],
    })
    assert r.status_code == 422, r.text
    assert r.json()["error"]["reason"] == "meta_analysis_requires_statistical_method"


def test_unknown_method_is_rejected(client, register_org):
    org = register_org()
    r = client.post(f"{BASE}/protocols", headers=org["headers"], json={"method": "vibes"})
    assert r.status_code == 422, r.text
    assert r.json()["error"]["reason"] == "unknown_synthesis_method"


def test_prisma_counts_are_derived_from_live_knowledge_base(client, register_org, db_session):
    org = register_org()
    h = org["headers"]
    ko, claim = _topic(client, h)
    s1, _ = _add_evidence(client, h, claim, title="Trial A", doi="10.1000/dup")
    s2, _ = _add_evidence(client, h, claim, title="Trial A copy", doi="10.1000/dup")
    s3, _ = _add_evidence(client, h, claim, title="Trial B", doi="10.1000/other")
    s4, _ = _add_evidence(client, h, claim, title="Trial C", doi="10.1000/retracted")
    s5, _ = _add_evidence(client, h, claim, title="Trial D", doi="10.1000/pending")

    _set_integrity(db_session, s1["id"], S.NOT_RETRACTED)
    _set_integrity(db_session, s3["id"], S.NOT_RETRACTED)
    _set_integrity(db_session, s4["id"], S.RETRACTED)

    r = client.post(f"{BASE}/protocols", headers=h, json={
        "method": "systematic_review", "knowledge_object_id": ko["id"],
        "search_strategy": {"databases": ["PubMed"], "query": "taranjabin"},
        "inclusion_criteria": ["human study"], "exclusion_criteria": ["retracted publication"],
    })
    assert r.status_code == 201, r.text
    protocol = r.json()
    prisma = protocol["prisma"]
    assert prisma["generated_from"] == "live_knowledge_base"
    assert prisma["records_identified"] == 5
    assert prisma["duplicates_removed"] == 1
    assert prisma["records_screened"] == 4
    assert prisma["excluded_retracted"] == 1
    assert prisma["excluded_review_required"] == 0
    assert prisma["pending_verification"] == 1
    assert prisma["studies_included"] == 2
    assert prisma["exclusion_reasons"]["retracted"] == 1
    assert any(x["source_id"] == s4["id"] and x["reason"] == "retracted"
               for x in protocol["retraction_exclusions"])


def test_screening_decision_updates_prisma_and_requires_reason(client, register_org, db_session):
    org = register_org()
    h = org["headers"]
    ko, claim = _topic(client, h)
    s1, _ = _add_evidence(client, h, claim, title="Trial A", doi="10.1000/a")
    s2, _ = _add_evidence(client, h, claim, title="Trial B", doi="10.1000/b")
    _set_integrity(db_session, s1["id"], S.NOT_RETRACTED)
    _set_integrity(db_session, s2["id"], S.NOT_RETRACTED)

    protocol = client.post(f"{BASE}/protocols", headers=h, json={
        "method": "systematic_review", "knowledge_object_id": ko["id"],
        "search_strategy": {"databases": ["PubMed"]},
        "inclusion_criteria": ["human study"], "exclusion_criteria": ["animal-only"],
    }).json()
    assert protocol["prisma"]["studies_included"] == 2

    bad = client.post(f"{BASE}/protocols/{protocol['id']}/screening-decisions", headers=h,
                      json={"source_id": s2["id"], "decision": "exclude"})
    assert bad.status_code == 422, bad.text
    assert bad.json()["error"]["reason"] == "exclusion_requires_reason"

    ok = client.post(f"{BASE}/protocols/{protocol['id']}/screening-decisions", headers=h,
                     json={"source_id": s2["id"], "decision": "exclude", "reason": "animal-only",
                           "stage": "full_text"})
    assert ok.status_code == 201, ok.text
    body = ok.json()
    assert len(body["screening_decisions"]) == 1
    assert body["screening_decisions"][0]["stage"] == "full_text"
    assert body["prisma"]["excluded_by_screening"] == 1
    assert body["prisma"]["studies_included"] == 1

    live = client.get(f"{BASE}/protocols/{protocol['id']}/prisma", headers=h).json()
    assert live["prisma"]["studies_included"] == 1
    assert live["prisma"]["excluded_by_screening"] == 1


def test_synthesis_eligibility_gate_withholds_review_required_source(client, register_org, db_session):
    org = register_org()
    h = org["headers"]
    ko, claim = _topic(client, h)
    pending_src, _ = _add_evidence(client, h, claim, title="Pending Paper", doi="10.1000/pending")
    eligible_src, _ = _add_evidence(client, h, claim, title="Clean Paper", doi="10.1000/clean")
    review_src, _ = _add_evidence(client, h, claim, title="Concern Paper", doi="10.1000/concern")

    _set_integrity(db_session, eligible_src["id"], S.NOT_RETRACTED)
    _set_integrity(db_session, review_src["id"], S.EXPRESSION_OF_CONCERN)

    org_id = uuid.UUID(org["organization"]["id"])
    ko_id = uuid.UUID(ko["id"])
    units, scope = synthesis_service.collect_units(db_session, organization_id=org_id, knowledge_object_id=ko_id)

    eligibilities = {e["eligibility"] for u in units for e in u.evidence}
    assert "eligible" in eligibilities and "pending_verification" in eligibilities
    assert "review_required" not in eligibilities
    assert all(e["source_id"] != review_src["id"] for u in units for e in u.evidence)
    assert scope["evidence_eligibility"]["eligible"] == 1
    assert scope["evidence_eligibility"]["pending_verification"] == 1
    assert scope["evidence_eligibility"]["review_required"] == 1
    assert scope["claims_excluded_by_filters"]["by_publication_integrity"] == 1


def test_collect_units_reports_evidence_distinctions(client, register_org, db_session):
    org = register_org()
    h = org["headers"]
    ko, claim = _topic(client, h)
    src, ev = _add_evidence(client, h, claim, title="Trial D", doi="10.1000/d")
    _set_integrity(db_session, src["id"], S.NOT_RETRACTED)
    client.post(f"/api/v1/evidence/{ev['id']}/review", json={"status": "verified"}, headers=h)

    org_id = uuid.UUID(org["organization"]["id"])
    units, scope = synthesis_service.collect_units(
        db_session, organization_id=org_id, knowledge_object_id=uuid.UUID(ko["id"]))
    d = scope["evidence_distinctions"]
    assert d["verified_evidence"] == 1
    assert d["conflicting_evidence"] == 0
    assert d["unsupported_claims"] == 0
    assert d["retracted_or_review_excluded"] == 0
