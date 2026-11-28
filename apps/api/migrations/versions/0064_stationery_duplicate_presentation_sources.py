"""Preserve repeated normalized source offers without auto-pricing them.

Revision ID: 0064_stationery_duplicate_presentation_sources
Revises: 0063_stationery_normalized_catalog_presentations
"""

from alembic import op


revision = "0064_stationery_duplicate_presentation_sources"
down_revision = "0063_stationery_normalized_catalog_presentations"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("uq_stationery_item_presentation_quantity", "stationery_catalog_presentations", type_="unique")
    op.create_unique_constraint(
        "uq_stationery_item_presentation_quantity_position", "stationery_catalog_presentations",
        ["item_id", "label", "quantity", "position"],
    )


def downgrade():
    op.drop_constraint("uq_stationery_item_presentation_quantity_position", "stationery_catalog_presentations", type_="unique")
    op.create_unique_constraint(
        "uq_stationery_item_presentation_quantity", "stationery_catalog_presentations",
        ["item_id", "label", "quantity"],
    )
