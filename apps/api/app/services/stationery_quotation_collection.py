"""Stage 3: tenant-scoped collection of inbound stationery quotation evidence.

This module does not run OCR, catalog matching, AI, PDF rendering, or network
delivery.  It only binds transport-authenticated inbound evidence to one open
quotation for its active authorized seller.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import User, now_utc
from ..models_stationery import StationeryCatalogVersion
from ..models_stationery_access import StationeryAuthorizedSeller
from ..models_stationery_quotations import StationeryQuotation, StationeryQuotationSource
from .stationery_access import require_stationery_client_admin
from .stationery_quotation_workflow import (
    StationeryQuotationWorkflowError,
    _event,
    add_source,
    create_draft,
)
from .stationery_quotation_processing import enqueue_processing


class StationeryCollectionError(ValueError):
    pass


@dataclass(frozen=True)
class StationeryCollectionResult:
    quotation_id: uuid.UUID | None
    accepted: bool
    mode: str
    source_id: uuid.UUID | None = None


def _command(text: str, media_kind: str | None) -> str | None:
    """Recognize only complete, text-only Spanish control commands."""

    if media_kind:
        return None
    plain = "".join(
        char for char in unicodedata.normalize("NFKD", (text or "").casefold())
        if not unicodedata.combining(char)
    )
    plain = " ".join(re.findall(r"[a-z0-9]+", plain))
    if plain in {"listo", "cotizar"}:
        return "close"
    if plain == "nueva cotizacion":
        return "new"
    return None


def _active_seller(db: Session, client_id: uuid.UUID, seller_id: uuid.UUID) -> StationeryAuthorizedSeller:
    seller = db.scalar(select(StationeryAuthorizedSeller).where(
        StationeryAuthorizedSeller.id == seller_id,
        StationeryAuthorizedSeller.client_id == client_id,
        StationeryAuthorizedSeller.is_active.is_(True),
    ))
    if seller is None:
        raise StationeryCollectionError("an active seller in the channel client is required")
    return seller


def _active_catalog_version(db: Session, client_id: uuid.UUID) -> StationeryCatalogVersion:
    version = db.scalar(select(StationeryCatalogVersion).where(
        StationeryCatalogVersion.client_id == client_id,
        StationeryCatalogVersion.status == "active",
    ).order_by(StationeryCatalogVersion.version_number.desc()).limit(1))
    if version is None:
        raise StationeryCollectionError("an active catalog is required before collecting a quotation")
    return version


def _open_quotation(db: Session, client_id: uuid.UUID, seller_id: uuid.UUID) -> StationeryQuotation | None:
    return db.scalar(select(StationeryQuotation).where(
        StationeryQuotation.client_id == client_id,
        StationeryQuotation.seller_id == seller_id,
        StationeryQuotation.collection_status == "open",
    ).with_for_update())


def _latest_quotation(db: Session, client_id: uuid.UUID, seller_id: uuid.UUID) -> StationeryQuotation | None:
    return db.scalar(select(StationeryQuotation).where(
        StationeryQuotation.client_id == client_id,
        StationeryQuotation.seller_id == seller_id,
    ).order_by(StationeryQuotation.created_at.desc(), StationeryQuotation.id.desc()).limit(1))


def _require_quotation_agent(quote: StationeryQuotation, agent_id: uuid.UUID | None) -> None:
    """Keep a seller's collection bound to the agent that opened it."""

    if agent_id is not None and quote.agent_id != agent_id:
        raise StationeryCollectionError("the seller's quotation belongs to a different channel agent")


def _get_or_create_open_quotation(
    db: Session, client_id: uuid.UUID, seller_id: uuid.UUID, *, agent_id: uuid.UUID | None = None,
) -> StationeryQuotation:
    quote = _open_quotation(db, client_id, seller_id)
    if quote is not None:
        _require_quotation_agent(quote, agent_id)
        return quote
    version = _active_catalog_version(db, client_id)
    # The partial unique index is the cross-worker concurrency guard.  A
    # savepoint lets a loser re-read the quote created by a concurrent worker.
    try:
        with db.begin_nested():
            quote = create_draft(
                db, client_id=client_id, seller_id=seller_id, catalog_version_id=version.id, agent_id=agent_id,
            )
        return quote
    except IntegrityError:
        quote = _open_quotation(db, client_id, seller_id)
        if quote is None:
            raise
        return quote


def _existing_source(
    db: Session, client_id: uuid.UUID, channel_key: str, external_message_id: str
) -> StationeryQuotationSource | None:
    return db.scalar(select(StationeryQuotationSource).where(
        StationeryQuotationSource.client_id == client_id,
        StationeryQuotationSource.channel_key == channel_key,
        StationeryQuotationSource.external_message_id == external_message_id,
    ))


def _record_conversation_control(
    db: Session, quotation: StationeryQuotation, *, channel_key: str, external_message_id: str,
    received_at: datetime | None,
) -> StationeryQuotationSource | None:
    """Persist only the transport id of a post-collection conversational turn.

    Buyer data stays on its dedicated quotation fields and is never copied into
    inbound evidence.  The empty control source is solely the durable webhook
    idempotency key.
    """
    if quotation.status in {"approved", "sent"}:
        return None
    position = (db.scalar(select(func.max(StationeryQuotationSource.source_position)).where(
        StationeryQuotationSource.quotation_id == quotation.id
    )) or 0) + 1
    source = StationeryQuotationSource(
        client_id=quotation.client_id, quotation_id=quotation.id,
        source_position=position, channel_key=channel_key,
        external_message_id=external_message_id, source_kind="text",
        text="", is_control=True, received_at=received_at or now_utc(),
    )
    try:
        with db.begin_nested():
            db.add(source)
            db.flush()
        return source
    except IntegrityError:
        return None


def collect_inbound_evidence(
    db: Session,
    *,
    client_id: uuid.UUID,
    seller_id: uuid.UUID,
    agent_id: uuid.UUID | None = None,
    channel_key: str,
    external_message_id: str,
    text: str = "",
    media_kind: str | None = None,
    media_data: bytes | None = None,
    media_mime: str | None = None,
    media_filename: str | None = None,
    received_at: datetime | None = None,
) -> StationeryCollectionResult:
    """Append one authenticated inbound item to the seller's open quotation.

    Caller-supplied text is evidence only: it cannot select `client_id` or
    `seller_id`.  Commands are persisted as control sources, making webhook
    retries idempotent without sending replies or invoking Stage 4 work.
    """

    if not channel_key.strip() or not external_message_id.strip():
        raise StationeryCollectionError("channel key and external message id are required")
    _active_seller(db, client_id, seller_id)
    existing = _existing_source(db, client_id, channel_key, external_message_id)
    if existing is not None:
        return StationeryCollectionResult(existing.quotation_id, False, "duplicate", existing.id)

    command = _command(text, media_kind)
    quote = _open_quotation(db, client_id, seller_id)
    if quote is not None:
        _require_quotation_agent(quote, agent_id)
    if command == "new" and quote is None:
        # A command after a closed/paused collection explicitly starts the
        # next request; it never reopens or mutates the previous quotation.
        quote = _get_or_create_open_quotation(db, client_id, seller_id, agent_id=agent_id)
    elif quote is None:
        latest = _latest_quotation(db, client_id, seller_id)
        if latest is not None:
            _require_quotation_agent(latest, agent_id)
            if latest.collection_status != "closed":
                return StationeryCollectionResult(latest.id, False, f"collection_{latest.collection_status}")
            control = _record_conversation_control(
                db, latest, channel_key=channel_key,
                external_message_id=external_message_id, received_at=received_at,
            )
            if control is None:
                return StationeryCollectionResult(latest.id, False, "duplicate")
            return StationeryCollectionResult(latest.id, False, f"collection_{latest.collection_status}", control.id)
        quote = _get_or_create_open_quotation(db, client_id, seller_id, agent_id=agent_id)
    source_kind = media_kind if media_kind in {"image", "document"} else "text"
    try:
        with db.begin_nested():
            source = add_source(
                db,
                quote,
                channel_key=channel_key,
                external_message_id=external_message_id,
                source_kind=source_kind,
                text=text,
                media_data=media_data,
                media_mime=media_mime,
                media_filename=media_filename,
                is_control=command is not None,
            )
    except IntegrityError:
        # A simultaneous retry may lose the unique external-message race. It
        # is idempotent if the committed source belongs to this same client.
        existing = _existing_source(db, client_id, channel_key, external_message_id)
        if existing is not None:
            return StationeryCollectionResult(existing.quotation_id, False, "duplicate", existing.id)
        raise
    if received_at is not None:
        source.received_at = received_at

    if command == "close":
        quote.collection_status = "closed"
        quote.collection_closed_at = now_utc()
        quote.status = "review"
        enqueue_processing(db, quote)
        _event(db, quote, "submitted_for_review", details={"source_id": str(source.id), "command": text})
        return StationeryCollectionResult(quote.id, True, "closed", source.id)
    if command == "new":
        quote.collection_status = "paused"
        _event(db, quote, "collection_paused", details={"source_id": str(source.id), "command": text})
        next_quote = _get_or_create_open_quotation(db, client_id, seller_id, agent_id=agent_id)
        return StationeryCollectionResult(next_quote.id, True, "new", source.id)
    return StationeryCollectionResult(quote.id, True, "collected", source.id)


def reopen_closed_collection(
    db: Session,
    *,
    administrator: User,
    client_id: uuid.UUID,
    quotation_id: uuid.UUID,
) -> StationeryQuotation:
    """Explicit administrator operation; never triggered by a WhatsApp text."""

    require_stationery_client_admin(db, administrator, client_id)
    quotation = db.scalar(select(StationeryQuotation).where(
        StationeryQuotation.id == quotation_id,
        StationeryQuotation.client_id == client_id,
    ).with_for_update())
    if quotation is None or quotation.collection_status != "closed" or quotation.status != "review":
        raise StationeryCollectionError("only a closed review quotation can be reopened")
    if _open_quotation(db, client_id, quotation.seller_id) is not None:
        raise StationeryCollectionError("seller already has another open quotation")
    quotation.collection_status = "open"
    quotation.collection_closed_at = None
    quotation.status = "draft"
    _event(db, quotation, "collection_reopened", actor_user_id=administrator.id)
    return quotation
