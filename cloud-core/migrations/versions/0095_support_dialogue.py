"""Select the paying platform routing policy for vacation conversations."""
from alembic import op
import sqlalchemy as sa

revision = "0095_support_dialogue"
down_revision = "0094_support_vacation"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("support_vacation", sa.Column("policy_id", sa.Uuid(), sa.ForeignKey("ai_routing_policies.id", ondelete="SET NULL")))
    op.add_column("support_vacation", sa.Column("generation", sa.Integer(), nullable=False, server_default="0"))

def downgrade():
    op.drop_column("support_vacation", "generation")
    op.drop_column("support_vacation", "policy_id")
