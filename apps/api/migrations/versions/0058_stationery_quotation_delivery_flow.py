"""Stage 6 conversation state and safe delivery outcomes.

Revision ID: 0058_stationery_delivery_flow
Revises: 0057_stationery_buyer_details
"""
from alembic import op
import sqlalchemy as sa

revision = "0058_stationery_delivery_flow"
down_revision = "0057_stationery_buyer_details"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("stationery_quotations", sa.Column("buyer_collection_step", sa.String(16), nullable=True))
    op.create_check_constraint("ck_stationery_quote_buyer_step", "stationery_quotations", "buyer_collection_step IS NULL OR buyer_collection_step IN ('name', 'document', 'validity')")
    op.drop_constraint("ck_stationery_quote_delivery_status", "stationery_quotation_deliveries", type_="check")
    op.create_check_constraint("ck_stationery_quote_delivery_status", "stationery_quotation_deliveries", "status IN ('pending', 'sent', 'failed', 'unknown')")
    op.drop_constraint("ck_stationery_quote_event_action", "stationery_quotation_events", type_="check")
    op.create_check_constraint("ck_stationery_quote_event_action", "stationery_quotation_events", "action IN ('created', 'source_added', 'line_changed', 'submitted_for_review', 'collection_paused', 'collection_reopened', 'buyer_data_requested', 'buyer_data_submitted', 'buyer_data_confirmed', 'approved', 'pdf_registered', 'delivery_prepared', 'delivery_sent', 'delivery_failed', 'delivery_unknown')")

def downgrade():
    op.drop_constraint("ck_stationery_quote_event_action", "stationery_quotation_events", type_="check")
    op.create_check_constraint("ck_stationery_quote_event_action", "stationery_quotation_events", "action IN ('created', 'source_added', 'line_changed', 'submitted_for_review', 'collection_paused', 'collection_reopened', 'buyer_data_requested', 'buyer_data_submitted', 'buyer_data_confirmed', 'approved', 'pdf_registered', 'delivery_prepared', 'delivery_sent', 'delivery_failed')")
    op.drop_constraint("ck_stationery_quote_delivery_status", "stationery_quotation_deliveries", type_="check")
    op.create_check_constraint("ck_stationery_quote_delivery_status", "stationery_quotation_deliveries", "status IN ('pending', 'sent', 'failed')")
    op.drop_constraint("ck_stationery_quote_buyer_step", "stationery_quotations", type_="check")
    op.drop_column("stationery_quotations", "buyer_collection_step")
