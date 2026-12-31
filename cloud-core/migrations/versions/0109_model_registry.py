"""Global AI model registry fields (master prompt section 14)."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0109_model_registry"
down_revision = "0108_processing_telemetry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ai_models", sa.Column("model_identifier", sa.String(length=160), nullable=True))
    op.add_column("ai_models", sa.Column("release_date", sa.Date(), nullable=True))
    op.add_column("ai_models", sa.Column("release_info", sa.String(length=500), nullable=True))
    op.add_column("ai_models", sa.Column("output_modalities", postgresql.ARRAY(sa.String(length=20)),
                                          nullable=False, server_default="{}"))
    op.add_column("ai_models", sa.Column("supports_reasoning", sa.Boolean(), nullable=True))
    op.add_column("ai_models", sa.Column("categories", postgresql.ARRAY(sa.String(length=30)),
                                          nullable=False, server_default="{}"))
    op.add_column("ai_models", sa.Column("input_price_per_million", sa.Numeric(14, 6), nullable=True))
    op.add_column("ai_models", sa.Column("output_price_per_million", sa.Numeric(14, 6), nullable=True))
    op.add_column("ai_models", sa.Column("price_currency", sa.String(length=3), nullable=True))
    op.add_column("ai_models", sa.Column("price_source", sa.String(length=300), nullable=True))
    op.add_column("ai_models", sa.Column("price_verified_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("ai_models", sa.Column("availability", sa.String(length=30), nullable=True))
    op.add_column("ai_models", sa.Column("official_source_url", sa.String(length=500), nullable=True))
    op.add_column("ai_models", sa.Column("approval_status", sa.String(length=20),
                                          nullable=False, server_default="pending"))
    op.add_column("ai_models", sa.Column("performance_score", sa.Numeric(8, 3), nullable=True))
    op.add_column("ai_models", sa.Column("performance_source", sa.String(length=300), nullable=True))
    op.add_column("ai_models", sa.Column("popularity_score", sa.Numeric(14, 3), nullable=True))
    op.add_column("ai_models", sa.Column("popularity_source", sa.String(length=300), nullable=True))
    op.create_check_constraint("approval_status", "ai_models",
                               "approval_status IN ('pending','approved','rejected')")


def downgrade() -> None:
    op.drop_constraint("approval_status", "ai_models", type_="check")
    for column in (
        "popularity_source", "popularity_score", "performance_source", "performance_score",
        "approval_status", "official_source_url", "availability", "price_verified_at",
        "price_source", "price_currency", "output_price_per_million", "input_price_per_million",
        "categories", "supports_reasoning", "output_modalities", "release_info",
        "release_date", "model_identifier",
    ):
        op.drop_column("ai_models", column)
