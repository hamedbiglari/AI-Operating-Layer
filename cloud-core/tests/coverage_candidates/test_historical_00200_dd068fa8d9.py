"""Database-backed regression tests for platform-admin knowledge exports."""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.audit_log import AuditLog
from app.models.enums import UserRole
from app.models.knowledge_object import KnowledgeObject
from app.models.organization import Organization
from app.models.platform_admin import PlatformAdmin
from app.models.user import User
from app.security.tokens import create_access_token
from app.services import knowledge_representation


EXPORT_ACTION = "knowledge.exported_by_platform_admin"


def _export_url(user_id, knowledge_id, export_format):
    return (
        f"{settings.API_V1_PREFIX}/admin/support/users/{user_id}"
        f"/knowledge/{knowledge_id}/export/{export_format}"
    )


def _headers(user):
    token = create_access_token(
        user_id=str(user.id),
        organization_id=str(user.organization_id),
        role=user.role.value,
        auth_version=user.auth_version,
    )
    return {"Authorization": f"Bearer {token}"}


def _export_audits(db, knowledge_id):
    return db.scalars(
        select(AuditLog).where(
            AuditLog.action == EXPORT_ACTION,
            AuditLog.resource_id == knowledge_id,
        )
    ).all()


def _assert_error(response, status, code, message):
    assert response.status_code == status, response.text
    assert response.json()["error"] == {"code": code, "message": message}
    assert "content-disposition" not in response.headers


@pytest.fixture
def export_data(db_session, monkeypatch):
    monkeypatch.setattr(settings, "SECRET_KEY", "knowledge-export-regression-test-signing-key")
    customer_org = Organization(name="Export customer", slug=f"export-customer-{uuid4()}")
    staff_org = Organization(name="Export staff", slug=f"export-staff-{uuid4()}")
    owner = User(
        organization=customer_org,
        name="Knowledge owner",
        email=f"owner-{uuid4()}@example.invalid",
        role=UserRole.OWNER,
    )
    admin = User(
        organization=staff_org,
        name="Support administrator",
        email=f"staff-{uuid4()}@example.invalid",
        role=UserRole.OWNER,
    )
    db_session.add_all([owner, admin])
    db_session.flush()

    knowledge = KnowledgeObject(
        organization_id=owner.organization_id,
        owner_user_id=owner.id,
        canonical_name="Café export reference",
        slug="cafe-export-reference",
        object_type="concept",
        description="Owner-authored reference text.",
    )
    db_session.add_all([
        knowledge,
        PlatformAdmin(user_id=admin.id, organization_id=admin.organization_id),
    ])
    db_session.flush()
    return owner, admin, knowledge


def test_export_returns_404_for_missing_selected_user(client, db_session, export_data):
    _, admin, knowledge = export_data
    missing_user_id = uuid4()
    assert db_session.get(User, missing_user_id) is None

    response = client.get(_export_url(missing_user_id, knowledge.id, "json"), headers=_headers(admin))

    _assert_error(response, 404, "NOT_FOUND", "User not found.")
    assert _export_audits(db_session, knowledge.id) == []


@pytest.mark.parametrize(
    ("export_format", "renderer_name"),
    [("markdown", "to_markdown"), ("json", "to_json"), ("jsonld", "to_json_ld")],
)
def test_export_returns_404_when_representation_disappears_after_lookup(
    client, db_session, export_data, monkeypatch, export_format, renderer_name
):
    owner, admin, knowledge = export_data
    render_calls = []

    def missing_representation(db, *, knowledge_object_id, organization_id):
        render_calls.append((db, knowledge_object_id, organization_id))
        return None

    monkeypatch.setattr(knowledge_representation, renderer_name, missing_representation)

    response = client.get(_export_url(owner.id, knowledge.id, export_format), headers=_headers(admin))

    _assert_error(response, 404, "NOT_FOUND", "Knowledge object not found.")
    assert render_calls == [(db_session, knowledge.id, owner.organization_id)]
    assert _export_audits(db_session, knowledge.id) == []


@pytest.mark.parametrize(
    ("export_format", "media_type", "extension"),
    [
        ("markdown", "text/markdown", "md"),
        ("json", "application/json", "json"),
        ("jsonld", "application/ld+json", "jsonld"),
    ],
)
def test_platform_admin_downloads_selected_users_knowledge_and_records_audit(
    client, db_session, export_data, export_format, media_type, extension
):
    owner, admin, knowledge = export_data

    response = client.get(_export_url(owner.id, knowledge.id, export_format), headers=_headers(admin))

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].split(";", 1)[0] == media_type
    assert response.headers["content-disposition"] == (
        f'attachment; filename="{knowledge.id}.{extension}"'
    )
    if export_format == "markdown":
        assert response.text.splitlines()[0] == f"# {knowledge.canonical_name}"
        assert f"**Canonical ID:** `{knowledge.id}`" in response.text
        assert knowledge.description in response.text
    elif export_format == "json":
        payload = response.json()
        assert payload["id"] == str(knowledge.id)
        assert payload["canonical_name"] == knowledge.canonical_name
        assert payload["description"] == knowledge.description
        assert payload["coverage"]["claim_count"] == 0
    else:
        payload = response.json()
        assert payload["@type"] == "DefinedTerm"
        assert payload["@id"] == f"urn:aiol:knowledge:{knowledge.id}"
        assert payload["name"] == knowledge.canonical_name
        assert payload["description"] == knowledge.description

    audit, = _export_audits(db_session, knowledge.id)
    assert audit.organization_id == owner.organization_id
    assert audit.user_id == admin.id
    assert audit.resource_type == "knowledge_object"
    assert audit.new_value == {"format": export_format, "target_user_id": str(owner.id)}


def test_export_rejects_unsupported_format(client, db_session, export_data):
    owner, admin, knowledge = export_data

    response = client.get(_export_url(owner.id, knowledge.id, "csv"), headers=_headers(admin))

    _assert_error(response, 422, "VALIDATION_ERROR", "Supported formats are markdown, json and jsonld.")
    assert _export_audits(db_session, knowledge.id) == []


def test_export_rejects_knowledge_outside_selected_users_scope(client, db_session, export_data):
    _, admin, knowledge = export_data

    response = client.get(_export_url(admin.id, knowledge.id, "json"), headers=_headers(admin))

    _assert_error(response, 404, "NOT_FOUND", "Knowledge object not found")
    assert _export_audits(db_session, knowledge.id) == []


def test_admin_export_requires_platform_grant(client, db_session, export_data):
    owner, _, knowledge = export_data

    response = client.get(_export_url(owner.id, knowledge.id, "json"), headers=_headers(owner))

    _assert_error(response, 403, "FORBIDDEN", "Platform administrators only")
    assert _export_audits(db_session, knowledge.id) == []
