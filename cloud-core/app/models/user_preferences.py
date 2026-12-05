"""Per-user interface preferences persisted in AI Core (REQ-SET-001).
One row per user; tenant-scoped with a composite FK so a row can never point
at another tenant's user."""
import uuid

from sqlalchemy import Boolean, JSON, CheckConstraint, ForeignKey, ForeignKeyConstraint, SmallInteger, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

LANGUAGES = ("en", "fa")
THEMES = ("light", "dark", "system")


class UserPreferences(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "user_preferences"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_user_preferences_user"),
        ForeignKeyConstraint(["user_id", "organization_id"], ["users.id", "users.organization_id"],
                             ondelete="CASCADE", name="fk_user_preferences_user_org"),
        ForeignKeyConstraint(["selected_ai_policy_id", "organization_id"],
                             ["ai_routing_policies.id", "ai_routing_policies.organization_id"],
                             ondelete="SET NULL (selected_ai_policy_id)", name="fk_user_preferences_selected_ai_policy"),
        ForeignKeyConstraint(["selected_ai_policy_id", "organization_id", "selected_ai_policy_owner_user_id"],
                             ["ai_routing_policies.id", "ai_routing_policies.organization_id", "ai_routing_policies.owner_user_id"],
                             ondelete="SET NULL (selected_ai_policy_id, selected_ai_policy_owner_user_id)",
                             name="fk_user_preferences_selected_ai_policy_owner"),
        CheckConstraint("language IN ('en', 'fa')", name="ck_user_preferences_language"),
        CheckConstraint("theme IN ('light', 'dark', 'system')", name="ck_user_preferences_theme"),
        CheckConstraint("usage_alert_threshold BETWEEN 50 AND 100", name="ck_user_preferences_usage_alert_threshold"),
        CheckConstraint("selected_ai_policy_owner_user_id IS NULL OR selected_ai_policy_owner_user_id = user_id",
                        name="ck_user_preferences_ai_policy_owner"),
        CheckConstraint("selected_ai_policy_id IS NOT NULL OR selected_ai_policy_owner_user_id IS NULL",
                        name="ck_user_preferences_ai_policy_selection_pair"),
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    selected_ai_policy_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    selected_ai_policy_owner_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    language: Mapped[str] = mapped_column(String(5), nullable=False, default="en")
    theme: Mapped[str] = mapped_column(String(10), nullable=False, default="system")
    font: Mapped[str | None] = mapped_column(String(60))
    notifications: Mapped[dict | None] = mapped_column(JSON)
    # Percent of a quota at which the Usage view shows the upgrade nudge (ADR-127).
    usage_alert_threshold: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=80, server_default="80")
    # Explicit per-user consent. Missing preference rows and migrated accounts default to off.
    online_search_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
