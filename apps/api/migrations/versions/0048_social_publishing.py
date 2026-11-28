"""Secure tenant-scoped OAuth connections and per-destination publishing."""

from alembic import op
import sqlalchemy as sa


revision = "0048_social_publishing"
down_revision = "0047_legal_documents"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_marketing_social_connections_status", "marketing_social_connections", type_="check")
    op.execute("UPDATE marketing_social_connections SET status = 'not_configured' WHERE status = 'pending_configuration'")
    op.create_check_constraint(
        "ck_marketing_social_connections_status", "marketing_social_connections",
        "status IN ('not_configured', 'not_connected', 'connecting', 'connected', 'insufficient_permissions', 'incompatible_account', 'token_expired', 'review_required', 'disconnected', 'error')",
    )
    op.alter_column("marketing_social_connections", "status", server_default="not_connected")
    for column in (
        sa.Column("provider_user_id", sa.String(255), nullable=True),
        sa.Column("display_name", sa.String(255), nullable=True),
        sa.Column("username", sa.String(255), nullable=True),
        sa.Column("avatar_url", sa.Text(), nullable=True),
        sa.Column("granted_scopes", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("encrypted_access_token", sa.Text(), nullable=True),
        sa.Column("encrypted_refresh_token", sa.Text(), nullable=True),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reconnect_required", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("connected_by_user_id", sa.UUID(), nullable=True),
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    ):
        op.add_column("marketing_social_connections", column)
    op.create_foreign_key("fk_marketing_social_connections_connected_by", "marketing_social_connections", "users", ["connected_by_user_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_marketing_social_connections_connected_by_user_id", "marketing_social_connections", ["connected_by_user_id"])

    op.create_table(
        "marketing_oauth_states",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("agency_id", sa.UUID(), sa.ForeignKey("agencies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.UUID(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("state_hash", sa.String(64), nullable=False),
        sa.Column("encrypted_pkce_verifier", sa.Text(), nullable=True),
        sa.Column("return_path", sa.String(255), server_default="/marketing/networks", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("state_hash", name="uq_marketing_oauth_states_hash"),
    )
    for col in ("agency_id", "client_id", "user_id", "state_hash", "expires_at"):
        op.create_index(f"ix_marketing_oauth_states_{col}", "marketing_oauth_states", [col])

    op.create_table(
        "marketing_social_destinations",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("agency_id", sa.UUID(), sa.ForeignKey("agencies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.UUID(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("connection_id", sa.UUID(), sa.ForeignKey("marketing_social_connections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("network", sa.String(20), nullable=False),
        sa.Column("platform_account_id", sa.String(255), nullable=False),
        sa.Column("page_id", sa.String(255), nullable=True),
        sa.Column("ig_business_id", sa.String(255), nullable=True),
        sa.Column("display_name", sa.String(255), nullable=False),
        sa.Column("username", sa.String(255), nullable=True),
        sa.Column("avatar_url", sa.Text(), nullable=True),
        sa.Column("account_type", sa.String(80), nullable=True),
        sa.Column("granted_scopes", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("capabilities", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("encrypted_access_token", sa.Text(), nullable=True),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(30), server_default="connected", nullable=False),
        sa.Column("is_selected", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("connection_id", "network", "platform_account_id", name="uq_marketing_social_destination_account"),
        sa.CheckConstraint("network IN ('facebook', 'instagram', 'tiktok')", name="ck_marketing_social_destinations_network"),
    )
    for col in ("agency_id", "client_id", "connection_id", "network"):
        op.create_index(f"ix_marketing_social_destinations_{col}", "marketing_social_destinations", [col])

    op.create_table(
        "marketing_post_destinations",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("agency_id", sa.UUID(), sa.ForeignKey("agencies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.UUID(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("post_id", sa.UUID(), sa.ForeignKey("marketing_posts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("destination_id", sa.UUID(), sa.ForeignKey("marketing_social_destinations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("network", sa.String(20), nullable=False),
        sa.Column("caption", sa.Text(), server_default="", nullable=False),
        sa.Column("publish_mode", sa.String(30), server_default="direct", nullable=False),
        sa.Column("privacy_level", sa.String(80), nullable=True),
        sa.Column("is_aigc", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("compliance_confirmed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("status", sa.String(30), server_default="draft", nullable=False),
        sa.Column("approved_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_owner", sa.String(120), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("external_post_id", sa.String(255), nullable=True),
        sa.Column("external_container_id", sa.String(255), nullable=True),
        sa.Column("permalink", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(120), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("approved_by_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("post_id", "destination_id", name="uq_marketing_post_destination"),
        sa.UniqueConstraint("idempotency_key", name="uq_marketing_post_destinations_idempotency"),
        sa.CheckConstraint("status IN ('draft', 'pending_approval', 'approved', 'scheduled', 'publishing', 'published', 'failed', 'requires_reconnect', 'needs_user_action', 'cancelled')", name="ck_marketing_post_destinations_status"),
    )
    for col in ("agency_id", "client_id", "post_id", "destination_id", "network", "status", "scheduled_at", "next_attempt_at"):
        op.create_index(f"ix_marketing_post_destinations_{col}", "marketing_post_destinations", [col])

    op.create_table(
        "marketing_publication_events",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("agency_id", sa.UUID(), sa.ForeignKey("agencies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.UUID(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("post_id", sa.UUID(), sa.ForeignKey("marketing_posts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("post_destination_id", sa.UUID(), sa.ForeignKey("marketing_post_destinations.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actor_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("event_type", sa.String(80), nullable=False),
        sa.Column("details", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for col in ("agency_id", "client_id", "post_id", "post_destination_id", "event_type", "created_at"):
        op.create_index(f"ix_marketing_publication_events_{col}", "marketing_publication_events", [col])


def downgrade():
    op.drop_table("marketing_publication_events")
    op.drop_table("marketing_post_destinations")
    op.drop_table("marketing_social_destinations")
    op.drop_table("marketing_oauth_states")
    op.drop_index("ix_marketing_social_connections_connected_by_user_id", table_name="marketing_social_connections")
    op.drop_constraint("fk_marketing_social_connections_connected_by", "marketing_social_connections", type_="foreignkey")
    for column in (
        "revoked_at", "last_verified_at", "connected_by_user_id", "reconnect_required", "token_expires_at",
        "encrypted_refresh_token", "encrypted_access_token", "granted_scopes", "avatar_url", "username",
        "display_name", "provider_user_id",
    ):
        op.drop_column("marketing_social_connections", column)
    op.drop_constraint("ck_marketing_social_connections_status", "marketing_social_connections", type_="check")
    op.execute("UPDATE marketing_social_connections SET status = 'not_connected' WHERE status NOT IN ('not_connected', 'connected', 'error')")
    op.create_check_constraint("ck_marketing_social_connections_status", "marketing_social_connections", "status IN ('not_connected', 'pending_configuration', 'connected', 'error')")
    op.alter_column("marketing_social_connections", "status", server_default="not_connected")
