"""Database-backed regression tests for the support-channel DELETE endpoint."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.models.support_channel import SupportChannelLink
from app.models.user import User


def _add_link(db_session, account, channel):
    user = db_session.get(User, UUID(account["user"]["id"]))
    assert user is not None
    link = SupportChannelLink(
        organization_id=user.organization_id,
        user_id=user.id,
        channel=channel,
        external_chat_id=uuid4().hex,
        linked_at=datetime.now(timezone.utc),
    )
    db_session.add(link)
    db_session.flush()
    return link


@pytest.mark.parametrize(
    ("channel", "other_channel"),
    [("telegram", "whatsapp"), ("whatsapp", "telegram")],
)
def test_unlink_revokes_only_the_authenticated_users_selected_channel(
    client, db_session, register_org, channel, other_channel
):
    owner = register_org()
    other_owner = register_org()
    selected_link = _add_link(db_session, owner, channel)
    other_channel_link = _add_link(db_session, owner, other_channel)
    other_owner_link = _add_link(db_session, other_owner, channel)
    path = f"/api/v1/support/channels/{channel}"

    response = client.delete(path, headers=owner["headers"])

    assert response.status_code == 204, response.text
    assert response.content == b""
    db_session.refresh(selected_link)
    db_session.refresh(other_channel_link)
    db_session.refresh(other_owner_link)
    revoked_at = selected_link.revoked_at
    assert revoked_at is not None
    assert other_channel_link.revoked_at is None
    assert other_owner_link.revoked_at is None

    repeated = client.delete(path, headers=owner["headers"])

    assert repeated.status_code == 204, repeated.text
    assert repeated.content == b""
    db_session.refresh(selected_link)
    assert selected_link.revoked_at == revoked_at


def test_unlink_rejects_an_unsupported_channel(client, db_session, register_org):
    owner = register_org()
    active_link = _add_link(db_session, owner, "telegram")

    response = client.delete("/api/v1/support/channels/sms", headers=owner["headers"])

    assert response.status_code == 404, response.text
    db_session.refresh(active_link)
    assert active_link.revoked_at is None
