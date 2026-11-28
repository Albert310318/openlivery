"""Add the tenant-scoped Marketing foundation."""

from alembic import op
import sqlalchemy as sa

from migrations.bridge_helpers import (
    create_check_constraint_if_missing,
    create_foreign_key_if_missing,
    create_index_if_missing,
    create_unique_constraint_if_missing,
    require_columns,
    table_exists,
)


revision = "0045_marketing_module"
down_revision = "0044_user_schema_bridge"
branch_labels = None
depends_on = None


def _create_or_require(table_name, columns, constraints=()):
    if not table_exists(table_name):
        op.create_table(table_name, *columns, *constraints, sa.PrimaryKeyConstraint("id"))
    else:
        require_columns(table_name, [column.name for column in columns if getattr(column, "name", None)])


def upgrade():
    _create_or_require(
        "marketing_assets",
        [
            sa.Column("id", sa.UUID(), nullable=False), sa.Column("agency_id", sa.UUID(), nullable=False),
            sa.Column("client_id", sa.UUID(), nullable=False), sa.Column("product_id", sa.UUID(), nullable=True),
            sa.Column("name", sa.String(180), nullable=False), sa.Column("description", sa.Text(), server_default="", nullable=False),
            sa.Column("filename", sa.String(255), server_default="marketing-image", nullable=False),
            sa.Column("mime_type", sa.String(100), nullable=False), sa.Column("image_data", sa.LargeBinary(), nullable=False),
            sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        ],
    )
    _create_or_require(
        "marketing_promotions",
        [
            sa.Column("id", sa.UUID(), nullable=False), sa.Column("agency_id", sa.UUID(), nullable=False),
            sa.Column("client_id", sa.UUID(), nullable=False), sa.Column("product_id", sa.UUID(), nullable=True),
            sa.Column("asset_id", sa.UUID(), nullable=True), sa.Column("title", sa.String(180), nullable=False),
            sa.Column("description", sa.Text(), server_default="", nullable=False),
            sa.Column("price_normal", sa.Numeric(12, 2), nullable=True), sa.Column("price_promotional", sa.Numeric(12, 2), nullable=True),
            sa.Column("terms", sa.Text(), server_default="", nullable=False), sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True), sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
            sa.Column("cta", sa.String(240), server_default="", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        ],
    )
    _create_or_require(
        "marketing_brand_kits",
        [
            sa.Column("id", sa.UUID(), nullable=False), sa.Column("agency_id", sa.UUID(), nullable=False), sa.Column("client_id", sa.UUID(), nullable=False),
            sa.Column("logo_data", sa.LargeBinary(), nullable=True), sa.Column("logo_mime", sa.String(100), nullable=True),
            sa.Column("primary_color", sa.String(7), server_default="#635BFF", nullable=False), sa.Column("secondary_color", sa.String(7), server_default="#17213B", nullable=False),
            sa.Column("accent_color", sa.String(7), server_default="", nullable=False), sa.Column("visual_style", sa.String(40), server_default="Profesional", nullable=False),
            sa.Column("whatsapp", sa.String(80), server_default="", nullable=False), sa.Column("address", sa.Text(), server_default="", nullable=False),
            sa.Column("website", sa.String(255), server_default="", nullable=False), sa.Column("short_brand_text", sa.String(500), server_default="", nullable=False),
            sa.Column("default_cta", sa.String(240), server_default="", nullable=False), sa.Column("weekly_posts_count", sa.Integer(), server_default="2", nullable=False),
            sa.Column("auto_publish_without_approval", sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        ],
    )
    _create_or_require(
        "marketing_posts",
        [
            sa.Column("id", sa.UUID(), nullable=False), sa.Column("agency_id", sa.UUID(), nullable=False), sa.Column("client_id", sa.UUID(), nullable=False),
            sa.Column("promotion_id", sa.UUID(), nullable=True), sa.Column("product_id", sa.UUID(), nullable=True), sa.Column("asset_id", sa.UUID(), nullable=True),
            sa.Column("internal_title", sa.String(180), nullable=False), sa.Column("copy", sa.Text(), server_default="", nullable=False),
            sa.Column("cta", sa.String(240), server_default="", nullable=False), sa.Column("hashtags", sa.Text(), server_default="", nullable=False),
            sa.Column("intervention_level", sa.String(20), server_default="original", nullable=False), sa.Column("format", sa.String(20), server_default="1080x1080", nullable=False),
            sa.Column("target_networks", sa.JSON(), server_default="[]", nullable=False), sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(24), server_default="draft", nullable=False), sa.Column("image_generation_status", sa.String(24), server_default="not_required", nullable=False),
            sa.Column("image_data", sa.LargeBinary(), nullable=True), sa.Column("image_mime", sa.String(100), nullable=True), sa.Column("failure_reason", sa.Text(), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True), sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("source", sa.String(120), server_default="", nullable=False), sa.Column("campaign", sa.String(180), server_default="", nullable=False),
            sa.Column("publication_id", sa.String(180), server_default="", nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        ],
    )
    _create_or_require(
        "marketing_social_connections",
        [
            sa.Column("id", sa.UUID(), nullable=False), sa.Column("agency_id", sa.UUID(), nullable=False), sa.Column("client_id", sa.UUID(), nullable=False),
            sa.Column("network", sa.String(20), nullable=False), sa.Column("status", sa.String(30), server_default="not_connected", nullable=False),
            sa.Column("provider", sa.String(80), server_default="meta", nullable=False), sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        ],
    )

    for table, name, local, remote, ondelete in (
        ("marketing_assets", "marketing_assets_agency_id_fkey", ["agency_id"], "agencies", "CASCADE"),
        ("marketing_assets", "marketing_assets_client_id_fkey", ["client_id"], "clients", "CASCADE"),
        ("marketing_assets", "marketing_assets_product_id_fkey", ["product_id"], "restaurant_menu_products", "SET NULL"),
        ("marketing_promotions", "marketing_promotions_agency_id_fkey", ["agency_id"], "agencies", "CASCADE"),
        ("marketing_promotions", "marketing_promotions_client_id_fkey", ["client_id"], "clients", "CASCADE"),
        ("marketing_promotions", "marketing_promotions_product_id_fkey", ["product_id"], "restaurant_menu_products", "SET NULL"),
        ("marketing_promotions", "marketing_promotions_asset_id_fkey", ["asset_id"], "marketing_assets", "SET NULL"),
        ("marketing_brand_kits", "marketing_brand_kits_agency_id_fkey", ["agency_id"], "agencies", "CASCADE"),
        ("marketing_brand_kits", "marketing_brand_kits_client_id_fkey", ["client_id"], "clients", "CASCADE"),
        ("marketing_posts", "marketing_posts_agency_id_fkey", ["agency_id"], "agencies", "CASCADE"),
        ("marketing_posts", "marketing_posts_client_id_fkey", ["client_id"], "clients", "CASCADE"),
        ("marketing_posts", "marketing_posts_promotion_id_fkey", ["promotion_id"], "marketing_promotions", "SET NULL"),
        ("marketing_posts", "marketing_posts_product_id_fkey", ["product_id"], "restaurant_menu_products", "SET NULL"),
        ("marketing_posts", "marketing_posts_asset_id_fkey", ["asset_id"], "marketing_assets", "SET NULL"),
        ("marketing_social_connections", "marketing_social_connections_agency_id_fkey", ["agency_id"], "agencies", "CASCADE"),
        ("marketing_social_connections", "marketing_social_connections_client_id_fkey", ["client_id"], "clients", "CASCADE"),
    ):
        create_foreign_key_if_missing(name, table, remote, local, ["id"], ondelete=ondelete)

    for table, name, columns in (
        ("marketing_brand_kits", "uq_marketing_brand_kits_client_id", ["client_id"]),
        ("marketing_social_connections", "uq_marketing_social_connections_client_network", ["client_id", "network"]),
    ):
        create_unique_constraint_if_missing(name, table, columns)

    checks = (
        ("ck_marketing_promotions_price_normal", "marketing_promotions", "price_normal IS NULL OR price_normal >= 0"),
        ("ck_marketing_promotions_price_promotional", "marketing_promotions", "price_promotional IS NULL OR price_promotional >= 0"),
        ("ck_marketing_promotions_dates", "marketing_promotions", "ends_at IS NULL OR starts_at IS NULL OR ends_at > starts_at"),
        ("ck_marketing_posts_status", "marketing_posts", "status IN ('draft', 'pending_approval', 'approved', 'scheduled', 'published', 'failed')"),
        ("ck_marketing_posts_intervention", "marketing_posts", "intervention_level IN ('original', 'improved', 'ai_creative')"),
        ("ck_marketing_posts_format", "marketing_posts", "format IN ('1080x1080', '1080x1350', '1080x1920')"),
        ("ck_marketing_posts_image_generation_status", "marketing_posts", "image_generation_status IN ('not_required', 'pending_generation', 'ready', 'failed')"),
        ("ck_marketing_social_connections_network", "marketing_social_connections", "network IN ('facebook', 'instagram', 'tiktok')"),
        ("ck_marketing_social_connections_status", "marketing_social_connections", "status IN ('not_connected', 'pending_configuration', 'connected', 'error')"),
    )
    for name, table, condition in checks:
        create_check_constraint_if_missing(name, table, condition)

    for table, columns in (
        ("marketing_assets", ["agency_id"]), ("marketing_assets", ["client_id"]), ("marketing_assets", ["product_id"]),
        ("marketing_promotions", ["agency_id"]), ("marketing_promotions", ["client_id"]), ("marketing_promotions", ["product_id"]), ("marketing_promotions", ["asset_id"]),
        ("marketing_brand_kits", ["agency_id"]), ("marketing_brand_kits", ["client_id"]),
        ("marketing_posts", ["agency_id"]), ("marketing_posts", ["client_id"]), ("marketing_posts", ["promotion_id"]), ("marketing_posts", ["product_id"]), ("marketing_posts", ["asset_id"]),
        ("marketing_social_connections", ["agency_id"]), ("marketing_social_connections", ["client_id"]),
    ):
        create_index_if_missing(f"ix_{table}_{columns[0]}", table, columns)


def downgrade():
    for table in ("marketing_social_connections", "marketing_posts", "marketing_brand_kits", "marketing_promotions", "marketing_assets"):
        if table_exists(table):
            op.drop_table(table)
