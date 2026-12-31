"""Regression tests for public newsletter subscription behavior (ADR-118)."""
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import select

import app.api.v1.website as website_module
from app.models.website import NewsletterSubscriber


W = "/api/v1/public/website"


def _slug(org):
    return org["organization"]["slug"]


def test_public_subscribe_rate_limited_returns_429_and_retry_after(
    client, register_org, monkeypatch
) -> None:
    org = register_org()
    slug = _slug(org)
    captured = {}

    def deny_rate_limit(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(allowed=False, retry_after=37)

    monkeypatch.setattr(website_module, "check_rate_limit", deny_rate_limit)

    response = client.post(
        f"{W}/{slug}/subscribe",
        json={
            "email": "reader@example.com",
            "consent": True,
            "consent_text": "I agree to receive the monthly newsletter.",
            "source": "/",
        },
    )

    assert response.status_code == 429
    payload = response.json()
    assert payload["error"] == {
        "code": "RATE_LIMITED",
        "message": "Too many requests.",
    }
    assert payload["request_id"]
    assert response.headers["retry-after"] == "37"
    assert captured["limit"] == 10
    assert captured["window_seconds"] == 3600
    assert captured["installation_id"].startswith(f"subscribe:{slug}:")


def test_public_subscribe_resubscribes_an_unsubscribed_address(
    client, register_org, db_session
) -> None:
    org = register_org()
    slug = _slug(org)
    organization_id = org["organization"]["id"]
    email = "reader@example.com"
    old_consent = "I previously agreed to receive the newsletter."
    new_consent = "I explicitly agree to receive the newsletter again."
    old_time = datetime(2025, 1, 1, tzinfo=timezone.utc)

    subscriber = NewsletterSubscriber(
        organization_id=organization_id,
        email=email,
        lang="en",
        status="unsubscribed",
        source="/newsletter",
        consent_text=old_consent,
        consented_at=old_time,
        unsubscribed_at=old_time,
        unsubscribe_token="existing-unsubscribe-token",
    )
    db_session.add(subscriber)
    db_session.commit()

    response = client.post(
        f"{W}/{slug}/subscribe",
        json={
            "email": "Reader@Example.com",
            "consent": True,
            "consent_text": new_consent,
            "source": "/",
        },
    )

    assert response.status_code == 202
    assert response.json() == {
        "status": "accepted",
        "message": "If the address is valid, it is on the list.",
    }

    db_session.expire_all()
    refreshed = db_session.execute(
        select(NewsletterSubscriber).where(
            NewsletterSubscriber.organization_id == organization_id,
            NewsletterSubscriber.email == email,
        )
    ).scalar_one()

    assert refreshed.status == "subscribed"
    assert refreshed.unsubscribed_at is None
    assert refreshed.consent_text == new_consent
    assert refreshed.consented_at is not None
    assert refreshed.consented_at > old_time
