"""DB-backed tests: mandatory source-processing report (master prompt section 20.7/20.8).

The report must list retracted articles as NOT_USED_RETRACTED with their exclusion
reason and verification provenance, and the dashboard summary must count them.
"""
import uuid

from app.integrations.publication_integrity.base import ProviderOutcome
from app.models.publication_integrity import PublicationIntegrityStatus as S
from app.models.source import Source
from app.services import publication_integrity_service

REPORT = "/api/v1/sources/processing-report"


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


def _source(client, headers, title="Paper"):
    r = client.post("/api/v1/sources", json={"source_type": "scientific_paper", "title": title}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _verify(db_session, source_id, status, reason=None):
    source = db_session.get(Source, uuid.UUID(str(source_id)))
    publication_integrity_service.verify_source_integrity(
        db_session, source=source, providers=[_Provider(status, reason)], commit=False)
    return source


def test_report_lists_retracted_source_as_not_used_retracted(client, register_org, db_session):
    org = register_org()
    source_id = _source(client, org["headers"], "Retracted paper")
    _verify(db_session, source_id, S.RETRACTED, "unreliable results")

    r = client.get(REPORT, headers=org["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["source_id"] == source_id
    assert item["report_status"] == "not_used_retracted"
    assert item["exclusion_reason"] == "retracted_publication"
    assert item["publication_integrity_status"] == "retracted"
    assert item["scientific_evidence_eligible"] is False
    assert item["verification_source"] == "aggregate"
    assert item["verification_sources"] == ["fake_integrity"]
    assert item["verification_timestamp"] is not None
    assert item["retraction_reason"] == "unreliable results"
    assert item["retraction_notice_url"] == "https://example.org/notice"
    assert body["counts_by_report_status"]["not_used_retracted"] == 1


def test_report_lists_not_retracted_source_as_used(client, register_org, db_session):
    org = register_org()
    source_id = _source(client, org["headers"])
    _verify(db_session, source_id, S.NOT_RETRACTED)

    item = client.get(REPORT, headers=org["headers"]).json()["items"][0]
    assert item["report_status"] == "used"
    assert item["exclusion_reason"] is None
    assert item["scientific_evidence_eligible"] is True


def test_report_defaults_to_verification_pending(client, register_org):
    org = register_org()
    _source(client, org["headers"])

    body = client.get(REPORT, headers=org["headers"]).json()
    item = body["items"][0]
    assert item["report_status"] == "not_used_verification_pending"
    assert item["exclusion_reason"] == "publication_integrity_verification_pending"
    assert item["verification_source"] == "none"
    assert item["verification_sources"] == []
    assert body["counts_by_report_status"]["not_used_verification_pending"] == 1


def test_report_flags_review_required_status(client, register_org, db_session):
    org = register_org()
    source_id = _source(client, org["headers"])
    _verify(db_session, source_id, S.EXPRESSION_OF_CONCERN)

    item = client.get(REPORT, headers=org["headers"]).json()["items"][0]
    assert item["report_status"] == "not_used_review_required"
    assert item["exclusion_reason"] == "publication_integrity_requires_review"


def test_overview_item_carries_report_status(client, register_org, db_session):
    org = register_org()
    source_id = _source(client, org["headers"])
    _verify(db_session, source_id, S.RETRACTED, "unreliable results")

    r = client.get("/api/v1/sources/overview", headers=org["headers"])
    assert r.status_code == 200, r.text
    item = r.json()["items"][0]
    assert item["report_status"] == "not_used_retracted"
    assert item["publication_integrity_status"] == "retracted"
    assert item["scientific_evidence_eligible"] is False


def test_dashboard_summary_counts_publication_integrity(client, register_org, db_session):
    org = register_org()
    retracted_id = _source(client, org["headers"], "Retracted paper")
    _verify(db_session, retracted_id, S.RETRACTED, "unreliable results")
    _source(client, org["headers"], "Pending paper")

    r = client.get("/api/v1/dashboard/summary", headers=org["headers"])
    assert r.status_code == 200, r.text
    integrity = r.json()["publication_integrity"]
    assert integrity == {"retracted_excluded": 1, "review_required": 0, "verification_pending": 1}


def test_report_filters_by_report_status(client, register_org, db_session):
    org = register_org()
    retracted_id = _source(client, org["headers"], "Retracted paper")
    _verify(db_session, retracted_id, S.RETRACTED, "unreliable results")
    _source(client, org["headers"], "Pending paper")

    body = client.get(REPORT, params={"report_status": "not_used_retracted"}, headers=org["headers"]).json()
    assert body["total"] == 1
    assert body["items"][0]["source_id"] == retracted_id
    assert body["counts_by_report_status"]["not_used_retracted"] == 1
    assert body["counts_by_report_status"]["not_used_verification_pending"] == 1
