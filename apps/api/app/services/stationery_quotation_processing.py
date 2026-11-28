"""Deferred, idempotent Stage 4 processing for closed stationery quotations."""
from __future__ import annotations

import re
import socket
import uuid
from decimal import Decimal, ROUND_HALF_UP
from typing import Awaitable, Callable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from ..models import Agent, now_utc
from ..models_stationery import StationeryCatalogItem, StationeryCatalogVersion
from ..models_stationery_quotations import (
    StationeryQuotation, StationeryQuotationExtraction, StationeryQuotationLine,
    StationeryQuotationProcessingJob, StationeryQuotationSource,
)
from .stationery_quotation_workflow import _event
from .stationery_quotation import _exact_presentation_plan
from .stationery_vision import (
    ExtractedStationeryLine, Legibility, StationeryListExtraction,
    StationeryVisionError, commercial_quantity_units,
)
from .stationery_vision import SUPPORTED_IMAGE_TYPES, extract_stationery_list
from .providers import resolve_agent_credentials

MONEY = Decimal("0.01")
VisionExtractor = Callable[[bytes, str], Awaitable[StationeryListExtraction]]


def real_vision_extractor(db: Session, quotation: StationeryQuotation) -> VisionExtractor:
    """Resolve only the active agent explicitly bound to this quotation."""
    if quotation.agent_id is None:
        raise StationeryVisionError("quotation has no assigned channel agent")
    agent = db.scalar(select(Agent).where(
        Agent.id == quotation.agent_id,
        Agent.client_id == quotation.client_id,
        Agent.is_active.is_(True),
    ))
    if agent is None:
        raise StationeryVisionError("the quotation's assigned agent is unavailable")
    credentials = resolve_agent_credentials(db, agent)
    model = agent.image_model.strip() or agent.model.strip()
    if not credentials or not model:
        raise StationeryVisionError("vision provider configuration is incomplete")
    base_url, api_key = credentials
    async def extract(data: bytes, mime: str) -> StationeryListExtraction:
        if mime.split(";", 1)[0].strip().lower() not in {"image/jpeg", "image/png", "image/webp"}:
            raise StationeryVisionError("unsupported quotation image type")
        return await extract_stationery_list(base_url=base_url, api_key=api_key, model=model, image=data, content_type=mime)
    return extract


def claim_next_job(db: Session, worker_id: str, *, lease_seconds: int = 300) -> StationeryQuotationProcessingJob | None:
    """Atomically claim pending or expired work; caller commits before OCR."""
    from datetime import timedelta
    now = now_utc()
    job = db.scalar(select(StationeryQuotationProcessingJob).where(or_(
        StationeryQuotationProcessingJob.status == "pending",
        (StationeryQuotationProcessingJob.status == "processing") & (StationeryQuotationProcessingJob.lease_expires_at < now),
    )).order_by(StationeryQuotationProcessingJob.created_at).with_for_update(skip_locked=True).limit(1))
    if job is None:
        return None
    job.status, job.lease_owner, job.lease_expires_at = "processing", worker_id, now + timedelta(seconds=lease_seconds)
    return job


async def run_worker_once(session_factory, *, worker_id: str | None = None, vision_factory=None) -> bool:
    """Independent worker entry point; no webhook or in-memory queue required."""
    worker_id = worker_id or f"{socket.gethostname()}:{id(session_factory)}"
    with session_factory() as db:
        job = claim_next_job(db, worker_id)
        if job is None:
            return False
        quotation_id = job.quotation_id
        db.commit()  # release row lock before external OCR
    with session_factory() as db:
        try:
            quote = db.get(StationeryQuotation, quotation_id)
            extractor = vision_factory(db, quote) if vision_factory else real_vision_extractor(db, quote)
            job = await process_quotation(db, quotation_id=quotation_id, vision_extractor=extractor)
            job.lease_owner = job.lease_expires_at = None
            db.commit()
        except Exception as exc:
            job = db.scalar(select(StationeryQuotationProcessingJob).where(StationeryQuotationProcessingJob.quotation_id == quotation_id).order_by(StationeryQuotationProcessingJob.created_at.desc()).limit(1))
            if job:
                job.status, job.error, job.lease_owner, job.lease_expires_at = "failed", str(exc)[:1000], None, None
                db.commit()
        return True


def enqueue_processing(db: Session, quotation: StationeryQuotation) -> StationeryQuotationProcessingJob:
    job = db.scalar(select(StationeryQuotationProcessingJob).where(
        StationeryQuotationProcessingJob.quotation_id == quotation.id,
        StationeryQuotationProcessingJob.revision == quotation.revision,
    ))
    if job is None:
        job = StationeryQuotationProcessingJob(client_id=quotation.client_id, quotation_id=quotation.id, revision=quotation.revision)
        db.add(job)
        db.flush()
    return job


def _text_lines(text: str) -> StationeryListExtraction:
    lines = []
    for number, raw in enumerate((line.strip() for line in text.splitlines()), 1):
        if not raw:
            continue
        fraction = re.match(r"^(\d+)\s*/\s*(\d+)\s+de\s+(gruesas?|gr)\b\s*(?:de\s+)?(.*)$", raw, re.IGNORECASE)
        commercial = re.match(r"^(\d+)\s*(?:[xX]\s*)?(docenas?|doc|gruesas?|gr|unidades?|uni)\b\s*(?:de\s+)?(.*)$", raw, re.IGNORECASE)
        match = re.match(r"^(?:(\d+)\s*[xX]?[\s-]+)?(.+)$", raw)
        if fraction:
            quantity, presentation, description = int(fraction.group(1)), f"{fraction.group(1)}/{fraction.group(2)} de {fraction.group(3)}", fraction.group(4).strip()
        elif commercial:
            quantity, presentation, description = int(commercial.group(1)), commercial.group(2), commercial.group(3).strip()
        else:
            quantity = int(match.group(1)) if match and match.group(1) else None
            presentation = None
            description = match.group(2).strip() if match else None
        lines.append(ExtractedStationeryLine(
            line_number=number, original_text=raw, quantity=quantity, description=description,
            brand=None, presentation=presentation, code_hint=None, legibility=Legibility.READABLE,
            illegible_fragments=[], ambiguities=[], needs_review=quantity is None,
        ))
    return StationeryListExtraction(lines=lines, document_warnings=[], partially_legible=any(line.needs_review for line in lines))


def _serialize(extraction: StationeryListExtraction) -> dict:
    return extraction.model_dump(mode="json")


async def process_quotation(
    db: Session, *, quotation_id: uuid.UUID, vision_extractor: VisionExtractor | None = None
) -> StationeryQuotationProcessingJob:
    """Run outside the webhook transaction; never sends, approves, or renders."""
    quote = db.scalar(select(StationeryQuotation).where(StationeryQuotation.id == quotation_id).with_for_update())
    if quote is None or quote.status in {"approved", "sent"} or quote.collection_status != "closed":
        raise ValueError("only a closed, unapproved quotation can be processed")
    version = db.scalar(select(StationeryCatalogVersion).where(
        StationeryCatalogVersion.id == quote.catalog_version_id,
        StationeryCatalogVersion.client_id == quote.client_id,
    ))
    job = enqueue_processing(db, quote)
    if version is None:
        job.status, job.error = "failed", "quotation catalog version is unavailable"
        db.flush(); return job
    job.status, job.error, job.attempts = "processing", None, job.attempts + 1
    sources = db.scalars(select(StationeryQuotationSource).where(
        StationeryQuotationSource.quotation_id == quote.id,
        StationeryQuotationSource.client_id == quote.client_id,
        StationeryQuotationSource.is_control.is_(False),
    ).order_by(StationeryQuotationSource.source_position)).all()
    extracted: list[tuple[StationeryQuotationSource, StationeryListExtraction]] = []
    for source in sources:
        record = db.scalar(select(StationeryQuotationExtraction).where(StationeryQuotationExtraction.source_id == source.id))
        try:
            if source.source_kind == "text": result = _text_lines(source.text)
            elif source.source_kind == "image" and vision_extractor and source.media_data:
                result = await vision_extractor(source.media_data, source.media_mime or "image/jpeg")
            else:
                raise StationeryVisionError("document/image format has no safe configured processor")
            if record is None:
                record = StationeryQuotationExtraction(client_id=quote.client_id, quotation_id=quote.id, source_id=source.id)
                db.add(record)
            record.status, record.extraction, record.error, record.processed_at = "completed", _serialize(result), None, now_utc()
            extracted.append((source, result))
        except (StationeryVisionError, ValueError) as exc:
            if record is None:
                record = StationeryQuotationExtraction(client_id=quote.client_id, quotation_id=quote.id, source_id=source.id)
                db.add(record)
            record.status, record.extraction, record.error, record.processed_at = "failed", {}, str(exc)[:1000], now_utc()
    db.flush()
    # Reprocessing replaces only preliminary lines and is blocked above for approved quotes.
    db.query(StationeryQuotationLine).filter_by(quotation_id=quote.id, client_id=quote.client_id).delete(synchronize_session=False)
    line_number = 0; total = Decimal("0")
    for source, result in extracted:
        for item in result.lines:
            candidates = db.scalars(select(StationeryCatalogItem).where(
                StationeryCatalogItem.client_id == quote.client_id,
                StationeryCatalogItem.catalog_version_id == quote.catalog_version_id,
                StationeryCatalogItem.description_normalized == (item.description or "").casefold(),
            ).options(selectinload(StationeryCatalogItem.presentations))).all()
            status = "needs_review"; product = None; selected_presentation = item.presentation
            if item.legibility is Legibility.UNREADABLE: status = "unreadable"
            elif item.needs_review or item.quantity is None: status = "needs_review"
            elif not candidates: status = "not_found"
            elif len(candidates) != 1: status = "needs_selection"
            elif not candidates[0].is_available: status = "unavailable"; product = candidates[0]
            else:
                product = candidates[0]
                # Price only the literal catalog presentation or the one whose
                # catalog quantity equals an explicit docena/gruesa/unidad.
                # In particular, a quarter gross is not priced from a gross.
                presentations = list(product.presentations)
                selected = None
                if item.presentation:
                    literal = item.presentation.casefold()
                    matches = [row for row in presentations if row.label.casefold() == literal]
                    if len(matches) == 1:
                        selected = matches[0]
                    else:
                        equivalent = commercial_quantity_units(1, item.presentation)
                        matches = [row for row in presentations if row.quantity == equivalent]
                        if len(matches) == 1:
                            selected = matches[0]
                    status = "matched" if selected else "needs_presentation"
                else:
                    individual = [row for row in presentations if row.quantity == 1]
                    # Unit requests are physical quantities.  Use only an
                    # exact combination of literal catalog presentations;
                    # never pro-rate a box or round a quantity up.
                    plan = _exact_presentation_plan(product, item.unit_equivalent or item.quantity)
                    selected = individual[0] if len(individual) == 1 else None
                    status = "matched" if plan else "needs_presentation"
                if selected is not None:
                    price = selected.price
                    selected_presentation = selected.label
                else:
                    price = None
                    selected_presentation = item.presentation
            if product is None or status != "matched":
                price = None
                selected_presentation = item.presentation
            components = []
            if product is not None and status == "matched":
                if item.presentation:
                    # quantity is commercial here (e.g. 2 docenas), while
                    # requested_units remains the physical quantity (24).
                    components = [(selected.label, item.quantity, selected.quantity, selected.price)]
                else:
                    components = [
                        (choice.presentation.label, choice.count, choice.presentation.units_per_presentation, choice.presentation.price)
                        for choice in _exact_presentation_plan(product, item.unit_equivalent or item.quantity) or ()
                    ]
            if not components:
                components = [(selected_presentation, item.quantity or 1, None, None)]
            for presentation, commercial_quantity, presentation_quantity, component_price in components:
                line_number += 1
                subtotal = (
                    Decimal(commercial_quantity) * component_price
                ).quantize(MONEY, rounding=ROUND_HALF_UP) if component_price is not None else Decimal("0")
                total += subtotal
                db.add(StationeryQuotationLine(client_id=quote.client_id, quotation_id=quote.id, line_number=line_number,
                    catalog_item_id=product.id if product else None, original_text=item.original_text, quantity=commercial_quantity,
                    product_code=product.code if product else None, description=product.description if product else item.description,
                    brand=product.brand if product else item.brand, presentation=presentation,
                    presentation_quantity=presentation_quantity, unit_price=component_price, subtotal=subtotal,
                    is_available=product.is_available if product else None, review_status=status,
                    notes={"source_id": str(source.id), "source_line": item.line_number, "ambiguities": item.ambiguities,
                           "confidence": item.legibility.value, "requested_units": item.unit_equivalent,
                           "physical_quantity": item.unit_equivalent or item.quantity,
                           "commercial_quantity": commercial_quantity,
                           "price_per_presentation": str(component_price) if component_price is not None else None}))
    quote.total = total.quantize(MONEY, rounding=ROUND_HALF_UP)
    job.status, job.completed_at = "completed", now_utc()
    _event(db, quote, "line_changed", details={"processing_job_id": str(job.id), "line_count": line_number})
    db.flush()
    return job
