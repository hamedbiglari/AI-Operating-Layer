"""Email-only, one-use password recovery with short expiry and session revocation."""
import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.auth_session import AuthSession
from app.models.enums import UserStatus
from app.models.login_code import LoginCode
from app.models.password_reset import PasswordResetRequest
from app.models.user import User
from app.security.passwords import hash_password
from app.services import email_delivery
from app.services.audit import record_audit_log

TTL = timedelta(minutes=30)
MAX_PER_HOUR = 3
logger = logging.getLogger(__name__)


def _url() -> str | None:
    raw = (settings.PASSWORD_RESET_PUBLIC_URL or "").strip()
    try:
        parsed = urlsplit(raw)
        local = settings.APP_ENV.lower() in ("development", "test") and parsed.hostname in ("localhost", "127.0.0.1")
    except ValueError:
        return None
    if (parsed.scheme != "https" and not (local and parsed.scheme == "http")) or not parsed.netloc:
        return None
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return None
    if not parsed.path.rstrip("/").endswith("/api/v1/auth/password-reset"):
        return None
    return raw


def available() -> bool:
    return bool(_url() and email_delivery.is_configured())


def _hash(token: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), ("password-reset:" + token).encode(), hashlib.sha256).hexdigest()


def issue(db: Session, user: User, *, admin: User | None = None) -> str:
    """Returns sent, rate_limited, unavailable or inactive; never returns the secret."""
    public_url = _url()
    if not public_url or not email_delivery.is_configured():
        return "unavailable"
    target = db.scalar(select(User).where(User.id == user.id).with_for_update())
    if target is None or target.status != UserStatus.ACTIVE or target.deleted_at is not None:
        return "inactive"
    now = datetime.now(timezone.utc)
    recent = db.scalar(select(func.count()).select_from(PasswordResetRequest).where(
        PasswordResetRequest.user_id == target.id, PasswordResetRequest.created_at >= now - timedelta(hours=1))) or 0
    if recent >= MAX_PER_HOUR:
        return "rate_limited"
    token = secrets.token_urlsafe(32)
    db.execute(update(PasswordResetRequest).where(PasswordResetRequest.user_id == target.id,
                                                   PasswordResetRequest.consumed_at.is_(None))
               .values(consumed_at=now))
    request = PasswordResetRequest(organization_id=target.organization_id, user_id=target.id,
                                   issued_by_admin_user_id=admin.id if admin else None,
                                   token_hash=_hash(token), expires_at=now + TTL)
    db.add(request)
    db.flush()
    try:
        email_delivery.send(
            to=target.email, subject=f"{settings.APP_NAME} password recovery",
            body=("A password recovery request was made for your account.\n\n"
                  "Open this link to set a new password within 30 minutes:\n"
                  f"{public_url}#token={token}\n\n"
                  "If you did not request this, ignore this message. Your password has not changed."),
        )
    except (email_delivery.DeliveryFailed, email_delivery.DeliveryNotConfigured):
        db.rollback()
        return "unavailable"
    record_audit_log(db, organization_id=target.organization_id, user_id=admin.id if admin else None,
                     action="auth.password_recovery_requested", resource_type="user", resource_id=target.id,
                     new_value={"initiator": "platform_admin" if admin else "email_request"})
    db.commit()
    return "sent"


def confirm(db: Session, *, token: str, new_password: str) -> bool:
    """Consume the secret once and make every earlier access and refresh token unusable."""
    if len(token) < 40 or len(token) > 80:
        return False
    candidate = db.scalar(select(PasswordResetRequest).where(PasswordResetRequest.token_hash == _hash(token)))
    if candidate is None:
        return False
    user = db.scalar(select(User).where(User.id == candidate.user_id).with_for_update())
    row = db.scalar(select(PasswordResetRequest).where(PasswordResetRequest.id == candidate.id).with_for_update().execution_options(populate_existing=True))
    now = datetime.now(timezone.utc)
    if (user is None or row is None or row.consumed_at is not None or row.expires_at <= now or
            user.status != UserStatus.ACTIVE or user.deleted_at is not None or
            row.organization_id != user.organization_id):
        return False
    user.password_hash = hash_password(new_password)
    user.auth_version += 1
    db.execute(update(PasswordResetRequest).where(PasswordResetRequest.user_id == user.id,
                                                   PasswordResetRequest.consumed_at.is_(None))
               .values(consumed_at=now))
    db.execute(update(AuthSession).where(AuthSession.user_id == user.id,
                                         AuthSession.organization_id == user.organization_id,
                                         AuthSession.revoked_at.is_(None)).values(
        revoked_at=now, revoked_reason="password_reset", previous_token_hash=None, previous_until=None))
    db.execute(update(LoginCode).where(LoginCode.user_id == user.id, LoginCode.consumed_at.is_(None))
               .values(consumed_at=now))
    record_audit_log(db, organization_id=user.organization_id, user_id=user.id,
                     action="auth.password_recovered", resource_type="user", resource_id=user.id)
    db.commit()
    try:
        email_delivery.send(to=user.email, subject=f"{settings.APP_NAME} password changed",
                            body=("The password for your account was changed. All earlier sessions were signed out.\n"
                                  "If this was not you, contact support through the website immediately."))
    except (email_delivery.DeliveryFailed, email_delivery.DeliveryNotConfigured):
        # The password and session revocation have already committed; notification failure cannot undo them.
        logger.warning("Password recovery notification could not be delivered for user_id=%s", user.id)
    return True
