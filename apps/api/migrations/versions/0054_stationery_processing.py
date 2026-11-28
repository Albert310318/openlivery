"""Persist deferred stationery quotation processing.

Revision ID: 0054_stationery_processing
Revises: 0053_stationery_collection
"""
from alembic import op
import sqlalchemy as sa

revision = "0054_stationery_processing"
down_revision = "0053_stationery_collection"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("stationery_quotation_extractions",
        sa.Column("id", sa.UUID(), primary_key=True), sa.Column("client_id", sa.UUID(), nullable=False), sa.Column("quotation_id", sa.UUID(), nullable=False), sa.Column("source_id", sa.UUID(), nullable=False), sa.Column("status", sa.String(20), nullable=False, server_default="pending"), sa.Column("extraction", sa.JSON(), nullable=False, server_default="{}"), sa.Column("error", sa.Text()), sa.Column("processed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("source_id", name="uq_stationery_quote_extraction_source"), sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"), sa.ForeignKeyConstraint(["source_id"], ["stationery_quotation_sources.id"], ondelete="CASCADE"), sa.ForeignKeyConstraint(["quotation_id", "client_id"], ["stationery_quotations.id", "stationery_quotations.client_id"], ondelete="CASCADE", name="fk_stationery_quote_extraction_tenant"))
    op.create_table("stationery_quotation_processing_jobs",
        sa.Column("id", sa.UUID(), primary_key=True), sa.Column("client_id", sa.UUID(), nullable=False), sa.Column("quotation_id", sa.UUID(), nullable=False), sa.Column("revision", sa.Integer(), nullable=False), sa.Column("status", sa.String(20), nullable=False, server_default="pending"), sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"), sa.Column("error", sa.Text()), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("quotation_id", "revision", name="uq_stationery_quote_processing_revision"), sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"), sa.ForeignKeyConstraint(["quotation_id", "client_id"], ["stationery_quotations.id", "stationery_quotations.client_id"], ondelete="CASCADE", name="fk_stationery_quote_processing_tenant"))

def downgrade():
    op.drop_table("stationery_quotation_processing_jobs")
    op.drop_table("stationery_quotation_extractions")
