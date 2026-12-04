"""Explicit source membership before processing starts."""
from alembic import op

revision = "0086"
down_revision = "0085"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE knowledge_source_list (
            knowledge_id uuid NOT NULL REFERENCES knowledge_objects(id) ON DELETE CASCADE,
            source_id uuid NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
            added_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (knowledge_id, source_id)
        )
    """)


def downgrade():
    op.drop_table("knowledge_source_list")
