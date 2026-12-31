"""Durable research ownership roots; unknown historical rows are quarantined.

Revision ID: 0060
Revises: 0059

The downgrade is intentionally refused when private or quarantined rows exist:
dropping these columns would publish their contents to organization readers.
"""
from typing import Sequence, Union
import logging

import sqlalchemy as sa
from alembic import op

revision: str = "0060"
down_revision: Union[str, None] = "0059"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for table in ("knowledge_gaps", "research_projects", "research_questions"):
        op.add_column(table, sa.Column("privacy_state", sa.String(20), nullable=False,
                                       server_default="quarantined"))
        op.add_column(table, sa.Column("owner_user_id", sa.UUID(), nullable=True))
        op.create_check_constraint(f"ck_{table}_privacy_owner", table,
            "(privacy_state = 'private' AND owner_user_id IS NOT NULL) OR "
            "(privacy_state IN ('shared', 'quarantined') AND owner_user_id IS NULL)")
        op.create_index(f"ix_{table}_privacy_owner", table,
                        ["organization_id", "privacy_state", "owner_user_id"])
    conn = op.get_bind()
    # A chat-linked root with conflicting users stays quarantined. A link
    # whose tenant differs from its root is also left quarantined.
    conn.execute(sa.text("""
        UPDATE knowledge_gaps AS g SET privacy_state='private', owner_user_id=link.user_id
        FROM (SELECT knowledge_gap_id, min(user_id::text)::uuid AS user_id,
                     min(organization_id::text)::uuid AS organization_id
              FROM conversation_research_requests WHERE knowledge_gap_id IS NOT NULL
              GROUP BY knowledge_gap_id HAVING count(DISTINCT user_id)=1
                 AND count(DISTINCT organization_id)=1) AS link
        WHERE g.id=link.knowledge_gap_id AND g.organization_id=link.organization_id
    """))
    conn.execute(sa.text("""
        UPDATE research_projects AS p SET privacy_state='private', owner_user_id=link.user_id
        FROM (SELECT research_project_id, min(user_id::text)::uuid AS user_id,
                     min(organization_id::text)::uuid AS organization_id
              FROM conversation_research_requests WHERE research_project_id IS NOT NULL
              GROUP BY research_project_id HAVING count(DISTINCT user_id)=1
                 AND count(DISTINCT organization_id)=1) AS link
        WHERE p.id=link.research_project_id AND p.organization_id=link.organization_id
    """))
    conn.execute(sa.text("""
        UPDATE research_questions AS q SET privacy_state='private', owner_user_id=p.owner_user_id
        FROM research_projects AS p WHERE q.research_project_id=p.id
          AND q.organization_id=p.organization_id AND p.privacy_state='private'
    """))
    # Treat provenance as a connected chain: one ambiguous, cross-tenant or
    # conflicting root quarantines every connected root, never picks an owner.
    conn.execute(sa.text("""
        CREATE TEMP TABLE f1_invalid_roots ON COMMIT DROP AS
        WITH RECURSIVE nodes AS (
            SELECT id, organization_id, owner_user_id, privacy_state FROM knowledge_gaps
            UNION ALL SELECT id, organization_id, owner_user_id, privacy_state FROM research_projects
            UNION ALL SELECT id, organization_id, owner_user_id, privacy_state FROM research_questions
        ), edges AS (
            SELECT id AS a, knowledge_gap_id AS b FROM research_projects WHERE knowledge_gap_id IS NOT NULL
            UNION SELECT id, research_project_id FROM research_questions WHERE research_project_id IS NOT NULL
            UNION SELECT knowledge_gap_id, research_project_id FROM conversation_research_requests
                WHERE knowledge_gap_id IS NOT NULL AND research_project_id IS NOT NULL
        ), invalid AS (
            SELECT id FROM nodes WHERE privacy_state='quarantined'
            UNION SELECT e.a FROM edges e JOIN nodes a ON a.id=e.a LEFT JOIN nodes b ON b.id=e.b
                WHERE b.id IS NULL OR a.organization_id<>b.organization_id
                   OR a.owner_user_id IS DISTINCT FROM b.owner_user_id
            UNION SELECT n.id FROM nodes n JOIN conversation_research_requests r
                ON n.id=r.knowledge_gap_id OR n.id=r.research_project_id
                LEFT JOIN users u ON u.id=r.user_id
                LEFT JOIN conversations c ON c.id=r.conversation_id
                WHERE u.organization_id IS DISTINCT FROM n.organization_id
                   OR c.organization_id IS DISTINCT FROM n.organization_id
                   OR c.user_id IS DISTINCT FROM r.user_id
                   OR r.organization_id IS DISTINCT FROM n.organization_id
        ), affected(id) AS (
            SELECT id FROM invalid
            UNION
            SELECT CASE WHEN e.a=x.id THEN e.b ELSE e.a END
            FROM affected x JOIN edges e ON e.a=x.id OR e.b=x.id
        ) SELECT DISTINCT id FROM affected
    """))
    for table in ("knowledge_gaps", "research_projects", "research_questions"):
        conn.execute(sa.text(f"UPDATE {table} SET privacy_state='quarantined', owner_user_id=NULL "
                             "WHERE id IN (SELECT id FROM f1_invalid_roots)"))
        unresolved = conn.execute(sa.text(
            f"SELECT count(*) FROM {table} WHERE privacy_state='quarantined'"
        )).scalar_one()
        logging.getLogger("alembic.runtime.migration").warning(
            "research ownership backfill: %d %s rows quarantined for review", unresolved, table
        )
    # Future explicit shared creation is the default; historical unknown rows
    # remain quarantined until a separately reviewed classification.
    for table in ("knowledge_gaps", "research_projects", "research_questions"):
        op.alter_column(table, "privacy_state", server_default="shared")


def downgrade() -> None:
    conn = op.get_bind()
    for table in ("knowledge_gaps", "research_projects", "research_questions"):
        count = conn.execute(sa.text(
            f"SELECT count(*) FROM {table} WHERE privacy_state <> 'shared'"
        )).scalar_one()
        if count:
            raise RuntimeError(f"unsafe downgrade refused: {count} non-shared {table}")
    for table in ("research_questions", "research_projects", "knowledge_gaps"):
        op.drop_index(f"ix_{table}_privacy_owner", table_name=table)
        op.drop_constraint(f"ck_{table}_privacy_owner", table_name=table, type_="check")
        op.drop_column(table, "owner_user_id")
        op.drop_column(table, "privacy_state")
