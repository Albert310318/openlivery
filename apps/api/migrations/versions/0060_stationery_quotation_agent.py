"""Bind WhatsApp-originated stationery quotations to their channel agent.

Revision ID: 0060_stationery_quotation_agent
Revises: 0059_client_commercial_name
"""

from alembic import op
import sqlalchemy as sa


revision = "0060_stationery_quotation_agent"
down_revision = "0059_client_commercial_name"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("stationery_quotations", sa.Column("agent_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_stationery_quotation_agent",
        "stationery_quotations",
        "agents",
        ["agent_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_stationery_quotations_agent_id", "stationery_quotations", ["agent_id"])


def downgrade():
    op.drop_index("ix_stationery_quotations_agent_id", table_name="stationery_quotations")
    op.drop_constraint("fk_stationery_quotation_agent", "stationery_quotations", type_="foreignkey")
    op.drop_column("stationery_quotations", "agent_id")
