"""Add recoverable leases for stationery processing workers.

Revision ID: 0055_stationery_leases
Revises: 0054_stationery_processing
"""
from alembic import op
import sqlalchemy as sa
revision = "0055_stationery_leases"
down_revision = "0054_stationery_processing"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("stationery_quotation_processing_jobs", sa.Column("lease_owner", sa.String(160)))
    op.add_column("stationery_quotation_processing_jobs", sa.Column("lease_expires_at", sa.DateTime(timezone=True)))
    op.create_index("ix_stationery_processing_claim", "stationery_quotation_processing_jobs", ["status", "lease_expires_at"])

def downgrade():
    op.drop_index("ix_stationery_processing_claim", table_name="stationery_quotation_processing_jobs")
    op.drop_column("stationery_quotation_processing_jobs", "lease_expires_at")
    op.drop_column("stationery_quotation_processing_jobs", "lease_owner")
