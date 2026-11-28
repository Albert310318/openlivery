"""Stage-one persistence rules for stationery quotations.

No HTTP, provider, PDF renderer, or WhatsApp sender is invoked here.  Future
stages must use these guards instead of writing quotation rows directly.
"""

from __future__ import annotations

import hashlib
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import Agent, User, now_utc
from ..models_stationery import StationeryCatalogItem, StationeryCatalogVersion
from ..models_stationery_access import StationeryAuthorizedSeller
from ..models_stationery_quotations import (
    StationeryQuotation,
    StationeryQuotationEvent,
    StationeryQuotationLine,
    StationeryQuotationSource,
)


class StationeryQuotationWorkflowError(ValueError):
    pass


def _event(db: Session, quotation: StationeryQuotation, action: str, *, actor_user_id=None, details: dict | None = None) -> None:
    db.add(StationeryQuotationEvent(
        client_id=quotation.client_id,
        quotation_id=quotation.id,
        action=action,
        actor_user_id=actor_user_id,
        details=details or {},
    ))


def create_draft(
    db: Session, *, client_id: uuid.UUID, seller_id: uuid.UUID, catalog_version_id: uuid.UUID,
    original_text: str = "", actor_user_id: uuid.UUID | None = None,
    agent_id: uuid.UUID | None = None,
    collection_status: str = "open",
) -> StationeryQuotation:
    seller = db.scalar(select(StationeryAuthorizedSeller).where(
        StationeryAuthorizedSeller.id == seller_id,
        StationeryAuthorizedSeller.client_id == client_id,
        StationeryAuthorizedSeller.is_active.is_(True),
    ))
    version = db.scalar(select(StationeryCatalogVersion).where(
        StationeryCatalogVersion.id == catalog_version_id,
        StationeryCatalogVersion.client_id == client_id,
        StationeryCatalogVersion.status == "active",
    ))
    if seller is None or version is None:
        raise StationeryQuotationWorkflowError("seller and active catalog must belong to the quotation client")
    if agent_id is not None:
        agent = db.scalar(select(Agent).where(
            Agent.id == agent_id,
            Agent.client_id == client_id,
            Agent.is_active.is_(True),
        ))
        if agent is None:
            raise StationeryQuotationWorkflowError("the assigned active agent must belong to the quotation client")
    if collection_status not in {"open", "closed"}:
        raise StationeryQuotationWorkflowError("invalid quotation collection status")
    quotation = StationeryQuotation(
        client_id=client_id, agent_id=agent_id, seller_id=seller_id, catalog_version_id=catalog_version_id,
        original_text=original_text, collection_status=collection_status,
    )
    db.add(quotation)
    db.flush()
    _event(db, quotation, "created", actor_user_id=actor_user_id, details={"catalog_version_id": str(catalog_version_id)})
    return quotation


def _editable(quotation: StationeryQuotation) -> None:
    if quotation.status in {"approved", "sent"}:
        raise StationeryQuotationWorkflowError("approved quotations are immutable")


def _resolved_lines(db: Session, quotation: StationeryQuotation) -> list[StationeryQuotationLine]:
    lines = db.scalars(select(StationeryQuotationLine).where(
        StationeryQuotationLine.quotation_id == quotation.id,
        StationeryQuotationLine.client_id == quotation.client_id,
    ).order_by(StationeryQuotationLine.line_number)).all()
    if not lines or any(
        line.review_status != "matched" or line.unit_price is None or not line.is_available
        for line in lines
    ):
        raise StationeryQuotationWorkflowError("all quotation lines need a matched available product and confirmed price")
    return lines


def request_buyer_details(db: Session, quotation: StationeryQuotation, *, actor_user_id: uuid.UUID | None = None) -> StationeryQuotation:
    """Move from product review to buyer-data collection only after resolution."""
    _editable(quotation)
    if quotation.status != "review":
        raise StationeryQuotationWorkflowError("buyer details can only be requested after product review")
    _resolved_lines(db, quotation)
    quotation.status = "buyer_data_pending"
    quotation.buyer_collection_step = "name"
    _event(db, quotation, "buyer_data_requested", actor_user_id=actor_user_id)
    return quotation


def record_buyer_name(quotation: StationeryQuotation, name: str) -> None:
    _editable(quotation)
    clean_name = " ".join(name.split())
    if quotation.status != "buyer_data_pending" or quotation.buyer_collection_step != "name" or not clean_name or len(clean_name) > 500:
        raise StationeryQuotationWorkflowError("buyer name is not valid at this step")
    quotation.buyer_name = clean_name
    quotation.buyer_collection_step = "document"


def record_buyer_document(quotation: StationeryQuotation, document_type: str, document_number: str) -> None:
    _editable(quotation)
    kind, number = document_type.strip().upper(), document_number.strip()
    if quotation.status != "buyer_data_pending" or quotation.buyer_collection_step != "document":
        raise StationeryQuotationWorkflowError("buyer document is not expected at this step")
    length = 8 if kind == "DNI" else 11 if kind == "RUC" else 0
    if not length or not number.isascii() or not number.isdigit() or len(number) != length:
        raise StationeryQuotationWorkflowError("buyer document format is invalid")
    quotation.buyer_document_type, quotation.buyer_document_number = kind, number
    quotation.buyer_collection_step = "validity"


def _buyer_details(name: str, document_type: str, document_number: str, price_validity: str) -> tuple[str, str, str, str]:
    clean_name = " ".join(name.split())
    clean_type = document_type.strip().upper()
    clean_number = document_number.strip()
    clean_validity = " ".join(price_validity.split())
    if not clean_name or len(clean_name) > 500:
        raise StationeryQuotationWorkflowError("buyer name or legal name is required")
    if clean_type not in {"DNI", "RUC"}:
        raise StationeryQuotationWorkflowError("buyer document must be DNI or RUC")
    expected_length = 8 if clean_type == "DNI" else 11
    if not clean_number.isascii() or not clean_number.isdigit() or len(clean_number) != expected_length:
        raise StationeryQuotationWorkflowError(f"{clean_type} must contain exactly {expected_length} digits")
    if not clean_validity or len(clean_validity) > 255:
        raise StationeryQuotationWorkflowError("price validity is required")
    # Format validation only.  This service makes no registry/official-verification claim.
    return clean_name, clean_type, clean_number, clean_validity


def record_buyer_details(
    db: Session, quotation: StationeryQuotation, *, name: str, document_type: str,
    document_number: str, price_validity: str, actor_user_id: uuid.UUID | None = None,
) -> StationeryQuotation:
    _editable(quotation)
    if quotation.status != "buyer_data_pending":
        raise StationeryQuotationWorkflowError("buyer details are not currently requested")
    _resolved_lines(db, quotation)
    name, document_type, document_number, price_validity = _buyer_details(
        name, document_type, document_number, price_validity
    )
    quotation.buyer_name = name
    quotation.buyer_document_type = document_type
    quotation.buyer_document_number = document_number
    quotation.price_validity = price_validity
    quotation.buyer_data_confirmed_at = None
    quotation.buyer_collection_step = None
    quotation.status = "buyer_data_confirmation"
    _event(db, quotation, "buyer_data_submitted", actor_user_id=actor_user_id)
    return quotation


def confirm_buyer_details(
    db: Session, quotation: StationeryQuotation, *, seller_id: uuid.UUID,
) -> StationeryQuotation:
    """Record the authorized seller's explicit final confirmation."""
    _editable(quotation)
    if quotation.status != "buyer_data_confirmation":
        raise StationeryQuotationWorkflowError("buyer details are not awaiting confirmation")
    if seller_id != quotation.seller_id:
        raise StationeryQuotationWorkflowError("only the quotation's authorized seller can confirm buyer details")
    seller = db.scalar(select(StationeryAuthorizedSeller).where(
        StationeryAuthorizedSeller.id == seller_id,
        StationeryAuthorizedSeller.client_id == quotation.client_id,
        StationeryAuthorizedSeller.is_active.is_(True),
    ))
    if seller is None:
        raise StationeryQuotationWorkflowError("seller is not authorized for this quotation")
    _resolved_lines(db, quotation)
    _buyer_details(
        quotation.buyer_name or "", quotation.buyer_document_type or "",
        quotation.buyer_document_number or "", quotation.price_validity or "",
    )
    quotation.buyer_data_confirmed_at = now_utc()
    quotation.status = "ready_for_approval"
    _event(db, quotation, "buyer_data_confirmed", details={"seller_id": str(seller_id)})
    return quotation


def _collection_open(quotation: StationeryQuotation) -> None:
    if quotation.collection_status != "open":
        raise StationeryQuotationWorkflowError("quotation evidence collection is closed")


def add_source(
    db: Session, quotation: StationeryQuotation, *, channel_key: str, external_message_id: str,
    source_kind: str, text: str = "", media_data: bytes | None = None, media_mime: str | None = None,
    media_filename: str | None = None, is_control: bool = False,
) -> StationeryQuotationSource:
    _editable(quotation)
    _collection_open(quotation)
    if source_kind not in {"text", "image", "document"} or not channel_key.strip() or not external_message_id.strip():
        raise StationeryQuotationWorkflowError("a typed source needs a channel and external message id")
    existing = db.scalar(select(StationeryQuotationSource).where(
        StationeryQuotationSource.client_id == quotation.client_id,
        StationeryQuotationSource.channel_key == channel_key,
        StationeryQuotationSource.external_message_id == external_message_id,
    ))
    if existing is not None:
        if existing.quotation_id != quotation.id:
            raise StationeryQuotationWorkflowError("external message is already bound to another quotation")
        return existing
    position = (db.scalar(select(StationeryQuotationSource.source_position).where(
        StationeryQuotationSource.quotation_id == quotation.id,
    ).order_by(StationeryQuotationSource.source_position.desc()).limit(1)) or 0) + 1
    source = StationeryQuotationSource(
        client_id=quotation.client_id, quotation_id=quotation.id, source_position=position,
        channel_key=channel_key, external_message_id=external_message_id, source_kind=source_kind,
        text=text, is_control=is_control, media_data=media_data, media_mime=media_mime, media_filename=media_filename,
        media_sha256=hashlib.sha256(media_data).hexdigest() if media_data else None,
    )
    db.add(source)
    # Make the unique external-message identity visible within this same unit
    # of work, so a webhook retry cannot queue a duplicate before commit.
    db.flush()
    _event(db, quotation, "source_added", details={"source_kind": source_kind, "source_position": position})
    return source


def add_line(
    db: Session, quotation: StationeryQuotation, *, line_number: int, original_text: str,
    quantity: int, review_status: str, catalog_item_id: uuid.UUID | None = None,
    presentation: str | None = None, unit_price: Decimal | None = None,
    is_available: bool | None = None,
) -> StationeryQuotationLine:
    _editable(quotation)
    if quotation.status not in {"draft", "review"}:
        raise StationeryQuotationWorkflowError("product lines are locked while buyer details are collected")
    if quantity < 1:
        raise StationeryQuotationWorkflowError("quantity must be positive")
    item = None
    if catalog_item_id is not None:
        item = db.scalar(select(StationeryCatalogItem).where(
            StationeryCatalogItem.id == catalog_item_id,
            StationeryCatalogItem.client_id == quotation.client_id,
            StationeryCatalogItem.catalog_version_id == quotation.catalog_version_id,
        ))
        if item is None:
            raise StationeryQuotationWorkflowError("catalog item is outside the quotation tenant or snapshot version")
    line = StationeryQuotationLine(
        client_id=quotation.client_id, quotation_id=quotation.id, line_number=line_number,
        catalog_item_id=catalog_item_id, original_text=original_text, quantity=quantity,
        product_code=item.code if item else None, description=item.description if item else None,
        brand=item.brand if item else None, presentation=presentation,
        unit_price=unit_price, is_available=is_available, review_status=review_status,
        subtotal=(Decimal(quantity) * unit_price) if review_status == "matched" and unit_price is not None else Decimal("0"),
    )
    db.add(line)
    # Approval validates persisted rows in the same transaction; make this
    # line visible before that query without committing the draft.
    db.flush()
    quotation.revision += 1
    _event(db, quotation, "line_changed", details={"line_number": line_number, "review_status": review_status})
    return line


def approve_quotation(
    db: Session, quotation: StationeryQuotation, *, seller_id: uuid.UUID,
) -> StationeryQuotation:
    """Authorize a quotation only from its authenticated active seller."""

    _editable(quotation)
    if quotation.status != "ready_for_approval" or quotation.buyer_data_confirmed_at is None:
        raise StationeryQuotationWorkflowError("buyer details must be explicitly confirmed before authorization")
    if seller_id != quotation.seller_id:
        raise StationeryQuotationWorkflowError("only the quotation's authorized seller can authorize it")
    seller = db.scalar(select(StationeryAuthorizedSeller).where(
        StationeryAuthorizedSeller.id == seller_id,
        StationeryAuthorizedSeller.client_id == quotation.client_id,
        StationeryAuthorizedSeller.is_active.is_(True),
    ))
    if seller is None:
        raise StationeryQuotationWorkflowError("seller is not authorized for this quotation")
    lines = _resolved_lines(db, quotation)
    buyer_name, document_type, document_number, price_validity = _buyer_details(
        quotation.buyer_name or "", quotation.buyer_document_type or "",
        quotation.buyer_document_number or "", quotation.price_validity or "",
    )
    total = sum((Decimal(line.subtotal) for line in lines), Decimal("0"))
    approved_at = now_utc()
    quotation.total = total
    quotation.approved_snapshot = {
        "revision": quotation.revision,
        "catalog_version_id": str(quotation.catalog_version_id),
        "seller_id": str(quotation.seller_id),
        # Rendering must not consult mutable quotation fields.  Capture the
        # approval date now so Stage 5 can use only this immutable snapshot.
        "approved_at": approved_at.isoformat(),
        "buyer": {"name": buyer_name, "document_type": document_type, "document_number": document_number},
        "price_validity": price_validity,
        "total": str(total),
        "lines": [{
            "line_number": line.line_number, "code": line.product_code, "description": line.description,
            "presentation": line.presentation, "quantity": line.quantity,
            "unit_price": str(line.unit_price), "subtotal": str(line.subtotal),
        } for line in lines],
    }
    quotation.status = "approved"
    quotation.approved_at = approved_at
    # This nullable legacy field denotes a platform-user approval.  A seller
    # confirmation must never impersonate an administrator.
    quotation.approved_by_user_id = None
    _event(db, quotation, "approved", details={
        "revision": quotation.revision,
        "seller_id": str(seller_id),
        "authorization": "seller_confirmation",
    })
    return quotation
