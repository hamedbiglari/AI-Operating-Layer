"""Processing progress telemetry events (master prompt section 11).

Section 11 requires live progress reporting and says: "Persist events so that
reconnecting clients can recover the current state." Each row is one
immutable progress snapshot for a tenant (optionally scoped to one processing
plan), ordered by a monotonic ``sequence``. A client reconnecting with the
last sequence it saw can replay everything it missed and then receive the
current snapshot.
"""
from __future__ import annotations

import uuid

from sqlalchemy import BigInteger, ForeignKey, Identity, Index, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class ProcessingProgressEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "processing_progress_events"
    __table_args__ = (
        Index("ix_processing_progress_events_org_plan_seq", "organization_id", "plan_id", "sequence"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("processing_plans.id", ondelete="CASCADE"), nullable=True, index=True)
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(always=False), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(
        String(40), nullable=False, default="progress", server_default="progress")
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")