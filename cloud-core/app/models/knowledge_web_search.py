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
        UniqueConstraint("organization_id", "provider", name="uq_knowledge_web_search_credentials_org_provider"),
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
        CheckConstraint("requested_depth BETWEEN 1 AND 200", name="ck_knowledge_web_search_runs_depth"),
        CheckConstraint(
            "query_expansion_limit BETWEEN 0 AND 20",
            name="ck_knowledge_web_search_runs_expansion_limit",
        ),
        CheckConstraint("effective_depth IS NULL OR effective_depth BETWEEN 1 AND 200",
                        name="ck_knowledge_web_search_runs_effective_depth"),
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
    provider: Mapped[str] = mapped_column(String(40), nullable=False, default="federated", server_default="federated")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued", server_default="queued", index=True)
    queries: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    selected_providers: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    requested_depth: Mapped[int] = mapped_column(Integer, nullable=False, default=20, server_default="20")
    query_expansion_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=20, server_default="20")
    processed_query_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    effective_depth: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider_statuses: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    expansion_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    country: Mapped[str] = mapped_column(String(3), nullable=False, default="US", server_default="US")
    search_lang: Mapped[str] = mapped_column(String(12), nullable=False, default="en", server_default="en")
    result_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    new_result_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    previously_seen_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    changed_result_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    already_saved_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    error_kind: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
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
    previous_result: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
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

