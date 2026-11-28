"""Add safe inbound collection state to stationery quotations.

Revision ID: 0053_stationery_collection
Revises: 0052_stationery_quotations
"""

from alembic import op
import sqlalchemy as sa


revision = "0053_stationery_collection"
down_revision = "0052_stationery_quotations"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "stationery_quotations",
        sa.Column("collection_status", sa.String(20), server_default="open", nullable=False),
    )
    op.add_column(
        "stationery_quotations",
        sa.Column("collection_closed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_stationery_quotation_collection_status",
        "stationery_quotations",
        "collection_status IN ('open', 'paused', 'closed')",
    )
    op.create_index(
        "uq_stationery_quotation_open_collection",
        "stationery_quotations",
        ["client_id", "seller_id"],
        unique=True,
        postgresql_where=sa.text("collection_status = 'open'"),
    )

    op.add_column("stationery_quotation_sources", sa.Column("is_control", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("stationery_quotation_sources", sa.Column("media_filename", sa.String(255), nullable=True))
    op.drop_constraint("ck_stationery_quote_source_kind", "stationery_quotation_sources", type_="check")
    op.create_check_constraint(
        "ck_stationery_quote_source_kind",
        "stationery_quotation_sources",
        "source_kind IN ('text', 'image', 'document')",
    )
    op.drop_constraint("ck_stationery_quote_event_action", "stationery_quotation_events", type_="check")
    op.create_check_constraint(
        "ck_stationery_quote_event_action",
        "stationery_quotation_events",
        "action IN ('created', 'source_added', 'line_changed', 'submitted_for_review', 'collection_paused', 'collection_reopened', 'approved', 'pdf_registered', 'delivery_prepared', 'delivery_sent', 'delivery_failed')",
    )


def downgrade():
    op.drop_constraint("ck_stationery_quote_event_action", "stationery_quotation_events", type_="check")
    op.create_check_constraint(
        "ck_stationery_quote_event_action",
        "stationery_quotation_events",
        "action IN ('created', 'source_added', 'line_changed', 'submitted_for_review', 'approved', 'pdf_registered', 'delivery_prepared', 'delivery_sent', 'delivery_failed')",
    )
    op.drop_constraint("ck_stationery_quote_source_kind", "stationery_quotation_sources", type_="check")
    op.create_check_constraint(
        "ck_stationery_quote_source_kind", "stationery_quotation_sources", "source_kind IN ('text', 'image')"
    )
    op.drop_column("stationery_quotation_sources", "media_filename")
    op.drop_column("stationery_quotation_sources", "is_control")
    op.drop_index("uq_stationery_quotation_open_collection", table_name="stationery_quotations")
    op.drop_constraint("ck_stationery_quotation_collection_status", "stationery_quotations", type_="check")
    op.drop_column("stationery_quotations", "collection_closed_at")
    op.drop_column("stationery_quotations", "collection_status")
