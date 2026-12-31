"""Track relationship origin and append-only evidence review decisions."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0071"
down_revision = "0070"
branch_labels = None
depends_on = None


relationship_origin = postgresql.ENUM(
    "extracted", "inferred", "user_asserted", "system_derived", "human_verified", "imported",
    name="relationship_origin", create_type=False,
)
relationship_validation_status = postgresql.ENUM(
    "candidate", "extracted", "reconciliation_required", "evidence_review_required",
    "validated", "rejected", "superseded",
    name="relationship_validation_status", create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    relationship_origin.create(bind, checkfirst=True)
    relationship_validation_status.create(bind, checkfirst=True)

    op.add_column(
        "relationships",
        sa.Column("origin", relationship_origin, nullable=False, server_default="user_asserted"),
    )
    op.add_column(
        "relationships",
        sa.Column(
            "validation_status",
            relationship_validation_status,
            nullable=False,
            server_default="evidence_review_required",
        ),
    )

    op.create_table(
        "relationship_review_events",
        sa.Column("id", sa.UUID(), primary_key=True, nullable=False),
        sa.Column("organization_id", sa.UUID(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("relationship_id", sa.UUID(), sa.ForeignKey("relationships.id", ondelete="CASCADE"), nullable=False),
        sa.Column("from_status", relationship_validation_status, nullable=False),
        sa.Column("to_status", relationship_validation_status, nullable=False),
        sa.Column("actor_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    for column in ("organization_id", "relationship_id", "actor_user_id"):
        op.create_index(
            "ix_relationship_review_events_" + column,
            "relationship_review_events",
            [column],
        )


def downgrade() -> None:
    op.drop_table("relationship_review_events")
    op.drop_column("relationships", "validation_status")
    op.drop_column("relationships", "origin")
    relationship_validation_status.drop(op.get_bind(), checkfirst=True)
    relationship_origin.drop(op.get_bind(), checkfirst=True)
