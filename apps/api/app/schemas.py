import uuid
from datetime import datetime
from typing import Literal

from pydantic import AliasPath, BaseModel, ConfigDict, EmailStr, Field


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class RegisterRequest(BaseModel):
    agency_name: str = Field(min_length=2, max_length=180)
    industry: str = Field(default="", max_length=160)
    whatsapp: str | None = Field(default=None, max_length=80)
    name: str = Field(min_length=2, max_length=160)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    legal_accepted: bool = False
    terms_version: str | None = Field(default=None, max_length=80)
    privacy_version: str | None = Field(default=None, max_length=80)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class UnifiedLoginOut(BaseModel):
    principal_type: Literal["admin", "portal"]
    redirect_to: str


class PortalVerificationPending(BaseModel):
    status: Literal["verification_required"] = "verification_required"
    masked_email: str
    retry_after: int
    verification_type: Literal["user"] | None = None


class PortalVerificationConfirm(BaseModel):
    code: str = Field(pattern=r"^[0-9]{6}$")


class PasswordRecoveryRequest(BaseModel):
    email: EmailStr


class PasswordRecoveryReset(BaseModel):
    new_password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)


class AgencyOut(ORMModel):
    id: uuid.UUID
    name: str
    slug: str
    brand_color: str
    logo_url: str | None = None


class AgencyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=180)
    slug: str | None = Field(default=None, min_length=2, max_length=180)
    brand_color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")


class LegalSettingsUpdate(BaseModel):
    trade_name: str = Field(min_length=2, max_length=180)
    public_legal_name: str | None = Field(default=None, max_length=240)
    public_tax_id: str | None = Field(default=None, max_length=30)
    public_address: str | None = Field(default=None, max_length=1000)
    public_privacy_email: EmailStr | None = None
    public_support_email: EmailStr | None = None
    internal_notes: str = Field(default="", max_length=4000)
    review_status: Literal["pending", "reviewed"] = "pending"


class LegalDocumentUpdate(BaseModel):
    version: str = Field(min_length=3, max_length=80, pattern=r"^[A-Za-z0-9._-]+$")
    status: Literal["draft", "pending_review", "published"]


class UserOut(ORMModel):
    id: uuid.UUID
    name: str
    email: EmailStr
    role: str
    is_vendiq_admin: bool
    agency: AgencyOut
    restaurant_role: str | None = None
    restaurant_client_id: uuid.UUID | None = None
    restaurant_client_name: str | None = None
    access_profile: Literal["agency", "restaurant", "stationery"] = "agency"
    stationery_client_ids: list[uuid.UUID] = Field(default_factory=list)
    stationery_client_name: str | None = None
    email_verification_pending: bool = False


class ClientBase(BaseModel):
    name: str = Field(min_length=1, max_length=180)
    commercial_name: str | None = Field(default=None, max_length=180)
    industry: str = Field(default="", max_length=160)
    description: str = ""
    general_context: str = ""
    is_active: bool = True


class ClientCreate(ClientBase):
    pass


class ClientUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=180)
    commercial_name: str | None = Field(default=None, max_length=180)
    industry: str | None = None
    description: str | None = None
    general_context: str | None = None
    is_active: bool | None = None
    sales_advisor_phone: str | None = Field(default=None, max_length=80)


class ClientPortalUpdate(BaseModel):
    portal_enabled: bool | None = None
    portal_slug: str | None = Field(default=None, min_length=2, max_length=180)
    portal_title: str | None = Field(default=None, max_length=180)
    portal_email: EmailStr | None = None
    portal_password: str | None = Field(default=None, min_length=8, max_length=128)


class AgentSummary(ORMModel):
    id: uuid.UUID
    name: str
    description: str
    is_active: bool


class ClientOut(ORMModel):
    id: uuid.UUID
    name: str
    commercial_name: str | None
    industry: str
    description: str
    general_context: str
    is_active: bool
    portal_slug: str
    portal_enabled: bool
    portal_title: str
    portal_email: EmailStr | None
    portal_email_verified_at: datetime | None
    portal_password_configured: bool
    portal_domain: str | None
    portal_domain_verified: bool
    sales_advisor_phone: str | None
    created_at: datetime
    updated_at: datetime
    agents: list[AgentSummary] = []


class ClientDomainSet(BaseModel):
    # A DNS hostname, e.g. "chat.brand.com". Lowercased and validated as a host.
    # No look-around: pydantic v2's regex engine does not support it.
    domain: str = Field(
        min_length=3,
        max_length=255,
        pattern=r"^([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$",
    )


class ClientDomainOut(BaseModel):
    domain: str | None
    verified: bool
    # DNS records the operator/client must create.
    txt_host: str | None
    txt_value: str | None


class ProviderKeyUpdate(BaseModel):
    api_key: str = Field(min_length=1)


class ProviderOut(BaseModel):
    provider: str
    label: str
    configured: bool
    api_key_masked: str = ""


class AgentBase(BaseModel):
    client_id: uuid.UUID
    name: str = Field(min_length=1, max_length=180)
    description: str = ""
    instructions: str = ""
    personality: str = ""
    brief_summary: str = ""
    brief_products: str = ""
    brief_audience: str = ""
    brief_policies: str = ""
    brief_goal: str = ""
    brief_dos: str = ""
    brief_donts: str = ""
    model: str = ""
    provider: str = Field(default="openai", pattern=r"^(openai|anthropic)$")
    timezone: str = Field(default="UTC", max_length=64)
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(default=2048, ge=1, le=32000)
    memory_limit: int = Field(default=30, ge=0, le=200)
    image_enabled: bool = False
    image_model: str = Field(default="", max_length=180)
    audio_enabled: bool = False
    audio_model: str = Field(default="whisper-1", max_length=180)
    widget_enabled: bool = False
    widget_greeting: str = Field(default="", max_length=2000)
    widget_color: str = Field(default="", max_length=20)
    widget_position: str = Field(default="right", pattern=r"^(right|left)$")
    is_active: bool = True


class AgentCreate(AgentBase):
    pass


class AgentUpdate(BaseModel):
    client_id: uuid.UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=180)
    description: str | None = None
    instructions: str | None = None
    personality: str | None = None
    brief_summary: str | None = None
    brief_products: str | None = None
    brief_audience: str | None = None
    brief_policies: str | None = None
    brief_goal: str | None = None
    brief_dos: str | None = None
    brief_donts: str | None = None
    model: str | None = None
    provider: str | None = Field(default=None, pattern=r"^(openai|anthropic)$")
    timezone: str | None = Field(default=None, max_length=64)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1, le=32000)
    memory_limit: int | None = Field(default=None, ge=0, le=200)
    image_enabled: bool | None = None
    image_model: str | None = Field(default=None, max_length=180)
    audio_enabled: bool | None = None
    audio_model: str | None = Field(default=None, max_length=180)
    widget_enabled: bool | None = None
    widget_greeting: str | None = Field(default=None, max_length=2000)
    widget_color: str | None = Field(default=None, max_length=20)
    widget_position: str | None = Field(default=None, pattern=r"^(right|left)$")
    is_active: bool | None = None


class AgentOut(ORMModel):
    id: uuid.UUID
    client_id: uuid.UUID
    provider: str
    name: str
    description: str
    instructions: str
    personality: str
    brief_summary: str
    brief_products: str
    brief_audience: str
    brief_policies: str
    brief_goal: str
    brief_dos: str
    brief_donts: str
    model: str
    timezone: str
    manual_context: str
    temperature: float
    max_tokens: int
    memory_limit: int
    image_enabled: bool
    image_model: str
    audio_enabled: bool
    audio_model: str
    widget_enabled: bool
    widget_public_id: str
    widget_greeting: str
    widget_color: str
    widget_position: str
    is_active: bool
    created_at: datetime
    updated_at: datetime
    client: ClientOut


class ManualContextRequest(BaseModel):
    manual_context: str


class QAPairCreate(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    answer: str = Field(min_length=1, max_length=8000)


class QAPairOut(ORMModel):
    id: uuid.UUID
    question: str
    answer: str


class ModelCatalogOut(BaseModel):
    id: str
    provider: str
    label: str
    family: str
    context_window: int
    max_output_tokens: int
    supports_tools: bool
    supports_vision: bool
    input_price_per_1k: float
    output_price_per_1k: float
    badge: str = ""
    note: str = ""


class DocumentOut(ORMModel):
    id: uuid.UUID
    filename: str
    status: str
    error_message: str | None
    created_at: datetime
    character_count: int = 0


class ConversationCreate(BaseModel):
    agent_id: uuid.UUID


class ConversationOut(ORMModel):
    id: uuid.UUID
    client_id: uuid.UUID
    agent_id: uuid.UUID
    title: str
    mode: str
    channel: str
    external_chat_id: str | None = None
    contact_name: str | None = None
    created_at: datetime
    updated_at: datetime
    preview: str = ""


class SourceOut(BaseModel):
    id: str
    filename: str
    excerpt: str = ""


class MessageOut(ORMModel):
    id: uuid.UUID
    role: str
    content: str
    sources: list[dict] = []
    tool_calls: list[dict] | None = None
    sender_type: str
    sender_name: str | None
    external_message_id: str | None = None
    media_kind: str | None = None
    media_mime: str | None = None
    media_filename: str | None = None
    media_url: str | None = None
    created_at: datetime


class ConversationLeadOut(ORMModel):
    id: uuid.UUID
    name: str | None
    phone: str | None
    email: str | None
    interest: str | None
    budget: str | None
    preferred_contact_time: str | None
    status: str


class ConversationDetail(ConversationOut):
    messages: list[MessageOut] = []
    lead: ConversationLeadOut | None = Field(default=None, validation_alias=AliasPath("lead_link", "lead"))


class ConversationInboxOut(BaseModel):
    id: uuid.UUID
    agent_id: uuid.UUID
    agent_name: str
    client_id: uuid.UUID
    title: str
    contact_name: str | None = None
    channel: str
    mode: str
    preview: str = ""
    unread: bool = False
    unread_count: int = 0
    updated_at: datetime


class SendMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=50000)


class ConversationModeUpdate(BaseModel):
    mode: str = Field(pattern=r"^(ai|human)$")


class PortalLoginRequest(BaseModel):
    email: EmailStr
    password: str


class PortalPublicOut(BaseModel):
    client_name: str
    portal_title: str
    portal_slug: str
    agency_name: str
    agency_brand_color: str
    agency_logo_url: str | None


class PortalSessionOut(BaseModel):
    client_id: uuid.UUID
    client_name: str
    portal_slug: str
    agency_name: str


class PortalSummaryOut(BaseModel):
    client_name: str
    industry: str
    description: str
    is_active: bool
    agents: int
    active_agents: int
    conversations: int
    leads: int
    channels: int
    connected_channels: int


class PortalChannelOut(BaseModel):
    type: str
    status: str
    display_name: str | None
    phone_number: str | None
    is_enabled: bool


class DashboardFollowUp(BaseModel):
    id: uuid.UUID
    name: str | None
    interest: str | None
    next_follow_up_at: datetime
    is_overdue: bool


class DashboardOut(BaseModel):
    clients: int
    active_clients: int
    agents: int
    active_agents: int
    conversations: int
    channels: int
    connected_channels: int
    recent_agents: list[AgentSummary]
    total_leads: int
    leads_by_status: dict[str, int]
    conversion_rate: float
    pending_follow_ups: list[DashboardFollowUp]


class DailyPoint(BaseModel):
    date: str
    count: int


class TopAgent(BaseModel):
    id: uuid.UUID
    name: str
    conversations: int


class ModelUsage(BaseModel):
    model: str
    input_tokens: int
    output_tokens: int


class DashboardMetrics(BaseModel):
    messages: int
    human_conversations: int
    by_channel: dict[str, int]
    daily_conversations: list[DailyPoint]
    top_agents: list[TopAgent]
    tokens_in: int
    tokens_out: int
    usage_by_model: list[ModelUsage]


class WhatsAppChannelUpdate(BaseModel):
    agent_id: uuid.UUID


class WhatsAppChannelTestModeUpdate(BaseModel):
    enabled: bool


class WhatsAppChannelOut(ORMModel):
    id: uuid.UUID
    client_id: uuid.UUID
    agent_id: uuid.UUID
    status: str
    phone_number: str | None
    display_name: str | None
    qr_code: str | None = None
    last_error: str | None
    is_enabled: bool
    test_mode_enabled: bool = False
    has_session: bool = False
    last_connected_at: datetime | None
    created_at: datetime
    updated_at: datetime


class WhatsAppInternalAuth(BaseModel):
    auth_state: dict


class WhatsAppInternalStatus(BaseModel):
    status: str = Field(pattern=r"^(disconnected|connecting|qr|connected|reconnecting|error)$")
    phone_number: str | None = None
    display_name: str | None = None
    qr_code: str | None = None
    error: str | None = None


class WidgetConfigOut(BaseModel):
    title: str
    greeting: str
    color: str
    position: str
    agency_name: str
    agency_logo_url: str | None = None


class WidgetMessageIn(BaseModel):
    session_id: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=8000)


class WidgetMessageOut(BaseModel):
    role: str
    content: str
    media_url: str | None = None
    media_filename: str | None = None


class WidgetReply(BaseModel):
    mode: str
    reply: str | None = None
    messages: list[WidgetMessageOut] = []
    media_url: str | None = None
    media_filename: str | None = None


class WhatsAppInbound(BaseModel):
    external_message_id: str = Field(min_length=1, max_length=255)
    remote_jid: str = Field(min_length=1, max_length=255)
    trusted_sender_jid: str | None = Field(default=None, max_length=255)
    message_timestamp: datetime | None = None
    is_historical: bool = False
    sender_name: str | None = Field(default=None, max_length=180)
    text: str = Field(default="", max_length=50000)
    # Optional media (base64) for voice notes / images, processed by the agent's
    # audio/image capabilities before reaching the model.
    media_kind: str | None = Field(default=None, pattern=r"^(image|audio|document)$")
    media_base64: str | None = None
    media_mime: str | None = Field(default=None, max_length=100)
    media_filename: str | None = Field(default=None, max_length=255)


class WhatsAppInboundResult(BaseModel):
    accepted: bool
    reply: str | None = None
    conversation_id: uuid.UUID | None = None
    mode: str | None = None
    outbound_message_id: uuid.UUID | None = None
    delivery_id: uuid.UUID | None = None
    welcome_flyer_message_id: uuid.UUID | None = None
    welcome_flyer_data: str | None = None
    welcome_flyer_mime: str | None = None
    welcome_flyer_caption: str | None = None


class WhatsAppOutboundConfirm(BaseModel):
    message_id: uuid.UUID
    external_message_id: str = Field(min_length=1, max_length=255)
    delivery_id: uuid.UUID | None = None
    accepted_at: datetime | None = None


class WhatsAppActivationFailure(BaseModel):
    delivery_id: uuid.UUID
    message_id: uuid.UUID
    state: str = Field(pattern=r"^(FAILED|UNKNOWN)$")
