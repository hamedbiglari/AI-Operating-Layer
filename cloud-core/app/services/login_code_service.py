"""Email one-time login code (see app/models/login_code.py), as changed by SEC-login-code-lockout (option B):

- every request creates its own six-digit code, bound to a challenge only the requester receives;
  resend can cancel the supplied challenge for the same account;
- a code is accepted only with its own challenge; wrong guesses count against that one code, and
  LOGIN_CODE_MAX_FAILURES of them cancel it; nothing ever locks the account;
- at most LOGIN_CODE_MAX_PER_HOUR codes are sent per address per rolling hour (no email above it);
- a sign-in cancels the user's other live codes.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.enums import UserStatus
from app.models.login_code import LoginCode, LoginCodeThrottle
from app.models.user import User
from app.services import email_delivery
from app.services.audit import record_audit_log

CODE_DIGITS = 6
CODE_PATTERN = rf"^[0-9]{{{CODE_DIGITS}}}$"
_WINDOW = timedelta(hours=1)
logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(code: str, user_id: uuid.UUID, challenge: uuid.UUID) -> str:
    key = settings.SECRET_KEY.encode()
    return hmac.new(key, f"login-code-v2:{user_id}:{challenge}:{code}".encode(), hashlib.sha256).hexdigest()


@dataclass
class Outcome:
    kind: str                     # accepted | delivery_unavailable | ok | invalid
    challenge: str | None = None
    user: User | None = None


def _serialize(db: Session, user: User) -> None:
    """Lock the same account row before issuing, replacing or consuming any of its codes."""
    db.execute(insert(LoginCodeThrottle).values(user_id=user.id, organization_id=user.organization_id)
               .on_conflict_do_nothing(index_elements=[LoginCodeThrottle.user_id]))
    db.execute(select(LoginCodeThrottle.user_id).where(LoginCodeThrottle.user_id == user.id)
               .with_for_update()).scalar_one()


def _user(db: Session, email: str) -> User | None:
    user = db.execute(select(User).where(func.lower(User.email) == email.strip().lower())).scalar_one_or_none()
    # A deleted user (V5-admin-trash) is treated like an unknown address: no code, the same answer.
    return user if user is not None and user.status == UserStatus.ACTIVE and user.deleted_at is None else None


def _deliver_code(email: str, code: str) -> None:
    try:
        email_delivery.send(to=email, subject=f"{settings.APP_NAME} sign-in code",
                            body=f"Your sign-in code is {code}. It expires in "
                                 f"{settings.LOGIN_CODE_TTL_SECONDS // 60} minutes.")
    except (email_delivery.DeliveryFailed, email_delivery.DeliveryNotConfigured) as exc:
        logger.warning("Sign-in email delivery could not be confirmed (%s)", type(exc).__name__)


def request_code(db: Session, *, email: str, enqueue: Callable[[Callable[[str, str], None], str, str], None],
                 replace_challenge: uuid.UUID | None = None) -> Outcome:
    # Checked before the account lookup so the answer never depends on
    # whether the address exists.
    if not email_delivery.is_configured():
        return Outcome("delivery_unavailable")
    challenge = uuid.uuid4()
    accepted = Outcome("accepted", challenge=str(challenge))
    user = _user(db, email)
    if user is None:
        return accepted
    _serialize(db, user)
    now = _now()
    recent = db.scalar(select(func.count()).select_from(LoginCode).where(
        LoginCode.user_id == user.id, LoginCode.created_at > now - _WINDOW,
    ))
    if recent >= settings.LOGIN_CODE_MAX_PER_HOUR:
        db.commit()
        return accepted
    if replace_challenge is not None:
        db.execute(update(LoginCode).where(
            LoginCode.id == replace_challenge, LoginCode.user_id == user.id, LoginCode.consumed_at.is_(None),
        ).values(consumed_at=now))
    code = f"{secrets.randbelow(10 ** CODE_DIGITS):0{CODE_DIGITS}d}"
    row = LoginCode(id=challenge, user_id=user.id, organization_id=user.organization_id,
                    code_hash=_hash(code, user.id, challenge),
                    expires_at=now + timedelta(seconds=settings.LOGIN_CODE_TTL_SECONDS))
    db.add(row)
    recipient = user.email
    db.commit()
    # SMTP runs after the public response. Delivery latency or failure must not change that response.
    enqueue(_deliver_code, recipient, code)
    return accepted


def verify_code(db: Session, *, email: str, challenge: str, code: str) -> Outcome:
    user = _user(db, email)
    if user is None:
        return Outcome("invalid")
    try:
        code_id = uuid.UUID(challenge)
    except (ValueError, TypeError, AttributeError):
        return Outcome("invalid")
    _serialize(db, user)
    now = _now()
    row = db.execute(select(LoginCode).where(
        LoginCode.id == code_id, LoginCode.user_id == user.id, LoginCode.consumed_at.is_(None),
        LoginCode.expires_at > now,
    ).with_for_update()).scalar_one_or_none()
    if row is None:
        return Outcome("invalid")   # unknown, used, cancelled or expired challenge: a guess changes nothing
    if (len(code) == CODE_DIGITS and code.isascii() and code.isdigit()
            and hmac.compare_digest(row.code_hash, _hash(code, user.id, code_id))):
        db.execute(update(LoginCode).where(LoginCode.user_id == user.id, LoginCode.consumed_at.is_(None))
                   .values(consumed_at=now))      # this code, and the user's other live codes with it
        record_audit_log(db, organization_id=user.organization_id, user_id=user.id, action="auth.login_code",
                         resource_type="user", resource_id=user.id)
        db.commit()
        return Outcome("ok", user=user)
    row.failed_attempts += 1
    if row.failed_attempts >= settings.LOGIN_CODE_MAX_FAILURES:
        row.consumed_at = now                     # too many wrong guesses cancel this code, not the account
    db.commit()
    return Outcome("invalid")
