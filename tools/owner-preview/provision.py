import json
import sys

from sqlalchemy import select

import app.models
from app.db.session import SessionLocal
from app.models.enums import UserRole
from app.models.platform_admin import PlatformAdmin
from app.models.user import User
from app.services.auth_service import register_organization

credentials = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
with SessionLocal() as db:
    for email, admin in (("admin@aiol.test", True), ("user@aiol.test", False)):
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            _, user = register_organization(
                db, organization_name="AIOL Preview - Synthetic " + ("Admin" if admin else "Standard"),
                owner_email=email, owner_name="Preview Administrator" if admin else "Preview User",
                owner_password=credentials[email],
            )
        if admin and not db.scalar(select(PlatformAdmin.id).where(PlatformAdmin.user_id == user.id)):
            db.add(PlatformAdmin(user_id=user.id, organization_id=user.organization_id))
        if not admin:
            user.role = UserRole.RESEARCHER
        db.commit()
