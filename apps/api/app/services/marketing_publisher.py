"""Persistent per-destination social publisher with leases and bounded retries."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import socket
from datetime import timedelta
from urllib.parse import urlencode, urlparse

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import SessionLocal
from ..models import now_utc
from ..models_marketing import (
    MarketingAsset, MarketingPost, MarketingPostDestination, MarketingPromotion,
    MarketingPublicationEvent, MarketingSocialConnection, MarketingSocialDestination,
)
from ..security import decrypt_secret, encrypt_secret
from .social_providers import (
    INSTAGRAM_LOGIN_SCOPES, SocialProviderError, discover_instagram_destination, publish_facebook_photo,
    publish_instagram_photo, publish_tiktok_photo, refresh_instagram_long_lived_token,
)

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 5
INSTAGRAM_REFRESH_WINDOW = timedelta(days=7)


def _signature(post_id: str, expires: int) -> str:
    return hmac.new(get_settings().secret_key.encode(), f"social-media:{post_id}:{expires}".encode(), hashlib.sha256).hexdigest()


def verify_media_signature(post_id: str, expires: int, signature: str) -> bool:
    return expires >= int(now_utc().timestamp()) and hmac.compare_digest(_signature(post_id, expires), signature)


def public_media_url(post_id: str, lifetime_seconds: int = 3600) -> str:
    settings = get_settings()
    base = settings.public_media_base_url.strip().rstrip("/")
    parsed = urlparse(base)
    if parsed.scheme != "https" or not parsed.hostname or parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
        raise SocialProviderError("public_media_not_configured", "La red exige una URL HTTPS pública y controlada para descargar la imagen.", permanent=True)
    expires = int((now_utc() + timedelta(seconds=lifetime_seconds)).timestamp())
    query = urlencode({"expires": expires, "signature": _signature(post_id, expires)})
    return f"{base}/api/marketing/public-media/{post_id}?{query}"


def _image(db: Session, post: MarketingPost) -> tuple[bytes, str]:
    if post.image_data:
        return post.image_data, post.image_mime or "image/png"
    if post.asset_id:
        asset = db.scalar(select(MarketingAsset).where(
            MarketingAsset.id == post.asset_id, MarketingAsset.client_id == post.client_id,
            MarketingAsset.agency_id == post.agency_id, MarketingAsset.is_active.is_(True),
        ))
        if asset:
            return asset.image_data, asset.mime_type
    raise SocialProviderError("image_unavailable", "La imagen aprobada ya no está disponible.", permanent=True)


def _validate_at_publish(db: Session, post: MarketingPost, job: MarketingPostDestination, destination: MarketingSocialDestination) -> None:
    if post.client_id != job.client_id or destination.client_id != job.client_id or post.agency_id != job.agency_id or destination.agency_id != job.agency_id:
        raise SocialProviderError("tenant_mismatch", "La publicación no supera la validación de empresa.", permanent=True)
    if destination.status != "connected" or not destination.encrypted_access_token:
        raise SocialProviderError("reconnect_required", "La cuenta destino debe volver a conectarse.", reconnect=True)
    capability = "photo_direct" if job.network == "tiktok" and job.publish_mode == "direct" else ("photo_upload" if job.network == "tiktok" else "photo_publish")
    if not destination.is_selected or not (destination.capabilities or {}).get(capability, False):
        raise SocialProviderError("permission_required", "La cuenta no está habilitada o no tiene el permiso vigente para este modo de publicación.", permanent=True)
    if job.network == "instagram" and (destination.capabilities or {}).get("api_variant") == "instagram_login":
        if not set(INSTAGRAM_LOGIN_SCOPES).issubset(set(destination.granted_scopes or [])):
            raise SocialProviderError(
                "insufficient_permissions",
                "Instagram ya no tiene todos los permisos necesarios; vuelve a conectar la cuenta.",
                reconnect=True,
            )
    if not post.approved_at or job.status not in {"approved", "scheduled", "publishing", "failed"}:
        raise SocialProviderError("approval_required", "La versión actual no tiene aprobación para publicarse.", permanent=True)
    if post.promotion_id:
        promotion = db.scalar(select(MarketingPromotion).where(
            MarketingPromotion.id == post.promotion_id, MarketingPromotion.client_id == post.client_id,
        ))
        if not promotion or not promotion.is_active or (promotion.ends_at and promotion.ends_at <= now_utc()):
            raise SocialProviderError("promotion_expired", "La promoción venció o fue desactivada; no se publicó.", permanent=True)
    if job.network == "tiktok" and not job.compliance_confirmed:
        raise SocialProviderError("tiktok_compliance_required", "TikTok requiere una revisión explícita del recurso y sus opciones antes de enviarlo.", permanent=True)


async def _instagram_token_for_publish(
    db: Session,
    destination: MarketingSocialDestination,
    http: httpx.AsyncClient,
) -> str:
    """Return a usable token, serializing refreshes on the destination row."""
    locked = db.scalar(
        select(MarketingSocialDestination)
        .where(
            MarketingSocialDestination.id == destination.id,
            MarketingSocialDestination.client_id == destination.client_id,
            MarketingSocialDestination.agency_id == destination.agency_id,
        )
        .with_for_update()
    )
    if not locked or locked.status != "connected" or not locked.encrypted_access_token:
        raise SocialProviderError(
            "reconnect_required",
            "La autorización de Instagram ya no está disponible; vuelve a conectar la cuenta.",
            reconnect=True,
        )
    now = now_utc()
    expires_at = locked.token_expires_at
    if expires_at and expires_at <= now:
        raise SocialProviderError(
            "token_expired",
            "La autorización de Instagram venció; vuelve a conectar la cuenta.",
            reconnect=True,
        )
    current_token = decrypt_secret(locked.encrypted_access_token)
    if not expires_at or expires_at > now + INSTAGRAM_REFRESH_WINDOW:
        db.commit()  # release the row lock before external publish calls
        return current_token

    try:
        refreshed = await refresh_instagram_long_lived_token(current_token, http)
    except SocialProviderError as exc:
        # A transient refresh failure must not destroy a still-valid token.
        db.rollback()
        if not exc.reconnect and expires_at > now:
            logger.warning(
                "Instagram token refresh deferred destination_id=%s code=%s",
                locked.id,
                exc.code,
            )
            return current_token
        raise SocialProviderError(
            "reconnect_required",
            "Instagram invalidó la autorización; vuelve a conectar la cuenta.",
            reconnect=True,
        ) from exc

    refreshed_token = str(refreshed["access_token"])
    refreshed_expiry = now + timedelta(seconds=int(refreshed["expires_in"]))
    locked.encrypted_access_token = encrypt_secret(refreshed_token)
    locked.token_expires_at = refreshed_expiry
    connection = db.scalar(
        select(MarketingSocialConnection).where(
            MarketingSocialConnection.id == locked.connection_id,
            MarketingSocialConnection.client_id == locked.client_id,
            MarketingSocialConnection.agency_id == locked.agency_id,
        )
    )
    if connection:
        connection.encrypted_access_token = locked.encrypted_access_token
        connection.token_expires_at = refreshed_expiry
        connection.status = "connected"
        connection.reconnect_required = False
        connection.last_error = None
        connection.last_verified_at = now
    db.commit()
    return refreshed_token


async def _verify_instagram_access(
    destination: MarketingSocialDestination,
    access_token: str,
    http: httpx.AsyncClient,
) -> None:
    try:
        discovered = await discover_instagram_destination(access_token, [], http)
    except SocialProviderError as exc:
        if exc.reconnect or exc.code == "insufficient_permissions":
            raise SocialProviderError(
                "reconnect_required",
                "Instagram invalidó la autorización o retiró permisos; vuelve a conectar la cuenta.",
                reconnect=True,
            ) from exc
        raise
    account_ids = {str(item.get("platform_account_id") or "") for item in discovered}
    if destination.platform_account_id not in account_ids:
        raise SocialProviderError(
            "account_mismatch",
            "La autorización de Instagram ya no corresponde a esta cuenta; vuelve a conectarla.",
            reconnect=True,
        )


def _audit(db: Session, post: MarketingPost, job: MarketingPostDestination, event_type: str, details: dict | None = None) -> None:
    db.add(MarketingPublicationEvent(
        agency_id=job.agency_id, client_id=job.client_id, post_id=post.id,
        post_destination_id=job.id, event_type=event_type, details=details or {},
    ))


async def publish_job(db: Session, job: MarketingPostDestination, http: httpx.AsyncClient | None = None) -> MarketingPostDestination:
    post = db.scalar(select(MarketingPost).where(MarketingPost.id == job.post_id, MarketingPost.client_id == job.client_id))
    destination = db.scalar(select(MarketingSocialDestination).where(
        MarketingSocialDestination.id == job.destination_id, MarketingSocialDestination.client_id == job.client_id,
    ))
    if not post or not destination:
        raise SocialProviderError("missing_resource", "La publicación o la cuenta destino ya no existe.", permanent=True)
    _validate_at_publish(db, post, job, destination)
    image, mime = _image(db, post)
    owns_http = http is None
    http = http or httpx.AsyncClient(timeout=45, follow_redirects=False)
    job.status = "publishing"
    job.attempts += 1
    job.error_code = None
    job.error_message = None
    _audit(db, post, job, "publishing", {"attempt": job.attempts})
    db.commit()
    try:
        token = decrypt_secret(destination.encrypted_access_token)
        if job.network == "instagram" and (destination.capabilities or {}).get("api_variant") == "instagram_login":
            token = await _instagram_token_for_publish(db, destination, http)
            await _verify_instagram_access(destination, token, http)
        if job.network == "facebook":
            result = await publish_facebook_photo(destination.page_id or destination.platform_account_id, token, image, mime, job.caption, http)
        elif job.network == "instagram":
            result = await publish_instagram_photo(
                destination.ig_business_id or destination.platform_account_id,
                token,
                public_media_url(str(post.id)),
                job.caption,
                http,
                instagram_login=(destination.capabilities or {}).get("api_variant") == "instagram_login",
            )
        elif job.network == "tiktok":
            result = await publish_tiktok_photo(token, public_media_url(str(post.id), 7200), job.caption[:2200], job.publish_mode, job.privacy_level, job.is_aigc, http)
        else:
            raise SocialProviderError("unsupported_network", "Red de publicación no soportada.", permanent=True)
        job.external_post_id = result.get("external_post_id")
        job.external_container_id = result.get("external_container_id")
        job.permalink = result.get("permalink")
        job.status = "needs_user_action" if result.get("needs_user_action") else "published"
        job.published_at = now_utc() if job.status == "published" else None
        job.lease_owner = None
        job.lease_expires_at = None
        _audit(db, post, job, job.status, {"external_post_id": job.external_post_id})
        sibling_statuses = list(db.scalars(select(MarketingPostDestination.status).where(MarketingPostDestination.post_id == post.id)).all())
        if sibling_statuses and all(value == "published" for value in sibling_statuses):
            post.status = "published"
            post.published_at = now_utc()
        db.commit()
        return job
    except SocialProviderError as exc:
        job.error_code = exc.code
        job.error_message = exc.public_message
        job.lease_owner = None
        job.lease_expires_at = None
        if exc.reconnect:
            job.status = "requires_reconnect"
            destination.status = "token_expired"
            if job.network == "instagram":
                connection = db.scalar(select(MarketingSocialConnection).where(
                    MarketingSocialConnection.id == destination.connection_id,
                    MarketingSocialConnection.client_id == destination.client_id,
                    MarketingSocialConnection.agency_id == destination.agency_id,
                ))
                if connection:
                    connection.status = "token_expired"
                    connection.reconnect_required = True
                    connection.last_error = exc.public_message
        elif exc.permanent or job.attempts >= MAX_ATTEMPTS:
            job.status = "failed"
        else:
            job.status = "scheduled"
            delay = min(15 * (2 ** max(job.attempts - 1, 0)), 3600)
            job.next_attempt_at = now_utc() + timedelta(seconds=delay)
        _audit(db, post, job, "publish_failed", {"code": exc.code, "retry": job.status == "scheduled"})
        db.commit()
        return job
    except httpx.HTTPError:
        # A transport failure after sending may have created the external post.
        # Never retry blindly: require reconciliation or explicit operator action.
        job.status = "needs_user_action"
        job.error_code = "provider_result_uncertain"
        job.error_message = "El proveedor no confirmó el resultado. Verifica la cuenta antes de reintentar para evitar duplicados."
        job.lease_owner = None
        job.lease_expires_at = None
        _audit(db, post, job, "publish_result_uncertain", {"retry": False})
        db.commit()
        return job
    finally:
        if owns_http:
            await http.aclose()


def claim_due_job(db: Session, worker_id: str) -> MarketingPostDestination | None:
    now = now_utc()
    # A worker that died after sending may have left an expired publishing
    # lease. Never retry that call blindly because the provider may already
    # have created the post; surface it for explicit reconciliation instead.
    uncertain = db.scalar(
        select(MarketingPostDestination)
        .where(
            MarketingPostDestination.status == "publishing",
            MarketingPostDestination.lease_expires_at < now,
        )
        .order_by(MarketingPostDestination.lease_expires_at)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if uncertain:
        uncertain.status = "needs_user_action"
        uncertain.error_code = "provider_result_uncertain"
        uncertain.error_message = "El worker se reinició durante el envío. Verifica la red antes de reintentar para evitar duplicados."
        uncertain.lease_owner = None
        uncertain.lease_expires_at = None
        post = db.get(MarketingPost, uncertain.post_id)
        if post:
            _audit(db, post, uncertain, "publish_result_uncertain", {"reason": "expired_worker_lease"})
        db.commit()
    job = db.scalar(
        select(MarketingPostDestination)
        .where(
            MarketingPostDestination.status == "scheduled",
            MarketingPostDestination.next_attempt_at <= now,
            or_(MarketingPostDestination.lease_expires_at.is_(None), MarketingPostDestination.lease_expires_at < now),
        )
        .order_by(MarketingPostDestination.next_attempt_at)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if job:
        job.lease_owner = worker_id
        job.lease_expires_at = now + timedelta(minutes=2)
        db.commit()
    return job


async def run_worker(stop: asyncio.Event) -> None:
    settings = get_settings()
    worker_id = f"{socket.gethostname()}:{id(stop)}"
    while not stop.is_set():
        with SessionLocal() as db:
            job = claim_due_job(db, worker_id)
            if job:
                try:
                    await publish_job(db, job)
                except Exception:
                    logger.exception("Social publishing worker failed safely for job %s", job.id)
        try:
            await asyncio.wait_for(stop.wait(), timeout=max(settings.social_worker_poll_seconds, 5))
        except asyncio.TimeoutError:
            pass
