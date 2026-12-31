"""Section 18: every source registration path records publication integrity (never silently skipped)."""
import uuid

import pytest
from sqlalchemy import select

from app.integrations.research.scholarly import ScholarlyRecord
from app.models.publication_integrity import PublicationIntegrityRecord
from app.models.source import Source
from app.services import federated_research_service, publication_integrity_service


@pytest.fixture()
def org(funded_register_org):
    return funded_register_org()


def test_manual_source_registration_records_verification_pending(client, db_session, org):
    h = org["headers"]
    r = client.post("/api/v1/sources", headers=h,
                    json={"source_type": "scientific_paper", "title": "Manual paper"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["publication_integrity_status"] == "verification_pending"
    assert body["scientific_evidence_eligible"] is False
    recs = db_session.execute(select(PublicationIntegrityRecord).where(
        PublicationIntegrityRecord.source_id == uuid.UUID(body["id"]))).scalars().all()
    assert len(recs) == 1
    assert recs[0].status == "verification_pending"
    assert recs[0].notes == "external_verification_not_authorized"


def test_url_source_registration_records_verification_pending(client, db_session, org):
    h = org["headers"]
    r = client.post("/api/v1/sources", headers=h,
                    json={"source_type": "web_page", "title": "URL source",
                          "url": "https://example.org/article"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["publication_integrity_status"] == "verification_pending"
    assert body["scientific_evidence_eligible"] is False
    assert db_session.execute(select(PublicationIntegrityRecord).where(
        PublicationIntegrityRecord.source_id == uuid.UUID(body["id"]))).scalars().first() is not None


def test_federated_discovery_upsert_verifies_integrity_once(db_session, org):
    org_id = uuid.UUID(org["organization"]["id"])
    user_id = uuid.UUID(org["user"]["id"])
    rec = ScholarlyRecord(provider="fake", external_id="x1", title="Federated discovery paper about herbs",
                          doi="10.1000/fed.1", journal="J Herbs", year="2025")
    src, matched = federated_research_service.upsert_source(db_session, org_id, user_id, rec)
    assert matched == "new"
    assert src.publication_integrity_status == "verification_pending"
    assert src.scientific_evidence_eligible is False
    db_session.flush()
    first = db_session.execute(select(PublicationIntegrityRecord).where(
        PublicationIntegrityRecord.source_id == src.id)).scalars().all()
    assert len(first) == 1
    # A second discovery hit for the same DOI reuses the source and does not re-verify it.
    src2, matched2 = federated_research_service.upsert_source(db_session, org_id, user_id, rec)
    assert matched2 != "new" and src2.id == src.id
    db_session.flush()
    second = db_session.execute(select(PublicationIntegrityRecord).where(
        PublicationIntegrityRecord.source_id == src.id)).scalars().all()
    assert len(second) == 1


def test_external_verification_is_off_by_default(monkeypatch):
    from app.core.config import settings
    assert settings.PUBLICATION_INTEGRITY_EXTERNAL_VERIFICATION is False
    assert publication_integrity_service.default_providers() == []


def test_online_search_requires_admin_configured_credential(client, db_session, org):
    h = org["headers"]
    ko = client.post("/api/v1/knowledge", json={"canonical_name": "Online search topic", "object_type": "topic"},
                     headers=h).json()
    r = client.post("/api/v1/knowledge-web-search/runs", headers=h, json={
        "knowledge_object_id": ko["id"], "mode": "manual_update",
        "queries": ["herbal tea"], "depth": 10})
    assert r.status_code == 503
    assert "not configured" in r.json()["error"]["message"].lower()
