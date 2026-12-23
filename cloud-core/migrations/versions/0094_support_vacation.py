"""Support vacation assistant configuration and explicit assistant attribution."""
from alembic import op
import sqlalchemy as sa

revision = "0094_support_vacation"
down_revision = "0093_support_ticket_attachments"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("support_vacation", sa.Column("id", sa.Integer, primary_key=True),
                    sa.Column("enabled", sa.Boolean, nullable=False),
                    sa.Column("answers", sa.JSON, nullable=False))
    op.execute("""INSERT INTO support_vacation (id, enabled, answers) VALUES (1, false, '[]')""")
    op.drop_constraint("ck_support_ticket_messages_author_kind", "support_ticket_messages", type_="check")
    op.create_check_constraint("ck_support_ticket_messages_author_kind", "support_ticket_messages",
                               "author_kind IN ('user','platform_admin','assistant')")

def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM support_ticket_messages WHERE author_kind='assistant' LIMIT 1")).first():
        raise RuntimeError("Retain assistant attribution before downgrading.")
    op.drop_constraint("ck_support_ticket_messages_author_kind", "support_ticket_messages", type_="check")
    op.create_check_constraint("ck_support_ticket_messages_author_kind", "support_ticket_messages",
                               "author_kind IN ('user','platform_admin')")
    op.drop_table("support_vacation")
