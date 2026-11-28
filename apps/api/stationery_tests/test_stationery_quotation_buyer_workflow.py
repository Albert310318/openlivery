"""Buyer-data gate for Stage 5, using only a disposable in-memory database."""

import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.models  # noqa: F401 - register all metadata referenced by quotation FKs
from app.database import Base
from app.models import Agency, Client, User
from app.models_stationery import StationeryCatalogItem, StationeryCatalogVersion
from app.models_stationery_access import StationeryAuthorizedSeller, StationeryClientAdmin
from app.services.stationery_quotation_workflow import (
    StationeryQuotationWorkflowError,
    add_line,
    approve_quotation,
    confirm_buyer_details,
    create_draft,
    record_buyer_details,
    request_buyer_details,
)
from app.services.stationery_quotation_pdf import generate_approved_quotation_pdf
from app.services.stationery_quotation_delivery import (
    DeliveryError,
    DeliveryUncertain,
    SimulatedWhatsAppDocumentAdapter,
    deliver_approved_pdf,
)
from app.services.stationery_quotation_conversation import handle_stationery_text


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    Base.metadata.drop_all(engine)
    engine.dispose()


def _reviewed_quote(db):
    agency = Agency(name="Agency", slug=f"buyer-{uuid.uuid4()}")
    db.add(agency)
    db.flush()
    admin = User(agency_id=agency.id, name="Admin", email=f"{uuid.uuid4()}@test.local", password_hash="x", role="admin")
    client = Client(agency_id=agency.id, name="Papelería", industry="papeleria", portal_slug=f"buyer-{uuid.uuid4()}")
    db.add_all([admin, client])
    db.flush()
    seller = StationeryAuthorizedSeller(client_id=client.id, name="Vendedora", whatsapp_number_normalized="+51987654321", created_by_user_id=admin.id, updated_by_user_id=admin.id)
    version = StationeryCatalogVersion(client_id=client.id, version_number=1, status="active", source_filename="catalogo.xlsx", source_sha256="a" * 64, source_sheet="Productos", row_count=1, created_by_user_id=admin.id)
    db.add_all([seller, version, StationeryClientAdmin(client_id=client.id, user_id=admin.id)])
    db.flush()
    item = StationeryCatalogItem(client_id=client.id, catalog_version_id=version.id, row_number=1, code="P-1", description="Cuaderno", description_normalized="cuaderno", brand="Marca", presentation="UNI", price=Decimal("5.50"), availability_source="S", is_available=True)
    db.add(item)
    db.flush()
    quote = create_draft(db, client_id=client.id, seller_id=seller.id, catalog_version_id=version.id)
    add_line(db, quote, line_number=1, original_text="2 cuadernos", quantity=2, review_status="matched", catalog_item_id=item.id, presentation="UNI", unit_price=Decimal("5.50"), is_available=True)
    quote.status = "review"
    return admin, seller, quote


def test_buyer_data_requires_resolved_products_and_valid_dni_or_ruc(db):
    admin, seller, quote = _reviewed_quote(db)
    request_buyer_details(db, quote)
    assert quote.status == "buyer_data_pending"
    with pytest.raises(StationeryQuotationWorkflowError, match="exactly 8 digits"):
        record_buyer_details(db, quote, name="Ana", document_type="DNI", document_number="123", price_validity="7 días")
    with pytest.raises(StationeryQuotationWorkflowError, match="exactly 11 digits"):
        record_buyer_details(db, quote, name="Empresa SAC", document_type="RUC", document_number="12345678A90", price_validity="7 días")
    with pytest.raises(StationeryQuotationWorkflowError, match="price validity"):
        record_buyer_details(db, quote, name="Ana", document_type="DNI", document_number="12345678", price_validity=" ")
    with pytest.raises(StationeryQuotationWorkflowError, match="product lines are locked"):
        add_line(db, quote, line_number=2, original_text="corrección tardía", quantity=1, review_status="matched")


def test_only_authorized_seller_confirmation_allows_approval_and_snapshot(db):
    admin, seller, quote = _reviewed_quote(db)
    request_buyer_details(db, quote)
    record_buyer_details(db, quote, name="  Ana   Pérez ", document_type="dni", document_number="12345678", price_validity="Hasta el 30/11/2026")
    assert quote.status == "buyer_data_confirmation"
    with pytest.raises(StationeryQuotationWorkflowError, match="authorized seller"):
        confirm_buyer_details(db, quote, seller_id=uuid.uuid4())
    with pytest.raises(StationeryQuotationWorkflowError, match="explicitly confirmed"):
        approve_quotation(db, quote, seller_id=admin.id)
    confirm_buyer_details(db, quote, seller_id=seller.id)
    approve_quotation(db, quote, seller_id=seller.id)
    assert quote.status == "approved"
    assert quote.approved_snapshot["buyer"] == {"name": "Ana Pérez", "document_type": "DNI", "document_number": "12345678"}
    assert quote.approved_snapshot["price_validity"] == "Hasta el 30/11/2026"
    with pytest.raises(StationeryQuotationWorkflowError, match="immutable"):
        record_buyer_details(db, quote, name="Otra", document_type="DNI", document_number="87654321", price_validity="1 día")


def test_approved_pdf_is_delivered_once_only_to_the_authorized_seller(db):
    admin, seller, quote = _reviewed_quote(db)
    request_buyer_details(db, quote)
    record_buyer_details(db, quote, name="Ana Pérez", document_type="DNI", document_number="12345678", price_validity="7 días")
    confirm_buyer_details(db, quote, seller_id=seller.id)
    approve_quotation(db, quote, seller_id=seller.id)
    generate_approved_quotation_pdf(db, client_id=quote.client_id, quotation_id=quote.id)
    adapter = SimulatedWhatsAppDocumentAdapter(external_id="wamid.simulado")
    first = asyncio.run(deliver_approved_pdf(db, client_id=quote.client_id, quotation_id=quote.id, channel_key="simulado", adapter=adapter))
    second = asyncio.run(deliver_approved_pdf(db, client_id=quote.client_id, quotation_id=quote.id, channel_key="simulado", adapter=adapter))
    assert first.status == "sent" and second.id == first.id
    assert len(adapter.sent or []) == 1
    assert adapter.sent[0]["recipient"] == seller.whatsapp_number_normalized


def test_conversation_collects_buyer_data_and_delivers_only_after_explicit_confirmation(db):
    _, seller, quote = _reviewed_quote(db)
    adapter = SimulatedWhatsAppDocumentAdapter(external_id="wamid.conversacion")

    async def speak(text):
        return await handle_stationery_text(
            db,
            client_id=quote.client_id,
            seller_id=seller.id,
            quotation_id=quote.id,
            text=text,
            channel_key="simulado",
            adapter=adapter,
        )

    assert "nombre completo" in asyncio.run(speak("CONFIRMAR PRODUCTOS"))
    assert "DNI" in asyncio.run(speak("Ana P\u00e9rez"))
    assert "vigencia" in asyncio.run(speak("DNI 12345678"))
    assert "CONFIRMO" in asyncio.run(speak("7 d\u00edas"))
    assert "te envi\u00e9" in asyncio.run(speak("CONFIRMO"))
    assert quote.status == "sent"
    assert quote.approved_snapshot["buyer"]["document_number"] == "12345678"
    assert len(adapter.sent or []) == 1
    assert adapter.sent[0]["recipient"] == seller.whatsapp_number_normalized


def test_unknown_delivery_is_not_retried_without_provider_reconciliation(db):
    admin, seller, quote = _reviewed_quote(db)
    request_buyer_details(db, quote)
    record_buyer_details(db, quote, name="Ana Pérez", document_type="DNI", document_number="12345678", price_validity="7 días")
    confirm_buyer_details(db, quote, seller_id=seller.id)
    approve_quotation(db, quote, seller_id=seller.id)
    generate_approved_quotation_pdf(db, client_id=quote.client_id, quotation_id=quote.id)

    class UncertainAdapter:
        async def send_document(self, **_kwargs):
            raise TimeoutError("estado remoto desconocido")

    with pytest.raises(DeliveryUncertain):
        asyncio.run(deliver_approved_pdf(db, client_id=quote.client_id, quotation_id=quote.id, channel_key="simulado", adapter=UncertainAdapter()))
    with pytest.raises(DeliveryError, match="requires provider reconciliation"):
        asyncio.run(deliver_approved_pdf(db, client_id=quote.client_id, quotation_id=quote.id, channel_key="simulado", adapter=UncertainAdapter()))
