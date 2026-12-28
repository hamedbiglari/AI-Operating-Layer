import json
from io import BytesIO
from tempfile import SpooledTemporaryFile
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.v1 import support
from app.models.audit_log import AuditLog
from app.models.platform_admin import PlatformAdmin
from app.security.tokens import create_access_token
from app.services import account_backup_service, auth_service


BACKUP_AUDIT_ACTION = "account.backup_exported_by_platform_admin"


@pytest.fixture(autouse=True)
def _reset_signin_throttles():
    """Shadow the Redis-backed reset because these tests never sign in over HTTP."""


@pytest.fixture
def backup_accounts(db_session):
    def create_owner(label):
        _, owner = auth_service.register_organization(
            db_session,
            organization_name=f"Backup regression {label}",
            owner_email=f"backup-{label}-{uuid4().hex}@example.dev",
            owner_name=label,
            owner_password=None,
        )
        return owner

    operator = create_owner("operator")
    target = create_owner("target")
    db_session.add(PlatformAdmin(user_id=operator.id, organization_id=operator.organization_id))
    db_session.flush()
    return operator, target


def _authorization(user):
    token = create_access_token(
        user_id=str(user.id), organization_id=str(user.organization_id), role=user.role.value
    )
    return {"Authorization": f"Bearer {token}"}


def _backup_url(user_id):
    return f"/api/v1/admin/support/users/{user_id}/backup.zip"


def _backup_audits(db, operator):
    return db.scalars(
        select(AuditLog).where(
            AuditLog.user_id == operator.id,
            AuditLog.action == BACKUP_AUDIT_ACTION,
        )
    ).all()


def test_platform_admin_downloads_selected_account_and_records_audit(client, db_session, backup_accounts):
    operator, target = backup_accounts

    response = client.get(_backup_url(target.id), headers=_authorization(operator))

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == f'attachment; filename="aiol-account-{target.id}.zip"'
    assert response.headers["cache-control"] == "private, no-store"
    with ZipFile(BytesIO(response.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        user_rows = [json.loads(line) for line in archive.read("records/users.jsonl").splitlines()]
    assert manifest["user_id"] == str(target.id)
    assert manifest["organization_id"] == str(target.organization_id)
    assert [row["id"] for row in user_rows] == [str(target.id)]
    assert "password_hash" not in user_rows[0]

    audit, = _backup_audits(db_session, operator)
    assert audit.organization_id == target.organization_id
    assert audit.resource_type == "account_backup"
    assert audit.resource_id == target.id


def test_platform_admin_backup_of_unknown_user_returns_404(client, db_session, backup_accounts):
    operator, _ = backup_accounts

    response = client.get(_backup_url(uuid4()), headers=_authorization(operator))

    assert response.status_code == 404
    assert response.json()["error"] == {"code": "NOT_FOUND", "message": "User not found."}
    assert _backup_audits(db_session, operator) == []


def test_platform_admin_backup_failure_closes_partial_archive(client, db_session, backup_accounts, monkeypatch):
    operator, target = backup_accounts
    spools = []

    def track_spool(*args, **kwargs):
        spool = SpooledTemporaryFile(*args, **kwargs)
        spools.append(spool)
        return spool

    def fail_after_writing(db, user, output):
        assert db is db_session
        assert user.id == target.id
        assert output is spools[0]
        output.write(b"partial archive")
        raise OSError("backup output write failed")

    monkeypatch.setattr(support, "SpooledTemporaryFile", track_spool)
    monkeypatch.setattr(account_backup_service, "build_account_backup", fail_after_writing)
    try:
        with TestClient(client.app, raise_server_exceptions=False) as error_client:
            response = error_client.get(_backup_url(target.id), headers=_authorization(operator))

        assert response.status_code == 500
        assert response.json()["error"] == {
            "code": "INTERNAL_ERROR",
            "message": "An unexpected error occurred",
        }
        spool, = spools
        assert spool.closed
        assert "content-disposition" not in response.headers
        assert _backup_audits(db_session, operator) == []
    finally:
        for spool in spools:
            spool.close()
