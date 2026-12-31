"""
Authentication endpoints.

POST /auth/register-organization  — bootstrap a brand-new tenant
POST /auth/login                  — OAuth2 password flow (email as username)
POST /auth/login-code/request     — email a six-digit sign-in code
POST /auth/login-code/verify      — exchange the code for a token
GET  /auth/me                     — current user + their organization
POST /auth/session                — open a browser session (code sign-in + HttpOnly refresh cookie)
POST /auth/session/refresh        — rotate the cookie, hand back a short-lived access token
DELETE /auth/session              — sign out of the browser session
POST /auth/native/session         — native client sign-in: refresh secret in the body (ADR-137)
POST /auth/native/session/refresh — rotate it (same reuse detection as the cookie)
POST /auth/native/session/end     — sign out a native client
"""

import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Cookie, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.security.client_ip import client_ip
from app.core.config import settings
from app.db.session import get_db
from app.models.organization import Organization
from app.models.user import User
from app.schemas.auth import (
    BrowserTokenResponse,
    MeResponse,
    BrowserSessionPersistenceRead,
    BrowserSessionPersistenceUpdate,
    RegisterOrganizationRequest,
    RegisterOrganizationResponse,
    TokenResponse,
)
from app.security.dependencies import get_current_user, is_platform_admin
from app.security.tokens import create_access_token
from app.services import auth_service, auth_session_service, login_code_service, signup_code_service

router = APIRouter(prefix="/auth", tags=["auth"])


def _record_successful_login(db: Session, user: User) -> None:
    from app.services.email_campaign_service import record_successful_login

    record_successful_login(db, user)
    db.commit()
    db.refresh(user)
    # Welcome mail is durable in the outbox; this kick only reduces latency.
    try:
        from app.workers.tasks import dispatch_email_outbox
        dispatch_email_outbox.delay()
    except Exception:  # noqa: BLE001
        pass


def _issue_token(user: User) -> TokenResponse:
    token = create_access_token(
        user_id=str(user.id),
        organization_id=str(user.organization_id),
        role=user.role.value,
        auth_version=user.auth_version,
    )
    return TokenResponse(access_token=token, expires_in_minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)


@router.post(
    "/register-organization",
    response_model=RegisterOrganizationResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_organization(
    payload: RegisterOrganizationRequest, request: Request, db: Session = Depends(get_db)
) -> RegisterOrganizationResponse:
    # Password registration creates a tenant without proving the e-mail address. It is off in production
    # unless explicitly enabled; the public path is /auth/signup/request + /verify (security audit SEC-03).
    if not settings.password_registration_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    _throttle(f"register-ip:{client_ip(request)}", settings.REGISTRATION_IP_LIMIT_PER_HOUR, 3600,
              "Too many registrations from this address. Try again later.")
    try:
        organization, owner = auth_service.register_organization(
            db,
            organization_name=payload.organization_name,
            owner_email=payload.owner_email,
            owner_name=payload.owner_name,
            owner_password=payload.owner_password,
        )
    except auth_service.EmailAlreadyRegisteredError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email is already registered"
        ) from None

    _record_successful_login(db, owner)
    return RegisterOrganizationResponse(
        organization=organization, user=owner, token=_issue_token(owner)
    )


# An http(s) address with a dotted host: nothing that could run as a link (javascript:, data:) is stored.
_WEBSITE = re.compile(r"^https?://[^\s/:@?#]+\.[^\s/:@?#]+(:\d{1,5})?([/?#]\S*)?$", re.IGNORECASE)


class SignupRequest(BaseModel):
    organization_name: str = Field(min_length=2, max_length=200)
    owner_email: EmailStr
    owner_name: str = Field(min_length=1, max_length=200)
    website: str | None = Field(default=None, max_length=255)   # optional company website (V5-signup-website-field)
    marketing_optin: bool = False   # "Send me occasional product updates" (V5-signup-marketing-optin); stored with its date

    @field_validator("website")
    @classmethod
    def _website(cls, v: str | None) -> str | None:
        v = (v or "").strip()
        if not v:
            return None
        if not _WEBSITE.match(v):
            raise ValueError("Enter the website as a web address starting with https://")
        return v


class SignupVerifyRequest(BaseModel):
    owner_email: EmailStr
    code: str = Field(min_length=8, max_length=8)


@router.post("/signup/request", status_code=status.HTTP_202_ACCEPTED)
def signup_request(payload: SignupRequest, request: Request, db: Session = Depends(get_db)) -> dict:
    """Start a passwordless sign-up: emails an 8-digit code. The answer never reveals whether the
    address already has an account."""
    ip = client_ip(request)
    out = signup_code_service.request_signup(db, email=payload.owner_email, organization_name=payload.organization_name,
                                             owner_name=payload.owner_name, ip=ip, website=payload.website,
                                             marketing_optin=payload.marketing_optin)
    if out.kind == "cooldown":
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "A code was just sent. Wait before asking for another.",
                            headers={"Retry-After": str(out.retry_after_seconds or 60)})
    if out.kind == "rate_limited":
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many sign-up attempts. Try again later.",
                            headers={"Retry-After": str(out.retry_after_seconds or 3600)})
    if out.kind == "delivery_unavailable":
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "Email delivery is not configured on this server, so a sign-up code cannot be sent.")
    return {"status": "code_sent", "resend_available_in_seconds": out.retry_after_seconds,
            "expires_in_seconds": signup_code_service.TTL_SECONDS,
            "max_attempts": signup_code_service.MAX_ATTEMPTS,
            "detail": "If that address can be registered, a code may arrive shortly. If it does not, wait before requesting another."}


@router.post("/signup/verify", response_model=RegisterOrganizationResponse, status_code=status.HTTP_201_CREATED)
def signup_verify(payload: SignupVerifyRequest, db: Session = Depends(get_db)) -> RegisterOrganizationResponse:
    """Finish the passwordless sign-up: creates the organization and its owner, once."""
    out = signup_code_service.verify_signup(db, email=payload.owner_email, code=payload.code)
    if out.kind == "ok":
        _record_successful_login(db, out.user)
        return RegisterOrganizationResponse(organization=out.organization, user=out.user, token=_issue_token(out.user))
    if out.kind == "expired":
        raise HTTPException(status.HTTP_410_GONE, "That code has expired. Request a new one.")
    if out.kind == "too_many_attempts":
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many wrong codes. Request a new one.")
    if out.kind == "conflict":
        raise HTTPException(status.HTTP_409_CONFLICT, "That email address is already registered.")
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "That code is not valid.")


def _throttle(key: str, limit: int, window_seconds: int, message: str) -> None:
    from app.security.rate_limit import check_rate_limit

    result = check_rate_limit(installation_id=key, limit=limit, window_seconds=window_seconds)
    if not result.allowed:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=message,
                            headers={"Retry-After": str(result.retry_after)})


@router.post("/login", response_model=TokenResponse)
def login(
    request: Request, form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)
) -> TokenResponse:
    # Online password guessing is throttled per address and per account (security audit SEC-02). The account
    # key is a hash so the limiter never stores the address in clear.
    import hashlib

    _throttle(f"login-pw-ip:{client_ip(request)}", settings.LOGIN_PASSWORD_IP_LIMIT_PER_MINUTE, 60,
              "Too many sign-in attempts. Try again later.")
    acct = hashlib.sha256(form_data.username.strip().lower().encode()).hexdigest()[:32]
    _throttle(f"login-pw-acct:{acct}", settings.LOGIN_PASSWORD_ACCOUNT_LIMIT_PER_15_MIN, 900,
              "Too many sign-in attempts for this account. Try again in 15 minutes, or sign in with an emailed code.")
    user = auth_service.authenticate(db, email=form_data.username, password=form_data.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    _record_successful_login(db, user)
    return _issue_token(user)


@router.get("/me", response_model=MeResponse)
def read_me(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> MeResponse:
    organization = db.get(Organization, current_user.organization_id)
    return MeResponse(user=current_user, organization=organization,
                      is_platform_admin=is_platform_admin(db, current_user.id))



# --- Email one-time login code (owner requirement, phases 1/13) -------------------

class LoginCodeRequest(BaseModel):
    email: EmailStr
    replace_challenge: uuid.UUID | None = None


class LoginCodeVerify(BaseModel):
    email: EmailStr
    # SEC-login-code-lockout: the challenge returned by /login-code/request; a code works only with its own.
    challenge: str = Field(min_length=1, max_length=64)
    code: str = Field(min_length=login_code_service.CODE_DIGITS, max_length=login_code_service.CODE_DIGITS,
                      pattern=login_code_service.CODE_PATTERN)


def _ip_limit(request: Request, *, sending: bool = False) -> None:
    """Per IP: code requests have their own bucket (each sends an email); verifications share the other."""
    from app.security.rate_limit import check_rate_limit

    ip = client_ip(request)
    bucket, limit = (("login-code-request-ip", settings.LOGIN_CODE_REQUEST_IP_LIMIT_PER_MINUTE) if sending
                     else ("login-code-ip", settings.LOGIN_CODE_IP_LIMIT_PER_MINUTE))
    result = check_rate_limit(installation_id=f"{bucket}:{ip}", limit=limit)
    if not result.allowed:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many requests.",
                            headers={"Retry-After": str(result.retry_after)})


@router.post("/login-code/request", status_code=status.HTTP_202_ACCEPTED)
def request_login_code(payload: LoginCodeRequest, request: Request, background_tasks: BackgroundTasks,
                       db: Session = Depends(get_db)) -> dict:
    _ip_limit(request, sending=True)
    outcome = login_code_service.request_code(db, email=payload.email, enqueue=background_tasks.add_task,
                                              replace_challenge=payload.replace_challenge)
    if outcome.kind == "delivery_unavailable":
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Email delivery is not available; no code was sent.")
    # New, unknown and address-throttled requests share the same response and challenge format.
    return {"status": "code_sent_if_account_exists", "challenge": outcome.challenge,
            "expires_in_seconds": settings.LOGIN_CODE_TTL_SECONDS,
            "max_attempts": settings.LOGIN_CODE_MAX_FAILURES}


@router.post("/login-code/verify", response_model=TokenResponse)
def verify_login_code(payload: LoginCodeVerify, request: Request, db: Session = Depends(get_db)) -> TokenResponse:
    _ip_limit(request)
    outcome = login_code_service.verify_code(db, email=payload.email, challenge=payload.challenge, code=payload.code)
    if outcome.kind == "ok":
        _record_successful_login(db, outcome.user)
        return _issue_token(outcome.user)
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired code.")


# --- Browser session: refresh cookie + in-memory access token (ADR-129) ----------
#
# The website keeps its access token in a JavaScript variable, never in localStorage or
# sessionStorage, so a cross-site script has nothing durable to read. What survives a reload is this
# HttpOnly cookie, which a page script cannot touch at all, and which is scoped to the browser-session
# routes so it is never attached to a chat or knowledge request.
#
# These routes are additive. /login, /login-code/verify and /signup/verify are untouched and still
# return a bearer token to API and dashboard clients that never wanted a cookie.


def _set_session_cookie(response: Response, cookie: str, expires_at: datetime) -> None:
    max_age = max(0, int((expires_at - datetime.now(timezone.utc)).total_seconds()))
    response.set_cookie(
        settings.SESSION_COOKIE_NAME,
        cookie,
        max_age=max_age,
        path=settings.session_cookie_path,
        domain=settings.SESSION_COOKIE_DOMAIN,
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite=settings.SESSION_COOKIE_SAMESITE.lower(),
    )


def _clear_session_cookie(response: Response) -> None:
    # Same path/domain as the cookie was set with, or the browser deletes nothing.
    response.delete_cookie(
        settings.SESSION_COOKIE_NAME,
        path=settings.session_cookie_path,
        domain=settings.SESSION_COOKIE_DOMAIN,
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite=settings.SESSION_COOKIE_SAMESITE.lower(),
    )


def _browser_token(user: User, expires_at: datetime) -> BrowserTokenResponse:
    """Deliberately shorter-lived than the API token: this one is replaceable at any moment by a
    cookie the page cannot read. It can never outlive its absolute browser-session deadline."""
    remaining_seconds = max(1, int((expires_at - datetime.now(timezone.utc)).total_seconds()))
    seconds = min(settings.BROWSER_ACCESS_TOKEN_EXPIRE_MINUTES * 60, remaining_seconds)
    token = create_access_token(
        user_id=str(user.id),
        organization_id=str(user.organization_id),
        role=user.role.value,
        auth_version=user.auth_version,
        expires_delta=timedelta(seconds=seconds),
    )
    return BrowserTokenResponse(access_token=token, expires_in_minutes=max(1, (seconds + 59) // 60),
                                expires_in_seconds=seconds, session_expires_at=expires_at)


@router.post("/session", response_model=BrowserTokenResponse)
def open_session(payload: LoginCodeVerify, request: Request, response: Response,
                 db: Session = Depends(get_db)) -> BrowserTokenResponse:
    """Verify an emailed code and open a browser session. Same verification, lockout and
    indistinguishable-failure rules as /login-code/verify — only the delivery differs."""
    _ip_limit(request)
    outcome = login_code_service.verify_code(db, email=payload.email, challenge=payload.challenge, code=payload.code)
    if outcome.kind != "ok":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired code.")
    _record_successful_login(db, outcome.user)
    started = auth_session_service.start(
        db, user=outcome.user, user_agent=request.headers.get("user-agent"), ip=client_ip(request),
        session_kind="browser",
    )
    _set_session_cookie(response, started.cookie, started.session.expires_at)
    return _browser_token(outcome.user, started.session.expires_at)


@router.post("/signup/session/verify", response_model=BrowserTokenResponse,
             status_code=status.HTTP_201_CREATED)
def signup_session_verify(payload: SignupVerifyRequest, request: Request, response: Response,
                          db: Session = Depends(get_db)) -> BrowserTokenResponse:
    """Complete web sign-up and open its one-hour browser session in the same request."""
    out = signup_code_service.verify_signup(db, email=payload.owner_email, code=payload.code)
    if out.kind == "expired":
        raise HTTPException(status.HTTP_410_GONE, "That code has expired. Request a new one.")
    if out.kind == "too_many_attempts":
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many wrong codes. Request a new one.")
    if out.kind == "conflict":
        raise HTTPException(status.HTTP_409_CONFLICT, "That email address is already registered.")
    if out.kind != "ok":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "That code is not valid.")
    _record_successful_login(db, out.user)
    started = auth_session_service.start(
        db, user=out.user, user_agent=request.headers.get("user-agent"), ip=client_ip(request),
        session_kind="browser",
    )
    _set_session_cookie(response, started.cookie, started.session.expires_at)
    return _browser_token(out.user, started.session.expires_at)


_SESSION_GONE = {
    "invalid": "No browser session.",
    "expired": "This session has expired. Sign in again.",
    "revoked": "This session was signed out. Sign in again.",
    "reuse_detected": "This session was ended because an old session cookie was presented. Sign in again.",
    "user_inactive": "This account is no longer active.",
    "already_decided": "This session choice was already saved.",
}


@router.post("/session/refresh", response_model=BrowserTokenResponse)
def refresh_session(request: Request, response: Response, db: Session = Depends(get_db),
                    session_cookie: str | None = Cookie(default=None,
                                                        alias=settings.SESSION_COOKIE_NAME)) -> BrowserTokenResponse:
    """Rotate the session cookie and issue the next access token. Every failure clears the cookie, so a
    browser is never left holding one that cannot work."""
    outcome = auth_session_service.rotate(
        db, cookie=session_cookie, user_agent=request.headers.get("user-agent"), ip=client_ip(request),
        expected_kind="browser",
    )
    if outcome.kind != "ok":
        _clear_session_cookie(response)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail=_SESSION_GONE.get(outcome.kind, _SESSION_GONE["invalid"]),
                            headers={"Set-Cookie": response.headers["set-cookie"]})
    _set_session_cookie(response, outcome.cookie, outcome.session.expires_at)
    return _browser_token(outcome.user, outcome.session.expires_at)


@router.delete("/session", status_code=status.HTTP_204_NO_CONTENT)
def close_session(response: Response, db: Session = Depends(get_db),
                  session_cookie: str | None = Cookie(default=None,
                                                      alias=settings.SESSION_COOKIE_NAME)) -> None:
    """Sign out. Succeeds whether or not there was a session to end, so a signed-out browser is never
    told that its cookie was already worthless."""
    auth_session_service.end(db, cookie=session_cookie)
    _clear_session_cookie(response)


@router.get("/session/persistence", response_model=BrowserSessionPersistenceRead)
def read_session_persistence(response: Response, db: Session = Depends(get_db),
                             session_cookie: str | None = Cookie(default=None,
                                                                 alias=settings.SESSION_COOKIE_NAME)
                             ) -> BrowserSessionPersistenceRead:
    """Return only the persistence choice and deadline for this browser's HttpOnly-cookie session."""
    outcome = auth_session_service.read_persistence(db, cookie=session_cookie)
    if outcome.kind != "ok":
        _clear_session_cookie(response)
        # The exception handler builds a separate response for the error envelope.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_SESSION_GONE.get(outcome.kind, _SESSION_GONE["invalid"]),
            headers={"Set-Cookie": response.headers["set-cookie"]},
        )
    session = outcome.session
    return BrowserSessionPersistenceRead(
        keep_signed_in=session.keep_signed_in,
        decision_recorded=session.persistence_decided_at is not None,
        expires_at=session.expires_at,
    )


@router.put("/session/persistence", response_model=BrowserTokenResponse)
def choose_session_persistence(payload: BrowserSessionPersistenceUpdate, response: Response,
                               db: Session = Depends(get_db),
                               session_cookie: str | None = Cookie(default=None,
                                                                   alias=settings.SESSION_COOKIE_NAME)
                               ) -> BrowserTokenResponse:
    """Save the one-time choice: one-hour browser sign-in or a bounded 30-day remembered session."""
    outcome = auth_session_service.choose_persistence(
        db, cookie=session_cookie, keep_signed_in=payload.keep_signed_in,
    )
    if outcome.kind == "already_decided":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=_SESSION_GONE["already_decided"])
    if outcome.kind != "ok":
        _clear_session_cookie(response)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail=_SESSION_GONE.get(outcome.kind, _SESSION_GONE["invalid"]),
                            headers={"Set-Cookie": response.headers["set-cookie"]})
    _set_session_cookie(response, outcome.cookie, outcome.session.expires_at)
    return _browser_token(outcome.user, outcome.session.expires_at)


# --- Native client session (ADR-137) ----------------------------------------------
#
# The official Windows, macOS, Android and iOS clients have no cookie jar the server can rely on. They
# open the SAME auth_sessions row the website does — same HMAC-only storage, same rotation, same reuse
# detection, same absolute lifetime — but the refresh secret travels in the response body, and the
# client keeps it in the operating system's secure storage (Credential Manager, Keychain, Android
# Keystore). The access token is as short-lived as the browser's. Nothing here changes the cookie routes.


class NativeSessionOpen(BaseModel):
    grant: Literal["login_code", "password"]
    email: EmailStr
    challenge: str | None = Field(default=None, min_length=1, max_length=64)   # with a login_code grant
    code: str | None = Field(default=None, min_length=login_code_service.CODE_DIGITS,
                             max_length=login_code_service.CODE_DIGITS, pattern=login_code_service.CODE_PATTERN)
    password: str | None = Field(default=None, min_length=1, max_length=200)
    # ADR-139: the sign-in checkbox. Required for the current CLIENT_TERMS_VERSION; one tick covers everything
    # listed next to it (terms, privacy, installation verification), so nothing else is asked afterwards.
    accept_terms: bool = False
    terms_version: str | None = Field(default=None, max_length=40)
    client_platform: Literal["windows", "macos", "android", "ios", "web"] | None = None


class NativeSignupSessionVerify(SignupVerifyRequest):
    # Keep the existing eight-digit signup code contract. Consent is checked before consuming it.
    accept_terms: bool = False
    terms_version: str | None = Field(default=None, max_length=40)
    client_platform: Literal["windows", "macos", "android", "ios", "web"] | None = None


NATIVE_CONSENTS = ["terms", "privacy", "device_intelligence"]


def _require_terms(payload: NativeSessionOpen) -> None:
    """Checked before any credential is verified, so a refused request never consumes a login code or a
    password attempt. The version must be the one currently published, so an old client cannot accept terms
    the user was never shown."""
    if not payload.accept_terms or payload.terms_version != settings.CLIENT_TERMS_VERSION:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
            "code": "terms_not_accepted",
            "message": "Accept the Terms of Use and the Privacy Policy to sign in.",
            "terms_version": settings.CLIENT_TERMS_VERSION})


def _record_terms(db: Session, user: User, payload: NativeSessionOpen) -> None:
    from sqlalchemy import select as _select

    from app.models.legal_acceptance import LegalAcceptance
    from app.services.audit import record_audit_log

    exists = db.execute(_select(LegalAcceptance).where(
        LegalAcceptance.user_id == user.id, LegalAcceptance.terms_version == payload.terms_version)
    ).scalar_one_or_none()
    if exists is None:
        db.add(LegalAcceptance(organization_id=user.organization_id, user_id=user.id,
                               terms_version=payload.terms_version, consents=list(NATIVE_CONSENTS),
                               client_platform=payload.client_platform))
        record_audit_log(db, organization_id=user.organization_id, user_id=user.id, action="legal.terms_accepted",
                         resource_type="user", resource_id=user.id,
                         new_value={"terms_version": payload.terms_version, "consents": NATIVE_CONSENTS,
                                    "client_platform": payload.client_platform})
        db.flush()


class NativeRefresh(BaseModel):
    refresh_token: str = Field(min_length=10, max_length=200)


class NativeSessionResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_minutes: int
    refresh_token: str
    refresh_expires_at: datetime


def _native_response(outcome) -> NativeSessionResponse:  # noqa: ANN001
    minutes = settings.NATIVE_ACCESS_TOKEN_EXPIRE_MINUTES
    user = outcome.user
    token = create_access_token(user_id=str(user.id), organization_id=str(user.organization_id),
                                role=user.role.value, auth_version=user.auth_version,
                                expires_delta=timedelta(minutes=minutes))
    return NativeSessionResponse(access_token=token, expires_in_minutes=minutes, refresh_token=outcome.cookie,
                                 refresh_expires_at=outcome.session.expires_at)


@router.post("/native/session", response_model=NativeSessionResponse)
def open_native_session(payload: NativeSessionOpen, request: Request,
                        db: Session = Depends(get_db)) -> NativeSessionResponse:
    """Sign in a native client with the methods the website and dashboard already use, under the same
    throttles and the same deliberately indistinguishable failures."""
    import hashlib

    _require_terms(payload)
    if payload.grant == "login_code":
        if not payload.code or not payload.challenge:
            raise HTTPException(status_code=422, detail="code and challenge are required for the login_code grant")
        _ip_limit(request)
        outcome = login_code_service.verify_code(db, email=payload.email, challenge=payload.challenge,
                                                 code=payload.code)
        if outcome.kind != "ok":
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired code.")
        user = outcome.user
    else:
        if not payload.password:
            raise HTTPException(status_code=422, detail="password is required for the password grant")
        _throttle(f"login-pw-ip:{client_ip(request)}", settings.LOGIN_PASSWORD_IP_LIMIT_PER_MINUTE, 60,
                  "Too many sign-in attempts. Try again later.")
        acct = hashlib.sha256(str(payload.email).strip().lower().encode()).hexdigest()[:32]
        _throttle(f"login-pw-acct:{acct}", settings.LOGIN_PASSWORD_ACCOUNT_LIMIT_PER_15_MIN, 900,
                  "Too many sign-in attempts for this account. Try again in 15 minutes, or sign in with an emailed code.")
        user = auth_service.authenticate(db, email=str(payload.email), password=payload.password)
        if user is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Incorrect email or password")
    _record_successful_login(db, user)
    _record_terms(db, user, payload)          # committed by session start, in the same transaction
    started = auth_session_service.start(db, user=user, user_agent=request.headers.get("user-agent"),
                                         ip=client_ip(request), session_kind="native")
    return _native_response(started)


@router.post("/native/signup/session/verify", response_model=NativeSessionResponse,
             status_code=status.HTTP_201_CREATED)
def native_signup_session_verify(payload: NativeSignupSessionVerify, request: Request,
                                 db: Session = Depends(get_db)) -> NativeSessionResponse:
    """Complete the existing eight-digit registration contract and open a secure native session."""
    _require_terms(payload)  # refuses before the single-use signup code can be consumed
    out = signup_code_service.verify_signup(db, email=payload.owner_email, code=payload.code)
    if out.kind == "expired":
        raise HTTPException(status.HTTP_410_GONE, "That code has expired. Request a new one.")
    if out.kind == "too_many_attempts":
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many wrong codes. Request a new one.")
    if out.kind == "conflict":
        raise HTTPException(status.HTTP_409_CONFLICT, "That email address is already registered.")
    if out.kind != "ok":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "That code is not valid.")
    _record_successful_login(db, out.user)
    _record_terms(db, out.user, payload)
    started = auth_session_service.start(db, user=out.user, user_agent=request.headers.get("user-agent"),
                                         ip=client_ip(request), session_kind="native")
    return _native_response(started)


@router.post("/native/session/refresh", response_model=NativeSessionResponse)
def refresh_native_session(payload: NativeRefresh, request: Request,
                           db: Session = Depends(get_db)) -> NativeSessionResponse:
    outcome = auth_session_service.rotate(db, cookie=payload.refresh_token,
                                          user_agent=request.headers.get("user-agent"), ip=client_ip(request),
                                          expected_kind="native")
    if outcome.kind != "ok":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail=_SESSION_GONE.get(outcome.kind, _SESSION_GONE["invalid"]))
    return _native_response(outcome)


@router.post("/native/session/end", status_code=status.HTTP_204_NO_CONTENT)
def end_native_session(payload: NativeRefresh, db: Session = Depends(get_db)) -> None:
    """Sign out. Idempotent and silent, exactly like DELETE /auth/session."""
    auth_session_service.end(db, cookie=payload.refresh_token)
