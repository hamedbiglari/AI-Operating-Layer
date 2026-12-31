"""Add missing lookup indexes declared by the ORM."""

from alembic import op

revision = "0099_lookup_indexes"
down_revision = "0098_tenant_scope"
branch_labels = None
depends_on = None

_INDEXES = (
    ("relationships", "source_id"),
    ("support_channel_link_tokens", "organization_id"),
    ("support_channel_link_tokens", "user_id"),
    ("visibility_projects", "site_id"),
    ("wallet_finance_requests", "request_type"),
)


def upgrade() -> None:
    for table, column in _INDEXES:
        op.create_index(f"ix_{table}_{column}", table, [column])


def downgrade() -> None:
    for table, column in reversed(_INDEXES):
        op.drop_index(f"ix_{table}_{column}", table_name=table)
