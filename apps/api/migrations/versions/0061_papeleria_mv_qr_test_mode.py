"""Add the narrow Papeleria MV QR reception test gate.

Revision ID: 0061_papeleria_mv_qr_test_mode
Revises: 0060_stationery_quotation_agent
"""

from alembic import op
import sqlalchemy as sa


revision = "0061_papeleria_mv_qr_test_mode"
down_revision = "0060_stationery_quotation_agent"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "whatsapp_channels",
        sa.Column("test_mode_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_table(
        "whatsapp_qr_test_receipts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("channel_id", sa.Uuid(), nullable=False),
        sa.Column("external_message_id", sa.String(length=255), nullable=False),
        sa.Column("message_kind", sa.String(length=16), nullable=False),
        sa.Column("has_media", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["channel_id"], ["whatsapp_channels.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("channel_id", "external_message_id", name="uq_whatsapp_qr_test_receipt_message"),
    )
    op.create_index("ix_whatsapp_qr_test_receipts_channel_id", "whatsapp_qr_test_receipts", ["channel_id"])
    # 0062's revision identifier is longer than Alembic's historic 32-char
    # default.  Widen this before Alembic records the next revision.
    op.alter_column("alembic_version", "version_num", existing_type=sa.String(32), type_=sa.String(64), existing_nullable=False)


def downgrade():
    op.drop_index("ix_whatsapp_qr_test_receipts_channel_id", table_name="whatsapp_qr_test_receipts")
    op.drop_table("whatsapp_qr_test_receipts")
    op.drop_column("whatsapp_channels", "test_mode_enabled")
