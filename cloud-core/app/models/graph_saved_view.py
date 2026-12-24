"""Private saved graph query parameters; results are resolved live."""

import uuid

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class GraphSavedView(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "graph_saved_views"
    __table_args__ = (Index("ix_graph_saved_views_owner", "organization_id", "created_by", "created_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    query: Mapped[str] = mapped_column(String(200), nullable=False)
    node_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
