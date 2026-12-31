"""Pydantic contracts for authentication endpoints."""

from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from app.schemas.organization import OrganizationRead
from app.schemas.user import UserRead


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_minutes: int


class BrowserTokenResponse(TokenResponse):
    # Browser-only values let the page stop at the server's absolute session deadline.
    expires_in_seconds: int
    session_expires_at: datetime


class BrowserSessionPersistenceUpdate(BaseModel):
    keep_signed_in: bool


class BrowserSessionPersistenceRead(BaseModel):
    keep_signed_in: bool
    decision_recorded: bool
    expires_at: datetime


class RegisterOrganizationRequest(BaseModel):
    """Bootstraps a brand-new tenant: creates the Organization and its
    first user as OWNER in a single transaction."""

    organization_name: str = Field(min_length=1, max_length=255)
    owner_email: EmailStr
    owner_name: str = Field(min_length=1, max_length=255)
    owner_password: str = Field(min_length=8, max_length=128)


class RegisterOrganizationResponse(BaseModel):
    organization: OrganizationRead
    user: UserRead
    token: TokenResponse


class MeResponse(BaseModel):
    user: UserRead
    organization: OrganizationRead
    # Step 14B: a platform-admin grant (platform_admins); the admin UI shows only when true.
    is_platform_admin: bool = False
