"""Add bilingual lifecycle email outbox, coupons and profile events.

Revision ID: 0091
Revises: 0090
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0091"
down_revision: Union[str, None] = "0090"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("marketing_optout_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("users", sa.Column("last_login_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("users", sa.Column("profile_job_title", sa.String(120), nullable=True))
    op.add_column("users", sa.Column("profile_country", sa.String(100), nullable=True))
    op.add_column("users", sa.Column("profile_website", sa.String(255), nullable=True))
    op.add_column("users", sa.Column("profile_completed_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.create_index("ix_users_last_login_at", "users", ["last_login_at"])

    op.create_table(
        "email_campaigns",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("campaign_key", sa.String(40), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("delay_minutes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("inactivity_days", sa.Integer(), server_default="0", nullable=False),
        sa.Column("subject_en", sa.String(300), nullable=False),
        sa.Column("body_en", sa.Text(), nullable=False),
        sa.Column("subject_fa", sa.String(300), nullable=False),
        sa.Column("body_fa", sa.Text(), nullable=False),
        sa.Column("coupon_code", sa.String(40), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("campaign_key IN ('welcome','profile_completion','inactive_90d')", name="ck_email_campaign_key"),
        sa.CheckConstraint("delay_minutes BETWEEN 0 AND 525600", name="ck_email_campaign_delay"),
        sa.CheckConstraint("inactivity_days BETWEEN 0 AND 3650", name="ck_email_campaign_inactivity"),
        sa.CheckConstraint("length(subject_en) BETWEEN 1 AND 300", name="ck_email_campaign_subject_en"),
        sa.CheckConstraint("length(subject_fa) BETWEEN 1 AND 300", name="ck_email_campaign_subject_fa"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("campaign_key", name="uq_email_campaigns_key"),
    )

    op.create_table(
        "email_outbox",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("recipient", sa.String(320), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("campaign_key", sa.String(40), nullable=True),
        sa.Column("language", sa.String(2), server_default="en", nullable=False),
        sa.Column("subject", sa.String(300), nullable=False),
        sa.Column("text_body", sa.Text(), nullable=False),
        sa.Column("html_body", sa.Text(), nullable=True),
        sa.Column("headers", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        sa.Column("triggered_login_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("status", sa.String(16), server_default="pending", nullable=False),
        sa.Column("scheduled_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("next_attempt_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("locked_until", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_attempt_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("sent_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind IN ('transactional','marketing','support')", name="ck_email_outbox_kind"),
        sa.CheckConstraint("status IN ('pending','sending','sent','failed','suppressed')", name="ck_email_outbox_status"),
        sa.CheckConstraint("attempts >= 0", name="ck_email_outbox_attempts"),
        sa.CheckConstraint("language IN ('en','fa')", name="ck_email_outbox_language"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_email_outbox_idempotency"),
    )
    op.create_index("ix_email_outbox_due", "email_outbox", ["status", "scheduled_at", "next_attempt_at"])
    op.create_index("ix_email_outbox_user", "email_outbox", ["organization_id", "user_id", "created_at"])
    op.create_index("ix_email_outbox_campaign_key", "email_outbox", ["campaign_key"])
    op.create_index("ix_email_outbox_organization_id", "email_outbox", ["organization_id"])
    op.create_index("ix_email_outbox_user_id", "email_outbox", ["user_id"])
    op.create_index("ix_email_outbox_scheduled_at", "email_outbox", ["scheduled_at"])

    op.create_table(
        "coupons",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("discount_type", sa.String(12), nullable=False),
        sa.Column("discount_value", sa.Integer(), nullable=False),
        sa.Column("min_amount_cents", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("starts_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("ends_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("max_redemptions", sa.Integer(), nullable=True),
        sa.Column("per_user_limit", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("discount_type IN ('percent','fixed')", name="ck_coupons_discount_type"),
        sa.CheckConstraint("(discount_type = 'percent' AND discount_value BETWEEN 1 AND 95) OR (discount_type = 'fixed' AND discount_value > 0)", name="ck_coupons_discount_value"),
        sa.CheckConstraint("min_amount_cents >= 0", name="ck_coupons_minimum"),
        sa.CheckConstraint("max_redemptions IS NULL OR max_redemptions > 0", name="ck_coupons_max_redemptions"),
        sa.CheckConstraint("per_user_limit > 0", name="ck_coupons_per_user_limit"),
        sa.CheckConstraint("ends_at IS NULL OR ends_at > starts_at", name="ck_coupons_date_window"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code", name="uq_coupons_code"),
    )
    op.create_index("ix_coupons_active_window", "coupons", ["active", "starts_at", "ends_at"])
    op.create_index("ix_coupons_created_by_user_id", "coupons", ["created_by_user_id"])

    op.add_column("wallet_finance_requests", sa.Column("payment_amount_cents", sa.BigInteger(), nullable=True))
    op.add_column("wallet_finance_requests", sa.Column("discount_cents", sa.BigInteger(), server_default="0", nullable=False))
    op.add_column("wallet_finance_requests", sa.Column("coupon_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("wallet_finance_requests", sa.Column("coupon_code", sa.String(40), nullable=True))
    op.execute("UPDATE wallet_finance_requests SET payment_amount_cents = amount_cents WHERE payment_amount_cents IS NULL")
    op.alter_column("wallet_finance_requests", "payment_amount_cents", nullable=False)
    op.create_foreign_key("fk_wallet_finance_requests_coupon", "wallet_finance_requests", "coupons", ["coupon_id"], ["id"], ondelete="SET NULL")
    op.create_check_constraint("payment_amount_positive", "wallet_finance_requests", "payment_amount_cents > 0")
    op.create_check_constraint("coupon_amount_breakdown", "wallet_finance_requests", "discount_cents >= 0 AND amount_cents = payment_amount_cents + discount_cents")

    op.create_table(
        "coupon_redemptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("coupon_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("finance_request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("coupon_code", sa.String(40), nullable=False),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("discount_cents", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(12), server_default="reserved", nullable=False),
        sa.Column("redeemed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('reserved','redeemed','released')", name="ck_coupon_redemptions_status"),
        sa.CheckConstraint("amount_cents > 0 AND discount_cents > 0 AND discount_cents < amount_cents", name="ck_coupon_redemptions_amounts"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["coupon_id"], ["coupons.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id", "organization_id"], ["users.id", "users.organization_id"], ondelete="CASCADE", name="fk_coupon_redemptions_user_org"),
        sa.ForeignKeyConstraint(["finance_request_id"], ["wallet_finance_requests.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("finance_request_id", name="uq_coupon_redemptions_request"),
    )
    op.create_index("ix_coupon_redemptions_limit", "coupon_redemptions", ["coupon_id", "status", "user_id"])
    op.create_index("ix_coupon_redemptions_organization_id", "coupon_redemptions", ["organization_id"])
    op.create_index("ix_coupon_redemptions_coupon_id", "coupon_redemptions", ["coupon_id"])
    op.create_index("ix_coupon_redemptions_user_id", "coupon_redemptions", ["user_id"])


def downgrade() -> None:
    op.drop_table("coupon_redemptions")
    op.drop_constraint("coupon_amount_breakdown", "wallet_finance_requests", type_="check")
    op.drop_constraint("payment_amount_positive", "wallet_finance_requests", type_="check")
    op.drop_constraint("fk_wallet_finance_requests_coupon", "wallet_finance_requests", type_="foreignkey")
    op.drop_column("wallet_finance_requests", "coupon_code")
    op.drop_column("wallet_finance_requests", "coupon_id")
    op.drop_column("wallet_finance_requests", "discount_cents")
    op.drop_column("wallet_finance_requests", "payment_amount_cents")
    op.drop_table("coupons")
    op.drop_table("email_outbox")
    op.drop_table("email_campaigns")
    op.drop_index("ix_users_last_login_at", table_name="users")
    op.drop_column("users", "profile_completed_at")
    op.drop_column("users", "profile_website")
    op.drop_column("users", "profile_country")
    op.drop_column("users", "profile_job_title")
    op.drop_column("users", "last_login_at")
    op.drop_column("users", "marketing_optout_at")
