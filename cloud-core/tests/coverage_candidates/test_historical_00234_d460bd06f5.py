"""Database regressions for platform support source deletion."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.platform_admin import PlatformAdmin
from app.models.source import Source


SUPPORT_USERS = "/api/v1/admin/support/users"
SOURCE_TITLE = "Owner's research source"


@pytest.fixture
def support_source(client, db_session, register_org):
    owner = register_org()
    operator = register_org()
    actor_id = UUID(operator["user"]["id"])
    db_session.add(
        PlatformAdmin(
            user_id=actor_id,
            organization_id=UUID(operator["organization"]["id"]),
        )
    )
    db_session.flush()

    owner_id = UUID(owner["user"]["id"])
    response = client.post(
        f"{SUPPORT_USERS}/{owner_id}/sources",
        headers=operator["headers"],
        json={"source_type": "website", "title": SOURCE_TITLE},
    )
    assert response.status_code == 201, response.text
    source_id = UUID(response.json()["id"])
    return owner, operator, source_id


def test_platform_admin_deletes_owned_source_and_records_both_audits(
    client, db_session, support_source,
):
    owner, operator, source_id = support_source
    owner_id = UUID(owner["user"]["id"])
    organization_id = UUID(owner["organization"]["id"])
    actor_id = UUID(operator["user"]["id"])
    source_row = select(Source.id).where(Source.id == source_id)
    assert db_session.scalar(source_row) == source_id

    response = client.delete(
        f"{SUPPORT_USERS}/{owner_id}/sources/{source_id}",
        headers=operator["headers"],
    )

    assert response.status_code == 204, response.text
    assert response.content == b""
    assert db_session.scalar(source_row) is None

    support_audit = db_session.scalars(
        select(AuditLog).where(
            AuditLog.action == "support_access.source_deleted",
            AuditLog.resource_id == owner_id,
        )
    ).one()
    assert support_audit.organization_id == organization_id
    assert support_audit.user_id == actor_id
    assert support_audit.resource_type == "support_access"
    assert support_audit.new_value == {
        "subject_user_id": str(owner_id),
        "scope": "source_deleted",
        "target_resource_type": "source",
        "target_resource_id": str(source_id),
    }

    deletion_audit = db_session.scalars(
        select(AuditLog).where(
            AuditLog.action == "source.deleted",
            AuditLog.resource_id == source_id,
        )
    ).one()
    assert deletion_audit.organization_id == organization_id
    assert deletion_audit.user_id == actor_id
    assert deletion_audit.resource_type == "source"
    assert deletion_audit.old_value == {
        "source_type": "website",
        "title": SOURCE_TITLE,
        "documents": 0,
    }


@pytest.mark.parametrize(
    ("case", "status", "code", "message"),
    [
        ("unknown-user", 404, "NOT_FOUND", "User not found."),
        ("wrong-owner", 404, "NOT_FOUND", "Source not found"),
        ("non-admin", 403, "FORBIDDEN", "Platform administrators only"),
    ],
)
def test_rejected_support_source_delete_preserves_source_and_writes_no_delete_audit(
    client, db_session, support_source, case, status, code, message,
):
    owner, operator, source_id = support_source
    owner_id = UUID(owner["user"]["id"])
    target_id = owner_id
    headers = operator["headers"]
    if case == "unknown-user":
        target_id = uuid4()
    elif case == "wrong-owner":
        target_id = UUID(operator["user"]["id"])
    elif case == "non-admin":
        headers = owner["headers"]

    response = client.delete(
        f"{SUPPORT_USERS}/{target_id}/sources/{source_id}", headers=headers,
    )

    assert response.status_code == status, response.text
    assert response.json()["error"] == {"code": code, "message": message}
    assert db_session.scalar(
        select(Source.owner_user_id).where(Source.id == source_id)
    ) == owner_id
    assert db_session.scalars(
        select(AuditLog.id).where(
            AuditLog.action.in_(("support_access.source_deleted", "source.deleted")),
            AuditLog.resource_id.in_((target_id, owner_id, source_id)),
        )
    ).all() == []
