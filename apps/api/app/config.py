from functools import lru_cache
from datetime import datetime, timezone
import logging
from pathlib import Path
from urllib.parse import urlparse

from pydantic_settings import BaseSettings, SettingsConfigDict


APP_DIR = Path(__file__).resolve().parents[1]   # apps/api
REPO_ROOT = Path(__file__).resolve().parents[3]  # monorepo root (used for a shared local .env)
logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    environment: str = "development"
    smtp_host: str = ""
    smtp_port: int = 1025
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_use_tls: bool = True
    smtp_timeout: float = 10
    app_name: str = "OpenLivery API"
    database_url: str = "postgresql+psycopg://openlivery:openlivery@localhost:5432/openlivery"
    secret_key: str = "dev-local-change-this-key-please"
    encryption_key: str = "dev-local-change-this-key-too"
    frontend_url: str = "http://localhost:3000"
    access_token_minutes: int = 60 * 24 * 7
    # Session cookie flags. Defaults suit local HTTP; set cookie_secure=true (and
    # cookie_samesite=none when the frontend and API are on different sites)
    # behind HTTPS in production.
    cookie_secure: bool = False
    cookie_samesite: str = "lax"
    # Rate limiting on public/unauthenticated endpoints (per client IP). Disable
    # only for tests or when a proxy in front already enforces limits.
    rate_limit_enabled: bool = True
    # Only peers in these networks may supply the client IP forwarding headers.
    # Docker bridge addresses are included for the local Caddy gateway; operators
    # must narrow/adjust this list for a different trusted proxy topology.
    trusted_proxy_cidrs: str = "127.0.0.1/32,::1/128,172.16.0.0/12"
    # A self-hosted instance is single-agency by default: the first registration
    # creates the owner agency and closes public sign-up (like n8n's owner
    # setup). Enable only when one deployment must host many agencies.
    allow_multi_agency: bool = False
    # SSRF guard for agent HTTP tools: URLs resolving to private/loopback
    # addresses are rejected. Enable only on self-hosted deployments that need
    # tools to reach internal services.
    tools_allow_private_urls: bool = False
    storage_dir: Path = APP_DIR / "storage"
    backend_url: str = "http://localhost:8000"
    whatsapp_bridge_url: str = "http://localhost:3101"
    whatsapp_bridge_token: str = "dev-local-change-this-bridge-token"
    # Explicit UTC activation cutoff. An empty or invalid value intentionally
    # disables inbound automation/trial eligibility (fail closed).
    trial_activation_eligible_since: str = ""
    # Meta Graph API root used by the WhatsApp Cloud API channel; override to
    # point at a mock server in tests.
    meta_graph_base_url: str = "https://graph.facebook.com/v23.0"
    payment_notification_match_window_hours: int = 48
    payment_mailbox_poll_interval_seconds: int = 60
    payment_mailbox_imap_timeout_seconds: int = 20
    google_oauth_client_id: str = ""
    google_oauth_client_secret: str = ""
    google_oauth_scope: str = "https://www.googleapis.com/auth/calendar"
    google_oauth_authorize_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    google_oauth_token_url: str = "https://oauth2.googleapis.com/token"
    google_calendar_api_base_url: str = "https://www.googleapis.com/calendar/v3"
    # Social publishing is fail-closed.  In particular, the Meta Graph version
    # has no default so a deployment cannot silently keep using an obsolete
    # version after Meta retires it.
    meta_app_id: str = ""
    meta_app_secret: str = ""
    meta_redirect_uri: str = ""
    meta_graph_api_version: str = ""
    meta_oauth_authorize_url: str = "https://www.facebook.com/dialog/oauth"
    meta_oauth_token_url: str = "https://graph.facebook.com/oauth/access_token"
    instagram_client_id: str = ""
    instagram_client_secret: str = ""
    instagram_redirect_uri: str = ""
    instagram_api_version: str = ""
    instagram_oauth_authorize_url: str = "https://www.instagram.com/oauth/authorize"
    instagram_oauth_token_url: str = "https://api.instagram.com/oauth/access_token"
    instagram_api_base_url: str = "https://graph.instagram.com"
    tiktok_client_key: str = ""
    tiktok_client_secret: str = ""
    tiktok_redirect_uri: str = ""
    tiktok_oauth_authorize_url: str = "https://www.tiktok.com/v2/auth/authorize/"
    tiktok_oauth_token_url: str = "https://open.tiktokapis.com/v2/oauth/token/"
    tiktok_api_base_url: str = "https://open.tiktokapis.com"
    # Request optional TikTok publishing scopes only after the corresponding
    # product/scopes have been approved for this app.  Accepted values:
    # disabled, upload, direct, both.
    tiktok_content_posting_mode: str = "disabled"
    public_media_base_url: str = ""
    social_worker_enabled: bool = False
    social_worker_poll_seconds: int = 15
    # Marketing creatives use the agency's encrypted OpenAI credential. Models
    # are deployment configuration, never tenant-controlled request values.
    marketing_copy_model: str = "gpt-4.1-mini"
    marketing_image_model: str = "gpt-image-2"

    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", APP_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


def is_local_development() -> bool:
    settings = get_settings()
    hostname = urlparse(settings.frontend_url).hostname
    return settings.environment.strip().lower() in {"development", "dev", "local"} and hostname in {"localhost", "127.0.0.1", "::1"}


def parse_trial_activation_eligible_since(value: str | None) -> datetime | None:
    """Parse the durable UTC cutoff, returning None on any unsafe value."""
    raw = (value or "").strip()
    if not raw:
        logger.warning("Trial activation disabled: TRIAL_ACTIVATION_ELIGIBLE_SINCE is missing")
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        logger.warning("Trial activation disabled: invalid TRIAL_ACTIVATION_ELIGIBLE_SINCE=%r", raw)
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        logger.warning("Trial activation disabled: TRIAL_ACTIVATION_ELIGIBLE_SINCE must include a UTC offset")
        return None
    return parsed.astimezone(timezone.utc)


def trial_activation_eligible_since() -> datetime | None:
    return parse_trial_activation_eligible_since(get_settings().trial_activation_eligible_since)
