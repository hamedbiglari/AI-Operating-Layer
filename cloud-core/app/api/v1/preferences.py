"""GET/PUT /users/me/preferences — the signed-in user's own interface preferences (REQ-SET-001).
A user can only ever read or write their own row; there is no id in the path to tamper with."""
from typing import Literal
import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.user import User
from app.models.user_preferences import UserPreferences
from app.models.support_access_grant import SupportAccessGrant
from app.security.dependencies import get_current_user
from app.services.audit import record_audit_log

router = APIRouter(prefix="/users/me", tags=["preferences"])
NOTIFICATION_KEYS = ("processing_failures", "weekly_summary", "ai_budget_warnings", "security_alerts")


class PreferencesIn(BaseModel):
    language: Literal["en", "fa"] | None = None
    theme: Literal["light", "dark", "system"] | None = None
    font: str | None = Field(default=None, max_length=60)
    notifications: dict[str, bool] | None = None
    usage_alert_threshold: int | None = Field(default=None, ge=50, le=100)
    online_search_enabled: bool | None = None




class ProfileUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    job_title: str | None = Field(default=None, max_length=120)
    country: str | None = Field(default=None, max_length=100)
    website: str | None = Field(default=None, max_length=255)

    @classmethod
    def _normalize(cls, value: str | None) -> str | None:
        return (value.strip() or None) if value is not None else None

    @classmethod
    def _website(cls, value: str | None) -> str | None:
        value = cls._normalize(value)
        if value and not re.fullmatch(r"https?://[^\s/:@?#]+\.[^\s/:@?#]+(?::\d{1,5})?(?:[/?#]\S*)?", value, re.I):
            raise ValueError("Enter a website starting with https:// or http://.")
        return value

    model_config = {"extra": "forbid"}


class SupportAccessIn(BaseModel):
    enabled: bool
    duration_hours: int = Field(default=2, ge=1, le=4)

    model_config = {"extra": "forbid"}


def _out(p: UserPreferences | None) -> dict:
    if p is None:
        return {"language": "en", "theme": "system", "font": None,
                "notifications": {k: True for k in NOTIFICATION_KEYS}, "usage_alert_threshold": 80,
                "online_search_enabled": False,
                "persisted": False, "updated_at": None}
    return {"language": p.language, "theme": p.theme, "font": p.font,
            "notifications": {**{k: True for k in NOTIFICATION_KEYS}, **(p.notifications or {})},
            "usage_alert_threshold": p.usage_alert_threshold or 80,
            "online_search_enabled": bool(p.online_search_enabled),
            "persisted": True, "updated_at": p.updated_at}


def _row(db: Session, user: User) -> UserPreferences | None:
    return db.execute(select(UserPreferences).where(UserPreferences.organization_id == user.organization_id,
                                                    UserPreferences.user_id == user.id)).scalar_one_or_none()


@router.get("/preferences")
def get_preferences(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return _out(_row(db, user))


@router.put("/preferences")
def put_preferences(body: PreferencesIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    row = _row(db, user)
    if row is None:
        row = UserPreferences(organization_id=user.organization_id, user_id=user.id, language="en", theme="system",
                              usage_alert_threshold=80)
        db.add(row)
    data = body.model_dump(exclude_none=True)
    # A reset (V5-settings-reset-backend) sends the defaults: an explicit empty `notifications` clears the stored
    # overrides (every notification back to its default), an explicit `font: null` restores the system font.
    # Any other partial update still merges, so one toggle never wipes the others.
    if "font" in body.model_fields_set and body.font is None:
        row.font = None
    if data.get("notifications") == {}:
        row.notifications = {}
        del data["notifications"]
    if "notifications" in data:
        unknown = set(data["notifications"]) - set(NOTIFICATION_KEYS)
        if unknown:
            from fastapi import HTTPException
            raise HTTPException(422, f"Unknown notification keys: {', '.join(sorted(unknown))}")
        data["notifications"] = {**(row.notifications or {}), **data["notifications"]}
    for k, v in data.items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)
    return _out(row)


def _support_access_out(row: SupportAccessGrant | None) -> dict:
    now = datetime.now(timezone.utc)
    active = bool(row and row.revoked_at is None and row.expires_at > now)
    return {
        "active": active,
        "granted_at": row.granted_at if row else None,
        "expires_at": row.expires_at if row and active else None,
        "revoked_at": row.revoked_at if row else None,
        "scopes": ["account_profile", "library_structure"] if active else [],
        "raw_sources_or_knowledge_content_allowed": False,
    }


@router.get("/support-access")
def get_support_access(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    row = db.scalar(select(SupportAccessGrant).where(
        SupportAccessGrant.organization_id == user.organization_id,
        SupportAccessGrant.user_id == user.id,
    ))
    return _support_access_out(row)


@router.put("/support-access")
def put_support_access(body: SupportAccessIn, user: User = Depends(get_current_user),
                       db: Session = Depends(get_db)) -> dict:
    row = db.scalar(select(SupportAccessGrant).where(
        SupportAccessGrant.organization_id == user.organization_id,
        SupportAccessGrant.user_id == user.id,
    ).with_for_update())
    now = datetime.now(timezone.utc)
    if body.enabled:
        if row is None:
            row = SupportAccessGrant(
                organization_id=user.organization_id,
                user_id=user.id,
                granted_at=now,
                expires_at=now + timedelta(hours=body.duration_hours),
            )
            db.add(row)
        else:
            row.granted_at = now
            row.expires_at = now + timedelta(hours=body.duration_hours)
            row.revoked_at = None
            row.last_accessed_at = None
        action = "support_access.granted"
        value = {"expires_at": row.expires_at.isoformat(), "scopes": ["account_profile", "library_structure"]}
    else:
        if row is not None and row.revoked_at is None:
            row.revoked_at = now
        action = "support_access.revoked"
        value = {"scopes": []}

    if row is not None:
        record_audit_log(
            db, organization_id=user.organization_id, user_id=user.id,
            action=action, resource_type="support_access_grant", resource_id=row.id,
            new_value=value,
        )
    db.commit()
    if row is not None:
        db.refresh(row)
    return _support_access_out(row)


@router.get("/profile")
def get_profile(user: User = Depends(get_current_user)) -> dict:
    complete = bool(user.profile_job_title and user.profile_country)
    return {
        "name": user.name, "job_title": user.profile_job_title,
        "country": user.profile_country, "website": user.profile_website,
        "complete": complete, "completed_at": user.profile_completed_at,
    }


@router.put("/profile")
def update_profile(payload: ProfileUpdate, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)) -> dict:
    from datetime import datetime, timezone

    if not payload.model_fields_set:
        raise HTTPException(422, "At least one profile field is required.")
    data = payload.model_dump(exclude_unset=True)
    for name in ("name", "job_title", "country", "website"):
        if name in data and data[name] is not None:
            data[name] = data[name].strip() or None
    if "name" in data and not data["name"]:
        raise HTTPException(422, "Name cannot be blank.")
    if "name" in data:
        user.name = data["name"]
    if "job_title" in data:
        user.profile_job_title = data["job_title"]
    if "country" in data:
        user.profile_country = data["country"]
    if "website" in data:
        website = data["website"]
        if website and not re.fullmatch(r"https?://[^\s/:@?#]+\.[^\s/:@?#]+(?::\d{1,5})?(?:[/?#]\S*)?", website, re.I):
            raise HTTPException(422, "Enter a website starting with https:// or http://.")
        user.profile_website = website
    user.profile_completed_at = datetime.now(timezone.utc) if user.profile_job_title and user.profile_country else None
    record_audit_log(db, organization_id=user.organization_id, user_id=user.id,
        action="user.profile_updated", resource_type="user_profile", resource_id=user.id,
        new_value={"complete": user.profile_completed_at is not None})
    db.commit()
    db.refresh(user)
    return get_profile(user)
