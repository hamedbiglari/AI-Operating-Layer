"""Browser sessions — rotation, reuse detection and revocation (see app/models/auth_session.py)."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.auth_session import AuthSession
from app.models.enums import OrganizationStatus, UserStatus
from app.models.organization import Organization
from app.models.user import User
from app.services.audit import record_audit_log

# The cookie is "<session id>.<secret>". A dot cannot appear in either half, so one split is exact.
_SEPARATOR = "."

# How long the secret replaced by the most recent rotation stays acceptable. Two tabs of the same
# site refresh together and both send the cookie the browser had; that is ordinary, and logging the
# person out for it would be a bug, not security. Long enough for a concurrent call and a network
# retry, short enough that a replayed cookie is still caught.
_ROTATION_GRACE = timedelta(seconds=30)
_BROWSER_SESSION_LIFETIME = timedelta(hours=1)  # 60 minutes since the last explicit user activity
_BROWSER_REMEMBER_LIFETIME = timedelta(days=30)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(secret: str, session_id: uuid.UUID) -> str:
    """Keyed, and bound to the session it belongs to, so a secret lifted from one row cannot be
    replayed against another."""
    return hmac.new(settings.SECRET_KEY.encode(), f"{session_id}:{secret}".encode(), hashlib.sha256).hexdigest()


@dataclass
class Outcome:
    kind: str                       # ok | invalid | expired | revoked | reuse_detected | user_inactive | already_decided
    cookie: str | None = None
    user: User | None = None
    session: AuthSession | None = None


def _split(cookie: str) -> tuple[uuid.UUID, str] | None:
    raw = (cookie or "").strip()
    if raw.count(_SEPARATOR) != 1:
        return None
    head, secret = raw.split(_SEPARATOR)
    if not secret:
        return None
    try:
        return uuid.UUID(head), secret
    except ValueError:
        return None


def _issue(session: AuthSession, *, now: datetime | None = None) -> str:
    """Mint a new secret for this session and store only its hash. Returns the cookie value, which is
    the one and only moment the secret exists outside the browser. The secret being replaced is kept,
    briefly, so a second tab mid-refresh is not mistaken for an attacker."""
    if now is not None and session.token_hash:
        session.previous_token_hash = session.token_hash
        session.previous_until = now + _ROTATION_GRACE
    secret = secrets.token_urlsafe(32)
    session.token_hash = _hash(secret, session.id)
    return f"{session.id}{_SEPARATOR}{secret}"


def _trim(value: str | None, limit: int) -> str | None:
    value = (value or "").strip()
    return value[:limit] or None


def _matches_cookie(session: AuthSession, secret: str, now: datetime) -> bool:
    presented = _hash(secret, session.id)
    current = hmac.compare_digest(session.token_hash, presented)
    concurrent = (not current
                  and session.previous_token_hash is not None
                  and session.previous_until is not None
                  and session.previous_until > now
                  and hmac.compare_digest(session.previous_token_hash, presented))
    return current or concurrent


def _verified_session(db: Session, *, cookie: str | None, now: datetime, lock: bool = True) -> Outcome:
    """Validate the rotating cookie without returning any account or session identifier to the caller."""
    parsed = _split(cookie or "")
    if parsed is None:
        return Outcome("invalid")
    session_id, secret = parsed
    statement = select(AuthSession).where(AuthSession.id == session_id)
    if lock:
        statement = statement.with_for_update()
    session = db.execute(statement).scalar_one_or_none()
    if session is None:
        return Outcome("invalid")
    if session.revoked_at is not None:
        return Outcome("revoked")
    if session.expires_at <= now:
        _revoke(db, session, "expired", now=now)
        db.commit()
        return Outcome("expired")
    if not _matches_cookie(session, secret, now):
        # A secret from a completed rotation is indistinguishable from a replay. End the session.
        _revoke(db, session, "reuse_detected", now=now)
        record_audit_log(db, organization_id=session.organization_id, user_id=session.user_id,
                         action="auth.session_reuse_detected", resource_type="auth_session",
                         resource_id=session.id)
        db.commit()
        return Outcome("reuse_detected")
    return Outcome("ok", session=session)


def _active_user(db: Session, session: AuthSession, *, now: datetime) -> User | None:
    user = db.get(User, session.user_id)
    organization = db.get(Organization, session.organization_id) if user is not None else None
    if (user is None or user.status != UserStatus.ACTIVE or user.deleted_at is not None or organization is None
            or organization.status not in (OrganizationStatus.ACTIVE, OrganizationStatus.PENDING)):
        _revoke(db, session, "logout", now=now)
        db.commit()
        return None
    return user


def start(db: Session, *, user: User, user_agent: str | None = None, ip: str | None = None,
          session_kind: str = "native") -> Outcome:
    """Open a bounded browser or native session for a user who has just proved who they are."""
    if session_kind not in {"browser", "native"}:
        raise ValueError("session_kind must be 'browser' or 'native'")
    now = _now()
    session = AuthSession(
        id=uuid.uuid4(),
        organization_id=user.organization_id,
        user_id=user.id,
        token_hash="",  # replaced by _issue below, which needs the id
        expires_at=(now + _BROWSER_SESSION_LIFETIME if session_kind == "browser"
                    else now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)),
        session_kind=session_kind,
        keep_signed_in=False,
        persistence_decided_at=None,
        last_used_at=now,
        user_agent=_trim(user_agent, 200),
        ip=_trim(ip, 64),
    )
    cookie = _issue(session)
    db.add(session)
    record_audit_log(db, organization_id=user.organization_id, user_id=user.id, action="auth.session_started",
                     resource_type="auth_session", resource_id=session.id)
    db.commit()
    return Outcome("ok", cookie=cookie, user=user, session=session)


def _revoke(db: Session, session: AuthSession, reason: str, *, now: datetime) -> None:
    session.revoked_at = now
    session.revoked_reason = reason


def rotate(db: Session, *, cookie: str | None, user_agent: str | None = None, ip: str | None = None,
           expected_kind: str | None = None) -> Outcome:
    """Exchange a session cookie for the next one. Every outcome other than `ok` means the caller must
    sign in again — the wording differs, the consequence does not."""
    now = _now()
    verified = _verified_session(db, cookie=cookie, now=now)
    if verified.kind != "ok":
        return verified
    session = verified.session

    if expected_kind not in (None, "browser", "native"):
        return Outcome("invalid")
    if expected_kind is not None:
        if session.session_kind == "legacy":
            # Existing rows cannot be reliably classified from user-agent data. Convert only after
            # the cookie proves ownership. Legacy browser rows get the original one-hour deadline;
            # native rows keep their existing absolute expiry.
            session.session_kind = expected_kind
            if expected_kind == "browser":
                created_at = session.created_at or now
                session.expires_at = min(session.expires_at, created_at + _BROWSER_SESSION_LIFETIME)
                if session.expires_at <= now:
                    _revoke(db, session, "expired", now=now)
                    db.commit()
                    return Outcome("expired")
        elif session.session_kind != expected_kind:
            return Outcome("invalid")

    # The session proves the cookie is current; it does not prove the account still is.
    user = _active_user(db, session, now=now)
    if user is None:
        return Outcome("user_inactive")

    cookie_value = _issue(session, now=now)
    session.rotations += 1
    # Passive refresh renews credentials, not the idle clock. Only a user gesture may do that.
    if session.session_kind == "native":
        session.last_used_at = now
    session.user_agent = _trim(user_agent, 200) or session.user_agent
    session.ip = _trim(ip, 64) or session.ip
    db.commit()
    return Outcome("ok", cookie=cookie_value, user=user, session=session)


def record_browser_activity(db: Session, *, cookie: str | None) -> Outcome:
    """Rotate the cookie and extend the deadline only after a real browser interaction.

    The caller invokes this on a user gesture; background token refresh uses rotate()
    and never extends either the one-hour idle deadline or the remembered window.
    """
    now = _now()
    outcome = _verified_session(db, cookie=cookie, now=now)
    if outcome.kind != "ok":
        return outcome
    session = outcome.session
    if session.session_kind != "browser":
        return Outcome("invalid")
    user = _active_user(db, session, now=now)
    if user is None:
        return Outcome("user_inactive")
    session.last_used_at = now
    session.expires_at = now + (_BROWSER_REMEMBER_LIFETIME if session.keep_signed_in
                                else _BROWSER_SESSION_LIFETIME)
    cookie_value = _issue(session, now=now)
    session.rotations += 1
    db.commit()
    return Outcome("ok", cookie=cookie_value, user=user, session=session)


def read_persistence(db: Session, *, cookie: str | None) -> Outcome:
    """Read the persistence choice for the currently authenticated browser session only."""
    now = _now()
    outcome = _verified_session(db, cookie=cookie, now=now)
    if outcome.kind != "ok":
        return outcome
    session = outcome.session
    if session.session_kind != "browser":
        return Outcome("invalid")
    user = _active_user(db, session, now=now)
    if user is None:
        return Outcome("user_inactive")
    return Outcome("ok", user=user, session=session)


def choose_persistence(db: Session, *, cookie: str | None, keep_signed_in: bool) -> Outcome:
    """Record one explicit browser-session choice and rotate the cookie with its new expiry."""
    now = _now()
    outcome = _verified_session(db, cookie=cookie, now=now)
    if outcome.kind != "ok":
        return outcome
    session = outcome.session
    if session.session_kind != "browser":
        return Outcome("invalid")
    user = _active_user(db, session, now=now)
    if user is None:
        return Outcome("user_inactive")

    if session.persistence_decided_at is not None:
        if session.keep_signed_in != keep_signed_in:
            return Outcome("already_decided", user=user, session=session)
    else:
        session.keep_signed_in = keep_signed_in
        session.persistence_decided_at = now
        # Recording the choice is a user action, so the idle window starts now.
        session.expires_at = now + (_BROWSER_REMEMBER_LIFETIME if keep_signed_in
                                    else _BROWSER_SESSION_LIFETIME)
        if session.expires_at <= now:
            _revoke(db, session, "expired", now=now)
            db.commit()
            return Outcome("expired")
        record_audit_log(db, organization_id=session.organization_id, user_id=session.user_id,
                         action="auth.session_persistence_selected", resource_type="auth_session",
                         resource_id=session.id)

    cookie_value = _issue(session, now=now)
    session.rotations += 1
    session.last_used_at = now  # choosing persistence is an explicit user interaction
    db.commit()
    return Outcome("ok", cookie=cookie_value, user=user, session=session)


def end(db: Session, *, cookie: str | None) -> None:
    """Sign out. Idempotent, and deliberately silent: an unknown or already-revoked cookie is not a
    failure the caller can act on, and saying which it was would confirm a guess."""
    parsed = _split(cookie or "")
    if parsed is None:
        return
    session_id, secret = parsed
    session = db.execute(
        select(AuthSession).where(AuthSession.id == session_id).with_for_update()
    ).scalar_one_or_none()
    if session is None or session.revoked_at is not None:
        return
    now = _now()
    # The grace window applies here too: a tab holding the just-replaced cookie is still this user,
    # and "sign out" from it must actually sign them out.
    accepted = _matches_cookie(session, secret, now)
    if not accepted:
        # Signing out is not a reason to believe the caller; a wrong secret revokes nothing.
        return
    _revoke(db, session, "logout", now=now)
    record_audit_log(db, organization_id=session.organization_id, user_id=session.user_id,
                     action="auth.session_ended", resource_type="auth_session", resource_id=session.id)
    db.commit()
