"""Database regressions for permanent deletion through the admin trash API."""

import logging
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.billing_wallet import Wallet, WalletLedgerEntry
from app.models.enums import SyncJobType, UserRole
from app.models.organization import Organization
from app.models.platform_admin import PlatformAdmin
from app.models.sync_job import SyncJob
from app.models.user import User
from app.security.tokens import create_access_token
from app.services import support_attachment_storage


@pytest.fixture
def purge_account(db_session, monkeypatch, tmp_path):
    suffix = uuid4().hex
    admin_org = Organization(name="Admin organization", slug=f"purge-admin-{suffix}")
    target_org = Organization(name="Target organization", slug=f"purge-target-{suffix}")
    db_session.add_all([admin_org, target_org])
    db_session.flush()

    actor = User(
        organization_id=admin_org.id,
        email=f"admin-{suffix}@example.test",
        name="Purge administrator",
        role=UserRole.OWNER,
    )
    target = User(
        organization_id=target_org.id,
        email=f"target-{suffix}@example.test",
        name="Purge target",
        role=UserRole.EDITOR,
    )
    db_session.add_all([actor, target])
    db_session.flush()
    db_session.add(PlatformAdmin(user_id=actor.id, organization_id=admin_org.id))
    wallet = Wallet(organization_id=target_org.id, owner_user_id=target.id, currency="USD")
    db_session.add(wallet)
    db_session.flush()
    credit = WalletLedgerEntry(
        organization_id=target_org.id,
        wallet_id=wallet.id,
        entry_type="credit_granted",
        amount_cents=725,
        idempotency_key=f"purge-credit-{suffix}",
    )
    db_session.add(credit)
    db_session.commit()

    token = create_access_token(
        user_id=str(actor.id), organization_id=str(admin_org.id), role=actor.role.value
    )
    store = support_attachment_storage.SupportAttachmentStore(root=tmp_path)
    monkeypatch.setattr(support_attachment_storage, "get_support_attachment_store", lambda: store)
    attachment = tmp_path / str(target_org.id) / f"user_{target.id}" / f"{uuid4()}.bin"
    attachment.parent.mkdir(parents=True)
    attachment.write_bytes(b"target attachment")
    unrelated = tmp_path / str(admin_org.id) / f"user_{actor.id}" / f"{uuid4()}.bin"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_bytes(b"unrelated attachment")

    return {
        "actor_id": actor.id,
        "user_id": target.id,
        "organization_id": target_org.id,
        "wallet_id": wallet.id,
        "credit_id": credit.id,
        "headers": {"Authorization": f"Bearer {token}"},
        "path": f"/api/v1/admin/users/{target.id}",
        "store": store,
        "attachment": attachment,
        "unrelated": unrelated,
    }


def _purge_audits(db_session, user_id):
    return db_session.scalars(
        select(AuditLog).where(AuditLog.resource_id == user_id, AuditLog.action == "user.purged")
    ).all()


def test_purge_rejects_an_account_outside_the_trash(client, db_session, purge_account):
    account = purge_account
    response = client.delete(f"{account['path']}/purge", headers=account["headers"])

    assert response.status_code == 409, response.text
    assert response.json()["error"] == {
        "code": "CONFLICT",
        "message": "Move the user to the trash first.",
    }
    db_session.expire_all()
    assert db_session.get(User, account["user_id"]).deleted_at is None
    assert db_session.get(Wallet, account["wallet_id"]).owner_user_id == account["user_id"]
    assert _purge_audits(db_session, account["user_id"]) == []
    assert account["attachment"].read_bytes() == b"target attachment"


def test_restricting_sync_job_rolls_back_purge_and_wallet_detachment(
    client, db_session, purge_account
):
    account = purge_account
    trashed = client.delete(account["path"], headers=account["headers"])
    assert trashed.status_code == 204, trashed.text
    job = SyncJob(
        organization_id=account["organization_id"],
        owner_user_id=account["user_id"],
        job_type=SyncJobType.DOCUMENT_INGESTION,
    )
    db_session.add(job)
    db_session.flush()
    job_id = job.id
    db_session.commit()
    deleted_at = db_session.get(User, account["user_id"], populate_existing=True).deleted_at
    assert deleted_at is not None

    response = client.delete(f"{account['path']}/purge", headers=account["headers"])

    assert response.status_code == 409, response.text
    assert response.json()["error"] == {
        "code": "CONFLICT",
        "message": "Other records still point to this user, so it cannot be purged.",
    }
    db_session.expire_all()
    assert db_session.get(User, account["user_id"]).deleted_at == deleted_at
    assert db_session.get(SyncJob, job_id).owner_user_id == account["user_id"]
    assert db_session.get(Wallet, account["wallet_id"]).owner_user_id == account["user_id"]
    assert db_session.get(WalletLedgerEntry, account["credit_id"]).amount_cents == 725
    assert _purge_audits(db_session, account["user_id"]) == []
    assert account["attachment"].read_bytes() == b"target attachment"


@pytest.mark.parametrize("cleanup_fails", [False, True], ids=["files-removed", "filesystem-error"])
def test_purge_preserves_wallet_credit_and_audits_even_if_file_cleanup_fails(
    client, db_session, purge_account, monkeypatch, caplog, cleanup_fails
):
    account = purge_account
    trashed = client.delete(account["path"], headers=account["headers"])
    assert trashed.status_code == 204, trashed.text
    cleanup_calls = []
    if cleanup_fails:
        def fail_cleanup(organization_id, owner_user_id):
            cleanup_calls.append((organization_id, owner_user_id))
            raise PermissionError("simulated attachment removal failure")

        monkeypatch.setattr(account["store"], "delete_owner", fail_cleanup)

    with caplog.at_level(logging.ERROR, logger="app.api.v1.admin"):
        response = client.delete(f"{account['path']}/purge", headers=account["headers"])

    assert response.status_code == 204, response.text
    assert response.content == b""
    db_session.expire_all()
    assert db_session.get(User, account["user_id"]) is None
    wallet = db_session.get(Wallet, account["wallet_id"])
    assert (wallet.organization_id, wallet.owner_user_id, wallet.currency) == (
        account["organization_id"], None, "USD"
    )
    credit = db_session.get(WalletLedgerEntry, account["credit_id"])
    assert (credit.wallet_id, credit.amount_cents) == (wallet.id, 725)
    audit, = _purge_audits(db_session, account["user_id"])
    assert (audit.organization_id, audit.user_id, audit.resource_type) == (
        account["organization_id"], account["actor_id"], "user"
    )
    assert account["unrelated"].read_bytes() == b"unrelated attachment"

    if cleanup_fails:
        assert cleanup_calls == [(account["organization_id"], account["user_id"])]
        assert account["attachment"].read_bytes() == b"target attachment"
        assert any(
            record.name == "app.api.v1.admin"
            and record.levelno == logging.ERROR
            and record.getMessage() == "Could not remove private support files after permanent user purge."
            and record.exc_info is not None
            and isinstance(record.exc_info[1], PermissionError)
            for record in caplog.records
        )
    else:
        assert not account["attachment"].parent.exists()
