import uuid
import hashlib
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import urlencode, urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..deps import get_current_user, restrict_to_stationery_clients
from ..models import Client, User, now_utc
from ..models_marketing import (
    MarketingAIUsage, MarketingAsset, MarketingBrandKit, MarketingOAuthState, MarketingPost, MarketingPostDestination,
    MarketingPromotion, MarketingPublicationEvent, MarketingSocialConnection, MarketingSocialDestination,
)
from ..models_restaurant import MenuProduct
from ..models_restaurant import RestaurantProfile
from ..schemas_marketing import (
    MarketingAssetOut, MarketingBrandKitOut, MarketingBrandKitWrite, MarketingCalendarOut, MarketingConnectionOut,
    MarketingAIGenerationWrite, MarketingCapabilitiesOut, MarketingDashboardOut, MarketingGenerationOut, MarketingPostOut, MarketingPostWrite, MarketingProductOut,
    MarketingDestinationSelection, MarketingOAuthStartOut, MarketingPostDestinationWrite, MarketingPublishConfirmation, MarketingPromotionOut, MarketingPromotionWrite,
    MarketingScheduleRequest,
)
from ..security import decrypt_secret, encrypt_secret
from ..services.marketing_content import deterministic_post_proposal
from ..services.marketing_ai import MarketingAIError, generate_marketing_creative
from ..services.providers import resolve_provider_credentials
from ..services.social_providers import (
    SocialProviderError, discover_instagram_destination, discover_meta_destinations, discover_tiktok_destination, exchange_oauth_code,
    new_oauth_state, oauth_authorization_url, provider_readiness, state_hash,
    revoke_authorization, tiktok_creator_info,
)
from ..services.marketing_publisher import public_media_url, publish_job, verify_media_signature
from ..services.file_validation import verified_image_mime


router = APIRouter(prefix="/marketing", tags=["Marketing"])
logger = logging.getLogger(__name__)
MAX_IMAGE_BYTES = 12 * 1024 * 1024
ALLOWED_NETWORKS = {"facebook", "instagram", "tiktok"}
NETWORKS = ("facebook", "instagram", "tiktok")


def _client(db: Session, user: User, client_id: uuid.UUID | None) -> Client:
    if user.is_vendiq_admin:
        if client_id is None:
            raise HTTPException(400, "Selecciona una empresa para usar Marketing")
        client = db.scalar(select(Client).where(Client.id == client_id))
    else:
        assigned_id = getattr(user, "restaurant_client_id", None)
        query = select(Client).where(Client.agency_id == user.agency_id)
        query = restrict_to_stationery_clients(query, Client.id, user)
        if assigned_id:
            query = query.where(Client.id == assigned_id)
        query = query.order_by(Client.created_at.asc())
        client = db.scalar(query)
        if client_id and (not client or client.id != client_id):
            client = None
    if not client:
        raise HTTPException(404, "Empresa no encontrada")
    return client


def _asset(db: Session, client: Client, asset_id: uuid.UUID) -> MarketingAsset:
    asset = db.scalar(select(MarketingAsset).where(MarketingAsset.id == asset_id, MarketingAsset.client_id == client.id, MarketingAsset.agency_id == client.agency_id))
    if not asset:
        raise HTTPException(400, "La imagen seleccionada no pertenece a esta empresa")
    return asset


def _product(db: Session, client: Client, product_id: uuid.UUID | None, required=False) -> MenuProduct | None:
    if product_id is None:
        if required:
            raise HTTPException(400, "Selecciona un producto válido")
        return None
    product = db.scalar(select(MenuProduct).where(MenuProduct.id == product_id, MenuProduct.client_id == client.id))
    if not product:
        raise HTTPException(400, "El producto seleccionado no pertenece a esta empresa")
    return product


def _promotion(db: Session, client: Client, promotion_id: uuid.UUID | None) -> MarketingPromotion | None:
    if promotion_id is None:
        return None
    promotion = db.scalar(select(MarketingPromotion).where(MarketingPromotion.id == promotion_id, MarketingPromotion.client_id == client.id, MarketingPromotion.agency_id == client.agency_id))
    if not promotion:
        raise HTTPException(400, "La promoción seleccionada no pertenece a esta empresa")
    return promotion


def _now(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def _promotion_lifecycle(promotion: MarketingPromotion, at: datetime | None = None) -> str:
    current = at or now_utc()
    starts = _now(promotion.starts_at)
    ends = _now(promotion.ends_at)
    if not promotion.is_active:
        return "inactive"
    if ends and ends <= current:
        return "expired"
    if starts and starts > current:
        return "scheduled"
    return "active"


def _asset_url(asset_id: uuid.UUID, client_id: uuid.UUID) -> str:
    return f"/api/marketing/assets/{asset_id}/image?client_id={client_id}"


def _promotion_out(db: Session, promotion: MarketingPromotion) -> dict:
    product = db.scalar(select(MenuProduct).where(MenuProduct.id == promotion.product_id)) if promotion.product_id else None
    return {
        "id": promotion.id, "client_id": promotion.client_id, "title": promotion.title,
        "description": promotion.description, "product_id": promotion.product_id,
        "product_name": product.name if product else None, "price_normal": promotion.price_normal,
        "price_promotional": promotion.price_promotional, "terms": promotion.terms,
        "starts_at": promotion.starts_at, "ends_at": promotion.ends_at, "is_active": promotion.is_active,
        "cta": promotion.cta, "asset_id": promotion.asset_id,
        "image_url": _asset_url(promotion.asset_id, promotion.client_id) if promotion.asset_id else None,
        "lifecycle": _promotion_lifecycle(promotion),
    }


def _post_out(post: MarketingPost, db: Session | None = None) -> dict:
    image_url = _asset_url(post.asset_id, post.client_id) if post.asset_id else (f"/api/marketing/posts/{post.id}/image?client_id={post.client_id}" if post.image_data else None)
    destinations = []
    if db:
        rows = db.execute(
            select(MarketingPostDestination, MarketingSocialDestination)
            .join(MarketingSocialDestination, MarketingSocialDestination.id == MarketingPostDestination.destination_id)
            .where(MarketingPostDestination.post_id == post.id, MarketingPostDestination.client_id == post.client_id)
            .order_by(MarketingPostDestination.created_at)
        ).all()
        destinations = [{
            "id": row.id, "destination_id": destination.id, "network": row.network,
            "display_name": destination.display_name, "username": destination.username,
            "caption": row.caption, "publish_mode": row.publish_mode, "privacy_level": row.privacy_level,
            "is_aigc": row.is_aigc, "compliance_confirmed": row.compliance_confirmed,
            "status": row.status, "scheduled_at": row.scheduled_at, "attempts": row.attempts,
            "external_post_id": row.external_post_id, "permalink": row.permalink,
            "error_code": row.error_code, "error_message": row.error_message,
        } for row, destination in rows]
    return {
        "id": post.id, "client_id": post.client_id, "promotion_id": post.promotion_id, "product_id": post.product_id,
        "asset_id": post.asset_id, "internal_title": post.internal_title, "copy": post.copy, "cta": post.cta,
        "hashtags": post.hashtags, "intervention_level": post.intervention_level, "format": post.format,
        "target_networks": post.target_networks or [], "scheduled_at": post.scheduled_at, "status": post.status,
        "image_generation_status": post.image_generation_status, "failure_reason": post.failure_reason,
        "approved_at": post.approved_at, "published_at": post.published_at, "source": post.source,
        "campaign": post.campaign, "publication_id": post.publication_id, "created_at": post.created_at,
        "updated_at": post.updated_at, "image_url": image_url, "destinations": destinations,
    }


def _event(db: Session, post: MarketingPost, event_type: str, user: User | None = None, row: MarketingPostDestination | None = None, details: dict | None = None) -> None:
    db.add(MarketingPublicationEvent(
        agency_id=post.agency_id, client_id=post.client_id, post_id=post.id,
        post_destination_id=row.id if row else None, actor_user_id=user.id if user else None,
        event_type=event_type, details=details or {},
    ))


def _sync_post_destinations(db: Session, client: Client, post: MarketingPost, requested: list[MarketingPostDestinationWrite]) -> None:
    existing = {row.destination_id: row for row in db.scalars(select(MarketingPostDestination).where(
        MarketingPostDestination.post_id == post.id, MarketingPostDestination.client_id == client.id,
    )).all()}
    requested_ids = {item.destination_id for item in requested}
    for item in requested:
        destination = db.scalar(select(MarketingSocialDestination).where(
            MarketingSocialDestination.id == item.destination_id,
            MarketingSocialDestination.client_id == client.id,
            MarketingSocialDestination.agency_id == client.agency_id,
            MarketingSocialDestination.status == "connected",
        ))
        if not destination:
            raise HTTPException(400, "La cuenta destino no pertenece a esta empresa o requiere reconexión")
        capability = "photo_direct" if destination.network == "tiktok" and item.publish_mode == "direct" else ("photo_upload" if destination.network == "tiktok" else "photo_publish")
        if not destination.is_selected or not (destination.capabilities or {}).get(capability, False):
            raise HTTPException(409, "La cuenta destino no está habilitada o no concedió el permiso de publicación requerido")
        if destination.network == "tiktok" and not item.compliance_confirmed:
            raise HTTPException(422, "TikTok exige confirmar la revisión de contenido antes de seleccionar este destino")
        row = existing.get(item.destination_id)
        if not row:
            row = MarketingPostDestination(
                agency_id=client.agency_id, client_id=client.id, post_id=post.id,
                destination_id=destination.id, network=destination.network,
                idempotency_key=f"{post.id}:{destination.id}:1",
            )
            db.add(row)
        row.caption = item.caption or "\n\n".join(part for part in (post.copy, post.cta, post.hashtags) if part.strip())
        row.publish_mode = item.publish_mode
        row.privacy_level = item.privacy_level
        row.is_aigc = item.is_aigc
        row.compliance_confirmed = item.compliance_confirmed
        row.status = "draft"
    for destination_id, row in existing.items():
        if destination_id not in requested_ids:
            db.delete(row)
    post.target_networks = sorted({row.network for row in db.scalars(select(MarketingSocialDestination).where(MarketingSocialDestination.id.in_(requested_ids))).all()}) if requested_ids else []


def _kit(db: Session, client: Client) -> MarketingBrandKit:
    profile = db.scalar(select(RestaurantProfile).where(RestaurantProfile.client_id == client.id))
    fallback = {
        "whatsapp": (client.sales_advisor_phone or (profile.phone if profile else None) or client.restaurant_delivery_phone or "").strip(),
        "address": (profile.address if profile else "").strip(),
        "website": (client.portal_domain or "").strip(),
        "short_brand_text": (client.description or "").strip(),
    }
    kit = db.scalar(select(MarketingBrandKit).where(MarketingBrandKit.client_id == client.id, MarketingBrandKit.agency_id == client.agency_id))
    if not kit:
        kit = MarketingBrandKit(client_id=client.id, agency_id=client.agency_id, **fallback)
        db.add(kit)
        db.commit()
        db.refresh(kit)
    else:
        changed = False
        for field, value in fallback.items():
            if not getattr(kit, field).strip() and value:
                setattr(kit, field, value)
                changed = True
        if changed:
            db.commit()
            db.refresh(kit)
    return kit


def _kit_out(db: Session, kit: MarketingBrandKit) -> dict:
    period = now_utc().strftime("%Y-%m")
    usage = db.scalar(select(MarketingAIUsage).where(
        MarketingAIUsage.client_id == kit.client_id,
        MarketingAIUsage.agency_id == kit.agency_id,
        MarketingAIUsage.period == period,
    ))
    return {
        "id": kit.id, "client_id": kit.client_id, "primary_color": kit.primary_color, "secondary_color": kit.secondary_color,
        "accent_color": kit.accent_color, "visual_style": kit.visual_style, "whatsapp": kit.whatsapp, "address": kit.address,
        "website": kit.website, "short_brand_text": kit.short_brand_text, "default_cta": kit.default_cta,
        "weekly_posts_count": kit.weekly_posts_count, "auto_publish_without_approval": kit.auto_publish_without_approval,
        "ai_generation_enabled": kit.ai_generation_enabled, "ai_monthly_limit": kit.ai_monthly_limit,
        "ai_monthly_used": usage.generation_count if usage else 0,
        "logo_url": f"/api/marketing/brand-kit/logo?client_id={kit.client_id}" if kit.logo_data else None,
    }


def _usage(db: Session, client: Client, *, lock: bool = False) -> MarketingAIUsage:
    period = now_utc().strftime("%Y-%m")
    query = select(MarketingAIUsage).where(
        MarketingAIUsage.client_id == client.id,
        MarketingAIUsage.agency_id == client.agency_id,
        MarketingAIUsage.period == period,
    )
    if lock:
        query = query.with_for_update()
    usage = db.scalar(query)
    if usage is None:
        usage = MarketingAIUsage(agency_id=client.agency_id, client_id=client.id, period=period)
        db.add(usage)
        db.flush()
    return usage


async def _read_image(file: UploadFile) -> tuple[bytes, str]:
    allowed = {"image/jpeg", "image/png", "image/webp", "image/gif"}
    data = await file.read(MAX_IMAGE_BYTES + 1)
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "La imagen debe pesar como máximo 12 MB")
    return data, verified_image_mime(data, file.content_type, allowed=allowed)


@router.get("/products", response_model=list[MarketingProductOut])
def products(client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    rows = db.scalars(select(MenuProduct).where(MenuProduct.client_id == client.id).order_by(MenuProduct.position, MenuProduct.name)).all()
    return rows


@router.get("/capabilities", response_model=MarketingCapabilitiesOut)
def capabilities(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    configured = resolve_provider_credentials(db, user.agency_id, "openai") is not None
    return {"image_provider_configured": configured, "image_provider": "openai" if configured else "not_configured"}


@router.get("/dashboard", response_model=MarketingDashboardOut)
def dashboard(client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    kit = _kit(db, client)
    posts = db.scalars(select(MarketingPost).where(MarketingPost.client_id == client.id, MarketingPost.agency_id == client.agency_id).order_by(MarketingPost.scheduled_at, MarketingPost.created_at.desc())).all()
    promotions = db.scalars(select(MarketingPromotion).where(MarketingPromotion.client_id == client.id, MarketingPromotion.agency_id == client.agency_id).order_by(MarketingPromotion.ends_at, MarketingPromotion.created_at.desc())).all()
    connections = _connections(db, client)
    current = now_utc()
    week_posts = [post for post in posts if post.created_at and (_now(post.created_at) - current).days >= -7]
    upcoming = [post for post in posts if post.scheduled_at and _now(post.scheduled_at) >= current and post.status == "scheduled"]
    return {
        "client_id": client.id, "week_posts": [_post_out(post, db) for post in week_posts[:kit.weekly_posts_count]],
        "upcoming_posts": [_post_out(post, db) for post in upcoming[:8]],
        "active_promotions": [_promotion_out(db, promo) for promo in promotions if _promotion_lifecycle(promo) == "active"][:8],
        "connected_networks": [_connection_out(db, connection) for connection in connections],
        "pending_approval": sum(post.status == "pending_approval" for post in posts), "weekly_target": kit.weekly_posts_count,
    }


@router.get("/promotions", response_model=list[MarketingPromotionOut])
def list_promotions(client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    rows = db.scalars(select(MarketingPromotion).where(MarketingPromotion.client_id == client.id, MarketingPromotion.agency_id == client.agency_id).order_by(MarketingPromotion.ends_at, MarketingPromotion.created_at.desc())).all()
    return [_promotion_out(db, row) for row in rows]


@router.post("/promotions", response_model=MarketingPromotionOut, status_code=status.HTTP_201_CREATED)
def create_promotion(payload: MarketingPromotionWrite, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    _product(db, client, payload.product_id)
    if payload.asset_id:
        _asset(db, client, payload.asset_id)
    promotion = MarketingPromotion(client_id=client.id, agency_id=client.agency_id, **payload.model_dump())
    db.add(promotion)
    db.commit()
    db.refresh(promotion)
    return _promotion_out(db, promotion)


@router.patch("/promotions/{promotion_id}", response_model=MarketingPromotionOut)
def update_promotion(promotion_id: uuid.UUID, payload: MarketingPromotionWrite, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    promotion = db.scalar(select(MarketingPromotion).where(MarketingPromotion.id == promotion_id, MarketingPromotion.client_id == client.id, MarketingPromotion.agency_id == client.agency_id))
    if not promotion:
        raise HTTPException(404, "Promoción no encontrada")
    _product(db, client, payload.product_id)
    if payload.asset_id:
        _asset(db, client, payload.asset_id)
    for key, value in payload.model_dump().items():
        setattr(promotion, key, value)
    db.commit()
    db.refresh(promotion)
    return _promotion_out(db, promotion)


@router.delete("/promotions/{promotion_id}", status_code=204)
def delete_promotion(promotion_id: uuid.UUID, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    promotion = db.scalar(select(MarketingPromotion).where(MarketingPromotion.id == promotion_id, MarketingPromotion.client_id == client.id, MarketingPromotion.agency_id == client.agency_id))
    if not promotion:
        raise HTTPException(404, "Promoción no encontrada")
    db.delete(promotion)
    db.commit()
    return Response(status_code=204)


@router.get("/assets", response_model=list[MarketingAssetOut])
def list_assets(client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    rows = db.scalars(select(MarketingAsset).where(MarketingAsset.client_id == client.id, MarketingAsset.agency_id == client.agency_id).order_by(MarketingAsset.created_at.desc())).all()
    return [{"id": row.id, "client_id": row.client_id, "product_id": row.product_id, "name": row.name, "description": row.description, "filename": row.filename, "mime_type": row.mime_type, "is_active": row.is_active, "created_at": row.created_at, "image_url": _asset_url(row.id, row.client_id), "product_name": (db.scalar(select(MenuProduct.name).where(MenuProduct.id == row.product_id)) if row.product_id else None)} for row in rows]


@router.post("/assets", response_model=MarketingAssetOut, status_code=201)
async def create_asset(
    client_id: uuid.UUID = Form(...), name: str = Form(...), description: str = Form(""), product_id: uuid.UUID | None = Form(None),
    file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    client = _client(db, user, client_id)
    _product(db, client, product_id)
    data, mime = await _read_image(file)
    asset = MarketingAsset(client_id=client.id, agency_id=client.agency_id, product_id=product_id, name=name.strip(), description=description.strip(), filename=file.filename or "marketing-image", mime_type=mime, image_data=data)
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return {"id": asset.id, "client_id": asset.client_id, "product_id": asset.product_id, "name": asset.name, "description": asset.description, "filename": asset.filename, "mime_type": asset.mime_type, "is_active": asset.is_active, "created_at": asset.created_at, "image_url": _asset_url(asset.id, asset.client_id), "product_name": None}


@router.get("/assets/{asset_id}/image")
def asset_image(asset_id: uuid.UUID, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    asset = _asset(db, client, asset_id)
    return Response(content=asset.image_data, media_type=asset.mime_type, headers={"Cache-Control": "no-store"})


@router.patch("/assets/{asset_id}", response_model=MarketingAssetOut)
def update_asset(asset_id: uuid.UUID, is_active: bool = Form(...), client_id: uuid.UUID = Form(...), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    asset = _asset(db, client, asset_id)
    asset.is_active = is_active
    db.commit()
    return {"id": asset.id, "client_id": asset.client_id, "product_id": asset.product_id, "name": asset.name, "description": asset.description, "filename": asset.filename, "mime_type": asset.mime_type, "is_active": asset.is_active, "created_at": asset.created_at, "image_url": _asset_url(asset.id, asset.client_id), "product_name": None}


@router.delete("/assets/{asset_id}", status_code=204)
def delete_asset(asset_id: uuid.UUID, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    asset = _asset(db, client, asset_id)
    db.delete(asset)
    db.commit()
    return Response(status_code=204)


@router.get("/brand-kit", response_model=MarketingBrandKitOut)
def get_brand_kit(client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _kit_out(db, _kit(db, _client(db, user, client_id)))


@router.put("/brand-kit", response_model=MarketingBrandKitOut)
def update_brand_kit(payload: MarketingBrandKitWrite, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    kit = _kit(db, _client(db, user, client_id))
    for key, value in payload.model_dump().items():
        setattr(kit, key, value)
    db.commit()
    db.refresh(kit)
    return _kit_out(db, kit)


@router.post("/brand-kit/logo", response_model=MarketingBrandKitOut)
async def update_brand_logo(client_id: uuid.UUID = Query(...), file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    kit = _kit(db, _client(db, user, client_id))
    data, mime = await _read_image(file)
    kit.logo_data = data
    kit.logo_mime = mime
    db.commit()
    db.refresh(kit)
    return _kit_out(db, kit)


@router.get("/brand-kit/logo")
def brand_logo(client_id: uuid.UUID = Query(...), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    kit = _kit(db, _client(db, user, client_id))
    if not kit.logo_data:
        raise HTTPException(404, "El kit de marca no tiene logo")
    return Response(content=kit.logo_data, media_type=kit.logo_mime or "image/png", headers={"Cache-Control": "no-store"})


@router.get("/posts", response_model=list[MarketingPostOut])
def list_posts(client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    rows = db.scalars(select(MarketingPost).where(MarketingPost.client_id == client.id, MarketingPost.agency_id == client.agency_id).order_by(MarketingPost.scheduled_at, MarketingPost.created_at.desc())).all()
    return [_post_out(row, db) for row in rows]


@router.get("/posts/{post_id}", response_model=MarketingPostOut)
def get_post(post_id: uuid.UUID, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _post_out(_post_for_user(db, user, post_id, client_id), db)


@router.post("/posts", response_model=MarketingPostOut, status_code=201)
def create_post(payload: MarketingPostWrite, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    promotion = _promotion(db, client, payload.promotion_id)
    product = _product(db, client, payload.product_id)
    asset = _asset(db, client, payload.asset_id) if payload.asset_id else (_asset(db, client, promotion.asset_id) if promotion and promotion.asset_id else None)
    kit = _kit(db, client)
    values = payload.model_dump(exclude={"destinations"})
    proposal = deterministic_post_proposal(client, promotion, product, kit)
    for field in ("internal_title", "copy", "cta", "hashtags"):
        if not values[field].strip():
            values[field] = proposal[field]
    if not values["internal_title"].strip():
        raise HTTPException(422, "Selecciona una promoción o producto, o escribe un título interno")
    values["asset_id"] = asset.id if asset else None
    post = MarketingPost(client_id=client.id, agency_id=client.agency_id, **values)
    post.status = "draft"
    post.image_generation_status = "not_required" if payload.intervention_level == "original" else "pending_generation"
    if not post.cta:
        post.cta = (promotion.cta if promotion else "") or kit.default_cta or ("Escríbenos por WhatsApp" if kit.whatsapp else "")
    db.add(post)
    db.flush()
    post.publication_id = str(post.id)
    _sync_post_destinations(db, client, post, payload.destinations)
    _event(db, post, "draft_created", user)
    db.commit()
    db.refresh(post)
    return _post_out(post, db)


@router.post("/posts/generate-ai", response_model=MarketingPostOut, status_code=201)
async def generate_ai_post(
    payload: MarketingAIGenerationWrite, client_id: uuid.UUID | None = Query(None),
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    client = _client(db, user, client_id)
    promotion = _promotion(db, client, payload.promotion_id)
    product = _product(db, client, payload.product_id)
    if not promotion and not product:
        raise HTTPException(422, "Selecciona un producto o promoción registrada para evitar inventar información comercial")
    credentials = resolve_provider_credentials(db, client.agency_id, "openai")
    if not credentials:
        raise HTTPException(503, "Configura el proveedor OpenAI de la agencia para generar imágenes y textos.")
    kit = _kit(db, client)
    if not kit.ai_generation_enabled:
        raise HTTPException(403, "La generación con IA está desactivada para esta empresa. Actívala en Kit de marca.")
    if kit.ai_monthly_limit <= 0:
        raise HTTPException(429, "La empresa no tiene generaciones de IA habilitadas para este mes.")
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"marketing-ai:{client.id}"})
    usage = _usage(db, client, lock=True)
    if usage.generation_count >= kit.ai_monthly_limit:
        raise HTTPException(429, f"Se alcanzó el límite mensual de {kit.ai_monthly_limit} generaciones para esta empresa.")
    usage.generation_count += 1
    db.commit()
    try:
        creative = await generate_marketing_creative(
            base_url=credentials[0], api_key=credentials[1], client=client,
            promotion=promotion, product=product, kit=kit, idea=payload.idea.strip(), format_name=payload.format,
            creative_style=payload.style,
        )
    except (MarketingAIError, HTTPException) as exc:
        failed_usage = _usage(db, client, lock=True)
        failed_usage.generation_count = max(0, failed_usage.generation_count - 1)
        db.commit()
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(502, exc.public_message) from exc
    post = None
    if payload.post_id:
        post = db.scalar(select(MarketingPost).where(
            MarketingPost.id == payload.post_id, MarketingPost.client_id == client.id,
            MarketingPost.agency_id == client.agency_id,
        ))
        if not post:
            raise HTTPException(404, "Borrador no encontrado")
        if post.status in {"scheduled", "published"}:
            raise HTTPException(409, "No se puede regenerar una publicación programada o publicada")
    if not post:
        post = MarketingPost(client_id=client.id, agency_id=client.agency_id, publication_id="")
        db.add(post)
        db.flush()
        post.publication_id = str(post.id)
    post.promotion_id = promotion.id if promotion else None
    post.product_id = product.id if product else None
    post.asset_id = None
    post.internal_title = creative.internal_title[:180]
    post.copy = creative.copy[:5000]
    post.cta = creative.cta[:240]
    post.hashtags = creative.hashtags[:1000]
    post.intervention_level = "ai_creative"
    post.format = payload.format
    post.status = "draft"
    post.approved_at = None
    post.image_generation_status = "ready"
    post.image_data = creative.image
    post.image_mime = creative.mime_type
    post.failure_reason = None
    post.source = "marketing_ai"
    post.campaign = payload.idea.strip()[:180]
    _event(db, post, "ai_draft_regenerated" if payload.post_id else "ai_draft_generated", user, details={"provider": "openai"})
    db.commit()
    db.refresh(post)
    return _post_out(post, db)


@router.patch("/posts/{post_id}", response_model=MarketingPostOut)
def update_post(post_id: uuid.UUID, payload: MarketingPostWrite, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    post = db.scalar(select(MarketingPost).where(MarketingPost.id == post_id, MarketingPost.client_id == client.id, MarketingPost.agency_id == client.agency_id))
    if not post:
        raise HTTPException(404, "Publicación no encontrada")
    if post.status in {"published", "scheduled"}:
        raise HTTPException(409, "Cancela la programación antes de editar esta publicación")
    promotion = _promotion(db, client, payload.promotion_id)
    product = _product(db, client, payload.product_id)
    asset = _asset(db, client, payload.asset_id) if payload.asset_id else (_asset(db, client, promotion.asset_id) if promotion and promotion.asset_id else None)
    values = payload.model_dump(exclude={"destinations"})
    proposal = deterministic_post_proposal(client, promotion, product, _kit(db, client))
    for field in ("internal_title", "copy", "cta", "hashtags"):
        if not values[field].strip():
            values[field] = proposal[field]
    if not values["internal_title"].strip():
        raise HTTPException(422, "Selecciona una promoción o producto, o escribe un título interno")
    values["asset_id"] = asset.id if asset else None
    for key, value in values.items():
        setattr(post, key, value)
    if asset:
        post.image_data = None
        post.image_mime = None
    post.status = "draft"
    post.approved_at = None
    post.scheduled_at = None
    post.failure_reason = None
    _sync_post_destinations(db, client, post, payload.destinations)
    _event(db, post, "draft_updated", user)
    if payload.intervention_level == "original" or asset:
        post.image_generation_status = "not_required"
    elif post.image_data:
        post.image_generation_status = "ready"
    else:
        post.image_generation_status = "pending_generation"
    db.commit()
    db.refresh(post)
    return _post_out(post, db)


def _post_for_user(db: Session, user: User, post_id: uuid.UUID, client_id: uuid.UUID | None) -> MarketingPost:
    client = _client(db, user, client_id)
    post = db.scalar(select(MarketingPost).where(MarketingPost.id == post_id, MarketingPost.client_id == client.id, MarketingPost.agency_id == client.agency_id))
    if not post:
        raise HTTPException(404, "Publicación no encontrada")
    return post


@router.post("/posts/{post_id}/submit", response_model=MarketingPostOut)
def submit_post(post_id: uuid.UUID, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    post = _post_for_user(db, user, post_id, client_id)
    if post.status not in {"draft", "failed"}:
        raise HTTPException(409, "La publicación no está lista para enviar a aprobación")
    post.status = "pending_approval"
    post.failure_reason = None
    for row in db.scalars(select(MarketingPostDestination).where(MarketingPostDestination.post_id == post.id)).all():
        row.status = "pending_approval"
    _event(db, post, "submitted_for_approval", user)
    db.commit()
    return _post_out(post, db)


@router.post("/posts/{post_id}/approve", response_model=MarketingPostOut)
def approve_post(post_id: uuid.UUID, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    post = _post_for_user(db, user, post_id, client_id)
    if post.status not in {"draft", "pending_approval"}:
        raise HTTPException(409, "La publicación no está esperando aprobación")
    post.status = "approved"
    post.approved_at = now_utc()
    for row in db.scalars(select(MarketingPostDestination).where(MarketingPostDestination.post_id == post.id)).all():
        row.status = "approved"
        row.approved_at = post.approved_at
        row.approved_by_user_id = user.id
    _event(db, post, "approved", user)
    db.commit()
    return _post_out(post, db)


@router.post("/posts/{post_id}/schedule", response_model=MarketingPostOut)
def schedule_post(post_id: uuid.UUID, payload: MarketingScheduleRequest, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    post = _post_for_user(db, user, post_id, client_id)
    if post.status not in {"approved", "scheduled"}:
        raise HTTPException(409, "Aprueba la publicación antes de programarla")
    if not post.approved_at:
        raise HTTPException(409, "La publicación no tiene una aprobación vigente")
    if payload.scheduled_at is not None:
        when = _now(payload.scheduled_at)
        if payload.scheduled_at.tzinfo is None or payload.scheduled_at.utcoffset() is None:
            raise HTTPException(422, "La fecha programada debe incluir una zona horaria")
        when = when.astimezone(timezone.utc)
    elif payload.local_date is not None and payload.local_time is not None:
        try:
            zone = ZoneInfo(payload.timezone)
        except ZoneInfoNotFoundError as exc:
            raise HTTPException(422, "La zona horaria seleccionada no es válida") from exc
        when = datetime.combine(payload.local_date, payload.local_time, tzinfo=zone).astimezone(timezone.utc)
    else:
        raise HTTPException(422, "Selecciona fecha y hora para programar la publicación")
    if when and when <= now_utc():
        raise HTTPException(422, "La fecha de programación debe estar en el futuro")
    if not post.image_data:
        asset = db.scalar(select(MarketingAsset).where(
            MarketingAsset.id == post.asset_id,
            MarketingAsset.client_id == post.client_id,
            MarketingAsset.agency_id == post.agency_id,
            MarketingAsset.is_active.is_(True),
        )) if post.asset_id else None
        if not asset:
            raise HTTPException(422, "Debes seleccionar o subir una imagen antes de programar.")
    post.scheduled_at = when
    rows = db.scalars(select(MarketingPostDestination).where(
        MarketingPostDestination.post_id == post.id,
        MarketingPostDestination.client_id == post.client_id,
        MarketingPostDestination.agency_id == post.agency_id,
    )).all()
    if not rows:
        raise HTTPException(422, "Debes seleccionar al menos una cuenta conectada para programar.")
    for row in rows:
        destination = db.scalar(select(MarketingSocialDestination).where(
            MarketingSocialDestination.id == row.destination_id,
            MarketingSocialDestination.client_id == post.client_id,
            MarketingSocialDestination.agency_id == post.agency_id,
        ))
        if not destination or destination.status != "connected" or not destination.is_selected or not destination.encrypted_access_token:
            raise HTTPException(409, "Una cuenta destino requiere reconexión o ya no está habilitada.")
        if not (destination.capabilities or {}).get("photo_publish", False):
            raise HTTPException(409, "Una cuenta destino no tiene permiso vigente para publicar fotografías.")
    # Validate the public HTTPS media configuration now; the signed URL itself
    # is generated again by the worker at execution time with a fresh expiry.
    try:
        public_media_url(str(post.id))
    except SocialProviderError as exc:
        raise HTTPException(409, exc.public_message) from exc
    post.status = "scheduled"
    for row in rows:
        row.scheduled_at = when
        row.next_attempt_at = when
        row.status = "scheduled"
    _event(db, post, "scheduled", user, details={"scheduled_at": when.isoformat(), "timezone": payload.timezone})
    db.commit()
    return _post_out(post, db)


@router.post("/posts/{post_id}/retry", response_model=MarketingPostOut)
def retry_post(post_id: uuid.UUID, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    post = _post_for_user(db, user, post_id, client_id)
    rows = db.scalars(select(MarketingPostDestination).where(
        MarketingPostDestination.post_id == post.id,
        MarketingPostDestination.client_id == post.client_id,
        MarketingPostDestination.status == "failed",
    )).all()
    retryable = [row for row in rows if row.error_code != "provider_result_uncertain" and not row.external_post_id]
    if not retryable:
        raise HTTPException(409, "No hay destinos fallidos que puedan reintentarse de forma segura.")
    current = now_utc()
    for row in retryable:
        row.status = "scheduled"
        row.scheduled_at = current
        row.next_attempt_at = current
        row.lease_owner = None
        row.lease_expires_at = None
    post.status = "scheduled"
    post.scheduled_at = current
    _event(db, post, "manual_retry_requested", user, details={"destinations": [str(row.id) for row in retryable]})
    db.commit()
    return _post_out(post, db)


@router.post("/posts/{post_id}/cancel-schedule", response_model=MarketingPostOut)
def cancel_schedule(post_id: uuid.UUID, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    post = _post_for_user(db, user, post_id, client_id)
    if post.status != "scheduled":
        raise HTTPException(409, "La publicación no está programada")
    post.scheduled_at = None
    post.status = "approved"
    for row in db.scalars(select(MarketingPostDestination).where(MarketingPostDestination.post_id == post.id)).all():
        row.scheduled_at = None
        row.next_attempt_at = None
        row.status = "approved"
    _event(db, post, "schedule_cancelled", user)
    db.commit()
    return _post_out(post, db)


@router.post("/posts/{post_id}/regenerate", response_model=MarketingPostOut)
def regenerate_post(post_id: uuid.UUID, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    post = _post_for_user(db, user, post_id, client_id)
    if post.intervention_level == "original":
        post.image_generation_status = "not_required"
    else:
        post.image_generation_status = "pending_generation"
    post.status = "draft"
    configured = resolve_provider_credentials(db, post.agency_id, "openai") is not None
    post.failure_reason = None if configured else "Proveedor de imagen pendiente de configuración"
    db.commit()
    return _post_out(post, db)


@router.get("/posts/{post_id}/image")
def post_image(post_id: uuid.UUID, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    post = _post_for_user(db, user, post_id, client_id)
    if not post.image_data:
        raise HTTPException(404, "La publicación aún no tiene una imagen generada")
    return Response(content=post.image_data, media_type=post.image_mime or "image/png", headers={"Cache-Control": "no-store"})


def _connections(db: Session, client: Client) -> list[MarketingSocialConnection]:
    rows = {row.network: row for row in db.scalars(select(MarketingSocialConnection).where(MarketingSocialConnection.client_id == client.id, MarketingSocialConnection.agency_id == client.agency_id)).all()}
    changed = False
    for network in NETWORKS:
        if network not in rows:
            rows[network] = MarketingSocialConnection(client_id=client.id, agency_id=client.agency_id, network=network)
            db.add(rows[network])
            changed = True
    if changed:
        db.commit()
    return [rows[network] for network in NETWORKS]


def _connection_out(db: Session, row: MarketingSocialConnection) -> dict:
    readiness = provider_readiness(row.network)
    current_status = row.status
    if not readiness.configured and current_status not in {"connected", "disconnected"}:
        current_status = "not_configured"
    destinations = []
    if current_status == "connected":
        destinations = db.scalars(select(MarketingSocialDestination).where(
            MarketingSocialDestination.connection_id == row.id,
            MarketingSocialDestination.client_id == row.client_id,
            MarketingSocialDestination.status == "connected",
        ).order_by(MarketingSocialDestination.display_name)).all()
    connected = current_status == "connected"
    return {
        "id": row.id, "client_id": row.client_id, "network": row.network, "status": current_status,
        "provider": row.provider, "last_error": row.last_error if connected or current_status in {"error", "insufficient_permissions", "token_expired"} else None, "configured": readiness.configured,
        "missing_configuration": list(readiness.missing), "review_required": readiness.review_required,
        "display_name": row.display_name if connected else None, "username": row.username if connected else None,
        "granted_scopes": (row.granted_scopes or []) if connected else [],
        "token_expires_at": row.token_expires_at if connected else None, "last_verified_at": row.last_verified_at if connected else None,
        "destinations": [{
            "id": item.id, "network": item.network, "display_name": item.display_name,
            "username": item.username, "avatar_url": item.avatar_url, "account_type": item.account_type,
            "status": item.status, "is_selected": item.is_selected, "capabilities": item.capabilities or {},
        } for item in destinations],
    }


@router.get("/networks", response_model=list[MarketingConnectionOut])
def list_networks(client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return [_connection_out(db, row) for row in _connections(db, _client(db, user, client_id))]


@router.post("/networks/{network}/connect", response_model=MarketingOAuthStartOut)
def connect_network(network: str, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if network not in ALLOWED_NETWORKS:
        raise HTTPException(404, "Red social no disponible")
    client = _client(db, user, client_id)
    readiness = provider_readiness(network)
    if not readiness.configured:
        raise HTTPException(503, {"code": "not_configured", "message": "Faltan credenciales y callback del proveedor en el servidor.", "missing": list(readiness.missing)})
    row = next(connection for connection in _connections(db, client) if connection.network == network)
    raw_state = new_oauth_state()
    # AYY uses Login Kit Web. TikTok documents PKCE for its Desktop flow, not
    # for Web; the latter is protected here with a session-bound, single-use
    # state and an exact HTTPS redirect URI.
    verifier = challenge = None
    expires_at = now_utc() + timedelta(minutes=10)
    try:
        authorization_url = oauth_authorization_url(network, raw_state, challenge)
    except SocialProviderError as exc:
        row.status = "error"
        row.last_error = exc.public_message
        db.commit()
        raise HTTPException(503, {"code": exc.code, "message": exc.public_message}) from exc
    oauth_state = MarketingOAuthState(
        agency_id=client.agency_id, client_id=client.id, user_id=user.id, provider=network,
        state_hash=state_hash(raw_state), encrypted_pkce_verifier=encrypt_secret(verifier) if verifier else None,
        return_path="/marketing/networks", expires_at=expires_at,
    )
    db.add(oauth_state)
    db.flush()
    row.status = "connecting"
    row.last_error = None
    db.commit()
    logger.info("Social OAuth started provider=%s attempt_id=%s", network, oauth_state.id)
    return {"authorization_url": authorization_url, "expires_at": expires_at}


@router.get("/oauth/callback")
async def oauth_callback(
    code: str | None = Query(None), state: str | None = Query(None), error: str | None = Query(None),
    error_reason: str | None = Query(None), error_description: str | None = Query(None), error_code: str | None = Query(None),
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    if not state:
        raise HTTPException(400, "Estado OAuth ausente")
    oauth = db.scalar(select(MarketingOAuthState).where(MarketingOAuthState.state_hash == state_hash(state)))
    if not oauth or oauth.used_at is not None or _now(oauth.expires_at) <= now_utc():
        raise HTTPException(400, "Estado OAuth inválido, vencido o ya utilizado")
    if oauth.user_id != user.id:
        raise HTTPException(403, "La autorización OAuth pertenece a otra sesión")
    client_record = _client(db, user, oauth.client_id)
    if client_record.agency_id != oauth.agency_id:
        raise HTTPException(403, "La autorización OAuth pertenece a otra empresa")
    oauth.used_at = now_utc()  # single use even when the provider reports denial
    connection = next(item for item in _connections(db, client_record) if item.network == oauth.provider)
    logger.info(
        "Social OAuth callback received provider=%s attempt_id=%s outcome=%s",
        oauth.provider,
        oauth.id,
        "provider_error" if error or error_reason or error_code or not code else "authorization_code",
    )
    return_path = oauth.return_path if oauth.return_path.startswith("/") and not oauth.return_path.startswith("//") else "/marketing/networks"
    if urlparse(return_path).scheme or urlparse(return_path).netloc:
        return_path = "/marketing/networks"
    frontend = get_settings().frontend_url.rstrip("/")
    def redirect_oauth(result: str, code_value: str | None = None) -> RedirectResponse:
        query = {"oauth": result}
        if code_value:
            query["code"] = code_value[:80]
        return RedirectResponse(f"{frontend}{return_path}?{urlencode(query)}", status_code=303)
    if error or error_reason or error_code or not code:
        connection.status = "not_connected"
        connection.last_error = "La autorización fue cancelada o rechazada por el proveedor."
        db.commit()
        return redirect_oauth("cancelled")
    try:
        verifier = decrypt_secret(oauth.encrypted_pkce_verifier) if oauth.encrypted_pkce_verifier else None
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as http:
            token = await exchange_oauth_code(oauth.provider, code, verifier, http)
            access_token = str(token.get("access_token") or "")
            if not access_token:
                raise SocialProviderError("missing_token", "El proveedor no devolvió una autorización utilizable.", permanent=True)
            if oauth.provider == "facebook":
                discovered = await discover_meta_destinations("facebook", access_token, http)
                provider_user_id = None
                refresh_token = None
            elif oauth.provider == "instagram":
                raw_scopes = token.get("permissions") or token.get("scope") or token.get("scopes") or ""
                granted_scopes = raw_scopes if isinstance(raw_scopes, list) else [item for item in str(raw_scopes).replace(" ", ",").split(",") if item]
                discovered = await discover_instagram_destination(access_token, granted_scopes, http)
                provider_user_id = str(token.get("user_id") or discovered[0].get("platform_account_id") or "")
                refresh_token = None
            else:
                provider_user_id = str(token.get("open_id") or "")
                refresh_token = str(token.get("refresh_token") or "") or None
                raw_scopes = token.get("scope") or token.get("scopes") or ""
                granted_scopes = raw_scopes if isinstance(raw_scopes, list) else [item for item in str(raw_scopes).replace(" ", ",").split(",") if item]
                if "user.info.basic" not in granted_scopes:
                    raise SocialProviderError("insufficient_permissions", "TikTok no concedió el permiso básico para identificar la cuenta.", permanent=True)
                discovered = await discover_tiktok_destination(access_token, provider_user_id, granted_scopes, http)
        if not discovered:
            connection.status = "insufficient_permissions" if oauth.provider == "facebook" else "incompatible_account"
            connection.last_error = "No se encontró una cuenta compatible con permiso efectivo para crear contenido."
            db.commit()
            return redirect_oauth("no_accounts")
        connection.provider_user_id = provider_user_id
        connection.display_name = discovered[0].get("display_name")
        connection.username = discovered[0].get("username")
        connection.avatar_url = discovered[0].get("avatar_url")
        connection.granted_scopes = list(discovered[0].get("granted_scopes") or [])
        connection.encrypted_access_token = encrypt_secret(access_token)
        connection.encrypted_refresh_token = encrypt_secret(refresh_token) if refresh_token else None
        expires_in = int(token.get("expires_in") or 0)
        connection.token_expires_at = now_utc() + timedelta(seconds=expires_in) if expires_in else None
        connection.status = "connected"
        connection.reconnect_required = False
        connection.connected_by_user_id = user.id
        connection.last_verified_at = now_utc()
        connection.revoked_at = None
        connection.last_error = None
        # A reconnect is authoritative for this provider+tenant. Historical
        # rows remain for audit/references but cannot appear or publish.
        for stale in db.scalars(select(MarketingSocialDestination).where(
            MarketingSocialDestination.connection_id == connection.id,
            MarketingSocialDestination.client_id == client_record.id,
        )).all():
            stale.status = "disconnected"
            stale.is_selected = False
            stale.encrypted_access_token = None
        for item in discovered:
            destination = db.scalar(select(MarketingSocialDestination).where(
                MarketingSocialDestination.connection_id == connection.id,
                MarketingSocialDestination.network == item["network"],
                MarketingSocialDestination.platform_account_id == item["platform_account_id"],
            ))
            if not destination:
                destination = MarketingSocialDestination(
                    agency_id=client_record.agency_id, client_id=client_record.id, connection_id=connection.id,
                    network=item["network"], platform_account_id=item["platform_account_id"],
                    display_name=item["display_name"],
                )
                db.add(destination)
            for field in ("page_id", "ig_business_id", "display_name", "username", "avatar_url", "account_type", "granted_scopes", "capabilities"):
                if field in item:
                    setattr(destination, field, item.get(field))
            destination.encrypted_access_token = encrypt_secret(item["access_token"])
            destination.token_expires_at = connection.token_expires_at
            destination.status = "connected"
        db.commit()
    except SocialProviderError as exc:
        connection.status = "token_expired" if exc.reconnect else "error"
        connection.reconnect_required = exc.reconnect
        connection.last_error = exc.public_message
        db.commit()
        return redirect_oauth("error", exc.code)
    return redirect_oauth("connected")


@router.post("/networks/{network}/verify", response_model=MarketingConnectionOut)
async def verify_network(network: str, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if network not in ALLOWED_NETWORKS:
        raise HTTPException(404, "Red social no disponible")
    client = _client(db, user, client_id)
    connection = next(item for item in _connections(db, client) if item.network == network)
    if not connection.encrypted_access_token:
        raise HTTPException(409, "La red no tiene una autorización que pueda verificarse")
    if connection.token_expires_at and _now(connection.token_expires_at) <= now_utc():
        connection.status = "token_expired"
        connection.reconnect_required = True
        connection.last_error = "La autorización venció; vuelve a conectar la cuenta."
        db.commit()
        return _connection_out(db, connection)
    try:
        access_token = decrypt_secret(connection.encrypted_access_token)
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as http:
            if network == "facebook":
                discovered = await discover_meta_destinations("facebook", access_token, http)
            elif network == "instagram":
                if "instagram_business_basic" in (connection.granted_scopes or []):
                    discovered = await discover_instagram_destination(access_token, connection.granted_scopes or [], http)
                else:
                    # Preserve verification for pre-existing Instagram
                    # connections created through Facebook Login.
                    discovered = await discover_meta_destinations("instagram", access_token, http)
            else:
                discovered = await discover_tiktok_destination(access_token, connection.provider_user_id or "", connection.granted_scopes or [], http)
        if not discovered:
            raise SocialProviderError("incompatible_account", "El proveedor ya no devuelve una cuenta compatible.", permanent=True)
        connection.status = "connected"
        connection.reconnect_required = False
        connection.last_verified_at = now_utc()
        connection.last_error = None
        db.commit()
    except SocialProviderError as exc:
        connection.status = "token_expired" if exc.reconnect else ("insufficient_permissions" if exc.code == "insufficient_permissions" else "error")
        connection.reconnect_required = exc.reconnect
        connection.last_error = exc.public_message
        db.commit()
    return _connection_out(db, connection)


@router.patch("/destinations/{destination_id}/selection", response_model=MarketingConnectionOut)
def select_destination(destination_id: uuid.UUID, payload: MarketingDestinationSelection, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    destination = db.scalar(select(MarketingSocialDestination).where(
        MarketingSocialDestination.id == destination_id,
        MarketingSocialDestination.client_id == client.id,
        MarketingSocialDestination.agency_id == client.agency_id,
    ))
    if not destination:
        raise HTTPException(404, "Cuenta destino no disponible")
    if payload.is_selected and (destination.status != "connected" or not any((destination.capabilities or {}).values())):
        raise HTTPException(409, "Esta cuenta no tiene autorización de publicación vigente")
    destination.is_selected = payload.is_selected
    db.commit()
    connection = db.get(MarketingSocialConnection, destination.connection_id)
    return _connection_out(db, connection)


@router.post("/networks/{network}/disconnect", response_model=MarketingConnectionOut)
async def disconnect_network(network: str, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if network not in ALLOWED_NETWORKS:
        raise HTTPException(404, "Red social no disponible")
    client = _client(db, user, client_id)
    connection = next(item for item in _connections(db, client) if item.network == network)
    provider_revoked = False
    if connection.encrypted_access_token:
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=False) as http:
                provider_revoked = await revoke_authorization(network, decrypt_secret(connection.encrypted_access_token), http)
        except Exception:
            provider_revoked = False
    destinations = db.scalars(select(MarketingSocialDestination).where(
        MarketingSocialDestination.connection_id == connection.id,
        MarketingSocialDestination.client_id == client.id,
    )).all()
    destination_ids = [item.id for item in destinations]
    if destination_ids:
        jobs = db.scalars(select(MarketingPostDestination).where(
            MarketingPostDestination.client_id == client.id,
            MarketingPostDestination.destination_id.in_(destination_ids),
            MarketingPostDestination.status.in_(("approved", "scheduled", "publishing", "failed")),
        )).all()
        for job in jobs:
            job.status = "cancelled"
            job.error_code = "connection_disconnected"
            job.error_message = "La conexión fue desconectada antes de publicar."
    for destination in destinations:
        destination.encrypted_access_token = None
        destination.status = "disconnected"
        destination.is_selected = False
    connection.encrypted_access_token = None
    connection.encrypted_refresh_token = None
    connection.status = "disconnected"
    connection.reconnect_required = False
    connection.revoked_at = now_utc()
    connection.last_error = None if provider_revoked or not provider_readiness(network).configured else "La autorización local fue eliminada; el proveedor no confirmó la revocación remota."
    db.commit()
    return _connection_out(db, connection)


@router.get("/destinations/{destination_id}/creator-info")
async def creator_info(destination_id: uuid.UUID, client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    destination = db.scalar(select(MarketingSocialDestination).where(
        MarketingSocialDestination.id == destination_id,
        MarketingSocialDestination.client_id == client.id,
        MarketingSocialDestination.agency_id == client.agency_id,
        MarketingSocialDestination.network == "tiktok",
        MarketingSocialDestination.status == "connected",
    ))
    if not destination or not destination.encrypted_access_token:
        raise HTTPException(404, "Cuenta TikTok no disponible")
    try:
        async with httpx.AsyncClient(timeout=20) as http:
            return await tiktok_creator_info(decrypt_secret(destination.encrypted_access_token), http)
    except SocialProviderError as exc:
        raise HTTPException(502, {"code": exc.code, "message": exc.public_message}) from exc


@router.post("/posts/{post_id}/publish-now", response_model=MarketingPostOut)
async def publish_now(
    post_id: uuid.UUID, payload: MarketingPublishConfirmation,
    client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    if not payload.confirm:
        raise HTTPException(422, "Confirma expresamente la vista previa y las cuentas destino")
    post = _post_for_user(db, user, post_id, client_id)
    if post.status != "approved":
        raise HTTPException(409, "Aprueba la versión final antes de publicar")
    rows = db.scalars(select(MarketingPostDestination).where(
        MarketingPostDestination.post_id == post.id,
        MarketingPostDestination.client_id == post.client_id,
        MarketingPostDestination.status == "approved",
    )).all()
    if not rows:
        raise HTTPException(422, "Debes conectar al menos una cuenta en Redes conectadas antes de publicar.")
    post.status = "scheduled"
    for row in rows:
        row.status = "scheduled"
        row.scheduled_at = now_utc()
        row.next_attempt_at = now_utc()
    _event(db, post, "publish_now_confirmed", user)
    db.commit()
    async with httpx.AsyncClient(timeout=45, follow_redirects=False) as http:
        for row in rows:
            try:
                await publish_job(db, row, http)
            except SocialProviderError as exc:
                row.status = "requires_reconnect" if exc.reconnect else "failed"
                row.error_code = exc.code
                row.error_message = exc.public_message
                db.commit()
    db.refresh(post)
    return _post_out(post, db)


@router.get("/public-media/{post_id}")
def public_social_media(post_id: uuid.UUID, expires: int = Query(...), signature: str = Query(...), db: Session = Depends(get_db)):
    if not verify_media_signature(str(post_id), expires, signature):
        raise HTTPException(404, "Recurso no disponible")
    post = db.get(MarketingPost, post_id)
    if not post or not post.approved_at:
        raise HTTPException(404, "Recurso no disponible")
    if post.image_data:
        data, mime = post.image_data, post.image_mime or "image/png"
    elif post.asset_id:
        asset = db.scalar(select(MarketingAsset).where(
            MarketingAsset.id == post.asset_id, MarketingAsset.client_id == post.client_id,
            MarketingAsset.agency_id == post.agency_id, MarketingAsset.is_active.is_(True),
        ))
        if not asset:
            raise HTTPException(404, "Recurso no disponible")
        data, mime = asset.image_data, asset.mime_type
    else:
        raise HTTPException(404, "Recurso no disponible")
    return Response(content=data, media_type=mime, headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"})


@router.get("/calendar", response_model=MarketingCalendarOut)
def calendar(client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    rows = db.scalars(select(MarketingPost).where(
        MarketingPost.client_id == client.id,
        MarketingPost.agency_id == client.agency_id,
    ).order_by(MarketingPost.scheduled_at, MarketingPost.created_at.desc())).all()
    return {
        "posts": [_post_out(row, db) for row in rows],
        "timezone": client.google_calendar_timezone or "America/Lima",
        "worker_enabled": get_settings().social_worker_enabled,
    }


@router.post("/generate-week", response_model=MarketingGenerationOut)
def generate_week(client_id: uuid.UUID | None = Query(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    client = _client(db, user, client_id)
    kit = _kit(db, client)
    current = now_utc()
    promotions = db.scalars(select(MarketingPromotion).where(MarketingPromotion.client_id == client.id, MarketingPromotion.agency_id == client.agency_id, MarketingPromotion.is_active.is_(True)).order_by(MarketingPromotion.ends_at, MarketingPromotion.created_at)).all()
    usable_promotions = [promo for promo in promotions if _promotion_lifecycle(promo, current) in {"active", "scheduled"}]
    products = db.scalars(select(MenuProduct).where(MenuProduct.client_id == client.id, MenuProduct.is_available.is_(True)).order_by(MenuProduct.position, MenuProduct.name)).all()
    if not usable_promotions and not products:
        raise HTTPException(400, "No hay promociones activas ni productos disponibles con información suficiente para generar publicaciones")
    created = []
    for index in range(kit.weekly_posts_count):
        promotion = usable_promotions[index] if index < len(usable_promotions) else None
        product_index = index - len(usable_promotions)
        product = _product(db, client, promotion.product_id) if promotion and promotion.product_id else (products[product_index] if 0 <= product_index < len(products) else None)
        if not promotion and not product:
            break
        title = promotion.title if promotion else product.name
        parts = [title]
        if promotion and promotion.description:
            parts.append(promotion.description)
        if promotion and promotion.price_promotional is not None:
            parts.append(f"Precio promocional: S/ {Decimal(promotion.price_promotional):.2f}")
        elif product and product.price is not None:
            parts.append(f"Precio: S/ {Decimal(product.price):.2f}")
        if promotion and promotion.terms:
            parts.append(f"Condiciones: {promotion.terms}")
        post = MarketingPost(
            client_id=client.id, agency_id=client.agency_id, promotion_id=promotion.id if promotion else None,
            product_id=product.id if product else None, asset_id=promotion.asset_id if promotion else None,
            internal_title=f"Publicación semanal — {title}", copy="\n".join(parts),
            cta=(promotion.cta if promotion else "") or kit.default_cta or ("Escríbenos por WhatsApp" if kit.whatsapp else ""),
            intervention_level="original", format="1080x1080", target_networks=[], status="pending_approval",
            image_generation_status="not_required", source="marketing_weekly", campaign="weekly", publication_id="",
        )
        db.add(post)
        db.flush()
        post.publication_id = str(post.id)
        created.append(post)
    db.commit()
    for post in created:
        db.refresh(post)
    configured = resolve_provider_credentials(db, client.agency_id, "openai") is not None
    return {"created": [_post_out(post, db) for post in created], "provider": "openai" if configured else "not_configured", "image_generation_pending": False}
