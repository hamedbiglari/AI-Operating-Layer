"""Database-backed regression tests for the support channel admin outbox."""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.models.platform_admin import PlatformAdmin
from app.models.support_channel import SupportChannelLink, SupportChannelOutbox
from app.models.support_ticket import SupportTicket, SupportTicketMessage


OUTBOX_URL = "/api/v1/admin/support/channels/outbox"


@pytest.fixture
def outbox_cases(db_session, register_org):
    owner = register_org()
    platform = register_org()
    db_session.add(PlatformAdmin(
        user_id=UUID(platform["user"]["id"]),
        organization_id=UUID(platform["organization"]["id"]),
    ))

    user_id = UUID(owner["user"]["id"])
    organization_id = UUID(owner["organization"]["id"])
    created_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    chat_id = str(uuid4().int)
    link = SupportChannelLink(
        organization_id=organization_id,
        user_id=user_id,
        channel="telegram",
        external_chat_id=chat_id,
        external_user_id=chat_id,
        display_name="Customer",
        linked_at=created_at,
    )
    ticket = SupportTicket(
        organization_id=organization_id,
        user_id=user_id,
        subject="Outbox inspection",
        category="technical",
        priority="normal",
        status="waiting_on_admin",
        language="en",
        last_message_at=created_at,
    )
    db_session.add_all([link, ticket])
    db_session.flush()

    expected_items = []
    for seconds, status, attempts, last_error in (
        (2, "sent", 1, None),
        (1, "failed", 3, "Delivery timed out"),
        (0, "failed", 2, "Provider unavailable"),
    ):
        message = SupportTicketMessage(
            organization_id=organization_id,
            ticket_id=ticket.id,
            author_kind="platform_admin",
            source="dashboard",
            body=f"Support reply {seconds}",
        )
        db_session.add(message)
        db_session.flush()
        queued_at = created_at + timedelta(seconds=seconds)
        sent_at = queued_at + timedelta(seconds=5) if status == "sent" else None
        row = SupportChannelOutbox(
            organization_id=organization_id,
            message_id=message.id,
            link_id=link.id,
            provider="telegram",
            status=status,
            attempts=attempts,
            last_error=last_error,
            created_at=queued_at,
            sent_at=sent_at,
        )
        db_session.add(row)
        db_session.flush()
        expected_items.append({
            "id": str(row.id),
            "provider": "telegram",
            "status": status,
            "attempts": attempts,
            "last_error": last_error,
            "created_at": queued_at.isoformat(),
            "sent_at": sent_at.isoformat() if sent_at else None,
        })

    return platform["headers"], expected_items


@pytest.mark.parametrize(
    ("params", "expected_indexes"),
    [
        ({"limit": 2}, (0, 1)),
        ({"status": "", "limit": 2}, (0, 1)),
        ({"status": "failed", "limit": 1}, (1,)),
        ({"status": "failed", "limit": 2}, (1, 2)),
        ({"status": "pending"}, ()),
    ],
    ids=["omitted-status", "empty-status", "filtered-limit", "filtered-order", "no-matches"],
)
def test_admin_outbox_lists_expected_deliveries(client, outbox_cases, params, expected_indexes):
    headers, expected_items = outbox_cases

    response = client.get(OUTBOX_URL, headers=headers, params=params)

    assert response.status_code == 200, response.text
    assert response.json() == {"items": [expected_items[index] for index in expected_indexes]}


def test_admin_outbox_rejects_unsupported_delivery_status(client, outbox_cases):
    headers, _ = outbox_cases

    response = client.get(OUTBOX_URL, headers=headers, params={"status": "delivered"})

    assert response.status_code == 422, response.text
    assert response.json()["error"] == {
        "code": "VALIDATION_ERROR",
        "message": "Unsupported delivery status.",
    }
