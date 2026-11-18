"""Durable ownership for planning completion tasks linked to private research.

Revision ID: 0061
Revises: 0060

Historical rows without reliable owner provenance remain quarantined. The
downgrade refuses to erase private or quarantined ownership.
"""
from typing import Sequence, Union
import logging

import sqlalchemy as sa
from alembic import op

revision: str = "0061"
down_revision: Union[str, None] = "0060"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    table = "evidence_completion_tasks"
    op.add_column(table, sa.Column("privacy_state", sa.String(20), nullable=False,
                                   server_default="quarantined"))
    op.add_column(table, sa.Column("owner_user_id", sa.UUID(), nullable=True))
    op.create_check_constraint("privacy_owner", table,
        "(privacy_state = 'private' AND owner_user_id IS NOT NULL) OR "
        "(privacy_state IN ('shared', 'quarantined') AND owner_user_id IS NULL)")
    op.create_index("ix_evidence_completion_tasks_privacy_owner", table,
                    ["organization_id", "privacy_state", "owner_user_id"])
    conn = op.get_bind()
    conn.execute(sa.text("""
        WITH roots AS (
            SELECT e.id, e.knowledge_gap_id, e.research_question_id,
                   g.privacy_state AS gap_state, g.owner_user_id AS gap_owner,
                   q.privacy_state AS question_state, q.owner_user_id AS question_owner
            FROM evidence_completion_tasks AS e
            LEFT JOIN knowledge_gaps AS g ON g.id=e.knowledge_gap_id
                 AND g.organization_id=e.organization_id
            LEFT JOIN research_questions AS q ON q.id=e.research_question_id
                 AND q.organization_id=e.organization_id
        )
        UPDATE evidence_completion_tasks AS e
        SET privacy_state='private', owner_user_id=COALESCE(r.gap_owner, r.question_owner)
        FROM roots AS r WHERE e.id=r.id
          AND (r.gap_owner IS NOT NULL OR r.question_owner IS NOT NULL)
          AND (r.knowledge_gap_id IS NULL OR r.gap_state IN ('shared','private'))
          AND (r.research_question_id IS NULL OR r.question_state IN ('shared','private'))
          AND (r.gap_owner IS NULL OR r.question_owner IS NULL OR r.gap_owner=r.question_owner)
    """))
    unresolved = conn.execute(sa.text(
        "SELECT count(*) FROM evidence_completion_tasks WHERE privacy_state='quarantined'"
    )).scalar_one()
    logging.getLogger("alembic.runtime.migration").warning(
        "research ownership backfill: %d evidence completion tasks quarantined for review", unresolved
    )
    op.alter_column(table, "privacy_state", server_default="shared")


def downgrade() -> None:
    table = "evidence_completion_tasks"
    count = op.get_bind().execute(sa.text(
        "SELECT count(*) FROM evidence_completion_tasks WHERE privacy_state <> 'shared'"
    )).scalar_one()
    if count:
        raise RuntimeError(f"unsafe downgrade refused: {count} non-shared evidence completion tasks")
    op.drop_index("ix_evidence_completion_tasks_privacy_owner", table_name=table)
    op.drop_constraint("privacy_owner", table_name=table, type_="check")
    op.drop_column(table, "owner_user_id")
    op.drop_column(table, "privacy_state")
