"""Platform support workspace stays owner-scoped and audits every access."""
from __future__ import annotations

import io
import json
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.ingestion.storage import OriginalSourceStore
from app.models.document_artifact import DocumentConversion
from app.models.platform_admin import PlatformAdmin
from app.models.user import User
from app.services import auth_session_service
from app.services.ingestion_service import process_pending_conversion


A = "/api/v1/admin"


def _grant(db, account):
    db.add(PlatformAdmin(
        user_id=uuid.UUID(account["user"]["id"]),
        organization_id=uuid.UUID(account["organization"]["id"]),
    ))
    db.flush()


def test_admin_support_owner_source_document_knowledge_and_backup_workflow(
    client, db_session, register_org, monkeypatch, tmp_path,
):
    import app.api.v1.admin as admin_api
    import app.ingestion.storage as source_storage

    target, operator, other = register_org(), register_org(), register_org()
    _grant(db_session, operator)
    monkeypatch.setattr(source_storage, "_store", OriginalSourceStore(root=tmp_path / "private originals"))
    monkeypatch.setattr(admin_api.ingest_document_job, "delay", lambda *_: None)

    user_id = target["user"]["id"]
    operator_headers = operator["headers"]
    profile = client.get(f"{A}/support/users/{user_id}/profile", headers=operator_headers)
    assert profile.status_code == 200 and profile.json()["support_access_mode"] == "platform_admin"
    structure = client.get(f"{A}/support/users/{user_id}/structure", headers=operator_headers).json()
    assert structure["counts"]["knowledge_objects"] == 0 and structure["content_returned"] is False
    assert client.get(f"{A}/support/users/{uuid.uuid4()}/profile", headers=operator_headers).status_code == 404
    assert client.get(f"{A}/support/users/{user_id}/profile", headers=target["headers"]).status_code == 403

    root = f"{A}/support/users/{user_id}"
    created = client.post(f"{root}/sources", headers=operator_headers, json={
        "source_type": "website", "title": "Owner research source", "url": "https://docs.example.org/source",
    })
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]
    edited = client.patch(f"{root}/sources/{source_id}", headers=operator_headers,
                          json={"title": "Reviewed source", "reliability_score": 0.9})
    assert edited.status_code == 200 and edited.json()["title"] == "Reviewed source"
    archived = client.post(f"{root}/sources/{source_id}/archive", headers=operator_headers,
                           json={"reason": "duplicate source record"})
    assert archived.status_code == 200 and archived.json()["archived_at"] is not None
    assert client.get(f"{root}/sources?include_archived=false", headers=operator_headers).json()["total"] == 0
    assert client.get(f"{root}/sources", headers=operator_headers).json()["total"] == 1
    assert client.delete(f"{root}/sources/{source_id}/archive", headers=operator_headers).status_code == 200

    uploaded = client.post(
        f"{root}/sources/{source_id}/upload", headers=operator_headers,
        data={"title": "Stored evidence", "language": "en", "ocr_languages": "eng", "enable_ocr": "false"},
        files={"file": ("evidence.txt", b"Admin support retained original bytes.", "text/plain")},
    )
    assert uploaded.status_code == 202, uploaded.text
    document_id = uploaded.json()["document_id"]
    assert uploaded.json()["storage_path_recorded"] is True
    docs = client.get(f"{root}/sources/{source_id}/documents", headers=operator_headers)
    assert docs.status_code == 200 and docs.json()["total"] == 1 and docs.json()["items"][0]["has_original"]
    original = client.get(f"{root}/sources/{source_id}/documents/{document_id}/original", headers=operator_headers)
    assert original.status_code == 200 and original.content == b"Admin support retained original bytes."
    assert original.headers["x-content-type-options"] == "nosniff"
    assert client.get(f"{root}/sources/{source_id}/documents/{document_id}/markdown",
                      headers=operator_headers).status_code == 404
    doc_id = uuid.UUID(document_id)
    conversion_id = db_session.scalar(select(DocumentConversion.id).where(DocumentConversion.document_id == doc_id))
    process_pending_conversion(
        db_session, document_id=doc_id, conversion_id=conversion_id, enable_ocr=False,
        organization_id=uuid.UUID(target["organization"]["id"]),
    )
    markdown = client.get(f"{root}/sources/{source_id}/documents/{document_id}/markdown", headers=operator_headers)
    assert markdown.status_code == 200 and markdown.headers["content-type"].startswith("text/markdown")
    assert "Admin support retained original bytes." in markdown.text
    assert client.get(f"{A}/support/users/{other['user']['id']}/sources/{source_id}/documents",
                      headers=operator_headers).status_code == 404

    knowledge = client.post(f"{root}/knowledge", headers=operator_headers, json={
        "canonical_name": "Owner private notes", "object_type": "topic", "description": "Initial text",
    })
    assert knowledge.status_code == 201, knowledge.text
    knowledge_id = knowledge.json()["id"]
    gap = client.post("/api/v1/knowledge-gaps", headers=target["headers"], json={
        "knowledge_object_id": knowledge_id, "gap_type": "source_gap",
        "description": "The owner is still reviewing the source.",
    })
    assert gap.status_code == 201, gap.text
    updated_gap = client.patch(
        f"{A}/support/users/{user_id}/knowledge/{knowledge_id}/gaps/{gap.json()['id']}",
        headers=operator_headers,
        json={"description": "Source review has started.", "status": "in_progress"},
    )
    assert updated_gap.status_code == 200 and updated_gap.json()["status"] == "in_progress"
    assert updated_gap.json()["description"] == "Source review has started."
    listing = client.get(f"{root}/knowledge", headers=operator_headers)
    assert listing.status_code == 200 and listing.json()["items"][0]["canonical_name"] == "Owner private notes"
    duplicate = client.post(f"{root}/knowledge", headers=operator_headers, json={
        "canonical_name": "Duplicate owner's notes", "slug": knowledge.json()["slug"], "object_type": "topic",
    })
    assert duplicate.status_code == 201, duplicate.text
    assert duplicate.json()["slug"] == f'{knowledge.json()["slug"]}-2'
    assert duplicate.json()["id"] != knowledge_id
    other_topic = client.post(f"{root}/knowledge", headers=operator_headers, json={
        "canonical_name": "Another owner topic", "object_type": "topic",
    })
    assert other_topic.status_code == 201, other_topic.text
    wrong_parent = client.patch(
        f"{root}/knowledge/{other_topic.json()['id']}/gaps/{gap.json()['id']}",
        headers=operator_headers, json={"description": "Attempt to edit through an unrelated topic"},
    )
    assert wrong_parent.status_code == 404 and wrong_parent.json()["error"]["message"] == "Knowledge gap not found."
    updated = client.patch(f"{root}/knowledge/{knowledge_id}", headers=operator_headers, json={
        "canonical_name": "Owner private notes v2", "change_summary": "Support correction",
    })
    assert updated.status_code == 200 and updated.json()["version"] == 2
    detail = client.get(f"{root}/knowledge/{knowledge_id}", headers=operator_headers)
    assert detail.status_code == 200 and len(detail.json()["versions"]) == 2
    for kind, content_type in (("markdown", "text/markdown"), ("json", "application/json"),
                               ("jsonld", "application/ld+json")):
        exported = client.get(f"{root}/knowledge/{knowledge_id}/export/{kind}", headers=operator_headers)
        assert exported.status_code == 200 and content_type in exported.headers["content-type"]
    assert client.get(f"{root}/knowledge/{knowledge_id}/export/xml", headers=operator_headers).status_code == 422
    archived_knowledge = client.delete(f"{root}/knowledge/{knowledge_id}", headers=operator_headers)
    assert archived_knowledge.status_code == 200 and archived_knowledge.json()["status"] == "archived"

    exported_backup = client.get(f"/api/v1/admin/support/users/{user_id}/backup.zip", headers=operator_headers)
    assert exported_backup.status_code == 200 and exported_backup.headers["cache-control"] == "private, no-store"
    with zipfile.ZipFile(io.BytesIO(exported_backup.content)) as archive:
        names = archive.namelist()
        manifest = json.loads(archive.read("manifest.json"))
        conversion_record = "records/document_conversions.jsonl"
        assert conversion_record in names, names
        conversions = [json.loads(line) for line in archive.read(conversion_record).decode().splitlines()]
        conversion_by_id = {row["id"]: row for row in conversions}
        assert "manifest.json" in names
        assert f"originals/{document_id}/" in "\n".join(names)
        assert manifest["original_files"][0]["document_id"] == document_id
        assert conversion_by_id[manifest["original_files"][0]["conversion_id"]]["source_hash"] == manifest[
            "original_files"][0]["sha256"]
    restored_backup = client.post(
        f"/api/v1/admin/support/users/{user_id}/backup/restore", headers=operator_headers,
        files={"file": ("account.zip", exported_backup.content, "application/zip")},
    )
    assert restored_backup.status_code == 200, restored_backup.text
    assert restored_backup.json()["billing_and_identity_restored"] is False

    audit = client.get(f"{root}/audit?limit=100", headers=operator_headers)
    scopes = {item["scope"] for item in audit.json()["items"]}
    assert audit.status_code == 200 and {"profile_read", "source_created", "document_uploaded", "knowledge_created"} <= scopes
    member = db_session.get(User, uuid.UUID(user_id))
    active = auth_session_service.start(db_session, user=member, session_kind="browser").session
    expired = auth_session_service.start(db_session, user=member, session_kind="native").session
    expired.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.flush()
    sessions = client.get(f"{root}/sessions", headers=operator_headers)
    assert sessions.status_code == 200, sessions.text
    listed = {row["id"]: row for row in sessions.json()["items"]}
    assert listed[str(active.id)]["state"] == "active" and listed[str(expired.id)]["state"] == "expired"
    assert all("refresh_token_hash" not in row for row in listed.values())
    revoked = client.post(f"{root}/sessions/revoke", headers=operator_headers)
    assert revoked.status_code == 200 and revoked.json()["access_tokens_invalidated"] is True
    assert client.post(f"{A}/support/users/{operator['user']['id']}/sessions/revoke",
                       headers=operator_headers).status_code == 409


def test_platform_finance_review_ledger_and_legacy_allocation_are_idempotent(client, db_session, register_org):
    from sqlalchemy import select

    from app.models.billing_wallet import Wallet, WalletLedgerEntry
    from app.services import billing_service, wallet_finance_service

    operator, target = register_org(), register_org()
    _grant(db_session, operator)
    org_id = uuid.UUID(target["organization"]["id"])
    user_id = uuid.UUID(target["user"]["id"])
    request = wallet_finance_service.create_finance_request(
        db_session, organization_id=org_id, user_id=user_id, request_type="top_up",
        amount_cents=1800, idempotency_key="admin-review-topup-1", customer_note="requested credit",
    )
    finance_url = f"{A}/billing/finance-requests"
    listed = client.get(finance_url, headers=operator["headers"], params={
        "status": "pending", "request_type": "top_up", "q": target["user"]["email"],
    })
    assert listed.status_code == 200 and listed.json()["total"] == 1
    assert listed.json()["items"][0]["organization_name"] == target["organization"]["name"]
    assert client.get(finance_url, headers=target["headers"]).status_code == 403
    reviewed = client.post(f"{finance_url}/{request['id']}/review", headers=operator["headers"], json={
        "action": "complete", "external_reference": "BANK-ADMIN-REF", "note": "verified statement",
    })
    assert reviewed.status_code == 200 and reviewed.json()["status"] == "completed"
    assert client.post(f"{finance_url}/{uuid.uuid4()}/review", headers=operator["headers"], json={
        "action": "reject",
    }).status_code == 404
    wallet = db_session.scalar(select(Wallet).where(
        Wallet.organization_id == org_id, Wallet.owner_user_id == user_id,
    ))
    ledger = client.get(f"{A}/billing/organizations/{org_id}/ledger", headers=operator["headers"], params={
        "wallet_id": str(wallet.id), "entry_type": "payment_captured", "q": "BANK-ADMIN-REF",
    })
    assert ledger.status_code == 200 and ledger.json()["total"] == 1
    assert ledger.json()["items"][0]["amount_cents"] == 1800
    assert client.get(f"{A}/billing/organizations/{uuid.uuid4()}/ledger", headers=operator["headers"]).status_code == 404
    assert client.get(f"{A}/billing/organizations/{org_id}/ledger", headers=operator["headers"],
                      params={"wallet_id": str(uuid.uuid4())}).status_code == 404

    legacy = Wallet(organization_id=org_id, owner_user_id=None, currency="USD")
    db_session.add(legacy)
    db_session.flush()
    billing_service._entry(
        db_session, legacy, "credit_granted", 2000, "legacy-credit-for-allocation",
        reference="legacy seed", note="test legacy funds",
    )
    db_session.commit()
    allocation_url = f"{A}/billing/legacy-wallets/{legacy.id}/allocations"
    body = {"user_id": str(user_id), "amount_cents": 500,
            "idempotency_key": "legacy-move-001", "note": "owner verified allocation"}
    moved = client.post(allocation_url, headers=operator["headers"], json=body)
    assert moved.status_code == 200 and moved.json()["idempotent_replay"] is False
    replay = client.post(allocation_url, headers=operator["headers"], json=body)
    assert replay.status_code == 200 and replay.json()["idempotent_replay"] is True
    entries = db_session.scalars(select(WalletLedgerEntry).where(
        WalletLedgerEntry.organization_id == org_id,
        WalletLedgerEntry.reference == "legacy-wallet-allocation:legacy-move-001",
    )).all()
    assert sorted((row.entry_type, row.amount_cents) for row in entries) == [
        ("manual_adjustment", -500), ("manual_adjustment", 500),
    ]
    short = client.post(allocation_url, headers=operator["headers"], json={
        **body, "amount_cents": 2500, "idempotency_key": "legacy-move-002",
    })
    assert short.status_code == 402
    insufficient_reason = client.post(allocation_url, headers=operator["headers"], json={
        **body, "amount_cents": 100, "idempotency_key": "legacy-move-003", "note": "short",
    })
    assert insufficient_reason.status_code == 422
    foreign = register_org()
    foreign_target = client.post(allocation_url, headers=operator["headers"], json={
        **body, "user_id": foreign["user"]["id"],
        "idempotency_key": "legacy-move-004",
    })
    assert foreign_target.status_code == 404
    owned_wallet = db_session.scalar(select(Wallet).where(
        Wallet.organization_id == org_id, Wallet.owner_user_id == user_id,
    ))
    assert client.post(f"{A}/billing/legacy-wallets/{owned_wallet.id}/allocations",
                       headers=operator["headers"], json=body).status_code == 404


def test_platform_admin_conversation_review_is_scoped_audited_and_cleans_private_uploads(
    client, db_session, register_org,
):
    from sqlalchemy import select

    from app.models.audit_log import AuditLog
    from app.models.conversation import Conversation, ConversationMessage, ConversationUpload

    target, operator, other = register_org(), register_org(), register_org()
    _grant(db_session, operator)
    user_id = uuid.UUID(target["user"]["id"])
    organization_id = uuid.UUID(target["organization"]["id"])
    conversation = Conversation(
        organization_id=organization_id, user_id=user_id, title="Owner's import question",
        language="en", state="active", message_count=2,
    )
    db_session.add(conversation)
    db_session.flush()
    db_session.add_all([
        ConversationMessage(organization_id=organization_id, conversation_id=conversation.id,
                            position=1, role="user", text="How do I import a file?"),
        ConversationMessage(organization_id=organization_id, conversation_id=conversation.id,
                            position=2, role="assistant", text="Use the source upload.",
                            answer_state="UNKNOWN", limitation="No verified article was available."),
    ])
    upload = ConversationUpload(
        conversation_id=conversation.id, organization_id=organization_id,
        filename='private "import".txt', content=b"owner-private-chat-file",
    )
    db_session.add(upload)
    db_session.flush()
    upload_id = upload.id

    root = f"{A}/support/users/{user_id}/conversations"
    headers = operator["headers"]
    listed = client.get(root, headers=headers)
    assert listed.status_code == 200 and listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == str(conversation.id)
    assert client.get(root, headers=target["headers"]).status_code == 403
    assert client.get(root, headers=headers, params={"offset": 1}).json()["items"] == []

    transcript = client.get(f"{root}/{conversation.id}/messages", headers=headers)
    assert transcript.status_code == 200 and transcript.json()["total"] == 2
    assert [row["role"] for row in transcript.json()["items"]] == ["user", "assistant"]
    assert transcript.json()["items"][1]["answer_state"] == "UNKNOWN"
    assert client.get(f"{root}/{uuid.uuid4()}/messages", headers=headers).status_code == 404

    uploads = client.get(f"{root}/{conversation.id}/uploads", headers=headers)
    assert uploads.status_code == 200 and uploads.json()["total"] == 1
    assert uploads.json()["items"][0]["byte_size"] == len(b"owner-private-chat-file")
    assert "content" not in uploads.json()["items"][0]
    download = client.get(f"{root}/{conversation.id}/uploads/{upload.id}", headers=headers)
    assert download.status_code == 200 and download.content == b"owner-private-chat-file"
    assert download.headers["cache-control"] == "private, no-store"
    assert download.headers["x-content-type-options"] == "nosniff"
    assert client.get(f"{root}/{conversation.id}/uploads/{uuid.uuid4()}", headers=headers).status_code == 404
    assert client.get(f"{root}/{uuid.uuid4()}/uploads", headers=headers).status_code == 404
    assert client.get(f"{root}/{uuid.uuid4()}/uploads/{upload.id}", headers=headers).status_code == 404

    audit_scopes = set(db_session.scalars(select(AuditLog.new_value["scope"].as_string()).where(
        AuditLog.action.like("support_access.%"),
        AuditLog.resource_id == user_id,
    )).all())
    assert {"chat_conversations_list", "chat_messages_read", "chat_uploads_list", "chat_upload_read"} <= audit_scopes
    denied_cross_user = client.delete(
        f"{A}/support/users/{other['user']['id']}/conversations/{conversation.id}", headers=headers,
    )
    assert denied_cross_user.status_code == 404
    removed = client.delete(f"{root}/{conversation.id}", headers=headers)
    assert removed.status_code == 204
    db_session.expire_all()
    assert db_session.get(Conversation, conversation.id) is None
    assert db_session.scalar(select(ConversationUpload.id).where(ConversationUpload.id == upload_id)) is None

def test_platform_admin_recovery_delivers_only_to_target(client, db_session, register_org, monkeypatch):
    from app.models.audit_log import AuditLog
    from app.services import password_reset_service as recovery

    target, operator = register_org(), register_org()
    _grant(db_session, operator)
    messages = []
    monkeypatch.setattr(recovery.settings, "PASSWORD_RESET_PUBLIC_URL",
                        "https://accounts.example.test/api/v1/auth/password-reset")
    monkeypatch.setattr(recovery.email_delivery, "is_configured", lambda: True)
    monkeypatch.setattr(recovery.email_delivery, "send", lambda **message: messages.append(message))
    url = f"{A}/users/{target['user']['id']}/password-reset"
    denied = client.post(url, headers=target["headers"])
    assert denied.status_code == 403 and not messages
    sent = client.post(url, headers=operator["headers"])
    assert sent.status_code == 202
    assert sent.json() == {"status": "sent", "email": target["user"]["email"]}
    assert len(messages) == 1 and messages[0]["to"] == target["user"]["email"]
    assert "#token=" in messages[0]["body"]
    audit = db_session.scalar(select(AuditLog).where(
        AuditLog.action == "auth.password_recovery_requested",
        AuditLog.resource_id == uuid.UUID(target["user"]["id"]),
    ))
    assert audit.user_id == uuid.UUID(operator["user"]["id"])
    assert audit.new_value == {"initiator": "platform_admin"}
