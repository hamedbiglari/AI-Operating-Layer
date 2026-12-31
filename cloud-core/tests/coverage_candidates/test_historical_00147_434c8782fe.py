"""Database regressions for the website admin unsubscribe endpoint."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.models.enums import UserRole
from app.models.organization import Organization
from app.models.user import User
from app.models.website import NewsletterSubscriber
from app.security.tokens import create_access_token


@pytest.fixture(autouse=True)
def _reset_signin_throttles(monkeypatch):
    """Keep the shared throttle setup from contacting Redis in this module."""
    monkeypatch.setattr("app.security.rate_limit._redis_client", lambda: None)


@pytest.fixture
def make_owner(db_session):
    def make():
        suffix = uuid4().hex
        organization = Organization(name="Newsletter workspace", slug=f"newsletter-{suffix}")
        db_session.add(organization)
        db_session.flush()
        owner = User(
            organization_id=organization.id,
            email=f"owner-{suffix}@example.com",
            name="Newsletter owner",
            role=UserRole.OWNER,
        )
        db_session.add(owner)
        db_session.commit()
        token = create_access_token(
            user_id=str(owner.id),
            organization_id=str(organization.id),
            role=owner.role.value,
        )
        return organization.id, {"Authorization": f"Bearer {token}"}

    return make


@pytest.fixture
def make_subscriber(db_session):
    def make(organization_id):
        subscriber = NewsletterSubscriber(
            organization_id=organization_id,
            email="reader@example.com",
            lang="en",
            status="subscribed",
            source="/newsletter",
            consent_text="I agree to receive the newsletter.",
            consented_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
            unsubscribe_token=uuid4().hex,
        )
        db_session.add(subscriber)
        db_session.commit()
        return subscriber

    return make


def test_admin_unsubscribe_persists_status_and_preserves_first_timestamp(
    client, db_session, make_owner, make_subscriber
):
    organization_id, headers = make_owner()
    subscriber = make_subscriber(organization_id)
    url = f"/api/v1/website/subscribers/{subscriber.id}/unsubscribe"
    started_at = datetime.now(timezone.utc)

    response = client.post(url, headers=headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(subscriber.id)
    assert body["email"] == subscriber.email
    assert body["status"] == "unsubscribed"
    unsubscribed_at = datetime.fromisoformat(body["unsubscribed_at"].replace("Z", "+00:00"))
    assert started_at <= unsubscribed_at <= datetime.now(timezone.utc)
    db_session.refresh(subscriber)
    assert subscriber.status == "unsubscribed"
    assert subscriber.unsubscribed_at == unsubscribed_at
    assert subscriber.consented_at == datetime(2024, 1, 1, tzinfo=timezone.utc)

    retry = client.post(url, headers=headers)

    assert retry.status_code == 200, retry.text
    assert retry.json() == body
    db_session.refresh(subscriber)
    assert subscriber.status == "unsubscribed"
    assert subscriber.unsubscribed_at == unsubscribed_at


@pytest.mark.parametrize("foreign_subscriber", [False, True], ids=["missing", "other-tenant"])
def test_admin_unsubscribe_returns_404_for_inaccessible_subscriber(
    client, db_session, make_owner, make_subscriber, foreign_subscriber
):
    organization_id, headers = make_owner()
    if foreign_subscriber:
        organization_id, _ = make_owner()
    subscriber = make_subscriber(organization_id)
    target_id = subscriber.id if foreign_subscriber else uuid4()

    response = client.post(
        f"/api/v1/website/subscribers/{target_id}/unsubscribe", headers=headers
    )

    assert response.status_code == 404, response.text
    request_id = response.headers["X-Request-ID"]
    assert request_id
    assert response.json() == {
        "error": {"code": "NOT_FOUND", "message": "Subscriber not found."},
        "request_id": request_id,
    }
    db_session.refresh(subscriber)
    assert subscriber.status == "subscribed"
    assert subscriber.unsubscribed_at is None
