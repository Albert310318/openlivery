"""Seller-only review commands for public stationery requests."""
from __future__ import annotations

import re
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models_stationery import StationeryCatalogItem, StationeryCatalogVersion
from ..models_stationery_quotations import StationeryQuotation, StationeryQuotationLine
from .stationery_quotation_workflow import StationeryQuotationWorkflowError, _event


def request_code(quote: StationeryQuotation) -> str:
    return f"MV-{str(quote.id).split('-')[0].upper()}"


def _quote(db: Session, client_id: uuid.UUID, seller_id: uuid.UUID, code: str) -> StationeryQuotation | None:
    match = re.fullmatch(r"MV-([0-9A-F]{8})", code.upper().strip())
    if not match:
        return None
    # The UUID prefix is only a human handle; tenant and seller remain mandatory filters.
    return db.scalar(select(StationeryQuotation).where(
        StationeryQuotation.client_id == client_id,
        StationeryQuotation.seller_id == seller_id,
        StationeryQuotation.id.cast(__import__('sqlalchemy').String).ilike(match.group(1) + "%"),
    ).with_for_update())


def review_summary(db: Session, client_id: uuid.UUID, seller_id: uuid.UUID, code: str) -> str:
    quote = _quote(db, client_id, seller_id, code)
    if quote is None:
        return "No encuentro esa solicitud para tu número autorizado."
    lines = list(db.scalars(select(StationeryQuotationLine).where(
        StationeryQuotationLine.quotation_id == quote.id,
        StationeryQuotationLine.client_id == client_id,
    ).order_by(StationeryQuotationLine.line_number)))
    pending = [line.line_number for line in lines if line.review_status != "matched" or not line.is_available or line.unit_price is None]
    rendered = [f"{line.line_number}. {line.description or line.original_text} ×{line.quantity} — " + (f"S/ {line.subtotal}" if line.line_number not in pending else "PENDIENTE") for line in lines]
    tail = (f"Pendientes: {', '.join(map(str, pending))}. Usa: CORREGIR {request_code(quote)} <línea> CODIGO <SKU>; "
            f"CORREGIR {request_code(quote)} <línea> CANTIDAD <n>; o CORREGIR {request_code(quote)} <línea> PRESENTACION <nombre>.") if pending else f"Total: S/ {sum((line.subtotal for line in lines), Decimal('0'))}. Escribe CONFIRMAR PRODUCTOS {request_code(quote)}."
    return f"{request_code(quote)} · {quote.buyer_name or 'Cliente'}\n" + "\n".join(rendered) + "\n" + tail


def correct_public_line(db: Session, client_id: uuid.UUID, seller_id: uuid.UUID, code: str, line_number: int, field: str, value: str) -> str:
    quote = _quote(db, client_id, seller_id, code)
    if quote is None or quote.status != "review":
        return "La solicitud no está disponible para revisión."
    line = db.scalar(select(StationeryQuotationLine).where(StationeryQuotationLine.quotation_id == quote.id, StationeryQuotationLine.client_id == client_id, StationeryQuotationLine.line_number == line_number).with_for_update())
    if line is None:
        return "No existe esa línea en la solicitud."
    field = field.upper()
    if field == "CANTIDAD":
        try: quantity = int(value)
        except ValueError: return "La cantidad debe ser un entero positivo."
        if quantity < 1: return "La cantidad debe ser positiva."
        line.quantity = quantity
    else:
        version = db.scalar(select(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == client_id, StationeryCatalogVersion.status == "active"))
        if version is None: return "No hay catálogo activo para esta papelería."
        item = db.scalar(select(StationeryCatalogItem).options(selectinload(StationeryCatalogItem.presentations)).where(StationeryCatalogItem.client_id == client_id, StationeryCatalogItem.catalog_version_id == version.id, StationeryCatalogItem.code == value.strip().upper(), StationeryCatalogItem.is_available.is_(True))) if field == "CODIGO" else None
        if field == "CODIGO":
            if item is None: return "No encuentro un SKU activo con ese código."
            line.catalog_item_id, line.product_code, line.description, line.brand = item.id, item.code, item.description, item.brand
            line.is_available = True
            # A code alone still needs an explicit validated presentation when it has alternatives.
            choices = [p for p in item.presentations if p.catalog_status == "VALIDADO"]
            if len(choices) != 1: line.review_status, line.unit_price, line.subtotal = "needs_review", None, Decimal("0")
            else:
                p = choices[0]; line.presentation, line.presentation_quantity, line.unit_price = p.label, p.quantity, Decimal(p.price); line.subtotal = line.quantity * Decimal(p.price); line.review_status = "matched"
        elif field == "PRESENTACION":
            if not line.catalog_item_id: return "Primero indica el CODIGO del producto."
            item = db.scalar(select(StationeryCatalogItem).options(selectinload(StationeryCatalogItem.presentations)).where(StationeryCatalogItem.id == line.catalog_item_id, StationeryCatalogItem.client_id == client_id, StationeryCatalogItem.catalog_version_id == version.id, StationeryCatalogItem.is_available.is_(True)))
            presentation = next((p for p in (item.presentations if item else []) if p.catalog_status == "VALIDADO" and p.label.casefold() == value.strip().casefold()), None)
            if presentation is None: return "Esa presentación no está disponible en el catálogo activo."
            line.presentation, line.presentation_quantity, line.unit_price = presentation.label, presentation.quantity, Decimal(presentation.price); line.subtotal = line.quantity * Decimal(presentation.price); line.is_available, line.review_status = True, "matched"
        else: return "Campo no reconocido. Usa CODIGO, CANTIDAD o PRESENTACION."
    if line.unit_price is not None and line.review_status == "matched": line.subtotal = line.quantity * line.unit_price
    _event(db, quote, "line_changed", details={"line_number": line_number, "review_status": line.review_status, "via": "seller_whatsapp"})
    return review_summary(db, client_id, seller_id, code)
