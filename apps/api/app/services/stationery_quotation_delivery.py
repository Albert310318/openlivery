"""Stage 6 private PDF delivery with a replaceable WhatsApp document adapter."""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import now_utc
from ..models_stationery_access import StationeryAuthorizedSeller
from ..models_stationery_quotations import StationeryQuotation, StationeryQuotationDelivery, StationeryQuotationPdf
from .stationery_quotation_workflow import _event


class DeliveryError(ValueError): pass
class DeliveryUncertain(RuntimeError): pass
class DeliveryFailed(RuntimeError): pass


class WhatsAppDocumentAdapter(Protocol):
    async def send_document(self, *, recipient: str, document: bytes, filename: str, caption: str) -> str: ...


@dataclass
class SimulatedWhatsAppDocumentAdapter:
    """Test-only adapter; never performs a network request."""
    external_id: str = "simulated-document-id"
    failure: Exception | None = None
    sent: list[dict] | None = None

    async def send_document(self, *, recipient: str, document: bytes, filename: str, caption: str) -> str:
        if self.failure: raise self.failure
        if self.sent is None: self.sent = []
        self.sent.append({"recipient": recipient, "document": document, "filename": filename, "caption": caption})
        return self.external_id


@dataclass
class QrWhatsAppDocumentAdapter:
    """Baileys bridge adapter; the bridge owns actual QR transport."""
    channel_id: uuid.UUID

    async def send_document(self, *, recipient: str, document: bytes, filename: str, caption: str) -> str:
        from .whatsapp import bridge_command
        import base64
        result = await bridge_command("POST", f"/channels/{self.channel_id}/send-document", {
            "remote_jid": recipient.lstrip("+") + "@s.whatsapp.net",
            "data_base64": base64.b64encode(document).decode("ascii"),
            "filename": filename, "caption": caption,
        })
        external_id = result.get("external_message_id")
        if not external_id: raise DeliveryUncertain("QR bridge returned no delivery identifier")
        return external_id


async def deliver_approved_pdf(
    db: Session, *, client_id: uuid.UUID, quotation_id: uuid.UUID, channel_key: str,
    adapter: WhatsAppDocumentAdapter,
) -> StationeryQuotationDelivery:
    """Deliver once to the quotation seller; unknown outcomes are never retried."""
    quote = db.scalar(select(StationeryQuotation).where(
        StationeryQuotation.id == quotation_id, StationeryQuotation.client_id == client_id,
    ).with_for_update())
    if quote is None or quote.status not in {"approved", "sent"} or not quote.approved_snapshot:
        raise DeliveryError("approved quotation required")
    seller = db.scalar(select(StationeryAuthorizedSeller).where(
        StationeryAuthorizedSeller.id == quote.seller_id,
        StationeryAuthorizedSeller.client_id == client_id,
        StationeryAuthorizedSeller.is_active.is_(True),
    ))
    if seller is None: raise DeliveryError("authorized active seller required")
    pdf = db.scalar(select(StationeryQuotationPdf).where(
        StationeryQuotationPdf.quotation_id == quote.id,
        StationeryQuotationPdf.client_id == client_id,
        StationeryQuotationPdf.revision == quote.revision,
        StationeryQuotationPdf.status == "generated",
    ))
    if pdf is None or not pdf.document_data or not pdf.sha256 or hashlib.sha256(pdf.document_data).hexdigest() != pdf.sha256:
        raise DeliveryError("generated PDF with verified integrity required")
    key = f"pdf:{pdf.id}:{pdf.sha256}"
    row = db.scalar(select(StationeryQuotationDelivery).where(
        StationeryQuotationDelivery.quotation_id == quote.id,
        StationeryQuotationDelivery.idempotency_key == key,
    ).with_for_update())
    if row is not None:
        if row.status == "sent": return row
        if row.status == "unknown": raise DeliveryError("delivery outcome requires provider reconciliation")
        # An explicit transport failure is safe to retry: no external id was
        # accepted.  Reuse this idempotency row/PDF instead of making another
        # quotation or document.
        if row.status == "failed":
            row.status, row.error = "pending", None
    else:
        row = StationeryQuotationDelivery(
            client_id=client_id, quotation_id=quote.id, seller_id=seller.id, pdf_id=pdf.id,
            channel_key=channel_key, recipient_whatsapp_number=seller.whatsapp_number_normalized,
            idempotency_key=key,
        )
        db.add(row); db.flush()
        _event(db, quote, "delivery_prepared", details={"pdf_id": str(pdf.id)})
    row.attempted_at = now_utc()
    try:
        external_id = await adapter.send_document(
            recipient=seller.whatsapp_number_normalized, document=pdf.document_data,
            filename=pdf.filename, caption="Tu proforma está lista.",
        )
        if not external_id: raise DeliveryUncertain("provider returned no delivery identifier")
    except DeliveryFailed as exc:
        row.status, row.error = "failed", str(exc)[:1000]
        _event(db, quote, "delivery_failed", details={"pdf_id": str(pdf.id)})
        db.flush(); raise
    except Exception as exc:
        row.status, row.error = "unknown", str(exc)[:1000]
        _event(db, quote, "delivery_unknown", details={"pdf_id": str(pdf.id)})
        db.flush(); raise DeliveryUncertain("provider outcome is unknown") from exc
    row.status, row.external_delivery_id, row.sent_at, row.error = "sent", external_id, now_utc(), None
    quote.status = "sent"
    _event(db, quote, "delivery_sent", details={"pdf_id": str(pdf.id), "external_delivery_id": external_id})
    db.flush()
    return row
