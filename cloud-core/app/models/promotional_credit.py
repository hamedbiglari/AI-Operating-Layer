"""Platform promotional units are separately accounted and never cash-redeemable."""
from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, ForeignKeyConstraint, String, TIMESTAMP, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UUIDPrimaryKeyMixin


class PromotionalBudget(Base):
    __tablename__ = "promotional_budgets"
    __table_args__ = (CheckConstraint("available >= 0", name="nonnegative"),)
    currency: Mapped[str] = mapped_column(String(3), primary_key=True)
    available: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")


class PromotionalPosting(UUIDPrimaryKeyMixin, Base):
    """Immutable transfer. The source debit and destination credit share one positive magnitude."""
    __tablename__ = "promotional_postings"
    __table_args__ = (
        CheckConstraint("amount > 0", name="positive_amount"),
        CheckConstraint("length(trim(reason)) >= 8", name="reason_required"),
        CheckConstraint(
            "(kind = 'fund' AND user_id IS NULL AND organization_id IS NULL) OR "
            "(kind = 'grant' AND user_id IS NOT NULL AND organization_id IS NOT NULL)", name="endpoints"),
        ForeignKeyConstraint(["user_id", "organization_id"], ["users.id", "users.organization_id"]),
    )
    currency: Mapped[str] = mapped_column(ForeignKey("promotional_budgets.currency"))
    kind: Mapped[str] = mapped_column(String(8))
    amount: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(String(1000))
    idempotency_key: Mapped[str] = mapped_column(String(150), unique=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    organization_id: Mapped[UUID | None]
    user_id: Mapped[UUID | None] = mapped_column(index=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now())
