"""Settings persistence (REQ-SET-001): UI -> API -> DB -> reload."""
from fastapi.testclient import TestClient
from sqlalchemy import select

P = "/api/v1/users/me/preferences"


def test_defaults_are_honestly_unpersisted(client: TestClient, register_org) -> None:
    org = register_org()
    r = client.get(P, headers=org["headers"]).json()
    assert r["persisted"] is False and r["language"] == "en" and r["theme"] == "system"
    assert r["online_search_enabled"] is False


def test_preferences_persist_and_merge(client: TestClient, register_org) -> None:
    org = register_org()
    r = client.put(P, headers=org["headers"], json={"language": "fa", "theme": "dark",
                                                      "online_search_enabled": True}).json()
    assert r["persisted"] and r["language"] == "fa" and r["theme"] == "dark"
    assert r["online_search_enabled"] is True
    client.put(P, headers=org["headers"], json={"notifications": {"weekly_summary": False}})
    again = client.get(P, headers=org["headers"]).json()
    assert again["language"] == "fa" and again["theme"] == "dark"            # untouched fields kept
    assert again["online_search_enabled"] is True
    assert again["notifications"]["weekly_summary"] is False and again["notifications"]["security_alerts"] is True


def test_invalid_values_are_rejected(client: TestClient, register_org) -> None:
    org = register_org()
    assert client.put(P, headers=org["headers"], json={"language": "de"}).status_code == 422
    assert client.put(P, headers=org["headers"], json={"theme": "neon"}).status_code == 422
    assert client.put(P, headers=org["headers"], json={"notifications": {"marketing_spam": True}}).status_code == 422


def test_preferences_are_per_user_and_per_tenant(client: TestClient, register_org) -> None:
    a, b = register_org(), register_org()
    client.put(P, headers=a["headers"], json={"theme": "dark"})
    assert client.get(P, headers=b["headers"]).json()["theme"] == "system"


def test_preferences_require_authentication(client: TestClient) -> None:
    assert client.get(P).status_code == 401


def test_reset_sends_the_defaults(client: TestClient, register_org) -> None:
    """V5-settings-reset-backend: PUT with the defaults resets every stored preference; partial updates still merge."""
    org = register_org()
    h = org["headers"]
    client.put(P, headers=h, json={"language": "fa", "theme": "dark", "font": "Vazirmatn",
                                  "notifications": {"weekly_summary": False, "security_alerts": False},
                                  "usage_alert_threshold": 95, "online_search_enabled": True})
    r = client.put(P, headers=h, json={"language": "en", "theme": "system", "font": None,
                                       "notifications": {}, "usage_alert_threshold": 80,
                                       "online_search_enabled": False})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["language"] == "en" and body["theme"] == "system" and body["font"] is None
    assert body["usage_alert_threshold"] == 80
    assert body["online_search_enabled"] is False
    assert all(body["notifications"].values())                 # every notification back to its default (on)
    again = client.get(P, headers=h).json()
    assert again["font"] is None and all(again["notifications"].values())
    # A later single toggle merges into the defaults and keeps the rest.
    client.put(P, headers=h, json={"notifications": {"weekly_summary": False}})
    n = client.get(P, headers=h).json()["notifications"]
    assert n["weekly_summary"] is False and n["security_alerts"] is True
    # Omitting font leaves it alone; only an explicit null clears it.
    client.put(P, headers=h, json={"font": "Vazirmatn"})
    client.put(P, headers=h, json={"theme": "dark"})
    assert client.get(P, headers=h).json()["font"] == "Vazirmatn"


def test_profile_and_support_access_grants_are_scoped_expiring_and_auditable(
    client, db_session, register_org,
):
    from datetime import datetime, timedelta, timezone
    from uuid import UUID

    from app.models.support_access_grant import SupportAccessGrant

    owner = register_org()
    headers = owner["headers"]
    access_path = "/api/v1/users/me/support-access"
    initial = client.get(access_path, headers=headers)
    assert initial.status_code == 200 and initial.json()["active"] is False
    assert initial.json()["raw_sources_or_knowledge_content_allowed"] is False

    invalid_duration = client.put(access_path, headers=headers, json={"enabled": True, "duration_hours": 5})
    assert invalid_duration.status_code == 422
    granted = client.put(access_path, headers=headers, json={"enabled": True, "duration_hours": 3})
    assert granted.status_code == 200 and granted.json()["active"] is True
    assert granted.json()["scopes"] == ["account_profile", "library_structure"]
    assert granted.json()["raw_sources_or_knowledge_content_allowed"] is False

    row = db_session.scalar(select(SupportAccessGrant).where(
        SupportAccessGrant.user_id == UUID(owner["user"]["id"]),
    ))
    assert row is not None
    row.last_accessed_at = datetime.now(timezone.utc)
    row.revoked_at = datetime.now(timezone.utc)
    row.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db_session.flush()
    renewed = client.put(access_path, headers=headers, json={"enabled": True, "duration_hours": 1})
    assert renewed.status_code == 200 and renewed.json()["active"] is True
    db_session.refresh(row)
    assert row.revoked_at is None and row.last_accessed_at is None

    revoked = client.put(access_path, headers=headers, json={"enabled": False})
    assert revoked.status_code == 200 and revoked.json()["active"] is False
    assert revoked.json()["revoked_at"] is not None and revoked.json()["scopes"] == []
    expired = datetime.now(timezone.utc) - timedelta(minutes=1)
    row.revoked_at = None
    row.expires_at = expired
    db_session.flush()
    assert client.get(access_path, headers=headers).json()["active"] is False

    profile_path = "/api/v1/users/me/profile"
    blank = client.put(profile_path, headers=headers, json={})
    assert blank.status_code == 422
    blank_name = client.put(profile_path, headers=headers, json={"name": "   "})
    assert blank_name.status_code == 422
    unsafe_site = client.put(profile_path, headers=headers, json={"website": "javascript:alert(1)"})
    assert unsafe_site.status_code == 422

    updated = client.put(profile_path, headers=headers, json={
        "name": "  Hamed Owner  ", "job_title": "Researcher", "country": "  IR  ",
        "website": "https://example.org/profile",
    })
    assert updated.status_code == 200 and updated.json()["complete"] is True
    assert updated.json()["name"] == "Hamed Owner" and updated.json()["country"] == "IR"
    assert updated.json()["completed_at"] is not None
    cleared = client.put(profile_path, headers=headers, json={"country": "   "})
    assert cleared.status_code == 200 and cleared.json()["complete"] is False
    assert cleared.json()["country"] is None and cleared.json()["completed_at"] is None
