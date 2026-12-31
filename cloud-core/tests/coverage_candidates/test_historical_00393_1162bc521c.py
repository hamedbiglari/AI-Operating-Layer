"""Regression coverage for failed category coverage audits (ADR-115)."""
import uuid

from sqlalchemy import select

from app.models.coverage_audit import CoverageAudit
from app.models.knowledge_schema import Category
from app.services import coverage_audit_service as svc
from tests.test_knowledge_schema import _category, _topic


def test_run_category_audit_records_failed_row_when_cross_topic_step_raises(
    client, register_org, db_session, monkeypatch
):
    org = register_org()
    category = _category(client, org)
    _topic(client, org, "Taranjabin", category["id"])

    category_id = uuid.UUID(str(category["id"]))
    category_row = db_session.execute(
        select(Category).where(Category.id == category_id)
    ).scalar_one()
    organization_id = category_row.organization_id

    original_latest_audit = svc.latest_audit

    def fail_topic_lookup(*args, **kwargs):
        if kwargs.get("scope") == "topic":
            raise RuntimeError("simulated category audit failure")
        return original_latest_audit(*args, **kwargs)

    monkeypatch.setattr(svc, "latest_audit", fail_topic_lookup)

    result = svc.run_category_audit(
        db_session,
        organization_id=organization_id,
        category_id=category_id,
        trigger="manual",
    )

    assert result.status == "failed"
    assert result.failure_reason == "RuntimeError: simulated category audit failure"
    assert result.finished_at is not None
    assert result.duration_ms is not None and result.duration_ms >= 0
    assert result.scope == "category"
    assert result.category_id == category_id
    assert result.trigger == "manual"

    db_session.expire_all()
    persisted = db_session.execute(
        select(CoverageAudit).where(CoverageAudit.id == result.id)
    ).scalar_one()
    assert persisted.status == "failed"
    assert persisted.failure_reason == "RuntimeError: simulated category audit failure"
    assert persisted.finished_at is not None
