"""Bridge a validated conversation draft into the durable quotation workflow.

The V10 catalog draft remains the pricing authority.  This module only copies
its already selected, tenant-scoped lines into the existing approval/PDF flow.
"""
from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models_stationery import StationeryCatalogItem
from ..models_stationery_conversation_drafts import StationeryConversationDraft
from ..models_stationery_quotations import StationeryQuotation
from ..services.leads import LeadContext
from .stationery_quotation_workflow import StationeryQuotationWorkflowError, add_line, create_draft


def draft_quotation_for_seller(db: Session, *, context: LeadContext, seller_id: uuid.UUID) -> StationeryQuotation:
    """Create once from a complete V10 draft, preserving seller and tenant."""
    marker = f"WhatsApp quotation draft:{context.conversation_id}"
    existing = db.scalar(select(StationeryQuotation).where(
        StationeryQuotation.client_id == context.client_id,
        StationeryQuotation.seller_id == seller_id,
        StationeryQuotation.original_text == marker,
    ).order_by(StationeryQuotation.created_at.desc()).limit(1).with_for_update())
    if existing is not None:
        return existing
    draft = db.scalar(select(StationeryConversationDraft).where(
        StationeryConversationDraft.client_id == context.client_id,
        StationeryConversationDraft.conversation_id == context.conversation_id,
    ))
    if draft is None or not draft.lines or any(not row.included_in_total for row in draft.lines):
        raise StationeryQuotationWorkflowError("all products must be selected before confirmation")
    quote = create_draft(
        db, client_id=context.client_id, seller_id=seller_id,
        catalog_version_id=draft.catalog_version_id, agent_id=context.agent_id,
        original_text=marker, collection_status="closed",
    )
    for number, row in enumerate(draft.lines, 1):
        if not row.selected_code or not row.selected_presentation or row.price_per_presentation is None:
            raise StationeryQuotationWorkflowError("a selected product and price are required")
        item = db.scalar(select(StationeryCatalogItem).where(
            StationeryCatalogItem.client_id == context.client_id,
            StationeryCatalogItem.catalog_version_id == draft.catalog_version_id,
            StationeryCatalogItem.code == row.selected_code,
        ))
        if item is None:
            raise StationeryQuotationWorkflowError("selected product is outside the active quotation catalog")
        line = add_line(
            db, quote, line_number=number,
            original_text=row.requested_description or item.description,
            quantity=row.commercial_quantity, review_status="matched",
            catalog_item_id=item.id, presentation=row.selected_presentation,
            unit_price=Decimal(row.price_per_presentation), is_available=True,
        )
        line.presentation_quantity = row.presentation_units
    quote.total = sum((Decimal(row.subtotal) for row in draft.lines), Decimal("0"))
    quote.status = "review"
    return quote
