"""Persist structured stationery drafts per conversation and tenant.

Revision ID: 0062_stationery_conversation_drafts
Revises: 0061_papeleria_mv_qr_test_mode
"""

from alembic import op
import sqlalchemy as sa


revision = "0062_stationery_conversation_drafts"
down_revision = "0061_papeleria_mv_qr_test_mode"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "stationery_conversation_drafts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("catalog_version_id", sa.Uuid(), nullable=False),
        sa.Column("total", sa.Numeric(18, 4), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["catalog_version_id"], ["stationery_catalog_versions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "client_id", name="uq_stationery_conversation_draft_tenant_identity"),
        sa.UniqueConstraint("conversation_id", "client_id", name="uq_stationery_conversation_draft_tenant"),
    )
    op.create_index("ix_stationery_conversation_drafts_client_id", "stationery_conversation_drafts", ["client_id"])
    op.create_index("ix_stationery_conversation_drafts_conversation_id", "stationery_conversation_drafts", ["conversation_id"])
    op.create_index("ix_stationery_conversation_drafts_catalog_version_id", "stationery_conversation_drafts", ["catalog_version_id"])
    op.create_index("ix_stationery_conversation_draft_client_conversation", "stationery_conversation_drafts", ["client_id", "conversation_id"])
    op.create_table(
        "stationery_conversation_draft_lines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("draft_id", sa.Uuid(), nullable=False),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("physical_quantity", sa.Integer(), nullable=False),
        sa.Column("commercial_quantity", sa.Integer(), nullable=False),
        sa.Column("requested_presentation", sa.String(255), nullable=True),
        sa.Column("requested_code", sa.String(180), nullable=True),
        sa.Column("requested_description", sa.Text(), nullable=False),
        sa.Column("requested_brand", sa.String(255), nullable=True),
        sa.Column("selected_code", sa.String(180), nullable=True),
        sa.Column("selected_presentation", sa.String(255), nullable=True),
        sa.Column("presentation_units", sa.Integer(), nullable=True),
        sa.Column("price_per_presentation", sa.Numeric(18, 4), nullable=True),
        sa.Column("subtotal", sa.Numeric(18, 4), server_default="0", nullable=False),
        sa.Column("review_status", sa.String(32), server_default="needs_review", nullable=False),
        sa.Column("included_in_total", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["draft_id", "client_id"], ["stationery_conversation_drafts.id", "stationery_conversation_drafts.client_id"], ondelete="CASCADE", name="fk_stationery_conversation_draft_line_tenant"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("draft_id", "line_number", name="uq_stationery_conversation_draft_line_number"),
        sa.CheckConstraint("physical_quantity > 0", name="ck_stationery_conversation_draft_physical_quantity"),
        sa.CheckConstraint("commercial_quantity > 0", name="ck_stationery_conversation_draft_commercial_quantity"),
        sa.CheckConstraint("price_per_presentation IS NULL OR price_per_presentation >= 0", name="ck_stationery_conversation_draft_price"),
    )
    op.create_index("ix_stationery_conversation_draft_lines_client_id", "stationery_conversation_draft_lines", ["client_id"])
    op.create_index("ix_stationery_conversation_draft_lines_draft_id", "stationery_conversation_draft_lines", ["draft_id"])


def downgrade():
    op.drop_index("ix_stationery_conversation_draft_lines_draft_id", table_name="stationery_conversation_draft_lines")
    op.drop_index("ix_stationery_conversation_draft_lines_client_id", table_name="stationery_conversation_draft_lines")
    op.drop_table("stationery_conversation_draft_lines")
    op.drop_index("ix_stationery_conversation_draft_client_conversation", table_name="stationery_conversation_drafts")
    op.drop_index("ix_stationery_conversation_drafts_catalog_version_id", table_name="stationery_conversation_drafts")
    op.drop_index("ix_stationery_conversation_drafts_conversation_id", table_name="stationery_conversation_drafts")
    op.drop_index("ix_stationery_conversation_drafts_client_id", table_name="stationery_conversation_drafts")
    op.drop_table("stationery_conversation_drafts")
