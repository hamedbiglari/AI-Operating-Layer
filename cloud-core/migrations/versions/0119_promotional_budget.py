"""Ring-fenced promotional budget and immutable two-sided transfers."""
import sqlalchemy as sa
from alembic import op

revision = "0119_promotional_budget"
down_revision = "0118_password_recovery"
branch_labels = None
depends_on = None


def upgrade():
    for name in ("can_fund_promotions", "can_grant_promotions"):
        op.add_column("platform_admins", sa.Column(name, sa.Boolean(), server_default=sa.false(), nullable=False))
    op.create_table("promotional_budgets",
        sa.Column("currency", sa.String(3), primary_key=True),
        sa.Column("available", sa.BigInteger(), nullable=False, server_default="0"),
        sa.CheckConstraint("available >= 0", name="nonnegative"))
    op.create_table("promotional_postings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("currency", sa.String(3), sa.ForeignKey("promotional_budgets.currency"), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.String(1000), nullable=False),
        sa.Column("idempotency_key", sa.String(150), unique=True, nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("organization_id", sa.Uuid()), sa.Column("user_id", sa.Uuid()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["user_id", "organization_id"], ["users.id", "users.organization_id"]),
        sa.CheckConstraint("amount > 0", name="positive_amount"),
        sa.CheckConstraint("length(trim(reason)) >= 8", name="reason_required"),
        sa.CheckConstraint("(kind = 'fund' AND user_id IS NULL AND organization_id IS NULL) OR "
                           "(kind = 'grant' AND user_id IS NOT NULL AND organization_id IS NOT NULL)", name="endpoints"))
    op.create_index("ix_promotional_postings_user_id", "promotional_postings", ["user_id"])
    op.execute("""
        CREATE FUNCTION apply_promotional_posting() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          UPDATE promotional_budgets SET available = available +
            CASE WHEN NEW.kind = 'fund' THEN NEW.amount ELSE -NEW.amount END
            WHERE currency = NEW.currency AND (NEW.kind = 'fund' OR available >= NEW.amount);
          IF NOT FOUND THEN RAISE EXCEPTION 'Insufficient promotional budget' USING ERRCODE = '23514'; END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER apply_promotional_posting AFTER INSERT ON promotional_postings
          FOR EACH ROW EXECUTE FUNCTION apply_promotional_posting();
        CREATE FUNCTION reject_promotional_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'Promotional postings are immutable'; END $$;
        CREATE TRIGGER immutable_promotional_postings BEFORE UPDATE OR DELETE OR TRUNCATE ON promotional_postings
          FOR EACH STATEMENT EXECUTE FUNCTION reject_promotional_mutation();
    """)


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM promotional_postings)")):
        raise RuntimeError("Preserve promotional accounting history before downgrade")
    op.drop_table("promotional_postings")
    op.execute("DROP FUNCTION reject_promotional_mutation()")
    op.execute("DROP FUNCTION apply_promotional_posting()")
    op.drop_table("promotional_budgets")
    for name in ("can_fund_promotions", "can_grant_promotions"):
        op.drop_column("platform_admins", name)
