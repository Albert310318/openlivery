"""Per-company Marketing AI enablement and monthly usage limits."""

from alembic import op
import sqlalchemy as sa


revision = "0049_marketing_ai_controls"
down_revision = "0048_social_publishing"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("marketing_brand_kits", sa.Column("ai_generation_enabled", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("marketing_brand_kits", sa.Column("ai_monthly_limit", sa.Integer(), server_default="20", nullable=False))
    op.create_check_constraint("ck_marketing_brand_kits_ai_monthly_limit", "marketing_brand_kits", "ai_monthly_limit >= 0 AND ai_monthly_limit <= 1000")
    op.create_table(
        "marketing_ai_usage",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("agency_id", sa.UUID(), sa.ForeignKey("agencies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.UUID(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("period", sa.String(7), nullable=False),
        sa.Column("generation_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("client_id", "period", name="uq_marketing_ai_usage_client_period"),
        sa.CheckConstraint("generation_count >= 0", name="ck_marketing_ai_usage_nonnegative"),
    )
    op.create_index("ix_marketing_ai_usage_agency_id", "marketing_ai_usage", ["agency_id"])
    op.create_index("ix_marketing_ai_usage_client_id", "marketing_ai_usage", ["client_id"])
    op.create_index("ix_marketing_ai_usage_period", "marketing_ai_usage", ["period"])


def downgrade():
    op.drop_table("marketing_ai_usage")
    op.drop_constraint("ck_marketing_brand_kits_ai_monthly_limit", "marketing_brand_kits", type_="check")
    op.drop_column("marketing_brand_kits", "ai_monthly_limit")
    op.drop_column("marketing_brand_kits", "ai_generation_enabled")
