export type User = {
  id: string;
  name: string;
  email: string;
  role: string;
  is_vendiq_admin: boolean;
  agency: Agency;
  restaurant_role?: "admin" | "cashier" | "waiter" | "kitchen" | "delivery" | null;
  restaurant_client_id?: string | null;
  restaurant_client_name?: string | null;
  access_profile?: "agency" | "restaurant" | "stationery";
  stationery_client_ids?: string[];
  stationery_client_name?: string | null;
};

export type MarketingPromotion = {
  id: string;
  client_id: string;
  title: string;
  description: string;
  product_id: string | null;
  product_name: string | null;
  price_normal: number | string | null;
  price_promotional: number | string | null;
  terms: string;
  starts_at: string | null;
  ends_at: string | null;
  is_active: boolean;
  cta: string;
  asset_id: string | null;
  image_url: string | null;
  lifecycle: "active" | "scheduled" | "expired" | "inactive";
};

export type MarketingAsset = {
  id: string;
  client_id: string;
  product_id: string | null;
  product_name: string | null;
  name: string;
  description: string;
  filename: string;
  mime_type: string;
  is_active: boolean;
  created_at: string;
  image_url: string;
};

export type MarketingBrandKit = {
  id: string;
  client_id: string;
  primary_color: string;
  secondary_color: string;
  accent_color: string;
  visual_style: string;
  whatsapp: string;
  address: string;
  website: string;
  short_brand_text: string;
  default_cta: string;
  weekly_posts_count: number;
  auto_publish_without_approval: boolean;
  ai_generation_enabled: boolean;
  ai_monthly_limit: number;
  ai_monthly_used: number;
  logo_url: string | null;
};

export type MarketingCapabilities = {
  image_provider_configured: boolean;
  image_provider: string;
};

export type MarketingProduct = {
  id: string;
  name: string;
  description: string;
  price: number | string;
  image_url: string | null;
  is_available: boolean;
};

export type MarketingPost = {
  id: string;
  client_id: string;
  promotion_id: string | null;
  product_id: string | null;
  asset_id: string | null;
  internal_title: string;
  copy: string;
  cta: string;
  hashtags: string;
  intervention_level: "original" | "improved" | "ai_creative";
  format: "1080x1080" | "1080x1350" | "1080x1920";
  target_networks: string[];
  scheduled_at: string | null;
  status: "draft" | "pending_approval" | "approved" | "scheduled" | "published" | "failed";
  image_generation_status: "not_required" | "pending_generation" | "ready" | "failed";
  failure_reason: string | null;
  approved_at: string | null;
  published_at: string | null;
  source: string;
  campaign: string;
  publication_id: string;
  created_at: string;
  updated_at: string;
  image_url: string | null;
  destinations: MarketingPostDestination[];
};

export type MarketingPostDestination = {
  id: string; destination_id: string; network: "facebook" | "instagram" | "tiktok";
  display_name: string; username: string | null; caption: string; publish_mode: string;
  privacy_level: string | null; is_aigc: boolean; compliance_confirmed: boolean;
  status: string; scheduled_at: string | null; attempts: number; external_post_id: string | null;
  permalink: string | null; error_code: string | null; error_message: string | null;
};

export type MarketingSocialDestination = {
  id: string; network: "facebook" | "instagram" | "tiktok"; display_name: string;
  username: string | null; avatar_url: string | null; account_type: string | null;
  status: string; is_selected: boolean; capabilities: Record<string, boolean>;
};

export type MarketingConnection = {
  id: string;
  client_id: string;
  network: "facebook" | "instagram" | "tiktok";
  status: "not_configured" | "not_connected" | "connecting" | "connected" | "insufficient_permissions" | "incompatible_account" | "token_expired" | "review_required" | "disconnected" | "error";
  provider: string;
  last_error: string | null;
  configured: boolean;
  missing_configuration: string[];
  review_required: boolean;
  display_name: string | null;
  username: string | null;
  granted_scopes: string[];
  token_expires_at: string | null;
  last_verified_at: string | null;
  destinations: MarketingSocialDestination[];
};

export type StationeryPresentation = { id: string; label: string; quantity: number; price: string; position: number; source_column: string; source_text: string };
export type StationeryCatalogItem = { id: string; client_id: string; catalog_version_id: string; row_number: number; code: string; description: string; brand: string; is_available: boolean; availability_source: "S" | "N"; updated_at: string; presentations: StationeryPresentation[] };
export type StationeryCatalogVersion = { id: string; client_id: string; version_number: number; status: "validated" | "active" | "archived"; source_filename: string; source_sha256: string; source_sheet: string; row_count: number; created_at: string; activated_at: string | null; created_by_user_id: string | null };
export type StationeryImportPreview = { valid: boolean; filename: string; sheet_name: string | null; total_products: number; available_products: number; unavailable_products: number; total_presentations: number; headers: Record<string, string>; errors: string[]; sample: Array<{ row_number: number; code: string; description: string; brand: string; is_available: boolean; presentations: Array<{ label: string; quantity: number; price: string }> }>; version: StationeryCatalogVersion | null };
export type StationeryCatalogPage = { version: StationeryCatalogVersion | null; items: StationeryCatalogItem[]; total: number; offset: number; limit: number };
export type StationeryAuthorizedSeller = { id: string; client_id: string; name: string; whatsapp_number_normalized: string; is_active: boolean; created_at: string; updated_at: string; created_by_user_id: string; updated_by_user_id: string };
export type StationeryAssignedClient = { id: string; name: string };

export type RestaurantOrderItem = {
  id: string;
  product_id: string;
  product_name: string;
  base_unit_price: string;
  unit_price: string;
  quantity: number;
  line_subtotal: string;
  variants: { id: string; name: string; price_delta?: string; price?: string }[];
  extras: { id: string; name: string; price_delta?: string; price?: string }[];
  observations: string | null;
  is_cancelled: boolean;
  cancelled_at: string | null;
};
export type RestaurantOrder = {
  id: string;
  client_id: string;
  order_number: string;
  source: "whatsapp" | "waiter";
  modality: "dine_in" | "pickup" | "delivery";
  table_account_id: string | null;
  table_number: string | null;
  customer_name: string | null;
  customer_phone: string | null;
  address: string | null;
  address_reference: string | null;
  delivery_zone_name: string | null;
  subtotal: string;
  delivery_fee: string;
  total: string;
  order_status: string;
  payment_status: string;
  payment_verification_status: string;
  payment_method: string | null;
  receipt_submitted: boolean;
  payment_reference: string | null;
  reported_payment_amount: string | null;
  payment_reported_at: string | null;
  payment_review_status: string;
  payment_rejection_reason: string | null;
  payment_rejected_at: string | null;
  payment_receipt_available: boolean;
  payment_receipt_filename: string | null;
  payment_receipt_mime: string | null;
  notes: string | null;
  created_by_user_id: string | null;
  conversation_id: string | null;
  created_at: string;
  updated_at: string;
  payment_confirmed_at: string | null;
  ready_at: string | null;
  delivered_at: string | null;
  items: RestaurantOrderItem[];
};
export type DeliveryNotification = { id: string; client_id: string; order_id: string; order_number: string; recipient: string; provider: string | null; status: "pending" | "sent" | "error"; external_message_id: string | null; error_message: string | null; attempts: number; sent_at: string | null; updated_at: string };
export type DeliveryOrder = {
  id: string;
  client_id: string;
  order_number: string;
  modality: "delivery";
  customer_name: string | null;
  customer_phone: string | null;
  address: string | null;
  address_reference: string | null;
  order_status: string;
  items: { id: string; product_name: string; quantity: number; observations: string | null; variants: { name: string }[]; extras: { name: string }[] }[];
  created_at: string;
  ready_at: string | null;
  delivered_at: string | null;
};
export type RestaurantTableAccount = {
  id: string;
  client_id: string;
  table_number: string;
  status: string;
  is_open: boolean;
  opened_at: string;
  paid_at: string | null;
  closed_at: string | null;
  subtotal: string;
  total: string;
  orders: RestaurantOrder[];
};
export type RestaurantMenuOption = { id: string; name: string; price: string; price_delta?: string; is_available: boolean };
export type RestaurantMenuProduct = { id: string; name: string; price: string; is_available: boolean; variants: RestaurantMenuOption[]; extras: RestaurantMenuOption[] };
export type RestaurantMenuCategory = { id: string; name: string; products: RestaurantMenuProduct[] };
export type RestaurantStaffAssignment = { user_id: string; role: string; is_active: boolean; user: { id: string; name: string; email: string; phone: string | null } };

export type Agency = { id: string; name: string; slug: string; brand_color: string; logo_url: string | null };

export type AgentSummary = { id: string; name: string; description: string; is_active: boolean };

export type Client = {
  id: string;
  name: string;
  commercial_name: string | null;
  industry: string;
  business_type?: string;
  business_custom?: string;
  timezone?: string;
  description: string;
  general_context: string;
  is_active: boolean;
  portal_slug: string;
  portal_enabled: boolean;
  portal_title: string;
  portal_email: string | null;
  portal_email_verified_at: string | null;
  portal_password_configured: boolean;
  portal_domain: string | null;
  portal_domain_verified: boolean;
  sales_advisor_phone: string | null;
  logo_url?: string | null;
  agents: AgentSummary[];
  created_at: string;
  updated_at: string;
};

export type PortalRole = "admin" | "agent";
export type PortalUser = {
  id: string;
  name: string;
  email: string;
  role: PortalRole;
  is_active: boolean;
  devices: number;
  created_at: string;
};

export type ClientDomain = {
  domain: string | null;
  verified: boolean;
  txt_host: string | null;
  txt_value: string | null;
};

export type Agent = {
  id: string;
  client_id: string;
  provider: string;
  name: string;
  description: string;
  prompt_language?: "en" | "es";
  instructions: string;
  personality: string;
  brief_summary: string;
  brief_products: string;
  brief_audience: string;
  brief_policies: string;
  brief_goal: string;
  brief_dos: string;
  brief_donts: string;
  model: string;
  timezone: string;
  manual_context: string;
  temperature: number;
  max_tokens: number;
  memory_limit: number;
  phone_handover_minutes?: number;
  reply_delay_min_seconds?: number;
  reply_delay_max_seconds?: number;
  image_enabled: boolean;
  image_model: string;
  audio_enabled: boolean;
  audio_model: string;
  embedding_model?: string;
  widget_enabled: boolean;
  widget_public_id: string;
  widget_greeting: string;
  widget_color: string;
  widget_position: string;
  is_active: boolean;
  client: Client;
  created_at: string;
  updated_at: string;
};

export type Provider = {
  provider: string;
  label: string;
  configured: boolean;
  api_key_masked: string;
};

export type ProviderTest = { ok: boolean; message: string; models: string[] };

export type KnowledgeDocument = {
  id: string;
  filename: string;
  status: "processed" | "error" | "pending";
  error_message: string | null;
  character_count: number;
  created_at: string;
  indexed_model?: string | null;
  chunk_count?: number;
};

export type EmbeddingModelInfo = {
  id: string;
  provider: string;
  label: string;
  context_window: number;
  input_price_per_1k: number;
  note: string;
};

export type QAPair = { id: string; question: string; answer: string };

export type ToolParam = { name: string; type: "string" | "number" | "integer" | "boolean"; description: string; required: boolean };
export type McpCachedTool = { name: string; description: string; input_schema?: Record<string, unknown>; read_only?: boolean; destructive?: boolean };
export type AgentTool = {
  id: string;
  agent_id: string;
  type: "http" | "mcp";
  name: string;
  description: string;
  enabled: boolean;
  url: string;
  http_method: string;
  prompt_instructions: string;
  body_params: ToolParam[];
  query_params: ToolParam[];
  timeout_seconds: number;
  transport: "sse" | "streamable_http";
  cached_tools: McpCachedTool[];
  tools_cached_at: string | null;
  enabled_tools?: string[] | null;
  has_headers: boolean;
  created_at: string;
  updated_at: string;
};
export type ToolCallMeta = { name: string; arguments: Record<string, unknown>; result_preview: string; is_error: boolean };

export type RestaurantSettings = {
  restaurant: boolean;
  currency: string;
  payment_instructions: string;
  kitchen_phone: string | null;
  delivery_phone: string | null;
};

export type CalendarStatus = {
  connected: boolean;
  calendar_id: string;
  timezone: string;
  workday_start: string;
  workday_end: string;
  working_days: string;
  slot_minutes: number;
  buffer_minutes: number;
  min_notice_minutes: number;
  booking_horizon_days: number;
  oauth_configured: boolean;
};

export type Source = { id: string; filename: string; excerpt: string };
export type Attachment = { id: string; kind: "image" | "audio" | "video" | "file"; mime: string; filename: string | null; size_bytes: number };
export type Message = {
  id: string;
  role: "user" | "assistant" | "system";
  kind?: "message" | "activity";
  delivery_status?: "pending" | "sent" | "delivered" | "read" | "failed" | "unknown" | null;
  delivery_error?: string | null;
  activity?: { event: string; hours?: number | string; assignee?: string; from?: string; team?: string; target?: string; reason?: string; tag?: string } | null;
  content: string;
  sources: Source[];
  tool_calls?: ToolCallMeta[] | null;
  sender_type: "visitor" | "ai" | "human";
  sender_name: string | null;
  reaction?: string | null;
  incoming_reaction?: string | null;
  quoted_message_id?: string | null;
  media_kind?: string | null;
  media_mime?: string | null;
  media_filename?: string | null;
  media_url?: string | null;
  created_at: string;
  attachments?: Attachment[];
};
export type ConversationLead = { id: string; name: string | null; phone: string | null; email: string | null; interest: string | null; budget: string | null; preferred_contact_time: string | null; status: string };
export type LeadStatus = "new" | "qualified" | "follow_up" | "won" | "lost";
export type Lead = {
  id: string;
  agency_id: string;
  client_id: string;
  agent_id: string;
  name: string | null;
  phone: string | null;
  email: string | null;
  interest: string | null;
  budget: string | null;
  preferred_contact_time: string | null;
  notes: string | null;
  source: string;
  status: LeadStatus;
  next_follow_up_at: string | null;
  created_at: string;
  updated_at: string;
};
export type LeadDetail = Lead & {
  conversations: { conversation_id: string; channel: string; title: string; created_at: string }[];
};

export type ConversationInbox = {
  id: string;
  agent_id: string;
  agent_name: string;
  client_id: string;
  title: string;
  contact_name: string | null;
  channel: string;
  account_label?: string | null;
  mode: "ai" | "human";
  preview: string;
  unread: boolean;
  unread_count: number;
  updated_at: string;
  last_inbound_at?: string | null;
};
export type PortalMember = { id: string; name: string; email: string; availability: "online" | "away" };
export type TeamMember = { id: string; name: string; email: string; availability: "online" | "away" };
export type Team = {
  id: string;
  name: string;
  description: string;
  strategy: "round_robin" | "least_busy";
  channels: string[];
  is_default: boolean;
  members: TeamMember[];
  open_count: number;
  unassigned_count: number;
};
export type Conversation = {
  id: string;
  client_id: string;
  agent_id: string;
  title: string;
  mode: "ai" | "human";
  status?: "open" | "resolved";
  resolved_at?: string | null;
  archived_at?: string | null;
  first_reply_at?: string | null;
  taken_over_at?: string | null;
  phone_pause_until?: string | null;
  waiting_since?: string | null;
  assignee_id?: string | null;
  assignee_name?: string | null;
  team_id?: string | null;
  team_name?: string | null;
  reply_window_until?: string | null;
  reply_window_open?: boolean;
  human_reply_window_open?: boolean;
  human_reply_window_until?: string | null;
  reply_block_reason?: string | null;
  social_channel_id?: string | null;
  account_label?: string | null;
  channel_capabilities?: ChannelCapabilities;
  channel: string;
  external_chat_id: string | null;
  contact_name: string | null;
  contact_email?: string | null;
  contact_id?: string | null;
  created_at: string;
  updated_at: string;
  last_inbound_at?: string | null;
  preview?: string;
  unread?: boolean;
  unread_count?: number;
  messages?: Message[];
  lead?: ConversationLead | null;
};

export type WhatsAppChannel = {
  id: string;
  client_id: string;
  agent_id: string;
  status: "disconnected" | "connecting" | "qr" | "connected" | "reconnecting" | "error";
  phone_number: string | null;
  display_name: string | null;
  label?: string | null;
  qr_code: string | null;
  last_error: string | null;
  is_enabled: boolean;
  has_session: boolean;
  last_connected_at: string | null;
  created_at: string;
  updated_at: string;
};

export type WhatsAppCloudChannel = {
  id: string;
  client_id: string;
  agent_id: string;
  status: "disconnected" | "connected" | "error";
  phone_number: string | null;
  display_name: string | null;
  label?: string | null;
  phone_number_id: string;
  waba_id: string | null;
  has_access_token: boolean;
  has_app_secret: boolean;
  webhook_url: string;
  webhook_verify_token: string;
  last_error: string | null;
  is_enabled: boolean;
  last_connected_at: string | null;
  created_at: string;
  updated_at: string;
};

export type PortalPublic = {
  client_name: string;
  portal_title: string;
  portal_slug: string;
  agency_name: string;
  agency_brand_color: string;
  agency_logo_url: string | null;
  client_logo_url?: string | null;
};

export type RestaurantProfile = {
  id: string;
  client_id: string;
  address: string;
  phone: string;
  currency: string;
  opening_hours: Record<string, string>;
  created_at: string;
  updated_at: string;
};

export type MenuOption = { id: string; name: string; price: string | number; is_available: boolean; position: number };
export type MenuProduct = {
  id: string;
  client_id: string;
  category_id: string;
  name: string;
  description: string;
  price: string | number;
  image_url: string | null;
  is_available: boolean;
  position: number;
  variants: MenuOption[];
  extras: MenuOption[];
};
export type MenuCategory = { id: string; client_id: string; name: string; position: number; is_active: boolean; products: MenuProduct[] };
export type RestaurantModalities = { id: string; client_id: string; dine_in_enabled: boolean; pickup_enabled: boolean; delivery_enabled: boolean; delivery_whatsapp: string | null; created_at: string; updated_at: string };
export type DeliveryZone = { id: string; client_id: string; name: string; fee: string | number; minimum_order: string | number; estimated_minutes: number; is_active: boolean; created_at: string; updated_at: string };
export type RestaurantPaymentMethod = { id: string; client_id: string; method: "cash" | "yape" | "plin" | "transfer" | "card" | "other"; display_name: string; instructions: string; account_name: string; account_number: string; qr_image_url: string | null; receipt_required: boolean; is_active: boolean; created_at: string; updated_at: string };
export type RestaurantPaymentMailbox = { id: string; client_id: string; email: string; imap_host: string; imap_port: number; imap_ssl: boolean; has_app_password: boolean; is_enabled: boolean; connection_status: string; last_checked_at: string | null; last_error: string | null };
export type RestaurantStaff = { id: string; client_id: string; user_id: string; role: "admin" | "cashier" | "waiter" | "kitchen" | "delivery"; is_active: boolean; user: { id: string; name: string; email: string; phone: string | null; role: string }; created_at: string; updated_at: string };
export type RestaurantStaffCandidate = { id: string; name: string; email: string; phone: string | null; role: string };
export type RestaurantWelcomeFlyer = { id: string; client_id: string; filename: string; mime_type: string; enabled: boolean; message: string; image_url: string; created_at: string; updated_at: string };
export type RestaurantOnboardingAgent = { id: string; client_id: string; name: string; personality: string; instructions: string; widget_greeting: string; is_active: boolean };
export type RestaurantReadiness = { profile: boolean; menu: boolean; modalities: boolean; payments: boolean; staff: boolean; agent: boolean; ready: boolean; status: "incomplete" | "ready_to_activate" | "agent_active" };
export type RestaurantOnboarding = { profile: RestaurantProfile; welcome_flyer: RestaurantWelcomeFlyer | null; categories: MenuCategory[]; modalities: RestaurantModalities; delivery_zones: DeliveryZone[]; payment_methods: RestaurantPaymentMethod[]; payment_mailbox: RestaurantPaymentMailbox | null; staff: RestaurantStaff[]; staff_candidates: RestaurantStaffCandidate[]; agent: RestaurantOnboardingAgent | null; readiness: RestaurantReadiness };

// Legacy contracts retained for inbox, portal, reporting and social-channel screens.
export type IndustryLabel = { en: string; es: string };
export type BusinessType = { code: string; label: IndustryLabel };
export type Industry = { code: string; label: IndustryLabel; types: BusinessType[] };

export type WidgetChannel = {
  id: string;
  client_id: string;
  agent_id: string;
  public_id: string;
  is_enabled: boolean;
  greeting: string;
  color: string;
  position: "right" | "left";
  created_at: string;
  updated_at: string;
};

export type TemplateHeader = { format: "TEXT" | "IMAGE" | "VIDEO" | "DOCUMENT" | "LOCATION" | string; text: string; parameters: string[] };
export type TemplateButton = { type: "QUICK_REPLY" | "URL" | "PHONE_NUMBER" | "COPY_CODE" | string; text: string; url: string; phone_number: string; example: string; dynamic: boolean };
export type Template = {
  id: string | null;
  name: string;
  language: string;
  category: string;
  status: "APPROVED" | "PENDING" | "REJECTED" | string;
  parameter_format: "NAMED" | "POSITIONAL" | string;
  header: TemplateHeader | null;
  body: string;
  footer: string;
  buttons: TemplateButton[];
  parameters: string[];
  variables: number;
  rejected_reason: string | null;
};
export type TemplateSend = { name: string; language: string; variables: string[]; header_value?: string; location?: { latitude: number; longitude: number; name?: string; address?: string } | null; button_values?: string[] };

export type PortalReport = {
  started: number; resolved: number; open_now: number; inbound_messages: number; human_replies: number; ai_replies: number;
  active_contacts: number; agents_online: number; handoffs: number; ai_resolved: number;
  avg_first_reply_seconds: number | null; avg_resolution_seconds: number | null;
  by_day: { date: string; started: number; resolved: number; inbound: number; ai_replies: number; human_replies: number }[];
  by_channel: { channel: string; started: number }[];
  by_agent: { name: string; availability: string; replies: number; assigned: number; open_now: number }[];
};
export type CannedResponse = { id: string; shortcut: string; content: string; updated_at: string };
export type PortalChannel = {
  channel: "whatsapp" | "whatsapp_cloud" | SocialProvider;
  id?: string; label?: string | null; provider?: SocialProvider; external_account_id?: string | null;
  username?: string | null; capabilities?: ChannelCapabilities; status: string;
  phone_number: string | null; display_name: string | null; supports_templates: boolean;
};
export type ContactTag = { id: string; name: string; color: string; contact_count: number; route_team_id?: string | null; route_team_name?: string | null; route_assignee_id?: string | null; route_assignee_name?: string | null };
export type Contact = { id: string; name: string; phone: string | null; email: string | null; notes: string; tags?: ContactTag[]; created_at: string; updated_at: string; conversation_count: number; open_count: number; last_activity_at: string | null; blocked_at?: string | null };
export type ContactImportError = { row: number; name: string; phone: string; reason: string };
export type ContactImportResult = { created: number; updated: number; unchanged: number; errors: ContactImportError[]; truncated: number };

export type SocialProvider = "instagram" | "messenger";
export type ChannelCapabilities = { text?: boolean; image?: boolean; video?: boolean; file?: boolean; audio?: boolean; reactions?: boolean; quotes?: boolean; templates?: boolean };
export type SocialConfig = Record<SocialProvider, { oauth_ready: boolean; manual_available: boolean; source: "operator" | "managed"; webhook_url: string }>;
export type SocialChannel = {
  id: string; client_id: string; agent_id: string; provider: SocialProvider; external_account_id: string | null;
  display_name: string | null; username: string | null; label: string | null; status: string; is_enabled: boolean;
  has_access_token: boolean; has_app_secret: boolean; webhook_url: string; webhook_verify_token: string | null;
  token_expires_at: string | null; last_error: string | null; human_agent_enabled: boolean;
  connection_source: "manual" | "oauth" | "managed"; app_id?: string | null; granted_scopes: string[]; created_at: string; updated_at: string;
};
export type SocialPending = { setup_id: string; accounts: { id: string; name: string; username?: string | null }[] };
export type SocialHistoryJob = { id: string; status: "pending" | "processing" | "completed" | "failed"; conversations_count: number; messages_count: number; max_conversations: number; last_error: string | null; limited: boolean; created_at: string; updated_at: string };

export type ReportGroup = { id: string | null; name: string; replies: number; input_tokens: number; output_tokens: number; cost_usd: number };
export type OpsMetrics = { conversations: number; contacts: number; new_contacts: number; ai_resolved: number; ai_resolved_pct: number; handoffs: number; open: number; unanswered: number; first_reply_s: number | null; resolution_s: number | null; human_wait_s: number | null; inbound: number; ai_replies: number; human_replies: number; delivery_failures: number; tool_errors: number };
export type OpsGroup = OpsMetrics & { id: string | null; name: string };
export type OpsPeriod = { day: string; conversations: number; handoffs: number; inbound: number; outbound: number };
export type Operations = { tz: string; bucket: string; totals: OpsMetrics; by_client: OpsGroup[]; by_channel: OpsGroup[]; by_period: OpsPeriod[] };
export type ReportFilters = { clients: { id: string; name: string }[]; agents: { id: string; name: string; client_id: string }[]; channels: string[]; models: string[] };
export type CostReport = { totals: { cost_usd: number; replies: number; conversations: number; input_tokens: number; output_tokens: number; avg_cost_per_reply_usd: number }; by_client: ReportGroup[]; by_agent: ReportGroup[]; by_model: ReportGroup[]; by_day: { date: string; replies: number; cost_usd: number }[]; tz: string };
export type ReportReply = { id: string; created_at: string; conversation_id: string | null; contact_name: string | null; client_id: string | null; client_name: string | null; agent_id: string | null; agent_name: string | null; channel: string | null; model: string; served_by: string; input_tokens: number; output_tokens: number; cached_tokens: number; reasoning_tokens: number; cost_usd: number; estimated: boolean; duration_ms: number | null; tools: number; tool_errors: number };
