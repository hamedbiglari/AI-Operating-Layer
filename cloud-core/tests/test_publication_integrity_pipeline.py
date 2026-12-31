"""DB-backed tests: publication integrity wired into source creation (section 20).

These run against a real PostgreSQL (throwaway) and exercise the actual
source_service.create_source path plus the integrity service.
"""
import uuid

from app.models.source import Source
from app.models.publication_integrity import PublicationIntegrityStatus as S
from app.integrations.publication_integrity.base import ProviderOutcome
from app.services import publication_integrity_service


def _create_source(client, org, *, title, doi):
    response = client.post(
        "/api/v1/sources",
        json={"source_type": "scientific_paper", "title": title, "doi": doi},
        headers=org["headers"],
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


def test_create_source_records_verification_pending_and_ineligible(client, register_org, db_session):
    org = register_org()
    source_id = _create_source(client, org, title="Paper A", doi="10.1234/a")

    source = db_session.get(Source, source_id)
    assert source.publication_integrity_status == "verification_pending"
    assert source.scientific_evidence_eligible is False

    record = publication_integrity_service.latest_record(
        db_session, organization_id=source.organization_id, source_id=source_id)
    assert record is not None
    assert record.status == "verification_pending"
    assert record.notes == "external_verification_not_authorized"


def test_verify_retracted_marks_source_ineligible(client, register_org, db_session):
    org = register_org()
    source_id = _create_source(client, org, title="Paper B", doi="10.1234/b")
    source = db_session.get(Source, source_id)

    class FakeRetractedProvider:
        name = "fake_retracted"

        def verify(self, query):
            return ProviderOutcome(
                provider="fake_retracted", available=True, status=S.RETRACTED,
                retraction_reason="unreliable results",
                retraction_notice_url="https://example.org/notice",
            )

    record = publication_integrity_service.verify_source_integrity(
        db_session, source=source, providers=[FakeRetractedProvider()], commit=False)

    assert record.status == "retracted"
    assert source.publication_integrity_status == "retracted"
    assert source.scientific_evidence_eligible is False
    assert source.restricted_contextual_use is False
    assert source.restricted_methodological_use is False


def test_verify_not_retracted_makes_source_eligible(client, register_org, db_session):
    org = register_org()
    source_id = _create_source(client, org, title="Paper C", doi="10.1234/c")
    source = db_session.get(Source, source_id)

    class FakeCleanProvider:
        name = "fake_clean"

        def verify(self, query):
            return ProviderOutcome(provider="fake_clean", available=True, status=S.NOT_RETRACTED)

    publication_integrity_service.verify_source_integrity(
        db_session, source=source, providers=[FakeCleanProvider()], commit=False)

    assert source.publication_integrity_status == "not_retracted"
    assert source.scientific_evidence_eligible is True