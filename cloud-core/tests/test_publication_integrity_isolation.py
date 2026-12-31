"""Tenant-isolation tests for the publication-integrity subsystem (master prompt section 27).

Publication-integrity data is tenant-scoped: reports, verification records, restricted-use
decisions, dashboard counts and refresh revalidation never cross an organization boundary.
"""
import uuid

from sqlalchemy import select

from app.integrations.publication_integrity.base import ProviderOutcome
from app.models.ai_center import AIJob, AIJobItem, AIRoutingPolicy
from app.models.audit_log import AuditLog
from app.models.publication_integrity import PublicationIntegrityStatus as S
from app.models.source import Source
from app.services import knowledge_update_service, publication_integrity_service

REPORT = "/api/v1/sources/processing-report"


class _RetractedProvider:
    name = "fake_retracted"

    def verify(self, query):
        return ProviderOutcome(
            provider="fake_retracted", available=True, status=S.RETRACTED,
            retraction_reason="unreliable results",
        )


def _retracted_source(client, org, db_session, title="Retracted paper"):
    r = client.post("/api/v1/sources", json={"source_type": "scientific_paper", "title": title},
                    headers=org["headers"])
    assert r.status_code == 201, r.text
    source = db_session.get(Source, uuid.UUID(r.json()["id"]))
    publication_integrity_service.verify_source_integrity(
        db_session, source=source, providers=[_RetractedProvider()], commit=False)
    return source


def test_processing_report_does_not_leak_across_organizations(client, register_org, db_session):
    org_a, org_b = register_org(), register_org()
    source = _retracted_source(client, org_a, db_session)

    report_b = client.get(REPORT, headers=org_b["headers"]).json()
    assert report_b["total"] == 0
    assert report_b["items"] == []
    assert report_b["counts_by_report_status"]["not_used_retracted"] == 0

    report_a = client.get(REPORT, headers=org_a["headers"]).json()
    assert report_a["total"] == 1
    assert report_a["items"][0]["source_id"] == str(source.id)


def test_processing_report_by_id_of_another_organization_is_not_found(client, register_org, db_session):
    org_a, org_b = register_org(), register_org()
    source = _retracted_source(client, org_a, db_session)

    r = client.get(REPORT, params={"id": str(source.id)}, headers=org_b["headers"])
    assert r.status_code == 404, r.text


def test_latest_integrity_record_is_tenant_scoped(client, register_org, db_session):
    org_a, org_b = register_org(), register_org()
    source = _retracted_source(client, org_a, db_session)

    assert publication_integrity_service.latest_record(
        db_session, organization_id=uuid.UUID(org_b["organization"]["id"]), source_id=source.id) is None
    record = publication_integrity_service.latest_record(
        db_session, organization_id=uuid.UUID(org_a["organization"]["id"]), source_id=source.id)
    assert record is not None and record.status == "retracted"


def test_restricted_use_audit_is_recorded_in_the_sources_organization(client, register_org, db_session):
    org_a, org_b = register_org(), register_org()
    source = _retracted_source(client, org_a, db_session)

    publication_integrity_service.apply_restricted_use(
        db_session, source=source, section="introduction", actor_user_id=uuid.UUID(org_a["user"]["id"]))

    entries = db_session.execute(select(AuditLog).where(
        AuditLog.action == "publication_integrity.restricted_use_evaluated")).scalars().all()
    assert len(entries) == 1
    assert str(entries[0].organization_id) == org_a["organization"]["id"]
    assert entries[0].organization_id != uuid.UUID(org_b["organization"]["id"])


def test_dashboard_integrity_counts_are_owner_scoped(client, register_org, db_session):
    org_a, org_b = register_org(), register_org()
    _retracted_source(client, org_a, db_session)

    summary_b = client.get("/api/v1/dashboard/summary", headers=org_b["headers"]).json()
    assert summary_b["publication_integrity"] == {
        "retracted_excluded": 0, "review_required": 0, "verification_pending": 0,
    }
    summary_a = client.get("/api/v1/dashboard/summary", headers=org_a["headers"]).json()
    assert summary_a["publication_integrity"]["retracted_excluded"] == 1


def test_refresh_revalidation_ignores_sources_of_another_organization(client, register_org, db_session):
    org_a, org_b = register_org(), register_org()
    foreign_source = _retracted_source(client, org_b, db_session)
    org_a_id = uuid.UUID(org_a["organization"]["id"])
    policy = AIRoutingPolicy(organization_id=org_a_id, name=f"iso-{uuid.uuid4()}", mode="manual_single")
    db_session.add(policy)
    db_session.flush()
    job = AIJob(
        organization_id=org_a_id, job_key=f"iso-{uuid.uuid4()}", goal="extract source claims",
        policy_id=policy.id, status="completed", output_contract="ktp_v1",
        knowledge_object_id=uuid.uuid4(), created_by_user_id=uuid.UUID(org_a["user"]["id"]),
    )
    db_session.add(job)
    db_session.flush()
    db_session.add(AIJobItem(
        organization_id=org_a_id, job_id=job.id, item_key="foreign", position=0,
        prompt="Extract all source-grounded claims", source_id=foreign_source.id, status="completed",
    ))
    db_session.flush()

    result = knowledge_update_service.revalidate_source_integrity(
        db_session, job=job, providers=[_RetractedProvider()])

    assert result["checked"] == [] and result["retracted"] == []
