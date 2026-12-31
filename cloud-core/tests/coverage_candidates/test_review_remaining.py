"""Consolidated boundary regressions for remaining controller review points."""
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.device_intelligence import DeviceChallenge
from app.models.enums import OfferAvailability, SearchDataSource
from app.models.search_observation import SearchObservation
from app.models.user import User
from app.services import ai_memory_service, commerce_service, memory_center_service, visibility_service
from tests.test_device_intelligence import D, Installation
from tests.test_email_campaign_api import _grant, _outbox
from tests.test_phase12_visibility import _budget
from tests.test_query_groups import _import_one
from tests.test_recommendations import _offer, _product


def test_preissued_verification_challenge_is_rejected_after_revocation(client, db_session, register_org):
    org, other = register_org(), register_org()
    installation = Installation()
    installation.register(client, org["headers"])
    credential_id = installation.credential_id
    issued = client.post(f"{D}/challenges", headers=org["headers"], json={
        "purpose": "verify", "credential_id": credential_id,
    })
    assert issued.status_code == 201
    challenge = issued.json()
    admin_url = f"{D}/admin/credentials/{credential_id}"
    assert client.post(f"{admin_url}/revoke", headers=org["headers"]).status_code == 200
    verify = client.post(f"{D}/credentials/{credential_id}/verify", headers=org["headers"], json={
        "challenge_id": challenge["challenge_id"], "nonce": challenge["nonce"],
        "signature": installation.sign(challenge["signing_input"]),
    })
    assert verify.status_code == 409
    assert verify.json()["error"]["reason"] == "credential_revoked"
    revoked = client.get(f"{D}/admin/credentials", headers=org["headers"], params={"state": "revoked"})
    assert [row["id"] for row in revoked.json()["items"]] == [credential_id]
    assert client.get(f"{D}/admin/credentials", headers=org["headers"], params={"state": "active"}).json()["total"] == 0
    stored = db_session.get(DeviceChallenge, UUID(challenge["challenge_id"]))
    assert stored.consumed_at is not None
    detail = client.get(admin_url, headers=org["headers"])
    assert detail.status_code == 200
    assert "DEVICE_CREDENTIAL_REVOKED" in detail.json()["assessment"]["categories"]
    assert client.get(admin_url, headers=other["headers"]).status_code == 404


def test_active_memory_requires_successor_to_be_superseded(db_session, register_org):
    org = register_org()
    key = dict(organization_id=UUID(org["organization"]["id"]), job_key="review-state",
               kind="job_state", created_by="system")
    first = ai_memory_service.write(db_session, **key, content={"step": 1})
    with pytest.raises(ai_memory_service.InvalidMemoryTransition, match="only by writing its newer version"):
        ai_memory_service.transition(db_session, first, "superseded", actor="reviewer")
    db_session.refresh(first)
    assert first.status == "active"
    assert first.superseded_by_id is None
    second = ai_memory_service.write(db_session, **key, content={"step": 2})
    assert (first.status, first.superseded_by_id, second.version) == ("superseded", second.id, 2)


def test_visibility_budget_compatibility_alias_reserves_atomically(client, db_session, register_org):
    org = register_org()
    organization_id = UUID(org["organization"]["id"])
    assert float(_budget(client, org["headers"], 0.1)["period_limit"]) == pytest.approx(0.1)
    first = visibility_service.check_budget(db_session, organization_id=organization_id, estimated_cost=0.06)
    assert float(first.period_spent) == pytest.approx(0.06)
    db_session.commit()
    with pytest.raises(HTTPException) as result:
        visibility_service.check_budget(db_session, organization_id=organization_id, estimated_cost=0.05)
    assert result.value.status_code == 402
    assert float(visibility_service.check_budget(
        db_session, organization_id=organization_id, estimated_cost=0,
    ).period_spent) == pytest.approx(0.06)


def test_search_market_filter_is_scoped_before_pagination(client, db_session, register_org):
    org, other = register_org(), register_org()
    for account, market in ((org, "IR"), (org, "US"), (other, "IR")):
        query = _import_one(client, account["headers"], f"visibility query {market}")
        if account is org and market == "IR":
            expected_query = query["query_id"]
        db_session.add(SearchObservation(
            organization_id=UUID(account["organization"]["id"]), query_id=UUID(query["query_id"]),
            data_source=SearchDataSource.MANUAL_IMPORT, market=market,
            observed_date=date(2026, 12, 17), collected_at=datetime.now(timezone.utc), provider_name="manual",
        ))
    db_session.flush()
    reply = client.get("/api/v1/visibility/search/observations", headers=org["headers"],
                       params={"market": "IR", "limit": 1})
    assert reply.status_code == 200
    payload = reply.json()
    assert payload["total"] == 1
    assert [row["market"] for row in payload["items"]] == ["IR"]
    assert payload["items"][0]["query_id"] == expected_query


def test_missing_visibility_snapshot_returns_404(client, register_org):
    org = register_org()
    reply = client.get(f"/api/v1/visibility/snapshots/{uuid4()}/rates", headers=org["headers"])
    assert reply.status_code == 404
    assert reply.json()["error"]["message"] == "Snapshot not found"


def test_outbox_campaign_filter_is_independent_from_status(client, db_session, register_org):
    org, operator = register_org(), register_org()
    _grant(db_session, operator)
    user = db_session.get(User, UUID(org["user"]["id"]))
    failed, pending = _outbox(db_session, user), _outbox(db_session, user, status="pending")
    excluded = _outbox(db_session, user)
    failed.campaign_key = pending.campaign_key = "review_campaign"
    excluded.campaign_key = "other"
    db_session.flush()
    url = "/api/v1/admin/email/outbox"
    assert client.get(url, headers=org["headers"], params={"campaign_key": "review_campaign"}).status_code == 403
    reply = client.get(url, headers=operator["headers"], params={"campaign_key": "review_campaign"})
    assert reply.status_code == 200
    unfiltered = client.get(url, headers=operator["headers"])
    assert unfiltered.status_code == 200
    assert {str(failed.id), str(pending.id), str(excluded.id)} <= {
        row["id"] for row in unfiltered.json()["items"]
    }
    assert reply.json()["total"] == 2
    assert {row["id"]: row["status"] for row in reply.json()["items"]} == {
        str(failed.id): "failed", str(pending.id): "pending",
    }


def test_empty_admin_ticket_queue_does_not_audit_unread_tenants(client, db_session, register_org):
    owner, operator = register_org(), register_org()
    _grant(db_session, operator)
    url = "/api/v1/admin/support/tickets"
    assert client.get(url, headers=owner["headers"]).status_code == 403
    reply = client.get(url, headers=operator["headers"], params={"user_id": owner["user"]["id"], "limit": 1})
    assert reply.status_code == 200
    assert reply.json() == {"items": [], "total": 0, "limit": 1, "offset": 0}
    assert db_session.scalar(select(AuditLog.id).where(
        AuditLog.user_id == UUID(operator["user"]["id"]),
        AuditLog.action == "support_ticket.admin_queue_read",
    )) is None


def test_memory_export_rejects_unsupported_service_format(db_session, register_org):
    org = register_org()
    with pytest.raises(HTTPException, match="format must be one of") as result:
        memory_center_service.export(
            db_session, organization_id=UUID(org["organization"]["id"]),
            user_id=UUID(org["user"]["id"]), fmt="unsupported", scope={},
        )
    assert result.value.status_code == 422


def test_offer_listing_without_product_filter_keeps_tenant_and_availability(client, db_session, register_org):
    org, other = register_org(), register_org()
    first = _product(client, org["headers"], "review-first", publish=False)
    second = _product(client, org["headers"], "review-second", publish=False)
    external = _product(client, other["headers"], "review-foreign", publish=False)
    kept = _offer(client, org["headers"], first["id"], availability="out_of_stock")
    _offer(client, org["headers"], second["id"], availability="in_stock")
    _offer(client, other["headers"], external["id"], availability="out_of_stock")

    offers, total = commerce_service.list_offers(
        db_session, organization_id=UUID(org["organization"]["id"]), product_id=None,
        availability=OfferAvailability.OUT_OF_STOCK, limit=1, offset=0,
    )
    assert total == 1
    assert [str(offer.id) for offer in offers] == [kept["id"]]
