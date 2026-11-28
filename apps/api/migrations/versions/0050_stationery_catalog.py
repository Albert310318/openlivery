"""Add tenant-isolated, versioned stationery catalogs.

Revision ID: 0050_stationery_catalog
Revises: 0049_marketing_ai_controls
"""

from alembic import op
import sqlalchemy as sa


revision = "0050_stationery_catalog"
down_revision = "0049_marketing_ai_controls"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "stationery_catalog_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("client_id", sa.UUID(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), server_default="validated", nullable=False),
        sa.Column("source_filename", sa.String(255), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("source_sheet", sa.String(255), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("import_metadata", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_user_id", sa.UUID(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("client_id", "version_number", name="uq_stationery_catalog_client_version"),
        sa.UniqueConstraint("id", "client_id", name="uq_stationery_catalog_version_tenant_identity"),
        sa.CheckConstraint("status IN ('validated', 'active', 'archived')", name="ck_stationery_catalog_version_status"),
    )
    op.create_index("ix_stationery_catalog_versions_client_id", "stationery_catalog_versions", ["client_id"])
    op.create_index("ix_stationery_catalog_versions_created_by_user_id", "stationery_catalog_versions", ["created_by_user_id"])
    op.create_index("ix_stationery_catalog_client_status", "stationery_catalog_versions", ["client_id", "status"])
    op.create_index(
        "uq_stationery_catalog_one_active_per_client",
        "stationery_catalog_versions",
        ["client_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
        sqlite_where=sa.text("status = 'active'"),
    )

    op.create_table(
        "stationery_catalog_items",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("client_id", sa.UUID(), nullable=False),
        sa.Column("catalog_version_id", sa.UUID(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(180), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("description_normalized", sa.Text(), nullable=False),
        sa.Column("brand", sa.String(255), server_default="", nullable=False),
        sa.Column("presentation", sa.String(255), server_default="", nullable=False),
        sa.Column("price", sa.Numeric(18, 4), nullable=False),
        sa.Column("availability_source", sa.String(1), nullable=False),
        sa.Column("is_available", sa.Boolean(), nullable=False),
        sa.Column("source_data", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["catalog_version_id", "client_id"],
            ["stationery_catalog_versions.id", "stationery_catalog_versions.client_id"],
            ondelete="CASCADE",
            name="fk_stationery_item_version_tenant",
        ),
        sa.UniqueConstraint("catalog_version_id", "code", name="uq_stationery_catalog_version_code"),
        sa.UniqueConstraint("id", "client_id", name="uq_stationery_catalog_item_tenant_identity"),
        sa.CheckConstraint("price >= 0", name="ck_stationery_catalog_item_price_nonnegative"),
        sa.CheckConstraint("availability_source IN ('S', 'N')", name="ck_stationery_catalog_item_availability_source"),
    )
    op.create_index("ix_stationery_catalog_items_client_id", "stationery_catalog_items", ["client_id"])
    op.create_index("ix_stationery_catalog_items_catalog_version_id", "stationery_catalog_items", ["catalog_version_id"])
    op.create_index("ix_stationery_item_client_code", "stationery_catalog_items", ["client_id", "code"])
    op.create_index("ix_stationery_item_client_description", "stationery_catalog_items", ["client_id", "description_normalized"])

    op.create_table(
        "stationery_catalog_presentations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("client_id", sa.UUID(), nullable=False),
        sa.Column("item_id", sa.UUID(), nullable=False),
        sa.Column("label", sa.String(40), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("price", sa.Numeric(18, 4), nullable=False),
        sa.Column("position", sa.Integer(), server_default="0", nullable=False),
        sa.Column("source_column", sa.String(80), server_default="", nullable=False),
        sa.Column("source_text", sa.Text(), server_default="", nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["item_id", "client_id"],
            ["stationery_catalog_items.id", "stationery_catalog_items.client_id"],
            ondelete="CASCADE",
            name="fk_stationery_presentation_item_tenant",
        ),
        sa.UniqueConstraint("item_id", "label", "quantity", name="uq_stationery_item_presentation_quantity"),
        sa.CheckConstraint("quantity > 0", name="ck_stationery_presentation_quantity_positive"),
        sa.CheckConstraint("price >= 0", name="ck_stationery_presentation_price_nonnegative"),
    )
    op.create_index("ix_stationery_catalog_presentations_client_id", "stationery_catalog_presentations", ["client_id"])
    op.create_index("ix_stationery_catalog_presentations_item_id", "stationery_catalog_presentations", ["item_id"])
    op.create_index("ix_stationery_presentation_client_label", "stationery_catalog_presentations", ["client_id", "label"])

    op.create_table(
        "stationery_catalog_audit",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("client_id", sa.UUID(), nullable=False),
        sa.Column("catalog_version_id", sa.UUID(), nullable=False),
        sa.Column("item_id", sa.UUID(), nullable=True),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("details", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["catalog_version_id", "client_id"],
            ["stationery_catalog_versions.id", "stationery_catalog_versions.client_id"],
            ondelete="CASCADE",
            name="fk_stationery_audit_version_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["item_id", "client_id"],
            ["stationery_catalog_items.id", "stationery_catalog_items.client_id"],
            ondelete="RESTRICT",
            name="fk_stationery_audit_item_tenant",
        ),
    )
    op.create_index("ix_stationery_catalog_audit_client_id", "stationery_catalog_audit", ["client_id"])
    op.create_index("ix_stationery_catalog_audit_catalog_version_id", "stationery_catalog_audit", ["catalog_version_id"])
    op.create_index("ix_stationery_catalog_audit_item_id", "stationery_catalog_audit", ["item_id"])
    op.create_index("ix_stationery_catalog_audit_created_at", "stationery_catalog_audit", ["created_at"])
    op.create_index("ix_stationery_audit_client_created", "stationery_catalog_audit", ["client_id", "created_at"])


def downgrade():
    op.drop_table("stationery_catalog_audit")
    op.drop_table("stationery_catalog_presentations")
    op.drop_table("stationery_catalog_items")
    op.drop_table("stationery_catalog_versions")
