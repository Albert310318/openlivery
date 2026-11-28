import asyncio
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models import Agency, Client, User
from app.models_stationery import StationeryCatalogItem, StationeryCatalogVersion
from app.models_stationery_access import StationeryAuthorizedSeller
from app.models_stationery_quotations import StationeryQuotationEvent, StationeryQuotationPdf
from app.services.stationery_access import authorize_stationery_message
from app.services.stationery_quotation_conversation import handle_stationery_text
from app.services.stationery_quotation_workflow import (
    StationeryQuotationWorkflowError, add_line, approve_quotation,
    create_draft, record_buyer_details, request_buyer_details,
)
from conftest import TestingSession


def _quote():
    db = TestingSession()
    agency = Agency(name="Prueba", slug="seller-confirmation")
    db.add(agency); db.flush()
    client = Client(agency_id=agency.id, name="Papelería", portal_slug="seller-confirmation")
    user = User(agency_id=agency.id, name="Operador", email="seller-confirmation@test.local", password_hash="x", role="admin")
    db.add_all([client, user]); db.flush()
    seller = StationeryAuthorizedSeller(client_id=client.id, name="Claudia", whatsapp_number_normalized="+51999111222", is_active=True, created_by_user_id=user.id, updated_by_user_id=user.id)
    other = StationeryAuthorizedSeller(client_id=client.id, name="Otra", whatsapp_number_normalized="+51999111333", is_active=True, created_by_user_id=user.id, updated_by_user_id=user.id)
    version = StationeryCatalogVersion(client_id=client.id, version_number=1, status="active", source_filename="test.xlsx", source_sha256="0" * 64, source_sheet="Productos", row_count=1)
    db.add_all([seller, other, version]); db.flush()
    item = StationeryCatalogItem(client_id=client.id, catalog_version_id=version.id, row_number=1, code="CUA", description="Cuaderno", description_normalized="cuaderno", brand="Artesco", presentation="UND", price=Decimal("5.50"), availability_source="S", is_available=True)
    db.add(item); db.flush()
    quote = create_draft(db, client_id=client.id, seller_id=seller.id, catalog_version_id=version.id)
    quote.status = "review"
    add_line(db, quote, line_number=1, original_text="Cuaderno", quantity=1, review_status="matched", catalog_item_id=item.id, presentation="UND", unit_price=item.price, is_available=True)
    request_buyer_details(db, quote)
    record_buyer_details(db, quote, name="Comprador", document_type="DNI", document_number="12345678", price_validity="7 días")
    return db, client, quote, seller, other


def test_only_requesting_seller_can_authorize_without_admin_identity():
    db, _client, quote, seller, other = _quote()
    from app.services.stationery_quotation_workflow import confirm_buyer_details
    confirm_buyer_details(db, quote, seller_id=seller.id)
    with pytest.raises(StationeryQuotationWorkflowError):
        approve_quotation(db, quote, seller_id=other.id)
    approve_quotation(db, quote, seller_id=seller.id)
    db.flush()
    event = db.scalar(select(StationeryQuotationEvent).where(StationeryQuotationEvent.quotation_id == quote.id, StationeryQuotationEvent.action == "approved"))
    assert quote.status == "approved" and quote.approved_at and quote.approved_by_user_id is None
    assert event.details["seller_id"] == str(seller.id) and event.actor_user_id is None
    db.close()


def test_confirmo_generates_one_pdf_and_duplicate_is_idempotent():
    db, client, quote, seller, _other = _quote()
    first = asyncio.run(handle_stationery_text(db, client_id=client.id, seller_id=seller.id, quotation_id=quote.id, text="CONFIRMO", channel_key="test"))
    second = asyncio.run(handle_stationery_text(db, client_id=client.id, seller_id=seller.id, quotation_id=quote.id, text="CONFIRMO", channel_key="test"))
    assert "PDF generado" in first and second == "Esta cotización ya fue aprobada."
    assert db.scalar(select(func.count()).select_from(StationeryQuotationPdf).where(StationeryQuotationPdf.quotation_id == quote.id)) == 1
    db.close()


def test_unrecognized_number_is_not_an_authorized_seller():
    db, client, quote, seller, other = _quote()
    assert authorize_stationery_message(db, client.id, seller.whatsapp_number_normalized)
    assert authorize_stationery_message(db, client.id, "+51999000000") is None
    db.close()
