"""Public, price-free stationery quotation intake.

The signed link pins the tenant and seller; clients never send either identity.
"""
from __future__ import annotations

import uuid
import re
from decimal import Decimal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..database import get_db
from ..models import Agent, Client
from ..models_stationery import StationeryCatalogItem, StationeryCatalogVersion
from ..models_stationery_access import StationeryAuthorizedSeller
from ..models_stationery_quotations import StationeryQuotation
from ..ratelimit import stationery_public_image_rate_limit, stationery_public_rate_limit
from ..security import decode_stationery_quote_token
from ..services.providers import resolve_agent_credentials
from ..services.stationery_access import normalize_e164
from ..services.stationery_catalog import DatabaseStationeryCatalogProvider, normalize_search_text
from ..services.stationery_attributes import catalog_attributes
from ..services.stationery_quotation import ReviewStatus, StationeryQuotationEngine
from ..services.stationery_quotation_workflow import _event, add_line, create_draft
from ..services.stationery_public_notification import notify_public_request
from ..services.stationery_vision import ExtractedStationeryLine, Legibility, StationeryListExtraction, SUPPORTED_IMAGE_TYPES, extract_stationery_list

router = APIRouter(prefix="/stationery/public", tags=["Public stationery quotations"])

class PublicLine(BaseModel):
    quantity: int = Field(ge=1, le=100_000)
    # A photographed line may be useful even when it cannot safely be tied to
    # a SKU.  Keep it for the seller instead of forcing the buyer to guess.
    catalog_item_id: uuid.UUID | None = None
    presentation_id: uuid.UUID | None = None
    attributes: dict[str, str] = Field(default_factory=dict)
    preference_note: str | None = Field(default=None, max_length=500)
    original_text: str | None = Field(default=None, min_length=1, max_length=1_000)
    description: str | None = Field(default=None, max_length=500)
    brand: str | None = Field(default=None, max_length=200)
    presentation: str | None = Field(default=None, max_length=200)

    @field_validator("original_text", "description", "brand", "presentation")
    @classmethod
    def clean_optional_text(cls, value: str | None) -> str | None:
        return value.strip() if value and value.strip() else None

    @model_validator(mode="after")
    def pending_line_needs_text(self):
        if self.catalog_item_id is None and not (self.original_text or self.description):
            raise ValueError("Indica el producto o conserva la línea original para revisión")
        return self

class PublicRequest(BaseModel):
    document_type: str
    document_number: str
    buyer_name: str = Field(min_length=1, max_length=500)
    whatsapp_number: str = Field(min_length=8, max_length=40)
    lines: list[PublicLine] = Field(min_length=1, max_length=100)

    @field_validator("document_type")
    @classmethod
    def document_kind(cls, value: str):
        value = value.strip().upper()
        if value not in {"DNI", "RUC"}: raise ValueError("Documento debe ser DNI o RUC")
        return value

    @field_validator("document_number")
    @classmethod
    def document_number_valid(cls, value: str):
        return value.strip()

    @field_validator("document_number")
    @classmethod
    def document_number_length(cls, value: str, info):
        document_type = info.data.get("document_type")
        required_length = 8 if document_type == "DNI" else 11
        if not value.isascii() or not value.isdigit() or len(value) != required_length:
            raise ValueError(f"{document_type} debe tener exactamente {required_length} dígitos")
        return value

    @field_validator("whatsapp_number")
    @classmethod
    def phone(cls, value: str): return normalize_e164(value)

def _context(token: str, db: Session) -> tuple[Client, StationeryAuthorizedSeller]:
    payload = decode_stationery_quote_token(token)
    if not payload: raise HTTPException(404, "Enlace de cotización no válido o vencido")
    try: client_id, seller_id = uuid.UUID(payload["client_id"]), uuid.UUID(payload["seller_id"])
    except (ValueError, KeyError): raise HTTPException(404, "Enlace de cotización no válido o vencido")
    seller = db.scalar(select(StationeryAuthorizedSeller).where(StationeryAuthorizedSeller.id == seller_id, StationeryAuthorizedSeller.client_id == client_id, StationeryAuthorizedSeller.is_active.is_(True)))
    client = db.get(Client, client_id)
    if not seller or not client: raise HTTPException(404, "Este enlace ya no está disponible")
    return client, seller

@router.get("/links/{token}", dependencies=[Depends(stationery_public_rate_limit)])
def quote_context(token: str, db: Session = Depends(get_db)):
    client, seller = _context(token, db)
    return {"business_name": client.name, "seller_name": seller.name, "whatsapp": seller.whatsapp_number_normalized}

def _public_product(item: StationeryCatalogItem) -> dict:
    presentations = [row for row in item.presentations if row.catalog_status == "VALIDADO"]
    return {
        "id": str(item.id), "product": item.description, "brand": item.brand,
        "attributes": catalog_attributes(item.description, item.brand, *(row.label for row in presentations)),
        "presentations": [{"id": str(row.id), "label": row.label, "physical_quantity": row.physical_quantity,
            "unit_sale_registered": row.unit_sale_registered} for row in presentations],
    }


def _public_catalog_rows(db: Session, client_id: uuid.UUID, codes: set[str]) -> dict[str, StationeryCatalogItem]:
    if not codes:
        return {}
    rows = db.scalars(select(StationeryCatalogItem).options(selectinload(StationeryCatalogItem.presentations)).join(StationeryCatalogVersion).where(
        StationeryCatalogItem.client_id == client_id,
        StationeryCatalogVersion.client_id == client_id,
        StationeryCatalogVersion.status == "active",
        StationeryCatalogItem.code.in_(codes),
        StationeryCatalogItem.is_available.is_(True),
    )).all()
    return {row.code: row for row in rows}


_PRESENTATION_WORDS = {"doc", "docena", "docenas", "uni", "unidad", "unidades", "gr", "gruesa", "gruesas"}


def _catalog_brand(db: Session, client_id: uuid.UUID, text: str) -> str | None:
    """Find one literal active-catalog brand in a request, longest first."""
    normalized = normalize_search_text(text)
    if not normalized:
        return None
    brands = db.scalars(select(StationeryCatalogItem.brand).join(StationeryCatalogVersion).where(
        StationeryCatalogItem.client_id == client_id, StationeryCatalogVersion.client_id == client_id,
        StationeryCatalogVersion.status == "active", StationeryCatalogItem.is_available.is_(True),
        StationeryCatalogItem.brand != "",
    ).distinct()).all()
    for brand in sorted({row.strip() for row in brands if row.strip()}, key=lambda row: len(normalize_search_text(row)), reverse=True):
        phrase = normalize_search_text(brand)
        if re.search(rf"(?:^|\s){re.escape(phrase)}(?:$|\s)", normalized):
            return brand
    return None


def _lookup_source(db: Session, client: Client, source: ExtractedStationeryLine) -> ExtractedStationeryLine:
    """Separate explicitly written commercial metadata without changing source text."""
    original = source.description or source.original_text
    normalized = normalize_search_text(original)
    detected_brand = source.brand or _catalog_brand(db, client.id, original)
    brand_phrase = normalize_search_text(detected_brand or "")
    tokens = normalized.split()
    if brand_phrase:
        phrase_tokens = brand_phrase.split()
        for index in range(len(tokens) - len(phrase_tokens) + 1):
            if tokens[index:index + len(phrase_tokens)] == phrase_tokens:
                tokens[index:index + len(phrase_tokens)] = []
                break
    presentation = source.presentation
    if not presentation:
        found = next((token.upper() for token in tokens if token in _PRESENTATION_WORDS), None)
        if found:
            presentation = found
            tokens.remove(found.casefold())
    # A leading count belongs to quantity only when explicitly written.
    quantity = source.quantity
    if quantity is None and tokens and tokens[0].isdigit():
        quantity = int(tokens.pop(0))
    description = " ".join(tokens).strip() or source.description
    return source.model_copy(update={"description": description, "brand": detected_brand, "presentation": presentation, "quantity": quantity})


def _catalog_lookup(db: Session, client: Client, source: ExtractedStationeryLine) -> tuple[list[dict], str | None, str | None]:
    """Use the one public predictive-search path for typing and imports.

    The image's uncertainty remains on the original line.  The lookup clone
    only removes that global gate so a doubtful colour or quantity cannot hide
    an otherwise exact, tenant-scoped product match.
    """
    source = _lookup_source(db, client, source)
    if len(normalize_search_text(source.description or "")) < 2:
        return [], None, None
    lookup_source = source.model_copy(update={
        "legibility": Legibility.READABLE, "illegible_fragments": [], "ambiguities": [], "needs_review": False,
    })
    draft = StationeryQuotationEngine(DatabaseStationeryCatalogProvider(db)).create_draft(
        client.id, StationeryListExtraction(lines=[lookup_source], document_warnings=[], partially_legible=False),
    )
    resolved = draft.lines[0]
    codes = {candidate.code for candidate in resolved.candidates}
    if resolved.selected_code:
        codes.add(resolved.selected_code)
    by_code = _public_catalog_rows(db, client.id, codes)
    # An explicitly written brand is a hard public-search constraint.  It
    # prevents a generic high score from offering another manufacturer.
    explicit_brand = normalize_search_text(source.brand or "")
    candidate_codes = [candidate.code for candidate in resolved.candidates if candidate.code in by_code and (
        not explicit_brand or normalize_search_text(by_code[candidate.code].brand) == explicit_brand
    )]
    suggestions = [_public_product(by_code[code]) for code in candidate_codes]
    selected_code = resolved.selected_code if resolved.review_status is ReviewStatus.MATCHED else None
    if selected_code and selected_code not in candidate_codes:
        selected_code = None
    return suggestions, selected_code, resolved.selected_presentation


@router.get("/links/{token}/catalog", dependencies=[Depends(stationery_public_rate_limit)])
def quote_catalog(token: str, q: str = "", brand: str | None = None, presentation: str | None = None, db: Session = Depends(get_db)):
    client, _seller = _context(token, db)
    source = ExtractedStationeryLine(line_number=1, original_text=q, quantity=1, description=q, brand=brand, presentation=presentation, code_hint=None, legibility=Legibility.READABLE, illegible_fragments=[], ambiguities=[], needs_review=False)
    suggestions, _selected_code, _selected_presentation = _catalog_lookup(db, client, source)
    return suggestions

@router.post("/links/{token}/requests", dependencies=[Depends(stationery_public_rate_limit)])
async def submit_request(token: str, payload: PublicRequest, db: Session = Depends(get_db)):
    client, seller = _context(token, db)
    version = db.scalar(select(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == client.id, StationeryCatalogVersion.status == "active"))
    if not version: raise HTTPException(409, "El catálogo no está disponible en este momento")
    quote = create_draft(db, client_id=client.id, seller_id=seller.id, catalog_version_id=version.id, original_text="Solicitud web pública", collection_status="closed")
    try:
        for number, requested in enumerate(payload.lines, 1):
            item = None
            if requested.catalog_item_id:
                item = db.scalar(select(StationeryCatalogItem).options(selectinload(StationeryCatalogItem.presentations)).where(StationeryCatalogItem.id == requested.catalog_item_id, StationeryCatalogItem.client_id == client.id, StationeryCatalogItem.catalog_version_id == version.id, StationeryCatalogItem.is_available.is_(True)))
                if not item: raise ValueError("Un producto ya no está disponible")
            presentation = next((p for p in item.presentations if p.id == requested.presentation_id and p.catalog_status == "VALIDADO"), None) if item else None
            if requested.presentation_id and not presentation: raise ValueError("La presentación seleccionada ya no está disponible")
            literal_preferences = "; ".join(f"{key}: {value}" for key, value in requested.attributes.items() if value)
            original_text = requested.original_text or (item.description if item else requested.description or "Producto pendiente")
            if literal_preferences: original_text += f" ({literal_preferences})"
            if requested.preference_note: original_text += f". Preferencia: {requested.preference_note}"
            exact = bool(item and presentation and sum(p.label == presentation.label and p.quantity == presentation.quantity for p in item.presentations) == 1)
            line = add_line(db, quote, line_number=number, original_text=original_text, quantity=requested.quantity,
                review_status="matched" if exact else "needs_review", catalog_item_id=item.id if item else None,
                presentation=presentation.label if exact else requested.presentation, unit_price=Decimal(presentation.price) if exact else None,
                is_available=True if item else None)
            if not item:
                line.description, line.brand = requested.description, requested.brand
            line.notes = {"requested_attributes": requested.attributes, "preference_note": requested.preference_note,
                "presentation_pending": not exact, "original_transcription": requested.original_text,
                "pending_identification": not bool(item)}
        # The buyer's legal data is compulsory, but pricing and approval remain
        # blocked until this seller resolves every pending line.
        quote.buyer_name = " ".join(payload.buyer_name.split())
        quote.buyer_document_type = payload.document_type
        quote.buyer_document_number = payload.document_number
        quote.price_validity = "Por confirmar con Papelería MV"
        quote.status = "review"
        quote.buyer_whatsapp_number = payload.whatsapp_number
        _event(db, quote, "submitted_for_review", details={"notification_status": "pending", "seller_id": str(seller.id)})
        db.commit()
    except ValueError as exc:
        db.rollback(); raise HTTPException(422, str(exc)) from exc
    # A disconnected channel leaves the durable event pending; retry happens
    # when the assigned seller next reaches the authenticated channel.
    try:
        await notify_public_request(db, client_id=client.id, quotation_id=quote.id)
    except Exception:
        db.rollback()
    return {"request_code": f"MV-{str(quote.id).split('-')[0].upper()}"}

@router.post("/links/{token}/extract", dependencies=[Depends(stationery_public_image_rate_limit)])
async def extract_list(token: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
    client, _seller = _context(token, db)
    content_type = (file.content_type or "").lower()
    if content_type not in SUPPORTED_IMAGE_TYPES: raise HTTPException(415, "Solo se admiten imágenes JPG, PNG, WEBP o GIF")
    data = await file.read()
    if not data or len(data) > 20 * 1024 * 1024: raise HTTPException(413, "La imagen debe pesar como máximo 20 MB")
    agent = db.scalar(select(Agent).where(Agent.client_id == client.id, Agent.is_active.is_(True), Agent.image_enabled.is_(True)).order_by(Agent.created_at).limit(1))
    credentials = resolve_agent_credentials(db, agent) if agent else None
    if not agent or not credentials or not (agent.image_model or agent.model).strip(): raise HTTPException(503, "La lectura de imágenes no está disponible temporalmente")
    base_url, api_key = credentials
    extraction = await extract_stationery_list(base_url=base_url, api_key=api_key, model=(agent.image_model or agent.model).strip(), image=data, content_type=content_type)
    payload = extraction.model_dump(mode="json")
    # Each product line runs through precisely the same V2 predictive lookup
    # used by the manual field.  A warning remains visible but does not turn
    # off candidate search or an otherwise unequivocal match.
    for result, source in zip(payload["lines"], extraction.lines):
        suggestions, selected_code, selected_presentation = _catalog_lookup(db, client, source)
        result["suggestions"] = suggestions
        selected_row = _public_catalog_rows(db, client.id, {selected_code}).get(selected_code) if selected_code else None
        selected = _public_product(selected_row) if selected_row else None
        if selected:
            selected_presentation_id = next((row["id"] for row in selected["presentations"] if row["label"] == selected_presentation), None)
            result["catalog_item"] = {**selected, "presentation_id": selected_presentation_id}
        else:
            result["catalog_item"] = None
            result["needs_review"] = True
            result["ambiguities"] = [*result["ambiguities"], "Producto pendiente de identificación por la vendedora."]
    return payload

