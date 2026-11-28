import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from .schemas import ORMModel


Format = Literal["1080x1080", "1080x1350", "1080x1920"]
CreativeStyle = Literal["Profesional", "Promocional", "Minimalista", "Creativo"]
Intervention = Literal["original", "improved", "ai_creative"]
Networks = Literal["facebook", "instagram", "tiktok"]


class MarketingPromotionWrite(BaseModel):
    title: str = Field(min_length=1, max_length=180)
    description: str = Field(default="", max_length=5000)
    product_id: uuid.UUID | None = None
    price_normal: Decimal | None = Field(default=None, ge=0)
    price_promotional: Decimal | None = Field(default=None, ge=0)
    terms: str = Field(default="", max_length=2000)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    is_active: bool = True
    asset_id: uuid.UUID | None = None
    cta: str = Field(default="", max_length=240)

    @field_validator("ends_at")
    @classmethod
    def end_after_start(cls, value, info):
        start = info.data.get("starts_at")
        if value is not None and start is not None and value <= start:
            raise ValueError("La fecha de vencimiento debe ser posterior al inicio")
        return value


class MarketingPromotionOut(ORMModel):
    id: uuid.UUID
    client_id: uuid.UUID
    title: str
    description: str
    product_id: uuid.UUID | None
    product_name: str | None = None
    price_normal: Decimal | None
    price_promotional: Decimal | None
    terms: str
    starts_at: datetime | None
    ends_at: datetime | None
    is_active: bool
    cta: str
    asset_id: uuid.UUID | None
    image_url: str | None = None
    lifecycle: Literal["active", "scheduled", "expired", "inactive"]


class MarketingAssetOut(ORMModel):
    id: uuid.UUID
    client_id: uuid.UUID
    product_id: uuid.UUID | None
    name: str
    description: str
    filename: str
    mime_type: str
    is_active: bool
    created_at: datetime
    image_url: str
    product_name: str | None = None


class MarketingBrandKitWrite(BaseModel):
    primary_color: str = Field(default="#635BFF", pattern=r"^#[0-9a-fA-F]{6}$")
    secondary_color: str = Field(default="#17213B", pattern=r"^#[0-9a-fA-F]{6}$")
    accent_color: str = Field(default="", pattern=r"^$|^#[0-9a-fA-F]{6}$")
    visual_style: Literal["Profesional", "Minimalista", "Moderno", "Elegante", "Divertido", "Gastronómico"] = "Profesional"
    whatsapp: str = Field(default="", max_length=80)
    address: str = Field(default="", max_length=1000)
    website: str = Field(default="", max_length=255)
    short_brand_text: str = Field(default="", max_length=2000)
    default_cta: str = Field(default="", max_length=240)
    weekly_posts_count: int = Field(default=2, ge=1, le=14)
    auto_publish_without_approval: bool = False
    ai_generation_enabled: bool = False
    ai_monthly_limit: int = Field(default=20, ge=0, le=1000)


class MarketingBrandKitOut(MarketingBrandKitWrite):
    id: uuid.UUID
    client_id: uuid.UUID
    logo_url: str | None = None
    ai_monthly_used: int = 0


class MarketingCapabilitiesOut(BaseModel):
    image_provider_configured: bool
    image_provider: str


class MarketingPostWrite(BaseModel):
    internal_title: str = Field(default="", max_length=180)
    copy: str = Field(default="", max_length=5000)
    cta: str = Field(default="", max_length=240)
    hashtags: str = Field(default="", max_length=1000)
    promotion_id: uuid.UUID | None = None
    product_id: uuid.UUID | None = None
    asset_id: uuid.UUID | None = None
    intervention_level: Intervention = "original"
    format: Format = "1080x1080"
    target_networks: list[Networks] = Field(default_factory=list)
    scheduled_at: datetime | None = None
    source: str = Field(default="", max_length=120)
    campaign: str = Field(default="", max_length=180)
    destinations: list["MarketingPostDestinationWrite"] = Field(default_factory=list, max_length=20)


class MarketingAIGenerationWrite(BaseModel):
    idea: str = Field(min_length=3, max_length=1000)
    post_id: uuid.UUID | None = None
    promotion_id: uuid.UUID | None = None
    product_id: uuid.UUID | None = None
    format: Format = "1080x1080"
    style: CreativeStyle = "Profesional"


class MarketingPostDestinationWrite(BaseModel):
    destination_id: uuid.UUID
    caption: str = Field(default="", max_length=5000)
    publish_mode: Literal["direct", "upload"] = "direct"
    privacy_level: str | None = Field(default=None, max_length=80)
    is_aigc: bool = False
    compliance_confirmed: bool = False


class MarketingPostDestinationOut(ORMModel):
    id: uuid.UUID
    destination_id: uuid.UUID
    network: Networks
    display_name: str
    username: str | None = None
    caption: str
    publish_mode: str
    privacy_level: str | None
    is_aigc: bool
    compliance_confirmed: bool
    status: str
    scheduled_at: datetime | None
    attempts: int
    external_post_id: str | None
    permalink: str | None
    error_code: str | None
    error_message: str | None


class MarketingPostOut(ORMModel):
    id: uuid.UUID
    client_id: uuid.UUID
    promotion_id: uuid.UUID | None
    product_id: uuid.UUID | None
    asset_id: uuid.UUID | None
    internal_title: str
    copy: str
    cta: str
    hashtags: str
    intervention_level: Intervention
    format: Format
    target_networks: list[str]
    scheduled_at: datetime | None
    status: Literal["draft", "pending_approval", "approved", "scheduled", "published", "failed"]
    image_generation_status: Literal["not_required", "pending_generation", "ready", "failed"]
    failure_reason: str | None
    approved_at: datetime | None
    published_at: datetime | None
    source: str
    campaign: str
    publication_id: str
    created_at: datetime
    updated_at: datetime
    image_url: str | None = None
    destinations: list[MarketingPostDestinationOut] = Field(default_factory=list)


class MarketingProductOut(ORMModel):
    id: uuid.UUID
    name: str
    description: str
    price: Decimal
    image_url: str | None
    is_available: bool


class MarketingConnectionOut(BaseModel):
    id: uuid.UUID
    client_id: uuid.UUID
    network: Networks
    status: Literal["not_configured", "not_connected", "connecting", "connected", "insufficient_permissions", "incompatible_account", "token_expired", "review_required", "disconnected", "error"]
    provider: str
    last_error: str | None
    configured: bool
    missing_configuration: list[str]
    review_required: bool
    display_name: str | None
    username: str | None
    granted_scopes: list[str]
    token_expires_at: datetime | None
    last_verified_at: datetime | None
    destinations: list["MarketingSocialDestinationOut"]


class MarketingSocialDestinationOut(BaseModel):
    id: uuid.UUID
    network: Networks
    display_name: str
    username: str | None
    avatar_url: str | None
    account_type: str | None
    status: str
    is_selected: bool
    capabilities: dict


class MarketingOAuthStartOut(BaseModel):
    authorization_url: str
    expires_at: datetime


class MarketingDestinationSelection(BaseModel):
    is_selected: bool


class MarketingPublishConfirmation(BaseModel):
    confirm: bool


class MarketingScheduleRequest(BaseModel):
    scheduled_at: datetime | None = None
    local_date: date | None = None
    local_time: time | None = None
    timezone: str = Field(default="America/Lima", min_length=1, max_length=64)


class MarketingDashboardOut(BaseModel):
    client_id: uuid.UUID
    week_posts: list[MarketingPostOut]
    upcoming_posts: list[MarketingPostOut]
    active_promotions: list[MarketingPromotionOut]
    connected_networks: list[MarketingConnectionOut]
    pending_approval: int
    weekly_target: int


class MarketingCalendarOut(BaseModel):
    posts: list[MarketingPostOut]
    timezone: str
    worker_enabled: bool


class MarketingGenerationOut(BaseModel):
    created: list[MarketingPostOut]
    provider: str
    image_generation_pending: bool
