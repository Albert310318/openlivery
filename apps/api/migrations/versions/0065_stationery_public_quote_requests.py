"""Store the buyer WhatsApp collected by the public stationery form.

Revision ID: 0065_stationery_public_quote_requests
Revises: 0064_stationery_duplicate_presentation_sources
"""
from alembic import op
import sqlalchemy as sa

revision = "0065_stationery_public_quote_requests"
down_revision = "0064_stationery_duplicate_presentation_sources"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("stationery_quotations", sa.Column("buyer_whatsapp_number", sa.String(16), nullable=True))

def downgrade():
    op.drop_column("stationery_quotations", "buyer_whatsapp_number")
