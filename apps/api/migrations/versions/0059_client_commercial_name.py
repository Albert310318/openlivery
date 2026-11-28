"""Add an optional customer-facing trade name to every client.

Revision ID: 0059_client_commercial_name
Revises: 0058_stationery_delivery_flow
"""

from alembic import op
import sqlalchemy as sa


revision = "0059_client_commercial_name"
down_revision = "0058_stationery_delivery_flow"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("clients", sa.Column("commercial_name", sa.String(length=180), nullable=True))


def downgrade():
    op.drop_column("clients", "commercial_name")
