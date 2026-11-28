"""Persist normalized PRECIOS02 presentation states and physical contents.

Revision ID: 0063_stationery_normalized_catalog_presentations
Revises: 0062_stationery_conversation_drafts
"""

from alembic import op
import sqlalchemy as sa


revision = "0063_stationery_normalized_catalog_presentations"
down_revision = "0062_stationery_conversation_drafts"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("stationery_catalog_presentations", sa.Column("physical_quantity", sa.Integer(), nullable=True))
    op.add_column("stationery_catalog_presentations", sa.Column(
        "catalog_status", sa.String(16), server_default="VALIDADO", nullable=False,
    ))
    op.add_column("stationery_catalog_presentations", sa.Column(
        "observation", sa.Text(), server_default="", nullable=False,
    ))
    op.add_column("stationery_catalog_presentations", sa.Column(
        "unit_sale_registered", sa.Boolean(), server_default=sa.text("false"), nullable=False,
    ))
    op.create_check_constraint(
        "ck_stationery_presentation_catalog_status", "stationery_catalog_presentations",
        "catalog_status IN ('VALIDADO', 'REVISAR', 'SIN STOCK')",
    )


def downgrade():
    op.drop_constraint("ck_stationery_presentation_catalog_status", "stationery_catalog_presentations", type_="check")
    op.drop_column("stationery_catalog_presentations", "unit_sale_registered")
    op.drop_column("stationery_catalog_presentations", "observation")
    op.drop_column("stationery_catalog_presentations", "catalog_status")
    op.drop_column("stationery_catalog_presentations", "physical_quantity")
