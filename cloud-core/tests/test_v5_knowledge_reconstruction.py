"""Prompt v5 Workflow A + E (ADR-134): several workers process different source batches, return Knowledge
Transfer Packages, and the validator + reconciler turn them into one evidence-linked canonical state.

* the same claim from two sources -> one claim with two evidence links (evidence preserved, not deduplicated away);
* a contradicting source -> linked as `contradicts`; a conflict is recorded after human review, without choosing a side;
* same subject+predicate, different value -> a separate variant claim pointing at the one it differs from;
* quotes not found in stored text, sources with no text, unknown entities, unsupported assertions and
  evidence about another substance filed as direct are rejected with a reason, never silently accepted;
* malformed or truncated output fails the item visibly; resubmission is idempotent; tenants are isolated.
"""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import func, select

from app.models.ai_center import AIJob, AIJobItem
from app.models.audit_log import AuditLog
from app.models.claim import Claim
from app.models.claim_evidence import ClaimEvidence
from app.models.document import Document
from app.models.document_artifact import DocumentConversion
from app.models.document_element import DocumentElement
from app.models.evidence import Evidence
from app.models.evidence_conflict import EvidenceConflict
from app.models.knowledge_transfer import KnowledgeTransferRecord
from app.models.knowledge_graph_version import KnowledgeGraphVersion
from app.models.relationship import Relationship
from app.models.enums import RelationshipOrigin, RelationshipValidationStatus
from app.models.source import Source
from app.services import ai_job_service
from tests.test_ai_center import B, Scripted, acct, cred_key, mk_account, mk_policy, mk_provider  # noqa: F401

K = "/api/v1/knowledge-transfer"

S1 = "Analysis of the exudate showed that Toranjebin contains mannitol as its principal sugar alcohol."
S2 = "In our samples Toranjebin contains mannitol, together with smaller amounts of sucrose."
S3 = "No mannitol was detected in any of the twelve Toranjebin samples examined by HPLC."
S4 = "Mannitol acts as an osmotic laxative in adults at oral doses above 20 g."


@pytest.fixture()
def org(register_org):
    return register_org()


@pytest.fixture(autouse=True)
def no_background(monkeypatch):
    import app.api.v1.ai_center as api
    monkeypatch.setattr(api, "_run_in_background", lambda job_id: None)


def _post(client, h, path, body):
    r = client.post(path, headers=h, json=body)
    assert r.status_code in (200, 201, 202), r.text
    return r.json()


@pytest.fixture()
def world(client, org):
    h = org["headers"]
    ko = _post(client, h, "/api/v1/knowledge", {"canonical_name": "Toranjebin", "object_type": "plant"})
    tor = _post(client, h, "/api/v1/entities", {"knowledge_object_id": ko["id"], "entity_type": "substance",
                                               "canonical_name": "Toranjebin", "aliases": ["Taranjabin"]})
    man = _post(client, h, "/api/v1/entities", {"knowledge_object_id": ko["id"], "entity_type": "compound",
                                               "canonical_name": "Mannitol"})
    src, doc = {}, {}
    for name, text_ in (("s1", S1), ("s2", S2), ("s3", S3), ("s4", S4)):
        src[name] = _post(client, h, "/api/v1/sources", {"source_type": "scientific_paper", "title": f"Paper {name}"})
        doc[name] = _post(client, h, f"/api/v1/documents?source_id={src[name]['id']}", {"title": name, "content": text_})
    src["empty"] = _post(client, h, "/api/v1/sources", {"source_type": "scientific_paper", "title": "Title only"})
    return {"h": h, "ko": ko, "tor": tor, "man": man, "src": src, "doc": doc}


def _ev(w, name, quote, **kw):
    return {"source_id": w["src"][name]["id"], "document_id": w["doc"][name]["id"], "quote": quote, **kw}


def _contains(local_id, evidence, value="mannitol"):
    return {"local_id": local_id, "subject": "Toranjebin", "predicate": "contains", "object_value": value,
            "evidence": evidence}


def _pkg(*claims, **extra):
    return json.dumps({"ktp_version": 1, "claims": list(claims), **extra})


def _add_document_element(db_session, document_id, *, page, text):
    document = db_session.get(Document, uuid.UUID(document_id))
    conversion = DocumentConversion(
        organization_id=document.organization_id,
        document_id=document.id,
        original_filename="paper.pdf",
        source_hash="a" * 64,
        source_size_bytes=100,
        converter_name="test",
        converter_version="1",
    )
    db_session.add(conversion)
    db_session.flush()
    element = DocumentElement(
        organization_id=document.organization_id,
        document_id=document.id,
        conversion_id=conversion.id,
        element_type="paragraph",
        reading_order=1,
        page=page,
        block_id="p1",
        text=text,
        normalized_text=text,
        method="test",
    )
    db_session.add(element)
    db_session.flush()
    return element


def _body(text_, stop="end_turn"):
    return {"id": "msg", "model": "m", "stop_reason": stop, "content": [{"type": "text", "text": text_}],
            "usage": {"input_tokens": 10, "output_tokens": 5}}


def _ktp_job(client, db, w, pol, prompts):
    key = f"ktp-{uuid.uuid4().hex[:8]}"
    _post(client, w["h"], f"{B}/jobs", {"job_key": key, "goal": "reconstruct", "policy_id": pol["id"],
                                        "knowledge_object_id": w["ko"]["id"], "output_contract": "ktp_v1",
                                        "items": [{"key": f"batch-{i}", "prompt": p} for i, p in enumerate(prompts)]})
    return db.execute(select(AIJob).where(AIJob.job_key == key)).scalar_one()


def test_workflow_a_two_workers_reconcile_into_one_evidence_linked_state(client, db_session, world):
    w, h = world, world["h"]
    p = mk_provider(client, h)
    a, b = mk_account(client, h, p["id"], "worker-A"), mk_account(client, h, p["id"], "worker-B")
    pol_a = mk_policy(client, h, "manual_single", [{"account_id": a["id"], "model": "m"}])
    pol_b = mk_policy(client, h, "manual_single", [{"account_id": b["id"], "model": "m"}])
    # Worker A reads batch 1 (S1); worker B reads batch 2 (S2 agrees, S3 disagrees, S4 is about mannitol only).
    out_a = _pkg(_contains("c1", [_ev(w, "s1", "Toranjebin contains mannitol as its principal sugar alcohol")]),
                 gaps=["no quantitative mannitol content reported"])
    out_b = _pkg(_contains("c1", [_ev(w, "s2", "Toranjebin contains mannitol"),
                                  _ev(w, "s3", "No mannitol was detected in any of the twelve Toranjebin samples",
                                      relation="contradicts")]),
                 {"local_id": "c2", "subject": "Toranjebin", "predicate": "may_act_as", "object_value": "laxative",
                  "evidence": [_ev(w, "s4", "Mannitol acts as an osmotic laxative", directness="indirect",
                                   route="compound_human", about="Mannitol")]})
    job_a = _ktp_job(client, db_session, w, pol_a, ["batch 1"])
    job_b = _ktp_job(client, db_session, w, pol_b, ["batch 2"])
    ra = ai_job_service.run_job(db_session, job_a, adapters={acct(db_session, a).id: Scripted(lambda n: (200, _body(out_a))).adapter()})
    rb = ai_job_service.run_job(db_session, job_b, adapters={acct(db_session, b).id: Scripted(lambda n: (200, _body(out_b))).adapter()})
    assert ra["status"] == rb["status"] == "completed"

    ko_id = uuid.UUID(w["ko"]["id"])
    claims = db_session.execute(select(Claim).where(Claim.knowledge_object_id == ko_id)).scalars().all()
    contains = [c for c in claims if c.predicate == "contains"]
    assert len(contains) == 1                                       # one canonical claim, not two
    links = db_session.execute(select(ClaimEvidence).where(ClaimEvidence.claim_id == contains[0].id)).scalars().all()
    rel = sorted(str(getattr(l.relation, "value", l.relation)) for l in links)
    assert rel == ["contradicts", "supports", "supports"]           # every independent source kept
    evidence_rows = db_session.execute(select(Evidence).where(Evidence.id.in_([link.evidence_id for link in links]))).scalars().all()
    assert len(evidence_rows) == 3 and all(e.status.value == "draft" and not e.human_reviewed for e in evidence_rows)
    conflicts = db_session.execute(select(EvidenceConflict).where(EvidenceConflict.claim_id == contains[0].id)).scalars().all()
    assert conflicts == []  # draft worker findings remain linked, but cannot create reviewed conflicts
    assert all(c.status.value == "draft" and c.source_generated for c in claims)      # workers never approve knowledge
    lax = next(c for c in claims if c.predicate == "may_act_as")
    lax_ev = db_session.execute(select(Evidence).join(ClaimEvidence, ClaimEvidence.evidence_id == Evidence.id)
                                .where(ClaimEvidence.claim_id == lax.id)).scalar_one()
    assert lax_ev.directness.value == "indirect" and lax_ev.evidence_about == "Mannitol"   # §35 labelled, not transferred

    pkgs = client.get(f"{K}/packages?knowledge_object_id={ko_id}", headers=h).json()
    assert pkgs["total"] == 2 and {x["status"] for x in pkgs["items"]} == {"reconciled"}
    outcomes = {o["outcome"] for x in pkgs["items"] for o in x["reconciliation"]["claims"]}
    assert outcomes == {"new_claim", "duplicate"}
    assert any(x["reconciliation"]["gaps"] for x in pkgs["items"])  # gaps are not lost on the way in
    # the knowledge is queryable through the existing claims API
    listed = client.get(f"/api/v1/claims?knowledge_object_id={ko_id}", headers=h).json()
    assert listed["total"] == 2


def test_variant_is_kept_beside_the_claim_it_differs_from(client, db_session, world):
    w = world
    first = client.post(f"{K}/packages", headers=w["h"], json={"knowledge_object_id": w["ko"]["id"], "package": _pkg(
        _contains("c1", [_ev(w, "s2", "Toranjebin contains mannitol")]))}).json()
    second = client.post(f"{K}/packages", headers=w["h"], json={"knowledge_object_id": w["ko"]["id"], "package": _pkg(
        _contains("c1", [_ev(w, "s2", "together with smaller amounts of sucrose")], value="sucrose"))}).json()
    assert first["status"] == second["status"] == "reconciled"
    out = second["reconciliation"]["claims"][0]
    assert out["outcome"] == "variant" and out["variant_of"] == [first["reconciliation"]["claims"][0]["claim_id"]]


def test_rejections_are_explicit(client, db_session, world):
    w = world
    pkg = _pkg(
        _contains("mismatch", [_ev(w, "s1", "Toranjebin cures every known disease of the liver")]),
        _contains("no-text", [{"source_id": w["src"]["empty"]["id"], "quote": "Toranjebin contains mannitol here"}]),
        {"local_id": "unknown", "subject": "Shirkhesht", "predicate": "contains", "object_value": "x",
         "evidence": [_ev(w, "s1", "Toranjebin contains mannitol")]},
        _contains("bare", []),
        {"local_id": "transfer", "subject": "Toranjebin", "predicate": "acts_as", "object_value": "laxative",
         "evidence": [_ev(w, "s4", "Mannitol acts as an osmotic laxative", about="Mannitol")]},
        _contains("ok", [_ev(w, "s1", "toranjebin   CONTAINS mannitol")]),    # whitespace/case-insensitive match
    )
    r = client.post(f"{K}/packages", headers=w["h"], json={"knowledge_object_id": w["ko"]["id"], "package": pkg}).json()
    assert r["status"] == "partially_reconciled"
    v = {c["local_id"]: c for c in r["validation"]["claims"]}
    assert v["mismatch"]["reason"] == "NO_VERIFIABLE_EVIDENCE" and v["mismatch"]["rejected_evidence"][0]["code"] == "CITATION_MISMATCH"
    assert v["no-text"]["rejected_evidence"][0]["code"] == "SOURCE_TEXT_UNAVAILABLE"
    assert v["unknown"]["reason"] == "UNKNOWN_ENTITY" and r["reconciliation"]["entity_candidates"] == ["Shirkhesht"]
    assert v["bare"]["reason"] == "UNSUPPORTED_ASSERTION"
    assert v["transfer"]["rejected_evidence"][0]["code"] == "EVIDENCE_ABOUT_OTHER_ENTITY_MARKED_DIRECT"
    assert v["ok"]["accepted"] is True


def test_malformed_and_truncated_output_fail_the_item(client, db_session, world):
    w, h = world, world["h"]
    p = mk_provider(client, h)
    a = mk_account(client, h, p["id"], "A")
    pol = mk_policy(client, h, "manual_single", [{"account_id": a["id"], "model": "m"}])
    good = _pkg(_contains("c1", [_ev(w, "s1", "Toranjebin contains mannitol")]))
    replies = [_body("Here is a summary: Toranjebin is sweet."), _body(good[: len(good) // 2], stop="max_tokens"),
               _body("```json\n" + good + "\n```")]
    job = _ktp_job(client, db_session, w, pol, ["b0", "b1", "b2"])
    res = ai_job_service.run_job(db_session, job, adapters={acct(db_session, a).id: Scripted(lambda n: (200, replies[n - 1])).adapter()})
    assert res["status"] == "completed_with_failures" and res["completed"] == 1 and res["failed"] == 2
    items = {i.item_key: i for i in db_session.execute(select(AIJobItem).where(AIJobItem.job_id == job.id)).scalars()}
    assert items["batch-0"].failure_reason.startswith("OUTPUT_INVALID: MALFORMED")
    assert items["batch-1"].failure_reason.startswith("OUTPUT_INVALID: OUTPUT_TRUNCATED")
    assert items["batch-2"].status == "completed"                   # a fenced JSON block is still read


def test_resubmission_is_idempotent(client, db_session, world):
    w = world
    body = {"knowledge_object_id": w["ko"]["id"], "package": _pkg(_contains("c1", [_ev(w, "s1", "Toranjebin contains mannitol")]))}
    one = client.post(f"{K}/packages", headers=w["h"], json=body).json()
    n_ev = db_session.execute(select(func.count()).select_from(Evidence)).scalar_one()
    two = client.post(f"{K}/packages", headers=w["h"], json=body).json()
    assert one["id"] == two["id"]
    assert db_session.execute(select(func.count()).select_from(Evidence)).scalar_one() == n_ev
    assert db_session.execute(select(func.count()).select_from(KnowledgeTransferRecord)).scalar_one() == 1


def test_tenant_isolation(client, db_session, register_org, world):
    w = world
    rec = client.post(f"{K}/packages", headers=w["h"], json={"knowledge_object_id": w["ko"]["id"], "package": _pkg(
        _contains("c1", [_ev(w, "s1", "Toranjebin contains mannitol")]))}).json()
    other = register_org()
    assert client.get(f"{K}/packages/{rec['id']}", headers=other["headers"]).status_code == 404
    assert client.get(f"{K}/packages", headers=other["headers"]).json()["total"] == 0
    # another tenant cannot write into this topic
    assert client.post(f"{K}/packages", headers=other["headers"], json={
        "knowledge_object_id": w["ko"]["id"], "package": _pkg()}).status_code == 404
    # nor cite this tenant's sources from its own topic
    ko2 = _post(client, other["headers"], "/api/v1/knowledge", {"canonical_name": "Toranjebin", "object_type": "plant"})
    _post(client, other["headers"], "/api/v1/entities", {"knowledge_object_id": ko2["id"], "entity_type": "substance",
                                                         "canonical_name": "Toranjebin"})
    r = client.post(f"{K}/packages", headers=other["headers"], json={"knowledge_object_id": ko2["id"], "package": _pkg(
        _contains("c1", [_ev(w, "s1", "Toranjebin contains mannitol")]))}).json()
    assert r["status"] == "nothing_accepted"
    assert r["validation"]["claims"][0]["rejected_evidence"][0]["code"] == "SOURCE_REFERENCE_INVALID"


def test_a_contract_job_needs_a_topic_in_the_callers_tenant(client, db_session, register_org, world):
    w = world
    other = register_org()
    p = mk_provider(client, other["headers"])
    a = mk_account(client, other["headers"], p["id"], "A")
    pol = mk_policy(client, other["headers"], "manual_single", [{"account_id": a["id"], "model": "m"}])
    body = {"job_key": "x", "goal": "g", "policy_id": pol["id"], "output_contract": "ktp_v1", "items": [{"key": "k", "prompt": "p"}]}
    assert client.post(f"{B}/jobs", headers=other["headers"], json=body).status_code == 422
    body["knowledge_object_id"] = w["ko"]["id"]
    assert client.post(f"{B}/jobs", headers=other["headers"], json=body).status_code == 404


def test_extracted_entity_claim_projects_an_unreviewed_graph_candidate(client, db_session, world):
    w = world
    package = _pkg({
        "local_id": "compound-claim",
        "subject": "Toranjebin",
        "predicate": "contains",
        "object_entity": "Mannitol",
        "evidence": [_ev(w, "s1", "Toranjebin contains mannitol as its principal sugar alcohol")],
    })
    response = client.post(f"{K}/packages", headers=w["h"], json={
        "knowledge_object_id": w["ko"]["id"], "package": package,
    })
    assert response.status_code == 201, response.text
    claim_id = uuid.UUID(response.json()["reconciliation"]["claims"][0]["claim_id"])
    claim = db_session.scalar(select(Claim).where(Claim.id == claim_id))
    edge = db_session.scalar(select(Relationship).where(Relationship.source_claim_id == claim.id))
    evidence = db_session.scalar(select(Evidence).join(ClaimEvidence).where(ClaimEvidence.claim_id == claim.id))
    assert claim.source_generated is True and claim.human_reviewed is False
    assert claim.relationship_origin == RelationshipOrigin.EXTRACTED
    assert edge is not None and edge.origin == RelationshipOrigin.EXTRACTED
    assert edge.validation_status == RelationshipValidationStatus.CANDIDATE
    assert evidence.status.value == "draft" and evidence.human_reviewed is False
    revision = db_session.scalar(select(KnowledgeGraphVersion).where(
        KnowledgeGraphVersion.knowledge_object_id == uuid.UUID(w["ko"]["id"]),
        KnowledgeGraphVersion.change_summary == "Knowledge transfer reconciled",
    ).order_by(KnowledgeGraphVersion.version.desc()))
    assert revision is not None
    assert {change["kind"] for change in revision.changes} >= {
        "claim", "relationship", "evidence", "claim_evidence",
    }


def test_document_claim_extraction_creates_an_idempotent_ktp_job(client, db_session, world):
    w, h = world, world["h"]
    provider = mk_provider(client, h)
    account = mk_account(client, h, provider["id"], "document-extractor")
    policy = mk_policy(client, h, "manual_single", [{"account_id": account["id"], "model": "m"}])
    document_id = w["doc"]["s1"]["id"]
    element = _add_document_element(db_session, document_id, page=17, text=S1)
    body = {"knowledge_object_id": w["ko"]["id"], "policy_id": policy["id"], "max_output_tokens": 1200}

    first = client.post(f"{K}/documents/{document_id}/extract-claims", headers=h, json=body)
    assert first.status_code == 202, first.text
    created = first.json()
    job_id = uuid.UUID(created["job_id"])
    job = db_session.scalar(select(AIJob).where(AIJob.id == job_id))
    items = db_session.execute(select(AIJobItem).where(AIJobItem.job_id == job.id)).scalars().all()
    assert job.output_contract == "ktp_v1" and job.task_type is None
    assert job.max_output_tokens == 1200 and created["item_count"] == len(items) == 1
    assert items[0].source_id == uuid.UUID(w["src"]["s1"]["id"])
    assert items[0].document_id == uuid.UUID(document_id)
    assert S1 in items[0].prompt
    assert f'"document_element_id":"{element.id}"' in items[0].prompt
    assert '"page":17' in items[0].prompt

    second = client.post(f"{K}/documents/{document_id}/extract-claims", headers=h, json=body)
    assert second.status_code == 202, second.text
    assert second.json()["created"] is False and second.json()["job_id"] == created["job_id"]
    assert db_session.scalar(select(func.count(AIJobItem.id)).where(AIJobItem.job_id == job.id)) == 1

    fallback = client.post(f"{K}/documents/{w['doc']['s2']['id']}/extract-claims", headers=h, json=body)
    assert fallback.status_code == 202, fallback.text
    fallback_job_id = uuid.UUID(fallback.json()["job_id"])
    fallback_item = db_session.scalar(select(AIJobItem).where(AIJobItem.job_id == fallback_job_id))
    assert S2 in fallback_item.prompt
    assert '"document_element_id":null' in fallback_item.prompt and '"page":null' in fallback_item.prompt



def test_document_extraction_job_key_tracks_prompt_context(client, world):
    w, h = world, world["h"]
    provider = mk_provider(client, h)
    account = mk_account(client, h, provider["id"], "extractor")
    policy = mk_policy(client, h, "manual_single", [{"account_id": account["id"], "model": "m"}])
    path = f"{K}/documents/{w['doc']['s1']['id']}/extract-claims"
    body = {"knowledge_object_id": w["ko"]["id"], "policy_id": policy["id"]}

    first = _post(client, h, path, body)
    repeated = _post(client, h, path, body)
    assert first["created"] is True
    assert repeated["created"] is False
    assert repeated["job_id"] == first["job_id"]

    added = client.post("/api/v1/entities", headers=h, json={
        "knowledge_object_id": w["ko"]["id"],
        "entity_type": "substance",
        "canonical_name": "sugar alcohol",
    })
    assert added.status_code == 201, added.text

    refreshed = _post(client, h, path, body)
    assert refreshed["created"] is True
    assert refreshed["job_id"] != first["job_id"]
    assert refreshed["job_key"] != first["job_key"]

def test_ktp_rejects_a_quote_at_the_wrong_document_element(client, db_session, world):
    w = world
    document_id = uuid.UUID(w["doc"]["s1"]["id"])
    element = _add_document_element(
        db_session, str(document_id), page=1,
        text="This different paragraph does not contain the cited claim.",
    )
    package = _pkg(_contains("wrong-location", [_ev(
        w, "s1", "Toranjebin contains mannitol as its principal sugar alcohol",
        document_element_id=str(element.id), page=1,
    )]))
    response = client.post(f"{K}/packages", headers=w["h"], json={
        "knowledge_object_id": w["ko"]["id"], "package": package,
    })
    assert response.status_code == 201, response.text
    verdict = response.json()["validation"]["claims"][0]
    assert verdict["accepted"] is False
    assert verdict["rejected_evidence"][0]["code"] == "CITATION_LOCATION_MISMATCH"


def test_unknown_entity_names_include_ranked_human_review_suggestions(client, db_session, world):
    w = world
    other_ko = _post(client, w["h"], "/api/v1/knowledge", {
        "canonical_name": "Unrelated topic", "object_type": "plant",
    })
    other_topic_entity = _post(client, w["h"], "/api/v1/entities", {
        "knowledge_object_id": other_ko["id"], "entity_type": "plant", "canonical_name": "Toranjebin",
    })
    package = _pkg({
        "local_id": "near-entity-names",
        "subject": "Toranjebi",
        "predicate": "contains",
        "object_entity": "Mannito",
        "evidence": [_ev(w, "s1", "Toranjebin contains mannitol as its principal sugar alcohol")],
    })
    response = client.post(f"{K}/packages", headers=w["h"], json={
        "knowledge_object_id": w["ko"]["id"], "package": package,
    })
    assert response.status_code == 201, response.text
    result = response.json()
    verdict = result["validation"]["claims"][0]
    assert verdict["accepted"] is False and verdict["reason"] == "UNKNOWN_ENTITY"
    suggestions = {item["role"]: item for item in verdict["entity_resolution_suggestions"]}
    assert suggestions["subject"]["unknown_name"] == "Toranjebi"
    assert suggestions["subject"]["candidates"][0]["entity_id"] == w["tor"]["id"]
    assert suggestions["object_entity"]["unknown_name"] == "Mannito"
    assert suggestions["object_entity"]["candidates"][0]["entity_id"] == w["man"]["id"]
    assert suggestions["subject"]["candidates"][0]["similarity"] >= 0.86
    assert all(candidate["entity_id"] != other_topic_entity["id"]
               for item in suggestions.values() for candidate in item["candidates"])
    assert result["reconciliation"]["entity_candidates"] == ["Mannito", "Toranjebi"]
    assert db_session.scalar(select(func.count()).select_from(Claim)) == 0
    assert db_session.scalar(select(func.count()).select_from(Relationship)) == 0


def _reviewable_unknown_entity_package(client, w, local_id="review-entity"):
    package = _pkg({
        "local_id": local_id,
        "subject": "Toranjebi",
        "predicate": "contains",
        "object_value": "mannitol",
        "evidence": [_ev(w, "s1", "Toranjebin contains mannitol as its principal sugar alcohol")],
    })
    return _post(client, w["h"], f"{K}/packages", {
        "knowledge_object_id": w["ko"]["id"], "package": package,
    })


def test_entity_resolution_decisions_are_audited_and_do_not_apply_the_match(client, db_session, world):
    w = world
    record = _reviewable_unknown_entity_package(client, w)
    endpoint = f"{K}/packages/{record['id']}/entity-resolution-decisions"
    payload = {
        "local_id": "review-entity",
        "role": "subject",
        "candidate_entity_id": w["tor"]["id"],
        "decision": "confirmed_match",
        "notes": "Reviewed the spelling against the cited source.",
    }

    confirmed = client.post(endpoint, headers=w["h"], json=payload)
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["from_decision"] is None
    assert confirmed.json()["to_decision"] == "confirmed_match"

    payload["decision"] = "rejected_match"
    payload["notes"] = "On second review, the names do not identify the same entity."
    rejected = client.post(endpoint, headers=w["h"], json=payload)
    assert rejected.status_code == 201, rejected.text
    assert rejected.json()["from_decision"] == "confirmed_match"
    assert rejected.json()["to_decision"] == "rejected_match"

    current = client.get(endpoint, headers=w["h"])
    history = client.get(f"{K}/packages/{record['id']}/entity-resolution-reviews", headers=w["h"])
    assert current.status_code == history.status_code == 200
    assert current.json()["total"] == 1
    assert current.json()["items"][0]["decision"] == "rejected_match"
    assert history.json()["total"] == 2
    assert db_session.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.action == "entity_resolution.reviewed",
    )) == 2
    rejected_decision_id = current.json()["items"][0]["id"]
    rejected_apply = client.post(
        f"{K}/packages/{record['id']}/apply-confirmed-entity-resolutions",
        headers=w["h"], json={"decision_ids": [rejected_decision_id]},
    )
    assert rejected_apply.status_code == 409

    unchanged = client.get(f"{K}/packages/{record['id']}", headers=w["h"]).json()
    entity = client.get(f"/api/v1/entities/{w['tor']['id']}", headers=w["h"]).json()
    assert unchanged["validation"]["claims"][0]["accepted"] is False
    assert entity["aliases"] == ["Taranjabin"]
    assert db_session.scalar(select(func.count()).select_from(Claim)) == 0
    assert db_session.scalar(select(func.count()).select_from(Relationship)) == 0


def test_entity_resolution_review_rejects_candidates_not_offered_for_claim(client, world):
    w = world
    record = _reviewable_unknown_entity_package(client, w)
    response = client.post(f"{K}/packages/{record['id']}/entity-resolution-decisions", headers=w["h"], json={
        "local_id": "review-entity",
        "role": "subject",
        "candidate_entity_id": w["man"]["id"],
        "decision": "confirmed_match",
        "notes": "This candidate was not suggested for the subject.",
    })
    assert response.status_code == 422


def test_entity_resolution_review_is_tenant_scoped_and_editor_only(client, register_org, world):
    w = world
    record = _reviewable_unknown_entity_package(client, w)
    endpoint = f"{K}/packages/{record['id']}/entity-resolution-decisions"
    other = register_org()
    assert client.get(endpoint, headers=other["headers"]).status_code == 404
    denied_cross_tenant = client.post(endpoint, headers=other["headers"], json={
        "local_id": "review-entity", "role": "subject", "candidate_entity_id": w["tor"]["id"],
        "decision": "confirmed_match", "notes": "Cross-tenant access must not reveal the candidate.",
    })
    assert denied_cross_tenant.status_code == 404

    client.post("/api/v1/users", headers=w["h"], json={
        "email": "entity-resolution-viewer@example.dev", "name": "Viewer",
        "password": "supersecret123", "role": "viewer",
    })
    login = client.post("/api/v1/auth/login", data={
        "username": "entity-resolution-viewer@example.dev", "password": "supersecret123",
    })
    viewer = {"Authorization": f"Bearer {login.json()['access_token']}"}
    denied_viewer = client.post(endpoint, headers=viewer, json={
        "local_id": "review-entity", "role": "subject", "candidate_entity_id": w["tor"]["id"],
        "decision": "confirmed_match", "notes": "Viewer role must not write a decision.",
    })
    assert denied_viewer.status_code == 403


def test_confirmed_entity_resolution_reprocesses_immutable_ktp_and_is_idempotent(client, db_session, world):
    w = world
    original = _reviewable_unknown_entity_package(client, w, local_id="apply-confirmed")
    decision_path = f"{K}/packages/{original['id']}/entity-resolution-decisions"
    _post(client, w["h"], decision_path, {
        "local_id": "apply-confirmed", "role": "subject", "candidate_entity_id": w["tor"]["id"],
        "decision": "confirmed_match", "notes": "The cited spelling refers to the topic Entity.",
    })
    decisions = client.get(decision_path, headers=w["h"])
    assert decisions.status_code == 200, decisions.text
    decision_id = decisions.json()["items"][0]["id"]

    apply_path = f"{K}/packages/{original['id']}/apply-confirmed-entity-resolutions"
    applied = client.post(apply_path, headers=w["h"], json={"decision_ids": [decision_id]})
    assert applied.status_code == 201, applied.text
    child = applied.json()
    assert child["id"] != original["id"]
    assert child["reprocessed_from_id"] == original["id"]
    assert child["status"] == "reconciled"
    original_detail = client.get(f"{K}/packages/{original['id']}", headers=w["h"]).json()
    child_detail = client.get(f"{K}/packages/{child['id']}", headers=w["h"]).json()
    assert child_detail["raw"] == original_detail["raw"]
    resolution = child_detail["validation"]["claims"][0]["entity_resolution_applied"][0]
    assert resolution["decision_id"] == decision_id
    assert resolution["resolved_entity_id"] == w["tor"]["id"]
    assert original_detail["validation"]["claims"][0]["accepted"] is False
    assert db_session.scalar(select(func.count()).select_from(Claim).where(
        Claim.subject_entity_id == uuid.UUID(w["tor"]["id"]),
    )) == 1

    retried = client.post(apply_path, headers=w["h"], json={"decision_ids": [decision_id]})
    assert retried.status_code == 201, retried.text
    assert retried.json()["id"] == child["id"]
    assert db_session.scalar(select(func.count()).select_from(Claim).where(
        Claim.subject_entity_id == uuid.UUID(w["tor"]["id"]),
    )) == 1


def test_ktp_evidence_persists_exact_source_span_section_and_table_cell(client, db_session, world):
    w = world
    document_id = uuid.UUID(w["doc"]["s1"]["id"])
    document = db_session.get(Document, document_id)
    source = db_session.get(Source, document.source_id)
    source.url = "https://example.org/paper#results"

    conversion = DocumentConversion(
        organization_id=document.organization_id,
        document_id=document.id,
        original_filename="paper.pdf",
        source_hash="b" * 64,
        source_size_bytes=100,
        converter_name="test",
        converter_version="1",
        layout_provider="test-layout",
        layout_provider_version="1",
    )
    db_session.add(conversion)
    db_session.flush()
    quote = "Toranjebin contains mannitol as its principal sugar alcohol"
    heading = DocumentElement(
        organization_id=document.organization_id, document_id=document.id, conversion_id=conversion.id,
        element_type="heading", reading_order=1, page=2, block_id="section-results", level=1,
        text="Results", normalized_text="Results", method="test",
    )
    table = DocumentElement(
        organization_id=document.organization_id, document_id=document.id, conversion_id=conversion.id,
        element_type="table", reading_order=2, page=2, block_id="p2-t0", parent_block_id="section-results",
        text=quote, normalized_text=quote, method="test",
        attributes={
            "strategy": "lines", "n_rows": 2, "n_cols": 1, "header_rows": 1,
            "cells": [{"row": 1, "col": 0, "text": quote, "rowspan": 1, "colspan": 1}],
        },
    )
    db_session.add_all([heading, table])
    db_session.flush()

    response = client.post(f"{K}/packages", headers=w["h"], json={
        "knowledge_object_id": w["ko"]["id"],
        "package": _pkg(_contains("precise-provenance", [_ev(
            w, "s1", quote, document_element_id=str(table.id), page=2,
        )])),
    })
    assert response.status_code == 201, response.text
    evidence = db_session.execute(select(Evidence).where(
        Evidence.document_element_id == table.id,
    )).scalar_one()
    location = evidence.location
    assert location["source_url"] == source.url
    assert location["document_id"] == str(document.id)
    assert location["section_path"] == [{"block_id": "section-results", "level": 1, "title": "Results"}]
    assert location["table"]["block_id"] == "p2-t0"
    assert location["element_text_span"]["cell"] == {
        "row": 1, "column": 0, "rowspan": 1, "colspan": 1, "index_base": 0,
    }
    span = location["text_span"]
    assert span["match_mode"] == "exact"
    assert document.content[span["start_char"]:span["end_char"]] == quote
    assert evidence.page_number == 2


def test_quote_span_maps_normalized_unicode_and_whitespace_to_original_offsets():
    from app.services.knowledge_reconciliation_service import _quote_span

    source_text = "prefix Cafe\u0301  text suffix"
    span = _quote_span(source_text, "CAFÉ text")
    assert span is not None
    assert span["match_mode"] == "normalized_case_whitespace_nfc"
    assert source_text[span["start_char"]:span["end_char"]] == "Cafe\u0301  text"
