"""Track owner-scoped document ingestion jobs and enforce idempotency.

Revision ID: 0088
Revises: 0087
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0088"
down_revision: Union[str, None] = "0087"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "sync_jobs",
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_sync_jobs_owner_user", "sync_jobs", "users",
        ["owner_user_id", "organization_id"], ["id", "organization_id"], ondelete="RESTRICT",
    )
    op.create_index("ix_sync_jobs_owner_user_id", "sync_jobs", ["owner_user_id"])

    # Backfill ownership from the source rather than assigning old data to
    # whichever user happens to trigger a later status request.
    op.execute(
        "UPDATE sync_jobs AS j "
        "SET owner_user_id = s.owner_user_id "
        "FROM documents AS d JOIN sources AS s ON s.id = d.source_id "
        "WHERE j.job_type::text = 'document_ingestion' AND j.document_id = d.id AND j.owner_user_id IS NULL "
        "AND d.organization_id = j.organization_id AND s.organization_id = j.organization_id"
    )
    op.execute(
        "UPDATE sync_jobs AS j "
        "SET owner_user_id = s.owner_user_id "
        "FROM sources AS s "
        "WHERE j.job_type::text = 'document_ingestion' AND j.owner_user_id IS NULL AND j.payload ? 'source_id' "
        "AND s.id = (j.payload->>'source_id')::uuid "
        "AND s.organization_id = j.organization_id"
    )

    # Keep every historical row while making the active idempotency key unique.
    op.execute("DROP INDEX IF EXISTS ix_sync_jobs_idempotency_key")
    op.execute("DROP INDEX IF EXISTS ix_sync_jobs_idempotency")
    op.execute(
        "WITH duplicates AS ("
        "  SELECT id, row_number() OVER (PARTITION BY organization_id, idempotency_key "
        "                                ORDER BY created_at, id) AS ordinal "
        "  FROM sync_jobs WHERE idempotency_key IS NOT NULL"
        ") "
        "UPDATE sync_jobs AS j "
        "SET idempotency_key = left(j.idempotency_key, 145) || ':legacy:' || j.id::text "
        "FROM duplicates AS d "
        "WHERE d.id = j.id AND d.ordinal > 1"
    )
    op.create_index(
        "uq_sync_jobs_idempotency", "sync_jobs",
        ["organization_id", "idempotency_key"], unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_sync_jobs_idempotency", table_name="sync_jobs")
    op.drop_index("ix_sync_jobs_owner_user_id", table_name="sync_jobs")
    op.drop_constraint("fk_sync_jobs_owner_user", "sync_jobs", type_="foreignkey")
    op.drop_column("sync_jobs", "owner_user_id")
    op.create_index("ix_sync_jobs_idempotency_key", "sync_jobs", ["idempotency_key"])
