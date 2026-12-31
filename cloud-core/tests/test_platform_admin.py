"""Platform admin (Step 14B): /api/v1/admin reads across organizations for platform admins only; a grant is a
platform_admins row read on every request; tenant routes keep their isolation even for a platform admin."""
from __future__ import annotations

import uuid

from sqlalchemy import delete

from app.models.platform_admin import PlatformAdmin

A = "/api/v1/admin"


def _grant(db, org):
    db.add(PlatformAdmin(user_id=uuid.UUID(org["user"]["id"]), organization_id=uuid.UUID(org["organization"]["id"])))
    db.flush()


def _member(client, h, role, name):
    r = client.post("/api/v1/users", headers=h, json={"email": f"{name.lower().replace(' ', '-')}-{uuid.uuid4().hex[:6]}@example.com", "name": name,
                    "password": "member-pass-12345", "role": role})
    assert r.status_code in (200, 201), r.text
    return r.json()


def _login(client, email):
    tok = client.post("/api/v1/auth/login", data={"username": email, "password": "member-pass-12345"}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def test_admin_routes_are_for_platform_admins_only(client, register_org):
    org = register_org()
    viewer = _member(client, org["headers"], "viewer", "Viewer")
    paths = ("/overview", "/organizations", "/users", "/billing/wallets", f"/users/{org['user']['id']}")
    for path in paths:
        assert client.get(A + path).status_code == 401
        assert client.get(A + path, headers=org["headers"]).status_code == 403          # an organization owner
        assert client.get(A + path, headers=_login(client, viewer["email"])).status_code == 403
    assert client.get("/api/v1/auth/me", headers=org["headers"]).json()["is_platform_admin"] is False


def test_admin_archive_reports_missing_records_after_authorization(client, db_session, register_org):
    admin, tenant = register_org(), register_org()
    _grant(db_session, admin)
    missing = uuid.uuid4()
    for path, message in (
        (f"/ai-executions/{missing}/error-message", "AI execution not found"),
        (f"/wallet-ledger/{missing}/note", "Ledger entry not found"),
        (f"/audit-logs/{missing}", "Audit log not found"),
    ):
        assert client.delete(A + path, headers=tenant["headers"]).status_code == 403
        response = client.delete(A + path, headers=admin["headers"])
        assert response.status_code == 404, response.text
        assert response.json()["error"]["message"] == message


def test_only_platform_admin_can_archive_audit_log(client, db_session, register_org):
    from app.models.audit_log import ArchivedAuditLog, AuditLog
    from app.services.audit import record_audit_log

    admin, tenant = register_org(), register_org()
    org_id = uuid.UUID(tenant["organization"]["id"])
    record = record_audit_log(
        db_session, organization_id=org_id, user_id=None,
        action="test.retention", resource_type="test", resource_id=None,
        new_value={"preserve": True},
    )
    record_id = record.id
    path = f"{A}/audit-logs/{record_id}"
    assert client.delete(path, headers=tenant["headers"]).status_code == 403
    assert db_session.get(AuditLog, record_id) is not None

    _grant(db_session, admin)
    assert client.delete(path, headers=admin["headers"]).status_code == 204
    assert db_session.get(AuditLog, record_id) is None
    archive = db_session.get(ArchivedAuditLog, record_id)
    assert archive.organization_id == org_id
    assert archive.archived_by == uuid.UUID(admin["user"]["id"])
    assert archive.snapshot["new_value"] == {"preserve": True}
    assert 365 <= (archive.purge_at - archive.archived_at).days <= 366
    deadline = archive.purge_at
    assert client.delete(path, headers=admin["headers"]).status_code == 204
    db_session.refresh(archive)
    assert archive.purge_at == deadline


def test_wallet_note_archive_preserves_financial_facts(client, db_session, register_org):
    from app.models.audit_log import ArchivedAuditLog
    from app.models.billing_wallet import Wallet, WalletLedgerEntry

    admin, tenant = register_org(), register_org()
    org_id = uuid.UUID(tenant["organization"]["id"])
    wallet = db_session.query(Wallet).filter_by(organization_id=org_id).one_or_none()
    if wallet is None:
        wallet = Wallet(organization_id=org_id)
        db_session.add(wallet)
        db_session.flush()
    entry = WalletLedgerEntry(
        organization_id=org_id, wallet_id=wallet.id, entry_type="ai_usage_charge",
        amount_cents=-27, idempotency_key="test-note-retention", note="removable detail",
        reference="required trace",
    )
    db_session.add(entry)
    db_session.flush()
    path = f"{A}/wallet-ledger/{entry.id}/note"
    assert client.delete(path, headers=tenant["headers"]).status_code == 403
    _grant(db_session, admin)
    assert client.delete(path, headers=admin["headers"]).status_code == 204
    db_session.refresh(entry)
    assert entry.note is None
    assert (entry.amount_cents, entry.entry_type, entry.idempotency_key, entry.reference) == (
        -27, "ai_usage_charge", "test-note-retention", "required trace",
    )
    archive = db_session.get(ArchivedAuditLog, entry.id)
    assert archive.record_kind == "wallet_note"
    assert archive.snapshot == {"note": "removable detail"}
    assert client.delete(path, headers=admin["headers"]).status_code == 204
    system_entry = WalletLedgerEntry(
        organization_id=org_id, wallet_id=wallet.id, entry_type="release",
        amount_cents=27, idempotency_key="test-system-note", note="hold closed at settlement",
    )
    db_session.add(system_entry)
    db_session.flush()
    assert client.delete(f"{A}/wallet-ledger/{system_entry.id}/note",
                         headers=admin["headers"]).status_code == 409
    url = "/api/v1/billing/wallet/ledger/export.json"
    exported = client.get(url, headers=tenant["headers"])
    assert exported.status_code == 200
    entries = {row["id"]: row for row in exported.json()["entries"]}
    assert entries[str(entry.id)]["note"] is None
    assert entries[str(system_entry.id)]["note"] == "hold closed at settlement"
    other = client.get(url, headers=admin["headers"]).json()
    assert str(entry.id) not in {row["id"] for row in other["entries"]}
    preview_url = "/api/v1/billing/wallet/ledger/export/preview"
    saved_page = exported.json()
    assert client.post(preview_url, headers=admin["headers"], json=saved_page).status_code == 403
    preview = client.post(preview_url, headers=tenant["headers"], json=saved_page)
    assert preview.status_code == 200
    assert preview.json()["organization_id"] == saved_page["organization_id"]
    assert [row["id"] for row in preview.json()["entries"]] == [row["id"] for row in saved_page["entries"]]
    assert client.get(url, headers=tenant["headers"]).json() == saved_page


def test_audit_archive_worker_purges_only_due_records(db_session, monkeypatch):
    from contextlib import nullcontext
    from datetime import timedelta
    from types import SimpleNamespace

    from sqlalchemy import func, select

    from app.models.audit_log import ArchivedAuditLog
    from app.workers import tasks

    now = db_session.scalar(select(func.now()))
    org_id, actor_id = uuid.uuid4(), uuid.uuid4()
    expired_id, due_id, future_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for record_id, offset in ((expired_id, -1), (due_id, 0), (future_id, 1)):
        deadline = now + timedelta(days=offset)
        db_session.add(ArchivedAuditLog(
            id=record_id, organization_id=org_id, archived_by=actor_id,
            archived_at=deadline - timedelta(days=365), purge_at=deadline,
            snapshot={"action": "test.retention"},
        ))
    db_session.flush()
    monkeypatch.setattr(tasks, "SessionLocal", SimpleNamespace(begin=lambda: nullcontext(db_session)))

    assert tasks.purge_expired_audit_archive.run() == 2
    assert set(db_session.scalars(select(ArchivedAuditLog.id).where(
        ArchivedAuditLog.organization_id == org_id,
    ))) == {future_id}
    assert tasks.purge_expired_audit_archive.run() == 0


def test_platform_admin_reads_every_organization(client, db_session, register_org):
    a, b = register_org(name="Alpha Org"), register_org(name="Beta Org")
    member = _member(client, b["headers"], "editor", "Bea Editor")
    _grant(db_session, a)
    h = a["headers"]
    orgs = client.get(f"{A}/organizations?limit=200&q=Org", headers=h).json()
    counts = {o["name"]: o["user_count"] for o in orgs["items"]}
    assert counts["Alpha Org"] == 1 and counts["Beta Org"] == 2
    beta = client.get(f"{A}/organizations?q=Beta Org", headers=h).json()
    assert beta["total"] == 1 and beta["items"][0]["slug"] == b["organization"]["slug"]
    found = client.get(f"{A}/users", headers=h, params={"q": member["email"]}).json()
    assert found["total"] == 1 and found["items"][0]["organization_name"] == "Beta Org" and found["items"][0]["role"] == "editor"
    by_org = client.get(f"{A}/users", headers=h, params={"q": "Beta Org", "status": "active"}).json()
    assert by_org["total"] == 2
    page = client.get(f"{A}/users", headers=h, params={"q": "Org", "limit": 1}).json()
    assert len(page["items"]) == 1 and page["total"] >= 3
    one = client.get(f"{A}/users/{member['id']}", headers=h)
    assert one.status_code == 200 and one.json()["organization_name"] == "Beta Org"
    assert client.get(f"{A}/users/{uuid.uuid4()}", headers=h).status_code == 404
    by_email = client.get(f"{A}/users", headers=h, params={"q": "Org", "sort_by": "email", "sort_dir": "asc"}).json()["items"]
    assert [u["email"] for u in by_email] == sorted(u["email"] for u in by_email)
    assert client.get(f"{A}/users", headers=h, params={"sort_by": "password_hash"}).status_code == 422


def test_overview_counts_organizations_and_users(client, db_session, register_org):
    a = register_org()
    _grant(db_session, a)
    before = client.get(f"{A}/overview", headers=a["headers"]).json()
    b = register_org()
    _member(client, b["headers"], "viewer", "Vic")
    after = client.get(f"{A}/overview", headers=a["headers"]).json()
    assert after["organizations"]["total"] - before["organizations"]["total"] == 1
    assert after["users"]["total"] - before["users"]["total"] == 2
    assert after["organizations"]["active"] >= after["organizations"]["total"] - before["organizations"]["total"]
    assert after["users"]["active"] >= 0 and after["failed_sync_jobs_24h"] >= 0 and after["failed_ai_jobs_24h"] >= 0
    assert after["as_of"]


def test_a_grant_is_read_on_every_request(client, db_session, register_org):
    a = register_org()
    h = a["headers"]
    _grant(db_session, a)
    assert client.get("/api/v1/auth/me", headers=h).json()["is_platform_admin"] is True
    assert client.get(f"{A}/overview", headers=h).status_code == 200
    db_session.execute(delete(PlatformAdmin).where(PlatformAdmin.user_id == uuid.UUID(a["user"]["id"])))
    db_session.flush()
    assert client.get("/api/v1/auth/me", headers=h).json()["is_platform_admin"] is False
    assert client.get(f"{A}/overview", headers=h).status_code == 403   # the same token, revoked in the database


def test_tenant_routes_stay_isolated_for_a_platform_admin(client, db_session, register_org):
    a, b = register_org(), register_org()
    other = _member(client, b["headers"], "viewer", "Other")
    _grant(db_session, a)
    h = a["headers"]
    mine = client.get("/api/v1/users", headers=h).json()
    assert [u["id"] for u in mine["items"]] == [a["user"]["id"]]
    assert client.get(f"/api/v1/users/{other['id']}", headers=h).status_code == 404
    assert client.get("/api/v1/organizations/me", headers=h).json()["id"] == a["organization"]["id"]


def test_grant_and_revoke_platform_admin(client, db_session, register_org):
    a, b = register_org(), register_org()
    member = _member(client, b["headers"], "editor", "Grant Me")
    _grant(db_session, a)
    h = a["headers"]
    assert client.post(f"{A}/grant", headers=b["headers"], json={"email": member["email"]}).status_code == 403
    r = client.post(f"{A}/grant", headers=h, json={"email": member["email"].upper()})
    assert r.status_code == 200 and r.json()["is_platform_admin"] is True and r.json()["organization_name"]
    assert client.post(f"{A}/grant", headers=h, json={"user_id": member["id"]}).status_code == 200   # idempotent
    mh = _login(client, member["email"])
    assert client.get(f"{A}/overview", headers=mh).status_code == 200
    listed = client.get(f"{A}/users", headers=h, params={"q": member["email"]}).json()["items"][0]
    assert listed["is_platform_admin"] is True
    assert client.post(f"{A}/grant", headers=h, json={"email": "nobody@example.com"}).status_code == 404
    assert client.post(f"{A}/grant", headers=h, json={}).status_code == 422
    assert client.post(f"{A}/grant", headers=h, json={"email": member["email"], "user_id": member["id"]}).status_code == 422
    assert client.delete(f"{A}/grant/{a['user']['id']}", headers=h).status_code == 409          # not your own
    assert client.delete(f"{A}/grant/{member['id']}", headers=h).status_code == 204
    assert client.get(f"{A}/overview", headers=mh).status_code == 403
    assert client.delete(f"{A}/grant/{member['id']}", headers=h).status_code == 404


def test_platform_billing_wallet_directory_is_read_only_scoped_and_currency_safe(client, db_session, register_org):
    from sqlalchemy import func, select

    from app.models.billing_wallet import Wallet, WalletLedgerEntry, WalletReservation
    from app.models.user import User

    # Independent-worker tests can leave committed accounts in the disposable database.
    existing_users = db_session.scalar(select(func.count()).select_from(User))
    admin, alpha, beta = (
        register_org(name="Admin Org"),
        register_org(name="Alpha Org"),
        register_org(name="Beta Org"),
    )
    _grant(db_session, admin)
    wa = Wallet(organization_id=uuid.UUID(alpha["organization"]["id"]), currency="USD")
    wb = Wallet(organization_id=uuid.UUID(beta["organization"]["id"]), currency="EUR")
    db_session.add_all([wa, wb])
    db_session.flush()
    db_session.add_all([
        WalletLedgerEntry(organization_id=wa.organization_id, wallet_id=wa.id, entry_type="payment_captured",
                          amount_cents=10000, idempotency_key="admin-wallet-alpha-payment"),
        WalletLedgerEntry(organization_id=wa.organization_id, wallet_id=wa.id, entry_type="ai_usage_charge",
                          amount_cents=-1200, idempotency_key="admin-wallet-alpha-usage"),
        WalletLedgerEntry(organization_id=wa.organization_id, wallet_id=wa.id, entry_type="reservation",
                          amount_cents=-3000, idempotency_key="admin-wallet-alpha-reservation-ledger"),
        WalletLedgerEntry(organization_id=wb.organization_id, wallet_id=wb.id, entry_type="payment_captured",
                          amount_cents=5000, idempotency_key="admin-wallet-beta-payment"),
        WalletReservation(organization_id=wa.organization_id, wallet_id=wa.id, amount_cents=3000,
                          status="held", idempotency_key="admin-wallet-alpha-hold"),
    ])
    db_session.flush()

    url = f"{A}/billing/wallets"
    assert client.get(url, headers=alpha["headers"]).status_code == 403
    response = client.get(url, headers=admin["headers"])
    assert response.status_code == 200, response.text
    data = response.json()
    # Modern user wallets are listed per user; balances left on pre-migration
    # organization wallets remain frozen in the separate legacy section.
    by_slug = {item["slug"]: item for item in data["legacy_wallets"]}
    a = by_slug[alpha["organization"]["slug"]]
    b = by_slug[beta["organization"]["slug"]]
    assert (a["currency"], a["available_cents"], a["reserved_cents"], a["consumed_cents"], a["balance_cents"]) == (
        "USD", 5800, 3000, 1200, 8800,
    )
    assert (b["currency"], b["available_cents"], b["reserved_cents"], b["consumed_cents"], b["balance_cents"]) == (
        "EUR", 5000, 0, 0, 5000,
    )
    assert data["total"] == existing_users + 3 and data["as_of"]
    filtered = client.get(url, headers=admin["headers"], params={"q": "Beta Org", "limit": 1}).json()
    assert filtered["total"] == 1 and [item["slug"] for item in filtered["items"]] == [beta["organization"]["slug"]]
    assert filtered["items"][0]["user_id"] == beta["user"]["id"]
    assert filtered["items"][0]["wallet_id"] is None
    assert filtered["items"][0]["balance_cents"] == 0
    assert client.post(url, headers=admin["headers"]).status_code == 405

    ledger_url = f"{A}/billing/organizations/{wa.organization_id}/ledger"
    assert client.get(ledger_url, headers=alpha["headers"]).status_code == 403
    ledger = client.get(ledger_url, headers=admin["headers"])
    assert ledger.status_code == 200, ledger.text
    assert ledger.json()["total"] == 3
    assert {(item["entry_type"], item["amount_cents"]) for item in ledger.json()["items"]} == {
        ("payment_captured", 10000), ("ai_usage_charge", -1200), ("reservation", -3000),
    }
    assert {item["wallet_id"] for item in ledger.json()["items"]} == {str(wa.id)}
    assert client.get(ledger_url, headers=admin["headers"], params={"wallet_id": str(wb.id)}).status_code == 404
