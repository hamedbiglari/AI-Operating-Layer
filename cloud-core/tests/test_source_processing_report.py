"""DB-backed tests: mandatory source-processing report (master prompt section 20.7/20.8).

The report must list retracted articles as NOT_USED_RETRACTED with their exclusion
reason and verification provenance, and the dashboard summary must count them.
"""
import csv
import io
import uuid
from datetime import date

from app.integrations.publication_integrity.base import ProviderOutcome
from app.models.publication_integrity import PublicationIntegrityStatus as S
from app.models.source import Source
from app.services import publication_integrity_service
from tests.test_claim_evidence import _setup_claim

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
            retraction_date=date(2025, 6, 8) if self.reason else None,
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
    assert item["retraction_date"] == "2025-06-08"
    assert item["retraction_notice_url"] == "https://example.org/notice"
    assert body["counts_by_report_status"]["not_used_retracted"] == 1


def test_report_distinguishes_eligibility_from_recorded_evidence_use(client, register_org, db_session):
    headers = register_org()["headers"]
    source_id = _source(client, headers, "Eligible study")
    _verify(db_session, source_id, S.NOT_RETRACTED)

    item = client.get(REPORT, headers=headers).json()["items"][0]
    assert item["report_status"] == "not_used"
    assert item["exclusion_reason"] is None
    assert item["scientific_evidence_eligible"] is True

    claim = _setup_claim(client, headers)
    evidence = client.post("/api/v1/evidence", headers=headers, json={
        "source_id": source_id, "summary": "The study records a controlled comparison.",
    })
    assert evidence.status_code == 201, evidence.text
    evidence_id = evidence.json()["id"]

    link = client.post("/api/v1/claim-evidence", headers=headers, json={
        "claim_id": claim["id"], "evidence_id": evidence_id, "relation": "neutral",
    })
    assert link.status_code == 201, link.text
    link_url = f"/api/v1/claim-evidence/{link.json()['id']}"
    review = client.post(f"/api/v1/evidence/{evidence_id}/review", headers=headers, json={"status": "verified"})
    assert review.status_code == 200, review.text
    unused = client.get(REPORT, headers=headers, params={"report_status": "not_used"}).json()
    assert unused["total"] == 1 and unused["items"][0]["evidence"] == 1
    changed = client.patch(link_url, headers=headers, json={"relation": "supports"})
    assert changed.status_code == 200, changed.text

    used = client.get(REPORT, headers=headers, params={"report_status": "used"}).json()
    assert [row["source_id"] for row in used["items"]] == [source_id]
    assert used["total"] == used["counts_by_report_status"]["used"] == 1
    assert used["counts_by_report_status"]["not_used"] == 0
    overview = client.get("/api/v1/sources/overview", headers=headers).json()
    assert overview["items"][0]["report_status"] == "used"

    _verify(db_session, source_id, S.RETRACTED, "unreliable results")
    retracted = client.get(REPORT, headers=headers).json()
    assert retracted["items"][0]["report_status"] == "not_used_retracted"
    assert retracted["counts_by_report_status"]["used"] == 0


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


def test_archived_publication_metadata_is_kept_in_the_report_and_csv(client, register_org, db_session):
    owner, outsider = register_org(), register_org()
    response = client.post("/api/v1/sources", headers=owner["headers"], json={
        "source_type": "scientific_paper", "title": "مقاله", "author": "A. Author; B. Author",
        "publisher": "Publisher", "doi": "10.1/example", "pmid": "123", "publication_date": "2020-05-04",
        "metadata": {"journal": "  =1+1", "year": "1999", "registration_method": "federated_search"},
    })
    assert response.status_code == 201, response.text
    source_id = response.json()["id"]
    _verify(db_session, source_id, S.RETRACTED, "unreliable results")
    archive = client.post(f"/api/v1/sources/{source_id}/archive", headers=owner["headers"], json={})
    assert archive.status_code == 200, archive.text

    report = client.get(REPORT, headers=owner["headers"]).json()
    assert report["total"] == 1 and report["counts_by_report_status"]["not_used_retracted"] == 1
    item = report["items"][0]
    assert item["source_id"] == source_id
    assert item["author"] == "A. Author; B. Author"
    assert item["journal"] == "=1+1" and item["publisher"] == "Publisher"
    assert item["publication_year"] == 2020 and item["doi"] == "10.1/example" and item["pmid"] == "123"
    assert item["registration_method"] == "manual"

    exported = client.get(REPORT + ".csv", headers=owner["headers"], params={"report_status": "not_used_retracted"})
    assert exported.status_code == 200 and exported.text.startswith("\ufeff")
    assert exported.headers["x-total-count"] == "1"
    rows = list(csv.DictReader(io.StringIO(exported.text.lstrip("\ufeff"))))
    assert len(rows) == 1 and rows[0]["source_id"] == source_id
    assert rows[0]["title"] == "مقاله" and rows[0]["journal"] == "'=1+1"
    assert rows[0]["report_status"] == "not_used_retracted" and rows[0]["retraction_date"] == "2025-06-08"
    assert rows[0]["verification_sources"] == "fake_integrity"

    foreign_export = client.get(REPORT + ".csv", headers=outsider["headers"])
    assert foreign_export.status_code == 200 and foreign_export.headers["x-total-count"] == "0"
    assert source_id not in foreign_export.text
