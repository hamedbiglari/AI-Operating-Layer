"""Database regressions for platform support conflict reviews and legacy allocations."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.billing_wallet import Wallet, WalletLedgerEntry
from app.models.evidence_conflict import EvidenceConflict
from app.models.knowledge_gap import KnowledgeGap
from app.models.platform_admin import PlatformAdmin
from app.security import rate_limit
from app.services import billing_service
from app.workers.tasks import dispatch_email_outbox

API = "/api/v1"
ADMIN = f"{API}/admin"
REVIEW_ACTION = "support_access.knowledge_conflict_review"
SEED_CENTS = 2000
ALLOCATION_KEY = "regression-00088-legacy"


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    """Keep the shared throttle reset and registration's worker kick offline."""
    monkeypatch.setattr(rate_limit, "_redis_client", lambda: None)
    monkeypatch.setattr(dispatch_email_outbox, "delay", lambda: None)


@pytest.fixture
def accounts(register_org, db_session):
    operator, target = register_org(), register_org()
    db_session.add(PlatformAdmin(
        user_id=UUID(operator["user"]["id"]),
        organization_id=UUID(operator["organization"]["id"]),
    ))
    db_session.commit()
    return operator, target


def _post(client, path, headers, payload, expected_status=201):
    response = client.post(path, headers=headers, json=payload)
    assert response.status_code == expected_status, response.text
    return response.json()


def _assert_error(response, status, code, message):
    assert response.status_code == status, response.text
    assert response.json()["error"] == {"code": code, "message": message}


@pytest.fixture
def conflict(client, accounts):
    _, target = accounts
    headers = target["headers"]
    topic = _post(client, f"{API}/knowledge", headers, {
        "canonical_name": "Taranjabin", "object_type": "plant",
    })
    subject = _post(client, f"{API}/entities", headers, {
        "knowledge_object_id": topic["id"], "entity_type": "plant",
        "canonical_name": "Taranjabin",
    })
    claim = _post(client, f"{API}/claims", headers, {
        "knowledge_object_id": topic["id"], "subject_entity_id": subject["id"],
        "predicate": "has_taste", "object_value": "sweet",
    })
    evidence_ids = []
    for relation, summary in (
        ("supports", "Participants reported a sweet taste."),
        ("contradicts", "Participants reported no sweet taste."),
    ):
        source = _post(client, f"{API}/sources", headers, {
            "source_type": "scientific_paper", "title": f"Taste study ({relation})",
        })
        evidence = _post(client, f"{API}/evidence", headers, {
            "source_id": source["id"], "evidence_strength": "high", "summary": summary,
        })
        _post(client, f"{API}/claim-evidence", headers, {
            "claim_id": claim["id"], "evidence_id": evidence["id"], "relation": relation,
        })
        evidence_ids.append(evidence["id"])
    for evidence_id in evidence_ids:
        _post(client, f"{API}/evidence/{evidence_id}/review", headers, {"status": "verified"}, 200)
    response = client.get(f"{API}/evidence-conflicts", headers=headers, params={"claim_id": claim["id"]})
    assert response.status_code == 200, response.text
    seeded, = response.json()["items"]
    assert seeded["knowledge_object_id"] == topic["id"]
    assert seeded["status"] == "unreviewed"
    return seeded


def _review_url(target, topic_id, conflict_id):
    return f"{ADMIN}/support/users/{target['user']['id']}/knowledge/{topic_id}/conflicts/{conflict_id}/review"


def _support_reviews(db, target):
    return db.scalars(select(AuditLog).where(
        AuditLog.organization_id == UUID(target["organization"]["id"]),
        AuditLog.resource_id == UUID(target["user"]["id"]),
        AuditLog.action == REVIEW_ACTION,
    )).all()


def test_conflict_review_requires_the_matching_knowledge_object(client, db_session, accounts, conflict):
    operator, target = accounts
    other_topic = _post(client, f"{API}/knowledge", target["headers"], {
        "canonical_name": "A different plant", "object_type": "plant",
    })
    response = client.post(
        _review_url(target, other_topic["id"], conflict["id"]),
        headers=operator["headers"], json={"status": "under_review"},
    )
    _assert_error(response, 404, "NOT_FOUND", "Conflict not found.")
    db_session.expire_all()
    row = db_session.get(EvidenceConflict, UUID(conflict["id"]))
    assert row.knowledge_object_id == UUID(conflict["knowledge_object_id"])
    assert row.status == "unreviewed"
    assert row.reviewed_by_user_id is None
    assert row.reviewed_at is None
    assert _support_reviews(db_session, target) == []


def test_platform_conflict_review_persists_resolution_and_support_audit(client, db_session, accounts, conflict):
    operator, target = accounts
    actor_id = UUID(operator["user"]["id"])
    conflict_id = UUID(conflict["id"])
    note = "The studies use different definitions of sweet taste."
    reviewed = _post(
        client, _review_url(target, conflict["knowledge_object_id"], conflict["id"]),
        operator["headers"], {"status": "resolved", "note": f"  {note}  "}, 200,
    )
    for field in ("id", "claim_id", "knowledge_object_id", "supporting_evidence_id", "contradicting_evidence_id"):
        assert reviewed[field] == conflict[field]
    assert reviewed["status"] == "resolved"
    assert reviewed["resolution_note"] == note
    assert reviewed["reviewed_at"]

    db_session.expire_all()
    row = db_session.get(EvidenceConflict, conflict_id)
    assert row.status == "resolved"
    assert row.resolution_note == note
    assert row.reviewed_by_user_id == actor_id
    assert row.reviewed_at is not None
    gap = db_session.scalars(select(KnowledgeGap).where(
        KnowledgeGap.source_evidence_conflict_id == conflict_id,
    )).one()
    assert gap.status.value == "resolved"
    assert gap.owner_user_id == UUID(target["user"]["id"])
    audit, = _support_reviews(db_session, target)
    assert audit.user_id == actor_id
    assert audit.resource_type == "support_access"
    assert audit.new_value == {
        "subject_user_id": target["user"]["id"], "scope": "knowledge_conflict_review",
        "target_resource_type": "evidence_conflict", "target_resource_id": conflict["id"],
        "status": "resolved",
    }


@pytest.fixture
def legacy_allocation(db_session, accounts, request):
    operator, target = accounts
    org_id = UUID(target["organization"]["id"])
    user_id = UUID(target["user"]["id"])
    destination = billing_service.wallet(db_session, org_id, user_id)
    currency = destination.currency
    if getattr(request, "param", None) == "currency":
        currency = "EUR" if currency == "USD" else "USD"
    source = Wallet(organization_id=org_id, owner_user_id=None, currency=currency)
    db_session.add(source)
    db_session.flush()
    billing_service._entry(db_session, source, "credit_granted", SEED_CENTS, f"seed-{uuid4()}")
    db_session.commit()
    payload = {
        "user_id": str(user_id), "amount_cents": SEED_CENTS,
        "idempotency_key": ALLOCATION_KEY, "note": "Owner confirmed allocation",
    }
    return operator["headers"], f"{ADMIN}/billing/legacy-wallets/{source.id}/allocations", payload, source, destination


def _allocation_entries(db, source):
    return db.scalars(select(WalletLedgerEntry).where(
        WalletLedgerEntry.organization_id == source.organization_id,
        WalletLedgerEntry.reference == f"legacy-wallet-allocation:{ALLOCATION_KEY}",
    )).all()


def test_allocate_full_legacy_balance_and_replay_without_duplicate_entries(client, db_session, legacy_allocation):
    headers, url, payload, source, destination = legacy_allocation
    original_destination = billing_service.balances(db_session, destination)["available_cents"]
    moved = _post(client, url, headers, payload, 200)
    assert moved == {
        "status": "completed", "idempotent_replay": False, "source_wallet_id": str(source.id),
        "wallet_id": str(destination.id), "user_id": payload["user_id"],
        "amount_cents": SEED_CENTS, "currency": destination.currency,
    }
    replay = _post(client, url, headers, payload, 200)
    assert replay == {**moved, "idempotent_replay": True}
    response = client.post(url, headers=headers, json={**payload, "amount_cents": SEED_CENTS - 1})
    _assert_error(response, 409, "CONFLICT", "This allocation key was already used with different details.")
    entries = _allocation_entries(db_session, source)
    assert len(entries) == 2
    assert {(entry.wallet_id, entry.entry_type, entry.amount_cents) for entry in entries} == {
        (source.id, "manual_adjustment", -SEED_CENTS),
        (destination.id, "manual_adjustment", SEED_CENTS),
    }
    assert billing_service.balances(db_session, source)["available_cents"] == 0
    assert billing_service.balances(db_session, destination)["available_cents"] == original_destination + SEED_CENTS


@pytest.mark.parametrize(
    "legacy_allocation, changes, status, code, message",
    [
        pytest.param("currency", {}, 409, "CONFLICT", "Legacy and personal wallet currencies must match.", id="currency"),
        pytest.param("insufficient", {"amount_cents": SEED_CENTS + 1}, 402, "HTTP_ERROR",
                     "Insufficient unallocated legacy balance.", id="insufficient"),
        pytest.param("short_after_trim", {"note": "  short  "}, 422, "VALIDATION_ERROR",
                     "Add a reason for this balance allocation.", id="short_after_trim"),
    ],
    indirect=["legacy_allocation"],
)
def test_rejected_legacy_allocations_leave_balances_intact(
    client, db_session, legacy_allocation, changes, status, code, message,
):
    headers, url, payload, source, destination = legacy_allocation
    before_source = billing_service.balances(db_session, source)
    before_destination = billing_service.balances(db_session, destination)
    response = client.post(url, headers=headers, json={**payload, **changes})
    _assert_error(response, status, code, message)
    assert _allocation_entries(db_session, source) == []
    assert billing_service.balances(db_session, source) == before_source
    assert billing_service.balances(db_session, destination) == before_destination
