"""End-to-end regression tests: publication integrity lifecycle (master prompt section 20.12).

One source followed from creation through retraction: ineligible, evidence blocked,
restricted contextual use granted without becoming evidence, listed as
NOT_USED_RETRACTED in the source-processing report, counted on the dashboard, and
append-only verification history preserved.
"""
import uuid

from sqlalchemy import select

from app.integrations.publication_integrity.base import ProviderOutcome
from app.models.publication_integrity import PublicationIntegrityRecord, PublicationIntegrityStatus as S
from app.models.source import Source
from app.services import publication_integrity_service


class _Provider:
    name = "fake_integrity"

    def __init__(self, status, reason=None):
        self.status = status
        self.reason = reason

    def verify(self, query):
        return ProviderOutcome(
            provider="fake_integrity", available=True, status=self.status,
            retraction_reason=self.reason,
            retraction_notice_url="https://example.org/notice" if self.reason else None,
        )


def test_retraction_lifecycle_end_to_end(client, register_org, db_session):
    org = register_org()
    created = client.post(
        "/api/v1/sources", json={"source_type": "scientific_paper", "title": "Lifecycle paper", "doi": "10.1/life"},
        headers=org["headers"])
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]
    source = db_session.get(Source, uuid.UUID(source_id))

    # 1. Created: verification pending, never evidence-eligible.
    assert source.publication_integrity_status == "verification_pending"
    assert source.scientific_evidence_eligible is False

    # 2. Retraction recorded: source ineligible and evidence creation blocked.
    publication_integrity_service.verify_source_integrity(
        db_session, source=source, providers=[_Provider(S.RETRACTED, "unreliable results")], commit=False)
    blocked = client.post(
        "/api/v1/evidence", json={"source_id": source_id, "evidence_strength": "high", "summary": "Finding."},
        headers=org["headers"])
    assert blocked.status_code == 422, blocked.text
    assert "retracted" in blocked.text.lower()

    # 3. Restricted contextual use for a permitted section: granted, still not evidence.
    decision = publication_integrity_service.apply_restricted_use(
        db_session, source=source, section="problem_statement", actor_user_id=uuid.UUID(org["user"]["id"]))
    assert decision.contextual_use is True and decision.methodological_use is False
    assert source.restricted_contextual_use is True
    assert source.scientific_evidence_eligible is False
    still_blocked = client.post(
        "/api/v1/evidence", json={"source_id": source_id, "evidence_strength": "high", "summary": "Finding."},
        headers=org["headers"])
    assert still_blocked.status_code == 422, still_blocked.text

    # 4. Source-processing report lists it as NOT_USED_RETRACTED with provenance.
    report = client.get("/api/v1/sources/processing-report", headers=org["headers"]).json()
    item = report["items"][0]
    assert item["report_status"] == "not_used_retracted"
    assert item["exclusion_reason"] == "retracted_publication"
    assert item["verification_sources"] == ["fake_integrity"]
    assert item["verification_timestamp"] is not None

    # 5. Dashboard summary counts the excluded source.
    summary = client.get("/api/v1/dashboard/summary", headers=org["headers"]).json()
    assert summary["publication_integrity"]["retracted_excluded"] == 1

    # 6. History is append-only: a later verification adds a record, never rewrites one.
    publication_integrity_service.verify_source_integrity(
        db_session, source=source, providers=[_Provider(S.NOT_RETRACTED)], commit=False)
    records = db_session.execute(
        select(PublicationIntegrityRecord)
        .where(PublicationIntegrityRecord.source_id == source.id)
        .order_by(PublicationIntegrityRecord.verification_timestamp)
    ).scalars().all()
    assert [r.status for r in records] == ["verification_pending", "retracted", "not_retracted"]
    assert source.publication_integrity_status == "not_retracted"
    assert source.scientific_evidence_eligible is True
    assert source.restricted_contextual_use is False
    assert source.restricted_methodological_use is False
