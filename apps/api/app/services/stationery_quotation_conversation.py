"""Short Spanish Stage 6 prompts over an already authenticated seller channel."""
from __future__ import annotations
import uuid
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..models_stationery_quotations import StationeryQuotation
from .stationery_quotation_workflow import (request_buyer_details, record_buyer_name, record_buyer_document, record_buyer_details, confirm_buyer_details, approve_quotation, StationeryQuotationWorkflowError)
from .stationery_quotation_pdf import generate_approved_quotation_pdf
from .stationery_quotation_delivery import WhatsAppDocumentAdapter, deliver_approved_pdf, DeliveryError, DeliveryUncertain


def requests_public_quote_link(text: str) -> bool:
    """Conservative natural-language intent for an authorized seller only."""
    import re
    import unicodedata
    normalized = "".join(char for char in unicodedata.normalize("NFKD", (text or "").casefold()) if not unicodedata.combining(char))
    words = set(re.findall(r"[a-z0-9]+", normalized))
    return bool(words & {"link", "enlace", "liga"}) and bool(words & {"cliente", "clientes", "pedido", "pedidos", "cotizacion", "cotizaciones", "formulario"})

async def handle_stationery_text(db: Session, *, client_id: uuid.UUID, seller_id: uuid.UUID, quotation_id: uuid.UUID, text: str, channel_key: str, adapter: WhatsAppDocumentAdapter | None = None) -> str:
    quote = db.scalar(select(StationeryQuotation).where(StationeryQuotation.id == quotation_id, StationeryQuotation.client_id == client_id).with_for_update())
    if quote is None or quote.seller_id != seller_id: return "No encuentro una cotización autorizada."
    message = " ".join((text or "").strip().split())
    upper = message.upper()
    try:
        if quote.status == "review":
            code = f"MV-{str(quote.id).split('-')[0].upper()}"
            if upper not in {"CONFIRMAR PRODUCTOS", "CONFIRMO PRODUCTOS", f"CONFIRMAR PRODUCTOS {code}", f"CONFIRMO PRODUCTOS {code}"}:
                return "Revisa productos, marcas, cantidades, presentaciones y precios. Cuando estén correctos escribe: CONFIRMAR PRODUCTOS."
            request_buyer_details(db, quote)
            # Public requests already contain validated buyer data.  Reuse the
            # same confirmation state instead of asking Claudia to transcribe it.
            if quote.buyer_name and quote.buyer_document_type and quote.buyer_document_number and quote.price_validity:
                record_buyer_details(db, quote, name=quote.buyer_name, document_type=quote.buyer_document_type, document_number=quote.buyer_document_number, price_validity=quote.price_validity)
                return "Productos y datos listos. Revisa el total y escribe CONFIRMO para autorizar la proforma."
            return "Productos confirmados. Indícame nombre completo o razón social del comprador."
        if quote.status == "buyer_data_pending":
            if quote.buyer_collection_step == "name":
                record_buyer_name(quote, message)
                return "Indícame DNI (8 dígitos) o RUC (11 dígitos), por ejemplo: DNI 12345678."
            if quote.buyer_collection_step == "document":
                parts = message.split(maxsplit=1)
                if len(parts) != 2: return "Envía DNI o RUC seguido del número, sin guiones."
                record_buyer_document(quote, parts[0], parts[1])
                return "Indícame la vigencia de precios de esta cotización."
            if quote.buyer_collection_step == "validity":
                record_buyer_details(db, quote, name=quote.buyer_name or "", document_type=quote.buyer_document_type or "", document_number=quote.buyer_document_number or "", price_validity=message)
            return "Datos listos. Revísalos y escribe CONFIRMO para autorizar la proforma."
        if quote.status == "buyer_data_confirmation":
            if upper not in {"CONFIRMO", "CONFIRMAR"}: return "Revisa los datos. Escribe CONFIRMO para autorizar la proforma."
            confirm_buyer_details(db, quote, seller_id=seller_id)
            approve_quotation(db, quote, seller_id=seller_id)
            generated = generate_approved_quotation_pdf(db, client_id=client_id, quotation_id=quote.id).record
            if adapter is None: return f"Proforma aprobada y PDF generado: {generated.filename}."
            await deliver_approved_pdf(db, client_id=client_id, quotation_id=quote.id, channel_key=channel_key, adapter=adapter)
            return "Listo, te envié la proforma en PDF."
        if quote.status == "approved":
            if upper not in {"REENVIAR PDF", "REINTENTAR ENVÍO"}:
                return "La cotización ya fue aprobada. Escribe REENVIAR PDF si necesitas reintentar el envío."
            if adapter is None:
                return "La proforma está aprobada y lista para enviar."
            await deliver_approved_pdf(db, client_id=client_id, quotation_id=quote.id, channel_key=channel_key, adapter=adapter)
            return "Listo, te envié la proforma en PDF."
        if quote.status == "sent": return "Esta cotización ya fue enviada."
        return "Tu cotización sigue en preparación. Escribe LISTO cuando termines de enviar la lista."
    except DeliveryUncertain:
        return "El envío quedó pendiente de verificación. No lo reenviaré automáticamente."
    except (StationeryQuotationWorkflowError, DeliveryError, ValueError):
        return "No pude completar ese paso. Revisa los datos y vuelve a intentarlo."
