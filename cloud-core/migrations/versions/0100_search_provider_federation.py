"""Federated provider selection and per-provider encrypted credentials.

Revision ID: 0100_search_provider_federation
Revises: 0099_knowledge_search_federation
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0100_search_provider_federation"
down_revision = "0099_knowledge_search_federation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "uq_knowledge_web_search_credentials_org",
        "knowledge_web_search_credentials",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_knowledge_web_search_credentials_org_provider",
        "knowledge_web_search_credentials",
        ["organization_id", "provider"],
    )
    op.add_column(
        "knowledge_web_search_runs",
        sa.Column(
            "selected_providers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    # Preserve the provider behavior for queued runs created before this migration.
    op.execute(
        "UPDATE knowledge_web_search_runs "
        "SET selected_providers = '[\"brave\",\"crossref\",\"pubmed\",\"europepmc\",\"openalex\"]'::jsonb "
        "WHERE selected_providers = '[]'::jsonb"
    )


def downgrade() -> None:
    # The prior schema allows only one credential per organization.
    # Retain Brave and remove newer provider keys before restoring that constraint.
    op.execute(
        "DELETE FROM knowledge_web_search_credentials WHERE provider <> 'brave'"
    )
    op.drop_column("knowledge_web_search_runs", "selected_providers")
    op.drop_constraint(
        "uq_knowledge_web_search_credentials_org_provider",
        "knowledge_web_search_credentials",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_knowledge_web_search_credentials_org",
        "knowledge_web_search_credentials",
        ["organization_id"],
    )
