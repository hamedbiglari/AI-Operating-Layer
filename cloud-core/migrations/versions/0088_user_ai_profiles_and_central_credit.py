"""Add private AI profiles, source selection, and execution credit reservations."""
import sqlalchemy as sa
from alembic import op

revision = "0088"
down_revision = "0087"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ai_provider_accounts", sa.Column("owner_user_id", sa.Uuid(as_uuid=True), nullable=True))
    op.add_column("ai_routing_policies", sa.Column("owner_user_id", sa.Uuid(as_uuid=True), nullable=True))
    op.add_column("ai_routing_policies", sa.Column("funding_source", sa.String(length=30), server_default="legacy", nullable=False))
    op.add_column("ai_routing_policies", sa.Column("speed_mode", sa.String(length=20), server_default="balanced", nullable=False))
    op.add_column("ai_routing_steps", sa.Column("owner_user_id", sa.Uuid(as_uuid=True), nullable=True))
    op.add_column("ai_jobs", sa.Column("routing_owner_user_id", sa.Uuid(as_uuid=True), nullable=True))
    op.add_column("user_preferences", sa.Column("selected_ai_policy_id", sa.Uuid(as_uuid=True), nullable=True))
    op.add_column("user_preferences", sa.Column("selected_ai_policy_owner_user_id", sa.Uuid(as_uuid=True), nullable=True))
    op.add_column("ai_executions", sa.Column("wallet_reservation_id", sa.Uuid(as_uuid=True), nullable=True))
    op.add_column("ai_executions", sa.Column("account_spend_hold", sa.Numeric(12, 6), nullable=True))
    op.create_check_constraint("ck_ai_executions_account_spend_hold_valid", "ai_executions",
                                "account_spend_hold IS NULL OR (account_spend_hold >= 0 AND "
                                "provider_account_id IS NOT NULL AND currency IS NOT NULL)")
    op.execute("""
        CREATE OR REPLACE FUNCTION ai_executions_spend_hold_immutable() RETURNS trigger AS $$
        BEGIN
            IF NEW.account_spend_hold IS DISTINCT FROM OLD.account_spend_hold THEN
                RAISE EXCEPTION 'ai_executions: account spend holds are immutable creation facts'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """)
    op.execute("DROP TRIGGER IF EXISTS trg_ai_executions_spend_hold_immutable ON ai_executions")
    op.execute("""CREATE TRIGGER trg_ai_executions_spend_hold_immutable
        BEFORE UPDATE ON ai_executions
        FOR EACH ROW EXECUTE FUNCTION ai_executions_spend_hold_immutable()""")

    op.create_index("ix_ai_provider_accounts_owner_user_id", "ai_provider_accounts", ["owner_user_id"])
    op.create_index("ix_ai_routing_policies_owner_user_id", "ai_routing_policies", ["owner_user_id"])
    op.create_index("ix_ai_routing_steps_owner_user_id", "ai_routing_steps", ["owner_user_id"])
    op.create_index("ix_ai_jobs_routing_owner_user_id", "ai_jobs", ["routing_owner_user_id"])
    op.create_index("ix_ai_executions_wallet_reservation_id", "ai_executions", ["wallet_reservation_id"])

    # Keep organization labels unique for shared accounts while allowing different users to
    # reuse their own labels. Personal profile names are unique per owner, not per workspace.
    op.drop_constraint("uq_ai_provider_accounts_label", "ai_provider_accounts", type_="unique")
    op.drop_constraint("uq_ai_routing_policies_name", "ai_routing_policies", type_="unique")
    op.create_index("uq_ai_provider_accounts_central_label", "ai_provider_accounts",
                    ["organization_id", "provider_id", "label"], unique=True,
                    postgresql_where=sa.text("owner_user_id IS NULL"))
    op.create_index("uq_ai_provider_accounts_personal_label", "ai_provider_accounts",
                    ["organization_id", "provider_id", "owner_user_id", "label"], unique=True,
                    postgresql_where=sa.text("owner_user_id IS NOT NULL"))
    op.create_index("uq_ai_routing_policies_central_name", "ai_routing_policies",
                    ["organization_id", "name"], unique=True,
                    postgresql_where=sa.text("owner_user_id IS NULL"))
    op.create_index("uq_ai_routing_policies_personal_name", "ai_routing_policies",
                    ["organization_id", "owner_user_id", "name"], unique=True,
                    postgresql_where=sa.text("owner_user_id IS NOT NULL"))

    op.create_unique_constraint("uq_ai_provider_accounts_id_org_owner", "ai_provider_accounts",
                                ["id", "organization_id", "owner_user_id"])
    op.create_foreign_key("fk_ai_provider_accounts_owner_user_org", "ai_provider_accounts", "users",
                          ["owner_user_id", "organization_id"], ["id", "organization_id"], ondelete="CASCADE")
    op.create_unique_constraint("uq_ai_routing_policies_id_org_owner", "ai_routing_policies",
                                ["id", "organization_id", "owner_user_id"])
    op.create_foreign_key("fk_ai_routing_policies_owner_user_org", "ai_routing_policies", "users",
                          ["owner_user_id", "organization_id"], ["id", "organization_id"], ondelete="CASCADE")
    op.create_check_constraint("ck_ai_routing_policies_funding_source", "ai_routing_policies",
                                "funding_source IN ('legacy', 'personal', 'central_free', 'central_credit')")
    op.create_check_constraint("ck_ai_routing_policies_speed_mode", "ai_routing_policies",
                                "speed_mode IN ('balanced', 'fast', 'quality')")
    op.create_check_constraint("ck_ai_routing_policies_funding_owner_scope", "ai_routing_policies",
                                "(funding_source = 'personal' AND owner_user_id IS NOT NULL) OR "
                                "(funding_source <> 'personal' AND owner_user_id IS NULL)")

    op.create_foreign_key("fk_ai_routing_steps_policy_owner", "ai_routing_steps", "ai_routing_policies",
                          ["policy_id", "organization_id", "owner_user_id"],
                          ["id", "organization_id", "owner_user_id"], ondelete="CASCADE")
    op.create_foreign_key("fk_ai_routing_steps_account_owner", "ai_routing_steps", "ai_provider_accounts",
                          ["account_id", "organization_id", "owner_user_id"],
                          ["id", "organization_id", "owner_user_id"], ondelete="CASCADE")
    op.create_foreign_key("fk_ai_jobs_policy_owner", "ai_jobs", "ai_routing_policies",
                          ["policy_id", "organization_id", "routing_owner_user_id"],
                          ["id", "organization_id", "owner_user_id"], ondelete="RESTRICT")
    op.create_check_constraint("ck_ai_jobs_routing_owner_is_creator", "ai_jobs",
                                "routing_owner_user_id IS NULL OR routing_owner_user_id = created_by_user_id")

    op.create_foreign_key("fk_user_preferences_selected_ai_policy", "user_preferences", "ai_routing_policies",
                          ["selected_ai_policy_id", "organization_id"], ["id", "organization_id"],
                          ondelete="SET NULL (selected_ai_policy_id)")
    op.create_foreign_key("fk_user_preferences_selected_ai_policy_owner", "user_preferences", "ai_routing_policies",
                          ["selected_ai_policy_id", "organization_id", "selected_ai_policy_owner_user_id"],
                          ["id", "organization_id", "owner_user_id"],
                          ondelete="SET NULL (selected_ai_policy_id, selected_ai_policy_owner_user_id)")
    op.create_check_constraint("ck_user_preferences_ai_policy_owner", "user_preferences",
                                "selected_ai_policy_owner_user_id IS NULL OR selected_ai_policy_owner_user_id = user_id")
    op.create_check_constraint("ck_user_preferences_ai_policy_selection_pair", "user_preferences",
                                "selected_ai_policy_id IS NOT NULL OR selected_ai_policy_owner_user_id IS NULL")

    op.create_unique_constraint("uq_wallet_reservations_id_organization_id", "wallet_reservations", ["id", "organization_id"])
    op.create_foreign_key("fk_ai_executions_wallet_reservation", "ai_executions", "wallet_reservations",
                          ["wallet_reservation_id", "organization_id"], ["id", "organization_id"],
                          ondelete="SET NULL (wallet_reservation_id)")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_ai_executions_spend_hold_immutable ON ai_executions")
    op.execute("DROP FUNCTION IF EXISTS ai_executions_spend_hold_immutable()")
    op.drop_constraint("ck_ai_executions_account_spend_hold_valid", "ai_executions", type_="check")
    op.drop_index("uq_ai_routing_policies_personal_name", table_name="ai_routing_policies")
    op.drop_index("uq_ai_routing_policies_central_name", table_name="ai_routing_policies")
    op.drop_index("uq_ai_provider_accounts_personal_label", table_name="ai_provider_accounts")
    op.drop_index("uq_ai_provider_accounts_central_label", table_name="ai_provider_accounts")
    op.create_unique_constraint("uq_ai_routing_policies_name", "ai_routing_policies", ["organization_id", "name"])
    op.create_unique_constraint("uq_ai_provider_accounts_label", "ai_provider_accounts",
                                ["organization_id", "provider_id", "label"])
    op.drop_constraint("fk_ai_executions_wallet_reservation", "ai_executions", type_="foreignkey")
    op.drop_constraint("uq_wallet_reservations_id_organization_id", "wallet_reservations", type_="unique")
    op.drop_constraint("ck_user_preferences_ai_policy_selection_pair", "user_preferences", type_="check")
    op.drop_constraint("ck_user_preferences_ai_policy_owner", "user_preferences", type_="check")
    op.drop_constraint("fk_user_preferences_selected_ai_policy_owner", "user_preferences", type_="foreignkey")
    op.drop_constraint("fk_user_preferences_selected_ai_policy", "user_preferences", type_="foreignkey")
    op.drop_constraint("ck_ai_jobs_routing_owner_is_creator", "ai_jobs", type_="check")
    op.drop_constraint("fk_ai_jobs_policy_owner", "ai_jobs", type_="foreignkey")
    op.drop_constraint("fk_ai_routing_steps_account_owner", "ai_routing_steps", type_="foreignkey")
    op.drop_constraint("fk_ai_routing_steps_policy_owner", "ai_routing_steps", type_="foreignkey")
    op.drop_constraint("ck_ai_routing_policies_funding_owner_scope", "ai_routing_policies", type_="check")
    op.drop_constraint("ck_ai_routing_policies_speed_mode", "ai_routing_policies", type_="check")
    op.drop_constraint("ck_ai_routing_policies_funding_source", "ai_routing_policies", type_="check")
    op.drop_constraint("fk_ai_routing_policies_owner_user_org", "ai_routing_policies", type_="foreignkey")
    op.drop_constraint("uq_ai_routing_policies_id_org_owner", "ai_routing_policies", type_="unique")
    op.drop_constraint("fk_ai_provider_accounts_owner_user_org", "ai_provider_accounts", type_="foreignkey")
    op.drop_constraint("uq_ai_provider_accounts_id_org_owner", "ai_provider_accounts", type_="unique")
    for name, table in (
        ("ix_ai_executions_wallet_reservation_id", "ai_executions"),
        ("ix_ai_jobs_routing_owner_user_id", "ai_jobs"),
        ("ix_ai_routing_steps_owner_user_id", "ai_routing_steps"),
        ("ix_ai_routing_policies_owner_user_id", "ai_routing_policies"),
        ("ix_ai_provider_accounts_owner_user_id", "ai_provider_accounts"),
    ):
        op.drop_index(name, table_name=table)
    for table, column in (
        ("ai_executions", "wallet_reservation_id"),
        ("ai_executions", "account_spend_hold"),
        ("user_preferences", "selected_ai_policy_owner_user_id"),
        ("user_preferences", "selected_ai_policy_id"),
        ("ai_jobs", "routing_owner_user_id"),
        ("ai_routing_steps", "owner_user_id"),
        ("ai_routing_policies", "speed_mode"),
        ("ai_routing_policies", "funding_source"),
        ("ai_routing_policies", "owner_user_id"),
        ("ai_provider_accounts", "owner_user_id"),
    ):
        op.drop_column(table, column)
