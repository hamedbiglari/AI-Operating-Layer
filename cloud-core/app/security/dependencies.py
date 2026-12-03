"""
FastAPI dependencies for authentication and tenant isolation.

`get_current_user` is the single choke point every protected endpoint
goes through: decode token -> load user from DB -> verify user AND their
organization are still active. `require_roles` layers authorization on
top. `get_current_user.organization_id` is what every service-layer
query must filter on — see app.security.tenant for the enforcement
helper.
"""

from collections.abc import Callable
from datetime import datetime, timezone
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.auth_session import AuthSession
from app.models.enums import OrganizationStatus, UserRole, UserStatus
from app.models.organization import Organization
from app.models.user import User
from app.security.tokens import TokenError, decode_access_token

# tokenUrl is documentation-only (drives the Swagger "Authorize" flow);
# the actual route is registered in app/api/v1/auth.py.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/v1/auth/login", auto_error=False)

_CREDENTIALS_EXCEPTION = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Could not validate credentials",
    headers={"WWW-Authenticate": "Bearer"},
)


def get_current_user(
    token: str | None = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    if token is None:
        raise _CREDENTIALS_EXCEPTION

    try:
        payload = decode_access_token(token)
        user_id = UUID(payload["sub"])
    except (TokenError, KeyError, ValueError):
        raise _CREDENTIALS_EXCEPTION from None

    user = db.get(User, user_id)
    if user is None or user.deleted_at is not None:   # a deleted user's tokens stop working (V5-admin-trash)
        raise _CREDENTIALS_EXCEPTION

    if payload.get("org") != str(user.organization_id):
        raise _CREDENTIALS_EXCEPTION

    session_id, session_kind = payload.get("sid"), payload.get("session_kind")
    if session_id is not None or session_kind is not None:
        if session_kind not in ("browser", "native") or not isinstance(session_id, str):
            raise _CREDENTIALS_EXCEPTION
        try:
            session = db.get(AuthSession, UUID(session_id))
        except ValueError:
            raise _CREDENTIALS_EXCEPTION from None
        if (session is None or session.session_kind != session_kind
                or session.user_id != user.id or session.organization_id != user.organization_id
                or session.revoked_at is not None or session.expires_at <= datetime.now(timezone.utc)):
            raise _CREDENTIALS_EXCEPTION

    if user.status != UserStatus.ACTIVE:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is not active")

    organization = db.get(Organization, user.organization_id)
    if organization is None or organization.status not in (
        OrganizationStatus.ACTIVE,
        OrganizationStatus.PENDING,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Organization is not active"
        )

    return user


def require_roles(*allowed_roles: UserRole) -> Callable[[User], User]:
    """Dependency factory: raises 403 unless current_user.role is allowed.

    Usage: `current_user: User = Depends(require_roles(UserRole.OWNER, UserRole.ADMIN))`
    """

    def _dependency(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action",
            )
        return current_user

    return _dependency


def is_platform_admin(db: Session, user_id: UUID) -> bool:
    """True when the user holds a platform-admin grant (platform_admins row). Read from the database on every
    call: the access token carries no such claim, so a revoked grant takes effect on the next request."""
    from app.models.platform_admin import PlatformAdmin

    return db.execute(select(PlatformAdmin.id).where(PlatformAdmin.user_id == user_id)).first() is not None


def require_platform_admin(
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> User:
    """Gate for /api/v1/admin (Step 14B): 403 unless the signed-in user is a platform admin. Tenant routes never
    use it, so organization isolation everywhere else is unchanged."""
    if not is_platform_admin(db, current_user.id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Platform administrators only")
    return current_user
