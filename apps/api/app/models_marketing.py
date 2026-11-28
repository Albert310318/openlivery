"""Tenant-scoped marketing planning and creative assets.

Marketing deliberately stores commercial facts separately from creative
generation metadata.  The latter can be supplied by a future provider without
allowing generated pixels to become the source of truth for prices or CTAs.
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, JSON, LargeBinary, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base
from .models import new_uuid, now_utc


class MarketingAsset(Base):
    __tablename__ = "marketing_assets"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    agency_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agencies.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("restaurant_menu_products.id", ondelete="SET NULL"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(180))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    filename: Mapped[str] = mapped_column(String(255), default="marketing-image", server_default="marketing-image")
    mime_type: Mapped[str] = mapped_column(String(100))
    image_data: Mapped[bytes] = mapped_column(LargeBinary)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class MarketingPromotion(Base):
    __tablename__ = "marketing_promotions"
    __table_args__ = (
        CheckConstraint("price_normal IS NULL OR price_normal >= 0", name="ck_marketing_promotions_price_normal"),
        CheckConstraint("price_promotional IS NULL OR price_promotional >= 0", name="ck_marketing_promotions_price_promotional"),
        CheckConstraint("ends_at IS NULL OR starts_at IS NULL OR ends_at > starts_at", name="ck_marketing_promotions_dates"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    agency_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agencies.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("restaurant_menu_products.id", ondelete="SET NULL"), nullable=True, index=True)
    asset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("marketing_assets.id", ondelete="SET NULL"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(180))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    price_normal: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    price_promotional: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    terms: Mapped[str] = mapped_column(Text, default="", server_default="")
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    cta: Mapped[str] = mapped_column(String(240), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class MarketingBrandKit(Base):
    __tablename__ = "marketing_brand_kits"
    __table_args__ = (
        UniqueConstraint("client_id", name="uq_marketing_brand_kits_client_id"),
        CheckConstraint("ai_monthly_limit >= 0 AND ai_monthly_limit <= 1000", name="ck_marketing_brand_kits_ai_monthly_limit"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    agency_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agencies.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    logo_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    logo_mime: Mapped[str | None] = mapped_column(String(100), nullable=True)
    primary_color: Mapped[str] = mapped_column(String(7), default="#635BFF", server_default="#635BFF")
    secondary_color: Mapped[str] = mapped_column(String(7), default="#17213B", server_default="#17213B")
    accent_color: Mapped[str] = mapped_column(String(7), default="", server_default="")
    visual_style: Mapped[str] = mapped_column(String(40), default="Profesional", server_default="Profesional")
    whatsapp: Mapped[str] = mapped_column(String(80), default="", server_default="")
    address: Mapped[str] = mapped_column(Text, default="", server_default="")
    website: Mapped[str] = mapped_column(String(255), default="", server_default="")
    short_brand_text: Mapped[str] = mapped_column(Text, default="", server_default="")
    default_cta: Mapped[str] = mapped_column(String(240), default="", server_default="")
    weekly_posts_count: Mapped[int] = mapped_column(Integer, default=2, server_default="2")
    auto_publish_without_approval: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    ai_generation_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    ai_monthly_limit: Mapped[int] = mapped_column(Integer, default=20, server_default="20")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class MarketingAIUsage(Base):
    __tablename__ = "marketing_ai_usage"
    __table_args__ = (
        UniqueConstraint("client_id", "period", name="uq_marketing_ai_usage_client_period"),
        CheckConstraint("generation_count >= 0", name="ck_marketing_ai_usage_nonnegative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    agency_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agencies.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    period: Mapped[str] = mapped_column(String(7), index=True)
    generation_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class MarketingPost(Base):
    __tablename__ = "marketing_posts"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'pending_approval', 'approved', 'scheduled', 'published', 'failed')", name="ck_marketing_posts_status"),
        CheckConstraint("intervention_level IN ('original', 'improved', 'ai_creative')", name="ck_marketing_posts_intervention"),
        CheckConstraint("format IN ('1080x1080', '1080x1350', '1080x1920')", name="ck_marketing_posts_format"),
        CheckConstraint("image_generation_status IN ('not_required', 'pending_generation', 'ready', 'failed')", name="ck_marketing_posts_image_generation_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    agency_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agencies.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    promotion_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("marketing_promotions.id", ondelete="SET NULL"), nullable=True, index=True)
    product_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("restaurant_menu_products.id", ondelete="SET NULL"), nullable=True, index=True)
    asset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("marketing_assets.id", ondelete="SET NULL"), nullable=True, index=True)
    internal_title: Mapped[str] = mapped_column(String(180))
    copy: Mapped[str] = mapped_column(Text, default="", server_default="")
    cta: Mapped[str] = mapped_column(String(240), default="", server_default="")
    hashtags: Mapped[str] = mapped_column(Text, default="", server_default="")
    intervention_level: Mapped[str] = mapped_column(String(20), default="original", server_default="original")
    format: Mapped[str] = mapped_column(String(20), default="1080x1080", server_default="1080x1080")
    target_networks: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="draft", server_default="draft")
    image_generation_status: Mapped[str] = mapped_column(String(24), default="not_required", server_default="not_required")
    image_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    image_mime: Mapped[str | None] = mapped_column(String(100), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source: Mapped[str] = mapped_column(String(120), default="", server_default="")
    campaign: Mapped[str] = mapped_column(String(180), default="", server_default="")
    publication_id: Mapped[str] = mapped_column(String(180), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class MarketingSocialConnection(Base):
    __tablename__ = "marketing_social_connections"
    __table_args__ = (
        UniqueConstraint("client_id", "network", name="uq_marketing_social_connections_client_network"),
        CheckConstraint("network IN ('facebook', 'instagram', 'tiktok')", name="ck_marketing_social_connections_network"),
        CheckConstraint("status IN ('not_configured', 'not_connected', 'connecting', 'connected', 'insufficient_permissions', 'incompatible_account', 'token_expired', 'review_required', 'disconnected', 'error')", name="ck_marketing_social_connections_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    agency_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agencies.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    network: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(30), default="not_connected", server_default="not_connected")
    provider: Mapped[str] = mapped_column(String(80), default="meta", server_default="meta")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    granted_scopes: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    encrypted_access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    encrypted_refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reconnect_required: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    connected_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class MarketingOAuthState(Base):
    __tablename__ = "marketing_oauth_states"
    __table_args__ = (UniqueConstraint("state_hash", name="uq_marketing_oauth_states_hash"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    agency_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agencies.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(20))
    state_hash: Mapped[str] = mapped_column(String(64), index=True)
    encrypted_pkce_verifier: Mapped[str | None] = mapped_column(Text, nullable=True)
    return_path: Mapped[str] = mapped_column(String(255), default="/marketing/networks", server_default="/marketing/networks")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class MarketingSocialDestination(Base):
    __tablename__ = "marketing_social_destinations"
    __table_args__ = (
        UniqueConstraint("connection_id", "network", "platform_account_id", name="uq_marketing_social_destination_account"),
        CheckConstraint("network IN ('facebook', 'instagram', 'tiktok')", name="ck_marketing_social_destinations_network"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    agency_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agencies.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("marketing_social_connections.id", ondelete="CASCADE"), index=True)
    network: Mapped[str] = mapped_column(String(20), index=True)
    platform_account_id: Mapped[str] = mapped_column(String(255))
    page_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ig_business_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str] = mapped_column(String(255))
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    account_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    granted_scopes: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    capabilities: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    encrypted_access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="connected", server_default="connected")
    is_selected: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class MarketingPostDestination(Base):
    __tablename__ = "marketing_post_destinations"
    __table_args__ = (
        UniqueConstraint("post_id", "destination_id", name="uq_marketing_post_destination"),
        UniqueConstraint("idempotency_key", name="uq_marketing_post_destinations_idempotency"),
        CheckConstraint("status IN ('draft', 'pending_approval', 'approved', 'scheduled', 'publishing', 'published', 'failed', 'requires_reconnect', 'needs_user_action', 'cancelled')", name="ck_marketing_post_destinations_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    agency_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agencies.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    post_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("marketing_posts.id", ondelete="CASCADE"), index=True)
    destination_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("marketing_social_destinations.id", ondelete="RESTRICT"), index=True)
    network: Mapped[str] = mapped_column(String(20), index=True)
    caption: Mapped[str] = mapped_column(Text, default="", server_default="")
    publish_mode: Mapped[str] = mapped_column(String(30), default="direct", server_default="direct")
    privacy_level: Mapped[str | None] = mapped_column(String(80), nullable=True)
    is_aigc: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    compliance_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    status: Mapped[str] = mapped_column(String(30), default="draft", server_default="draft", index=True)
    approved_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    idempotency_key: Mapped[str] = mapped_column(String(255))
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    lease_owner: Mapped[str | None] = mapped_column(String(120), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    external_post_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    external_container_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    permalink: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(120), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)


class MarketingPublicationEvent(Base):
    __tablename__ = "marketing_publication_events"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    agency_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agencies.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    post_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("marketing_posts.id", ondelete="CASCADE"), index=True)
    post_destination_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("marketing_post_destinations.id", ondelete="SET NULL"), nullable=True, index=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)
