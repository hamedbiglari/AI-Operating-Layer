"""Versioned processing plans and dependency-aware scheduling (master prompt section 8).

Every substantial research or knowledge-generation operation has a persistent
processing plan. A plan records its version, selected sources, processing mode,
stages, task dependencies, integrity/eligibility requirements, retry policy,
priority, approvals, execution status and checkpoint references (section 8).

Tasks are scheduled with a dependency-aware model: a task only becomes ready
when every task it depends on has SUCCEEDED (or been SKIPPED). Independent
tasks may run concurrently. Scheduling supports priority ordering, delayed /
scheduled execution (``not_before``), conditional execution (``condition``),
bounded retries, pause/resume, cancellation and manual review.
"""
from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class ProcessingMode(str, enum.Enum):
    """Section 7 processing modes."""

    COMPLETE = "complete"        # Mode A - Complete Resource Preparation (default)
    PROGRESSIVE = "progressive"  # Mode B - Progressive Resource Processing


PROCESSING_MODES = tuple(m.value for m in ProcessingMode)


class ProcessingPlanStatus(str, enum.Enum):
    DRAFT = "draft"
    APPROVED = "approved"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


PLAN_STATUSES = tuple(s.value for s in ProcessingPlanStatus)


class ProcessingTaskStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"
    NEEDS_REVIEW = "needs_review"


TASK_STATUSES = tuple(s.value for s in ProcessingTaskStatus)

# Terminal task states: a task in one of these never becomes ready again.
TERMINAL_TASK_STATUSES = frozenset({
    ProcessingTaskStatus.SUCCEEDED.value,
    ProcessingTaskStatus.FAILED.value,
    ProcessingTaskStatus.SKIPPED.value,
    ProcessingTaskStatus.CANCELLED.value,
})


def _in(values) -> str:  # noqa: ANN001
    return ",".join(f"'{v}'" for v in values)


class ProcessingPlan(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "processing_plans"
    __table_args__ = (
        UniqueConstraint("organization_id", "knowledge_object_id", "plan_version",
                         name="uq_processing_plans_org_ko_version"),
        CheckConstraint(f"processing_mode IN ({_in(PROCESSING_MODES)})", name="processing_mode"),
        CheckConstraint(f"execution_status IN ({_in(PLAN_STATUSES)})", name="execution_status"),
        Index("ix_processing_plans_org_status", "organization_id", "execution_status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    knowledge_object_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_objects.id", ondelete="CASCADE"), nullable=True, index=True)
    job_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    plan_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    processing_mode: Mapped[str] = mapped_column(
        String(20), nullable=False, default=ProcessingMode.COMPLETE.value)
    selected_source_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    processing_stages: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    task_dependencies: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    integrity_verification_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true")
    evidence_eligibility_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true")
    retry_policy: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    user_approvals: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    execution_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=ProcessingPlanStatus.DRAFT.value)
    checkpoint_refs: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class ProcessingTask(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "processing_tasks"
    __table_args__ = (
        UniqueConstraint("plan_id", "task_key", name="uq_processing_tasks_plan_key"),
        CheckConstraint(f"status IN ({_in(TASK_STATUSES)})", name="status"),
        Index("ix_processing_tasks_plan_status", "plan_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("processing_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    task_key: Mapped[str] = mapped_column(String(120), nullable=False)
    stage: Mapped[str] = mapped_column(String(60), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=ProcessingTaskStatus.PENDING.value)
    depends_on: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    not_before: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    condition: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    checkpoint_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    result: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(120), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
