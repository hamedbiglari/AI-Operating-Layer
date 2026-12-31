"""Database regressions for customer-context updates and their audit trail."""

from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.customer_context import CustomerContext
from app.models.enums import ConsentStatus, OrganizationStatus, UserRole, UserStatus
from app.models.organization import Organization
from app.models.user import User
from app.services.customer_context_service import update_customer_context


@pytest.fixture
def context_and_actor(db_session):
    suffix = uuid4().hex
    organization = Organization(
        name="Context Update Test",
        slug=f"context-update-{suffix}",
        status=OrganizationStatus.ACTIVE,
    )
    db_session.add(organization)
    db_session.flush()

    actor = User(
        organization_id=organization.id,
        email=f"{suffix}@example.test",
        name="Test Owner",
        password_hash="unused-test-placeholder",
        role=UserRole.OWNER,
        status=UserStatus.ACTIVE,
        auth_version=0,
    )
    context = CustomerContext(
        organization_id=organization.id,
        topic="Original topic",
        product_interest="Original product interest",
        preferences={"format": "summary"},
        consent_status=ConsentStatus.NOT_REQUIRED,
    )
    db_session.add_all([actor, context])
    db_session.flush()
    return context, actor.id


def _context_audit_entries(db_session, context_id):
    return db_session.scalars(
        select(AuditLog).where(AuditLog.resource_id == context_id)
    )


@pytest.mark.parametrize(
    "field_name",
    [
        "purchase_intent",
        "evidence_need",
        "trust_need",
        "price_sensitivity",
        "consent_status",
        "preferences",
    ],
)
def test_update_rejects_null_before_applying_any_fields(
    db_session, context_and_actor, field_name
):
    context, actor_id = context_and_actor
    context_id = context.id
    original_value = getattr(context, field_name)

    with pytest.raises(HTTPException) as error:
        update_customer_context(
            db_session,
            context=context,
            actor_user_id=actor_id,
            topic="This change must be rejected",
            **{field_name: None},
        )

    assert error.value.status_code == 422
    assert error.value.detail == f"'{field_name}' cannot be set to null."
    assert context.topic == "Original topic"
    assert getattr(context, field_name) == original_value
    db_session.refresh(context)
    assert context.topic == "Original topic"
    assert getattr(context, field_name) == original_value
    assert _context_audit_entries(db_session, context_id).all() == []


def test_update_persists_changes_and_audits_only_consent(db_session, context_and_actor):
    context, actor_id = context_and_actor
    context_id = context.id
    organization_id = context.organization_id

    updated = update_customer_context(
        db_session,
        context=context,
        actor_user_id=actor_id,
        topic=None,
        preferences={"format": "detailed"},
        consent_status=ConsentStatus.GRANTED,
    )

    assert updated.id == context_id
    assert updated.topic is None
    assert updated.preferences == {"format": "detailed"}
    assert updated.consent_status == ConsentStatus.GRANTED

    db_session.expunge(updated)
    persisted = db_session.get(CustomerContext, context_id)
    assert persisted is not None
    assert persisted.organization_id == organization_id
    assert persisted.topic is None
    assert persisted.preferences == {"format": "detailed"}
    assert persisted.consent_status == ConsentStatus.GRANTED
    assert persisted.product_interest == "Original product interest"

    audit = _context_audit_entries(db_session, context_id).one()
    assert audit.action == "customer_context.updated"
    assert audit.resource_type == "customer_context"
    assert audit.organization_id == organization_id
    assert audit.user_id == actor_id
    assert audit.old_value == {"consent_status": "not_required"}
    assert audit.new_value == {"consent_status": "granted"}
