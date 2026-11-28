"""Official OAuth and publishing adapters for tenant-owned social accounts.

Secrets enter and leave this module only in server-side calls.  Exceptions are
normalized so provider response bodies (which can contain tokens or account
data) are never returned to browsers or persisted as raw errors.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from ..config import Settings, get_settings


logger = logging.getLogger(__name__)

META_FACEBOOK_SCOPES = ("pages_show_list", "pages_read_engagement", "pages_manage_posts")
INSTAGRAM_LOGIN_SCOPES = ("instagram_business_basic", "instagram_business_content_publish")
TIKTOK_BASE_SCOPES = ("user.info.basic",)


def requested_scopes(network: str, settings: Settings | None = None) -> tuple[str, ...]:
    cfg = settings or get_settings()
    if network == "facebook":
        return META_FACEBOOK_SCOPES
    if network == "instagram":
        return INSTAGRAM_LOGIN_SCOPES
    mode = cfg.tiktok_content_posting_mode.strip().lower()
    optional = {
        "disabled": (),
        "upload": ("video.upload",),
        "direct": ("video.publish",),
        "both": ("video.publish", "video.upload"),
    }.get(mode)
    if optional is None:
        raise SocialProviderError("not_configured", "El modo de publicación TikTok no es válido.", permanent=True)
    return TIKTOK_BASE_SCOPES + optional


class SocialProviderError(Exception):
    def __init__(self, code: str, public_message: str, *, reconnect: bool = False, permanent: bool = False):
        super().__init__(public_message)
        self.code = code
        self.public_message = public_message
        self.reconnect = reconnect
        self.permanent = permanent


@dataclass(frozen=True)
class ProviderReadiness:
    configured: bool
    status: str
    missing: tuple[str, ...]
    review_required: bool = True


def provider_readiness(network: str, settings: Settings | None = None) -> ProviderReadiness:
    cfg = settings or get_settings()
    if network == "facebook":
        required = {
            "META_APP_ID": cfg.meta_app_id,
            "META_APP_SECRET": cfg.meta_app_secret,
            "META_REDIRECT_URI": cfg.meta_redirect_uri,
            "META_GRAPH_API_VERSION": cfg.meta_graph_api_version,
        }
    elif network == "instagram":
        required = {
            "INSTAGRAM_CLIENT_ID": cfg.instagram_client_id,
            "INSTAGRAM_CLIENT_SECRET": cfg.instagram_client_secret,
            "INSTAGRAM_REDIRECT_URI": cfg.instagram_redirect_uri,
            "INSTAGRAM_API_VERSION": cfg.instagram_api_version,
        }
    elif network == "tiktok":
        required = {
            "TIKTOK_CLIENT_KEY": cfg.tiktok_client_key,
            "TIKTOK_CLIENT_SECRET": cfg.tiktok_client_secret,
            "TIKTOK_REDIRECT_URI": cfg.tiktok_redirect_uri,
        }
    else:
        return ProviderReadiness(False, "unsupported", ("PROVIDER",))
    missing = tuple(name for name, value in required.items() if not value.strip())
    return ProviderReadiness(not missing, "ready_to_connect" if not missing else "not_configured", missing)


def new_oauth_state() -> str:
    return secrets.token_urlsafe(32)


def state_hash(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def new_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def oauth_authorization_url(network: str, state: str, pkce_challenge: str | None = None, settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    if network == "facebook":
        scopes = requested_scopes(network, cfg)
        return f"{cfg.meta_oauth_authorize_url}?{urlencode({'client_id': cfg.meta_app_id, 'redirect_uri': cfg.meta_redirect_uri, 'state': state, 'scope': ','.join(scopes), 'response_type': 'code'})}"
    if network == "instagram":
        redirect = urlparse(cfg.instagram_redirect_uri)
        frontend = urlparse(cfg.frontend_url)
        if redirect.scheme != "https" or redirect.path != "/api/marketing/oauth/callback" or redirect.query or redirect.fragment:
            raise SocialProviderError(
                "invalid_redirect_uri",
                "La URL de retorno de Instagram debe ser HTTPS y terminar exactamente en /api/marketing/oauth/callback.",
                permanent=True,
            )
        if cfg.environment.strip().lower() not in {"development", "dev", "local", "test"} and (
            redirect.scheme, redirect.netloc
        ) != (frontend.scheme, frontend.netloc):
            raise SocialProviderError(
                "redirect_uri_environment_mismatch",
                "La URL de retorno de Instagram no corresponde al dominio de este entorno.",
                permanent=True,
            )
        # Do not force re-authentication here. Instagram's first credential
        # login must preserve the OAuth transaction created by /oauth/authorize;
        # forcing it can hand off to a standalone login that returns to the
        # Instagram home page instead of resuming the authorization request.
        return f"{cfg.instagram_oauth_authorize_url}?{urlencode({'client_id': cfg.instagram_client_id, 'redirect_uri': cfg.instagram_redirect_uri, 'state': state, 'scope': ','.join(requested_scopes(network, cfg)), 'response_type': 'code', 'enable_fb_login': '0'})}"
    params = {
        "client_key": cfg.tiktok_client_key,
        "redirect_uri": cfg.tiktok_redirect_uri,
        "state": state,
        "scope": ",".join(requested_scopes(network, cfg)),
        "response_type": "code",
    }
    if pkce_challenge:
        params.update({"code_challenge": pkce_challenge, "code_challenge_method": "S256"})
    return f"{cfg.tiktok_oauth_authorize_url}?{urlencode(params)}"


async def _json(response: httpx.Response, message: str) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise SocialProviderError("provider_invalid_response", message) from exc
    error = payload.get("error") or {}
    has_provider_error = bool(error) and str(error.get("code", "")).lower() not in {"", "ok", "0"}
    if response.is_error or has_provider_error:
        code = str(error.get("code") or payload.get("error_code") or "provider_error")
        oauth_codes = {"102", "190", "access_token_invalid", "invalid_grant"}
        raise SocialProviderError(code, message, reconnect=code in oauth_codes)
    return payload


async def exchange_oauth_code(network: str, code: str, pkce_verifier: str | None, client: httpx.AsyncClient, settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    try:
        if network == "facebook":
            response = await client.get(cfg.meta_oauth_token_url, params={
                "client_id": cfg.meta_app_id, "client_secret": cfg.meta_app_secret,
                "redirect_uri": cfg.meta_redirect_uri, "code": code,
            })
        elif network == "instagram":
            response = await client.post(cfg.instagram_oauth_token_url, data={
                "client_id": cfg.instagram_client_id,
                "client_secret": cfg.instagram_client_secret,
                "grant_type": "authorization_code",
                "redirect_uri": cfg.instagram_redirect_uri,
                "code": code,
            })
            short_lived = await _json(
                response,
                "Instagram rechazó el intercambio de autorización.",
            )
            short_token = str(short_lived.get("access_token") or "")
            if not short_token:
                raise SocialProviderError(
                    "missing_token",
                    "Instagram no devolvió una autorización utilizable.",
                    permanent=True,
                )
            long_lived = await exchange_instagram_long_lived_token(short_token, client, cfg)
            # Preserve the account identifier returned by the authorization
            # code exchange, but never let the short-lived token escape this
            # server-side operation or reach persistence.
            if short_lived.get("user_id") is not None:
                long_lived["user_id"] = short_lived["user_id"]
            return long_lived
        else:
            data = {
                "client_key": cfg.tiktok_client_key, "client_secret": cfg.tiktok_client_secret,
                "code": code, "grant_type": "authorization_code", "redirect_uri": cfg.tiktok_redirect_uri,
            }
            if pkce_verifier:
                data["code_verifier"] = pkce_verifier
            response = await client.post(cfg.tiktok_oauth_token_url, data=data)
    except httpx.HTTPError as exc:
        raise SocialProviderError("provider_unavailable", "El proveedor no respondió. Intenta nuevamente.") from exc
    return await _json(response, "El proveedor rechazó el intercambio de autorización.")


async def exchange_instagram_long_lived_token(
    short_lived_token: str,
    client: httpx.AsyncClient,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Exchange an Instagram Login short token without logging credentials."""
    cfg = settings or get_settings()
    try:
        response = await client.get(
            f"{cfg.instagram_api_base_url.rstrip('/')}/access_token",
            params={
                "grant_type": "ig_exchange_token",
                "client_secret": cfg.instagram_client_secret,
                "access_token": short_lived_token,
            },
        )
    except httpx.HTTPError as exc:
        raise SocialProviderError(
            "provider_unavailable",
            "Instagram no respondió al preparar una autorización de larga duración.",
        ) from exc
    return await _validated_instagram_token_response(
        response,
        "Instagram no permitió convertir la autorización a larga duración.",
    )


async def refresh_instagram_long_lived_token(
    access_token: str,
    client: httpx.AsyncClient,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Refresh a still-valid long-lived Instagram Login token."""
    cfg = settings or get_settings()
    try:
        response = await client.get(
            f"{cfg.instagram_api_base_url.rstrip('/')}/refresh_access_token",
            params={"grant_type": "ig_refresh_token", "access_token": access_token},
        )
    except httpx.HTTPError as exc:
        raise SocialProviderError(
            "provider_unavailable",
            "Instagram no respondió al renovar la autorización.",
        ) from exc
    return await _validated_instagram_token_response(
        response,
        "Instagram no permitió renovar la autorización.",
    )


async def _validated_instagram_token_response(
    response: httpx.Response,
    message: str,
) -> dict[str, Any]:
    payload = await _json(response, message)
    token = str(payload.get("access_token") or "")
    try:
        expires_in = int(payload.get("expires_in") or 0)
    except (TypeError, ValueError) as exc:
        raise SocialProviderError("invalid_expiry", message) from exc
    if not token or expires_in <= 0:
        raise SocialProviderError("invalid_token_response", message)
    return {"access_token": token, "expires_in": expires_in}


def _graph_base(cfg: Settings) -> str:
    configured = cfg.meta_graph_api_version.strip()
    match = re.fullmatch(r"v?(\d+\.\d+)/?", configured)
    if not match:
        raise SocialProviderError(
            "invalid_graph_version",
            "META_GRAPH_API_VERSION debe contener solo una versión como v24.0, sin URL ni rutas.",
            permanent=True,
        )
    version = match.group(1)
    return f"https://graph.facebook.com/v{version}"


def _instagram_graph_base(cfg: Settings) -> str:
    configured = cfg.instagram_api_version.strip()
    match = re.fullmatch(r"v?(\d+\.\d+)/?", configured)
    if not match:
        raise SocialProviderError(
            "invalid_instagram_api_version",
            "INSTAGRAM_API_VERSION debe contener solo una versión como v24.0.",
            permanent=True,
        )
    return f"{cfg.instagram_api_base_url.rstrip('/')}/v{match.group(1)}"


def _log_meta_error(response: httpx.Response, operation: str) -> None:
    """Log useful Graph diagnostics without URLs, credentials or raw payloads."""
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict) or (response.is_success and not error):
        return
    message = " ".join(str(error.get("message") or "Error sin mensaje").split())
    message = re.sub(
        r"(?i)(access[_ -]?token|token)\s*[:=]\s*[^\s,;]+",
        r"\1=[REDACTED]",
        message,
    )
    message = re.sub(r"[A-Za-z0-9_-]{32,}", "[REDACTED]", message)[:300]
    logger.warning(
        "Meta Graph request failed operation=%s status=%s code=%s subcode=%s type=%s message=%s",
        operation,
        response.status_code,
        str(error.get("code") or "unknown")[:32],
        str(error.get("error_subcode") or "none")[:32],
        str(error.get("type") or "unknown")[:80],
        message,
    )


async def _diagnose_facebook_user_token(
    access_token: str,
    client: httpx.AsyncClient,
    cfg: Settings,
) -> str:
    """Validate a Facebook user token without logging ids or credentials."""
    app_access_token = f"{cfg.meta_app_id}|{cfg.meta_app_secret}"
    try:
        response = await client.get(
            f"{_graph_base(cfg)}/debug_token",
            params={"input_token": access_token},
            headers={"Authorization": f"Bearer {app_access_token}"},
        )
    except httpx.HTTPError as exc:
        raise SocialProviderError(
            "provider_unavailable",
            "No se pudo comprobar el tipo de autorización devuelto por Meta.",
        ) from exc
    _log_meta_error(response, "inspect_token_subject")
    payload = await _json(response, "Meta no permitió comprobar el tipo de autorización.")
    data = payload.get("data") if isinstance(payload, dict) else None
    data = data if isinstance(data, dict) else {}
    token_type = str(data.get("type") or "unknown").strip().upper()
    is_valid = data.get("is_valid") is True
    app_matches = str(data.get("app_id") or "") == cfg.meta_app_id
    scopes = sorted(str(item) for item in (data.get("scopes") or []) if item)
    logger.info(
        "Meta OAuth diagnostic graph_base=%s token_source=authorization_code token_type=%s valid=%s app_matches=%s scopes=%s",
        _graph_base(cfg),
        token_type,
        is_valid,
        app_matches,
        ",".join(scopes) or "none",
    )
    if not is_valid:
        raise SocialProviderError("invalid_token", "Meta devolvió una autorización inválida.", reconnect=True)
    if not app_matches:
        raise SocialProviderError(
            "token_app_mismatch",
            "La autorización de Meta no pertenece a la aplicación configurada.",
            permanent=True,
        )
    if token_type != "USER":
        raise SocialProviderError(
            "invalid_token_type",
            f"Meta devolvió una autorización de tipo {token_type}; Facebook Pages requiere una autorización USER verificable.",
            permanent=True,
        )
    return token_type


async def discover_meta_destinations(network: str, access_token: str, client: httpx.AsyncClient, settings: Settings | None = None) -> list[dict[str, Any]]:
    cfg = settings or get_settings()
    graph_base = _graph_base(cfg)
    fields = "id,name,access_token,tasks"
    if network == "instagram":
        fields += ",instagram_business_account{id,username,name,profile_picture_url}"
    headers = {"Authorization": f"Bearer {access_token}"}
    if network == "facebook":
        await _diagnose_facebook_user_token(access_token, client, cfg)
    try:
        response = await client.get(f"{graph_base}/me/accounts", params={"fields": fields}, headers=headers)
    except httpx.HTTPError as exc:
        raise SocialProviderError("provider_unavailable", "No se pudieron consultar las cuentas autorizadas.") from exc
    _log_meta_error(response, "list_pages")
    payload = await _json(response, "Meta no permitió consultar las páginas autorizadas.")
    permissions_response = await client.get(f"{graph_base}/me/permissions", headers=headers)
    _log_meta_error(permissions_response, "list_permissions")
    permissions_payload = await _json(permissions_response, "Meta no permitió comprobar los permisos concedidos.")
    granted = {
        str(item.get("permission")) for item in permissions_payload.get("data", [])
        if item.get("status") == "granted" and item.get("permission")
    }
    logger.info(
        "Meta OAuth diagnostic graph_base=%s network=%s granted_scopes=%s",
        graph_base,
        network,
        ",".join(sorted(granted)) or "none",
    )
    required = set(requested_scopes(network, cfg))
    if not required.issubset(granted):
        raise SocialProviderError("insufficient_permissions", "Meta no concedió todos los permisos necesarios para esta conexión.", permanent=True)
    destinations = []
    for page in payload.get("data", []):
        tasks = page.get("tasks") or []
        can_create = "CREATE_CONTENT" in tasks or "PROFILE_PLUS_CREATE_CONTENT" in tasks or "MANAGE" in tasks or "PROFILE_PLUS_FULL_CONTROL" in tasks
        if not can_create:
            continue
        page_token = page.get("access_token")
        if network == "facebook" and page_token:
            destinations.append({
                "network": "facebook", "platform_account_id": str(page["id"]), "page_id": str(page["id"]),
                "display_name": page.get("name") or "Página de Facebook", "access_token": page_token,
                "account_type": "page", "capabilities": {"photo_publish": "pages_manage_posts" in granted}, "granted_scopes": sorted(granted),
            })
        ig = page.get("instagram_business_account")
        if network == "instagram" and page_token and ig and ig.get("id"):
            destinations.append({
                "network": "instagram", "platform_account_id": str(ig["id"]), "page_id": str(page["id"]),
                "ig_business_id": str(ig["id"]), "display_name": ig.get("name") or ig.get("username") or page.get("name") or "Instagram profesional",
                "username": ig.get("username"), "avatar_url": ig.get("profile_picture_url"), "access_token": page_token,
                "account_type": "professional", "capabilities": {"photo_publish": "instagram_content_publish" in granted}, "granted_scopes": sorted(granted),
            })
    return destinations


async def discover_instagram_destination(
    access_token: str,
    granted_scopes: list[str],
    client: httpx.AsyncClient,
    settings: Settings | None = None,
) -> list[dict[str, Any]]:
    cfg = settings or get_settings()
    required = set(requested_scopes("instagram", cfg))
    granted = {str(item) for item in granted_scopes if item}
    headers = {"Authorization": f"Bearer {access_token}"}
    if not granted:
        permissions_response = await client.get(
            f"{_instagram_graph_base(cfg)}/me/permissions",
            headers=headers,
        )
        permissions_payload = await _json(
            permissions_response,
            "Instagram no permitió comprobar los permisos concedidos.",
        )
        granted = {
            str(item.get("permission"))
            for item in permissions_payload.get("data", [])
            if item.get("status") == "granted" and item.get("permission")
        }
    if not required.issubset(granted):
        raise SocialProviderError(
            "insufficient_permissions",
            "Instagram no concedió los permisos de identificación y publicación solicitados.",
            permanent=True,
        )
    # Instagram Login has returned both `user_id` and the standard Graph `id`
    # across supported API versions. Try the documented business-login shape
    # first, then the compatible `id` shape without falling back to Facebook
    # `/me/accounts` (which is a different OAuth product).
    payload: dict[str, Any] | None = None
    field_sets = (
        "user_id,username,name,profile_picture_url",
        "id,username,name,profile_picture_url",
    )
    for fields in field_sets:
        try:
            response = await client.get(
                f"{_instagram_graph_base(cfg)}/me",
                params={"fields": fields},
                headers=headers,
            )
        except httpx.HTTPError as exc:
            raise SocialProviderError("provider_unavailable", "No se pudo consultar la cuenta Instagram.") from exc
        try:
            payload = await _json(response, "Instagram no permitió consultar la cuenta profesional autorizada.")
            break
        except SocialProviderError as exc:
            if fields == field_sets[-1]:
                raise
            logger.info("Instagram profile field variant rejected code=%s; retrying compatible profile fields", exc.code)
    payload = payload or {}
    account_id = str(payload.get("user_id") or payload.get("id") or "")
    if not account_id:
        raise SocialProviderError(
            "incompatible_account",
            "Instagram no devolvió una cuenta profesional compatible.",
            permanent=True,
        )
    return [{
        "network": "instagram",
        "platform_account_id": account_id,
        "ig_business_id": account_id,
        "display_name": payload.get("name") or payload.get("username") or "Instagram profesional",
        "username": payload.get("username"),
        "avatar_url": payload.get("profile_picture_url"),
        "access_token": access_token,
        "account_type": "professional",
        "capabilities": {"photo_publish": True, "api_variant": "instagram_login"},
        "granted_scopes": sorted(granted),
    }]


async def discover_tiktok_destination(access_token: str, open_id: str, granted_scopes: list[str], client: httpx.AsyncClient, settings: Settings | None = None) -> list[dict[str, Any]]:
    cfg = settings or get_settings()
    try:
        response = await client.get(f"{cfg.tiktok_api_base_url}/v2/user/info/", params={"fields": "open_id,display_name,username,avatar_url"}, headers={"Authorization": f"Bearer {access_token}"})
    except httpx.HTTPError as exc:
        raise SocialProviderError("provider_unavailable", "No se pudo consultar la cuenta TikTok.") from exc
    payload = await _json(response, "TikTok no permitió consultar la cuenta autorizada.")
    user = (payload.get("data") or {}).get("user") or {}
    account_id = str(user.get("open_id") or open_id)
    if not account_id:
        raise SocialProviderError("incompatible_account", "TikTok no devolvió una cuenta publicable.", permanent=True)
    return [{
        "network": "tiktok", "platform_account_id": account_id, "display_name": user.get("display_name") or user.get("username") or "TikTok",
        "username": user.get("username"), "avatar_url": user.get("avatar_url"), "access_token": access_token,
        "account_type": "creator", "capabilities": {"photo_direct": "video.publish" in granted_scopes, "photo_upload": "video.upload" in granted_scopes}, "granted_scopes": sorted(granted_scopes),
    }]


async def tiktok_creator_info(access_token: str, client: httpx.AsyncClient, settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    response = await client.post(f"{cfg.tiktok_api_base_url}/v2/post/publish/creator_info/query/", headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json; charset=UTF-8"}, json={})
    return await _json(response, "TikTok no permitió consultar las opciones actuales del creador.")


async def revoke_authorization(network: str, access_token: str, client: httpx.AsyncClient, settings: Settings | None = None) -> bool:
    """Best-effort provider revocation; callers must still erase local tokens."""
    cfg = settings or get_settings()
    try:
        if network == "facebook":
            response = await client.delete(f"{_graph_base(cfg)}/me/permissions", params={"access_token": access_token})
        elif network == "instagram":
            response = await client.delete(
                f"{_instagram_graph_base(cfg)}/me/permissions",
                headers={"Authorization": f"Bearer {access_token}"},
            )
        else:
            response = await client.post(f"{cfg.tiktok_api_base_url}/v2/oauth/revoke/", data={"client_key": cfg.tiktok_client_key, "client_secret": cfg.tiktok_client_secret, "token": access_token})
        return response.is_success
    except (httpx.HTTPError, SocialProviderError):
        return False


async def publish_facebook_photo(page_id: str, access_token: str, image: bytes, mime: str, caption: str, client: httpx.AsyncClient, settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    response = await client.post(
        f"{_graph_base(cfg)}/{page_id}/photos",
        headers={"Authorization": f"Bearer {access_token}"},
        data={"caption": caption, "published": "true"},
        files={"source": ("publication", image, mime)},
    )
    payload = await _json(response, "Facebook rechazó la publicación de la fotografía.")
    external_id = str(payload.get("post_id") or payload.get("id") or "")
    if not external_id:
        raise SocialProviderError("missing_post_id", "Facebook no confirmó el identificador de la publicación.")
    permalink = None
    details = await client.get(
        f"{_graph_base(cfg)}/{external_id}", params={"fields": "permalink_url"},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    if details.is_success:
        try:
            permalink = details.json().get("permalink_url")
        except ValueError:
            permalink = None
    return {"external_post_id": external_id, "permalink": permalink}


async def publish_instagram_photo(ig_user_id: str, access_token: str, image_url: str, caption: str, client: httpx.AsyncClient, settings: Settings | None = None, *, instagram_login: bool = False) -> dict[str, Any]:
    cfg = settings or get_settings()
    base = _instagram_graph_base(cfg) if instagram_login else _graph_base(cfg)
    headers = {"Authorization": f"Bearer {access_token}"}
    created = await _json(await client.post(f"{base}/{ig_user_id}/media", data={"image_url": image_url, "caption": caption}, headers=headers), "Instagram rechazó la creación del contenedor.")
    container_id = str(created.get("id") or "")
    if not container_id:
        raise SocialProviderError("missing_container", "Instagram no confirmó el contenedor de publicación.")
    status = await _json(await client.get(f"{base}/{container_id}", params={"fields": "status_code,status"}, headers=headers), "Instagram no permitió comprobar el procesamiento.")
    if status.get("status_code") != "FINISHED":
        raise SocialProviderError("processing", "Instagram aún está procesando la imagen; se reintentará.")
    published = await _json(await client.post(f"{base}/{ig_user_id}/media_publish", data={"creation_id": container_id}, headers=headers), "Instagram rechazó la publicación final.")
    external_id = str(published.get("id") or "")
    if not external_id:
        raise SocialProviderError("missing_post_id", "Instagram no confirmó el identificador de la publicación.")
    permalink = None
    details = await client.get(f"{base}/{external_id}", params={"fields": "permalink"}, headers=headers)
    if details.is_success:
        try:
            permalink = details.json().get("permalink")
        except ValueError:
            permalink = None
    return {"external_post_id": external_id, "external_container_id": container_id, "permalink": permalink}


async def publish_tiktok_photo(access_token: str, image_url: str, title: str, mode: str, privacy_level: str | None, is_aigc: bool, client: httpx.AsyncClient, settings: Settings | None = None) -> dict[str, Any]:
    cfg = settings or get_settings()
    creator_payload = await tiktok_creator_info(access_token, client, cfg)
    creator = creator_payload.get("data") or {}
    endpoint = f"{cfg.tiktok_api_base_url}/v2/post/publish/content/init/"
    post_mode = "DIRECT_POST" if mode == "direct" else "MEDIA_UPLOAD"
    post_info: dict[str, Any] = {"title": title, "disable_comment": False, "auto_add_music": True, "is_aigc": is_aigc}
    if post_mode == "DIRECT_POST":
        if not privacy_level:
            raise SocialProviderError("privacy_required", "TikTok exige elegir la privacidad antes de publicar.", permanent=True)
        allowed_privacy = creator.get("privacy_level_options") or []
        if privacy_level not in allowed_privacy:
            raise SocialProviderError("privacy_not_allowed", "La privacidad elegida ya no está disponible para esta cuenta.", permanent=True)
        post_info["privacy_level"] = privacy_level
    body = {"post_info": post_info, "source_info": {"source": "PULL_FROM_URL", "photo_images": [image_url], "photo_cover_index": 0}, "post_mode": post_mode, "media_type": "PHOTO"}
    payload = await _json(await client.post(endpoint, headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json; charset=UTF-8"}, json=body), "TikTok rechazó el envío de la fotografía.")
    publish_id = str((payload.get("data") or {}).get("publish_id") or "")
    if not publish_id:
        raise SocialProviderError("missing_publish_id", "TikTok no confirmó la recepción del contenido.")
    return {"external_post_id": publish_id, "needs_user_action": post_mode == "MEDIA_UPLOAD"}
