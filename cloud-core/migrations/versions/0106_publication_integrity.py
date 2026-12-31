"""Publication integrity records + source integrity fields (master prompt section 20)."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0106_publication_integrity"
down_revision = "0105_knowledge_component_audits"
branch_labels = None
depends_on = None

_STATUSES = (
    "'not_retracted','retracted','partially_retracted','expression_of_concern',"
    "'corrected','withdrawn','status_unknown','verification_pending',"
    "'verification_failed','manual_review_required'"
)


def upgrade() -> None:
    op.create_table(
        "publication_integrity_records",
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("doi", sa.String(length=255), nullable=True),
        sa.Column("pmid", sa.String(length=50), nullable=True),
        sa.Column("pmcid", sa.String(length=50), nullable=True),
        sa.Column("verification_source", sa.String(length=100), nullable=False),
        sa.Column("verification_timestamp", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("matching_confidence", sa.Numeric(precision=4, scale=3), nullable=True),
        sa.Column("supporting_evidence", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False),
        sa.Column("retraction_notice_url", sa.String(length=2000), nullable=True),
        sa.Column("retraction_reason", sa.Text(), nullable=True),
        sa.Column("retraction_date", sa.Date(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.CheckConstraint(f"status IN ({_STATUSES})", name="ck_publication_integrity_records_status"),
        sa.CheckConstraint(
            "matching_confidence IS NULL OR (matching_confidence >= 0 AND matching_confidence <= 1)",
            name="ck_publication_integrity_records_matching_confidence_unit_interval",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_publication_integrity_org_source",
        "publication_integrity_records",
        ["organization_id", "source_id", "verification_timestamp"],
    )
    op.create_index(
        "ix_publication_integrity_org_status",
        "publication_integrity_records",
        ["organization_id", "status"],
    )
    op.create_index(
        "ix_publication_integrity_records_organization_id",
        "publication_integrity_records",
        ["organization_id"],
    )
    op.create_index(
        "ix_publication_integrity_records_source_id",
        "publication_integrity_records",
        ["source_id"],
    )

    op.add_column(
        "sources",
        sa.Column(
            "publication_integrity_status", sa.String(length=40), nullable=False,
            server_default="verification_pending",
        ),
    )
    op.add_column(
        "sources",
        sa.Column("scientific_evidence_eligible", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "sources",
        sa.Column("restricted_contextual_use", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "sources",
        sa.Column("restricted_methodological_use", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("sources", "restricted_methodological_use")
    op.drop_column("sources", "restricted_contextual_use")
    op.drop_column("sources", "scientific_evidence_eligible")
    op.drop_column("sources", "publication_integrity_status")
    op.drop_index("ix_publication_integrity_records_source_id", table_name="publication_integrity_records")
    op.drop_index("ix_publication_integrity_records_organization_id", table_name="publication_integrity_records")
    op.drop_index("ix_publication_integrity_org_status", table_name="publication_integrity_records")
    op.drop_index("ix_publication_integrity_org_source", table_name="publication_integrity_records")
    op.drop_table("publication_integrity_records")