"""Tenant-scoped online search history for knowledge updates and gap closure."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    TIMESTAMP,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class KnowledgeWebSearchCredential(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Organization-wide search credential; ciphertext only, never readable by API."""

    __tablename__ = "knowledge_web_search_credentials"
    __table_args__ = (
        UniqueConstraint("organization_id", name="uq_knowledge_web_search_credentials_org"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    provider: Mapped[str] = mapped_column(String(40), nullable=False, default="brave", server_default="brave")
    credential_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    credential_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    configured_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True,
    )


class KnowledgeWebSearchRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One durable search session, optionally tied to one unresolved knowledge gap."""

    __tablename__ = "knowledge_web_search_runs"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", name="uq_knowledge_web_search_runs_id_org"),
        CheckConstraint(
            "status IN ('queued','running','completed','partial','failed')",
            name="ck_knowledge_web_search_runs_status",
        ),
        CheckConstraint(
            "mode IN ('saved_keywords','manual_update','gap_auto','gap_manual')",
            name="ck_knowledge_web_search_runs_mode",
        ),
        CheckConstraint(
            "knowledge_update_status IN ('not_started','queued','processing','paused','blocked','completed_version','completed_no_change','failed')",
            name="ck_knowledge_web_search_runs_update_status",
        ),
        CheckConstraint("requested_depth BETWEEN 1 AND 50000", name="ck_knowledge_web_search_runs_depth"),
        Index("ix_knowledge_web_search_runs_knowledge_created", "organization_id", "knowledge_object_id", "created_at"),
        Index("ix_knowledge_web_search_runs_gap_created", "organization_id", "gap_id", "created_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    knowledge_object_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_objects.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    gap_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_gaps.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    mode: Mapped[str] = mapped_column(String(30), nullable=False)
    provider: Mapped[str] = mapped_column(String(40), nullable=False, default="brave", server_default="brave")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued", server_default="queued", index=True)
    queries: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    refresh_options: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    discovery_metadata: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    requested_depth: Mapped[int] = mapped_column(Integer, nullable=False, default=20, server_default="20")
    country: Mapped[str] = mapped_column(String(3), nullable=False, default="US", server_default="US")
    search_lang: Mapped[str] = mapped_column(String(12), nullable=False, default="en", server_default="en")
    result_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    new_result_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    previously_seen_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    changed_result_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    already_saved_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    error_kind: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    knowledge_update_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_jobs.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    knowledge_update_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="not_started", server_default="not_started",
    )
    knowledge_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_versions.id", ondelete="SET NULL"), nullable=True, index=True,
    )


class KnowledgeRefreshSchedule(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Owner-controlled, timezone-aware schedule for repeat discovery/rechecks."""

    __tablename__ = "knowledge_refresh_schedules"
    __table_args__ = (
        UniqueConstraint("organization_id", "knowledge_object_id", name="uq_knowledge_refresh_schedule_knowledge"),
        ForeignKeyConstraint(
            ["owner_user_id", "organization_id"], ["users.id", "users.organization_id"],
            name="fk_knowledge_refresh_schedule_owner_org", ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["knowledge_object_id", "organization_id"],
            ["knowledge_objects.id", "knowledge_objects.organization_id"],
            name="fk_knowledge_refresh_schedule_knowledge_org", ondelete="CASCADE",
        ),
        CheckConstraint("frequency IN ('manual','daily','weekly','monthly','quarterly','semiannual','annual','custom')",
                        name="ck_knowledge_refresh_schedule_frequency"),
        CheckConstraint("run_mode IN ('recheck_urls','discover','both')", name="ck_knowledge_refresh_schedule_mode"),
        CheckConstraint("status IN ('active','paused','cancelled')", name="ck_knowledge_refresh_schedule_status"),
        CheckConstraint("requested_depth BETWEEN 1 AND 50000", name="ck_knowledge_refresh_schedule_depth"),
        CheckConstraint("weekday IS NULL OR weekday BETWEEN 0 AND 6", name="ck_knowledge_refresh_schedule_weekday"),
        CheckConstraint("day_of_month IS NULL OR day_of_month BETWEEN 1 AND 28",
                        name="ck_knowledge_refresh_schedule_monthday"),
        CheckConstraint("month_of_year IS NULL OR month_of_year BETWEEN 1 AND 12",
                        name="ck_knowledge_refresh_schedule_month"),
        CheckConstraint("interval_days IS NULL OR interval_days BETWEEN 1 AND 3650",
                        name="ck_knowledge_refresh_schedule_interval"),
        CheckConstraint("max_sources_per_run BETWEEN 1 AND 50000",
                        name="ck_knowledge_refresh_schedule_source_budget"),
        CheckConstraint("max_provider_requests_per_run BETWEEN 1 AND 10000",
                        name="ck_knowledge_refresh_schedule_provider_budget"),
        Index("ix_knowledge_refresh_schedules_due", "status", "next_run_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    knowledge_object_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    frequency: Mapped[str] = mapped_column(String(20), nullable=False, default="manual", server_default="manual")
    timezone_name: Mapped[str] = mapped_column(String(80), nullable=False, default="UTC", server_default="UTC")
    local_time: Mapped[str] = mapped_column(String(5), nullable=False, default="03:00", server_default="03:00")
    weekday: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    day_of_month: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    month_of_year: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    interval_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    run_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="both", server_default="both")
    requested_depth: Mapped[int] = mapped_column(Integer, nullable=False, default=20, server_default="20")
    country: Mapped[str] = mapped_column(String(3), nullable=False, default="US", server_default="US")
    search_lang: Mapped[str] = mapped_column(String(12), nullable=False, default="en", server_default="en")
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="paused", server_default="paused")
    auto_process_authorized: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    authorization_expires_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    max_sources_per_run: Mapped[int] = mapped_column(Integer, nullable=False, default=100, server_default="100")
    max_provider_requests_per_run: Mapped[int] = mapped_column(Integer, nullable=False, default=100, server_default="100")
    next_run_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True, index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    last_run_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class KnowledgeWebSearchResult(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A deduplicated result URL plus the search terms that returned it."""

    __tablename__ = "knowledge_web_search_results"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", name="uq_knowledge_web_search_results_id_org"),
        UniqueConstraint("run_id", "url_hash", name="uq_knowledge_web_search_results_run_url"),
        ForeignKeyConstraint(
            ["run_id", "organization_id"],
            ["knowledge_web_search_runs.id", "knowledge_web_search_runs.organization_id"],
            ondelete="CASCADE",
            name="fk_knowledge_web_search_results_run_org",
        ),
        CheckConstraint(
            "comparison_state IN ('new','previously_seen','changed','already_saved')",
            name="ck_knowledge_web_search_results_comparison",
        ),
        CheckConstraint(
            "import_status IN ('not_imported','queued','succeeded','failed','rejected')",
            name="ck_knowledge_web_search_results_import_status",
        ),
        Index("ix_knowledge_web_search_results_run_position", "run_id", "position"),
        Index("ix_knowledge_web_search_results_org_hash", "organization_id", "url_hash"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_url: Mapped[str] = mapped_column(Text, nullable=False)
    url_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    title: Mapped[str] = mapped_column(String(1000), nullable=False, default="", server_default="")
    snippet: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    page_age: Mapped[str | None] = mapped_column(String(120), nullable=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    matched_queries: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    comparison_state: Mapped[str] = mapped_column(String(20), nullable=False, default="new", server_default="new")
    selected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    import_status: Mapped[str] = mapped_column(String(20), nullable=False, default="not_imported", server_default="not_imported")
    import_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sources.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    ingestion_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sync_jobs.id", ondelete="SET NULL"), nullable=True, index=True,
    )

