"""Durable, seller-scoped WhatsApp notices for public quote requests."""
from __future__ import annotations
import uuid
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..models import WhatsAppChannel
from ..models_stationery_access import StationeryAuthorizedSeller
from ..models_stationery_quotations import StationeryQuotation, StationeryQuotationEvent, StationeryQuotationLine
from .whatsapp import bridge_command

async def notify_public_request(db: Session, *, client_id: uuid.UUID, quotation_id: uuid.UUID) -> bool:
    quote = db.scalar(select(StationeryQuotation).where(StationeryQuotation.id == quotation_id, StationeryQuotation.client_id == client_id).with_for_update())
    if quote is None: return False
    event = db.scalar(select(StationeryQuotationEvent).where(StationeryQuotationEvent.quotation_id == quote.id, StationeryQuotationEvent.client_id == client_id, StationeryQuotationEvent.action == "submitted_for_review").with_for_update())
    if event is None or event.details.get("notification_status") == "sent": return False
    seller = db.scalar(select(StationeryAuthorizedSeller).where(StationeryAuthorizedSeller.id == quote.seller_id, StationeryAuthorizedSeller.client_id == client_id, StationeryAuthorizedSeller.is_active.is_(True)))
    channel = db.scalar(select(WhatsAppChannel).where(WhatsAppChannel.client_id == client_id, WhatsAppChannel.is_enabled.is_(True), WhatsAppChannel.status == "connected"))
    if seller is None or channel is None: return False  # pending is intentionally retained
    lines = list(db.scalars(select(StationeryQuotationLine).where(StationeryQuotationLine.quotation_id == quote.id, StationeryQuotationLine.client_id == client_id).order_by(StationeryQuotationLine.line_number)))
    pending = [str(line.line_number) for line in lines if line.review_status != "matched" or line.unit_price is None or not line.is_available]
    code = f"MV-{str(quote.id).split('-')[0].upper()}"
    text = f"Nueva solicitud {code} de {quote.buyer_name or 'cliente'}: {len(lines)} productos. Pendientes: {', '.join(pending) or 'ninguno'}. Escribe REVISAR {code}."
    result = await bridge_command("POST", f"/channels/{channel.id}/send", {"remote_jid": seller.whatsapp_number_normalized.lstrip('+') + "@s.whatsapp.net", "text": text})
    event.details = {**event.details, "notification_status": "sent", "external_message_id": result.get("external_message_id")}
    db.commit()
    return True
