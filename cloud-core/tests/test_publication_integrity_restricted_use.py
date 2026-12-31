"""DB-backed tests: restricted contextual/methodological use (master prompt section 20.6).

A retracted publication may only be examined in permitted non-result sections, and
methodology use additionally depends on the documented retraction reason. Restricted
use never makes the publication scientific evidence.
"""
import uuid

from sqlalchemy import select

from app.integrations.publication_integrity.base import ProviderOutcome
from app.models.audit_log import AuditLog
from app.models.publication_integrity import PublicationIntegrityStatus as S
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
        )


def _source_with_status(client, headers, db_session, status, reason=None):
    r = client.post("/api/v1/sources", json={"source_type": "scientific_paper", "title": "Paper"}, headers=headers)
    assert r.status_code == 201, r.text
    source = db_session.get(Source, uuid.UUID(r.json()["id"]))
    publication_integrity_service.verify_source_integrity(
        db_session, source=source, providers=[_Provider(status, reason)], commit=False)
    return source


def test_contextual_use_permitted_for_permitted_section(client, register_org, db_session):
    org = register_org()
    source = _source_with_status(client, org["headers"], db_session, S.RETRACTED, "unreliable results")

    decision = publication_integrity_service.apply_restricted_use(
        db_session, source=source, section="problem_statement", actor_user_id=uuid.UUID(org["user"]["id"]))

    assert decision.contextual_use is True
    assert decision.methodological_use is False
    assert decision.reason == "contextual_use_permitted"
    assert source.restricted_contextual_use is True
    assert source.restricted_methodological_use is False
    assert source.scientific_evidence_eligible is False
    audit = db_session.execute(
        select(AuditLog).where(AuditLog.action == "publication_integrity.restricted_use_evaluated")
    ).scalars().all()
    assert len(audit) == 1
    assert audit[0].new_value["reason"] == "contextual_use_permitted"


def test_restricted_use_blocked_for_results_section(client, register_org, db_session):
    org = register_org()
    source = _source_with_status(client, org["headers"], db_session, S.RETRACTED, "unreliable results")

    decision = publication_integrity_service.apply_restricted_use(
        db_session, source=source, section="results")

    assert decision.contextual_use is False
    assert decision.methodological_use is False
    assert decision.reason == "section_not_permitted_for_restricted_use"
    assert source.restricted_contextual_use is False
    assert source.restricted_methodological_use is False


def test_restricted_use_blocked_when_section_missing(client, register_org, db_session):
    org = register_org()
    source = _source_with_status(client, org["headers"], db_session, S.RETRACTED, "unreliable results")

    decision = publication_integrity_service.apply_restricted_use(db_session, source=source, section=None)

    assert decision.contextual_use is False and decision.methodological_use is False
    assert decision.reason == "section_boundary_unidentified"


def test_methodology_use_blocked_when_reason_invalidates_methods(client, register_org, db_session):
    org = register_org()
    source = _source_with_status(client, org["headers"], db_session, S.RETRACTED, "unreliable_methods")

    decision = publication_integrity_service.apply_restricted_use(
        db_session, source=source, section="materials_and_methods")

    assert decision.contextual_use is True
    assert decision.methodological_use is False
    assert decision.reason == "methodology_invalidated_by_retraction_reason"


def test_methodology_use_blocked_when_reason_unknown(client, register_org, db_session):
    org = register_org()
    source = _source_with_status(client, org["headers"], db_session, S.RETRACTED, None)

    decision = publication_integrity_service.apply_restricted_use(
        db_session, source=source, section="materials_and_methods")

    assert decision.contextual_use is True
    assert decision.methodological_use is False
    assert decision.reason == "methodology_use_requires_review_unknown_reason"


def test_methodology_use_permitted_after_reason_review(client, register_org, db_session):
    org = register_org()
    source = _source_with_status(client, org["headers"], db_session, S.RETRACTED, "unreliable results")

    decision = publication_integrity_service.apply_restricted_use(
        db_session, source=source, section="materials_and_methods")

    assert decision.contextual_use is True
    assert decision.methodological_use is True
    assert decision.reason == "methodology_permitted_after_reason_review"
    assert source.restricted_methodological_use is True
    assert source.scientific_evidence_eligible is False


def test_restricted_use_never_granted_for_non_retracted_source(client, register_org, db_session):
    org = register_org()
    source = _source_with_status(client, org["headers"], db_session, S.NOT_RETRACTED)

    decision = publication_integrity_service.apply_restricted_use(
        db_session, source=source, section="introduction")

    assert decision.contextual_use is False
    assert decision.methodological_use is False
    assert decision.reason == "not_a_retracted_publication"
    assert source.restricted_contextual_use is False
    assert source.restricted_methodological_use is False
