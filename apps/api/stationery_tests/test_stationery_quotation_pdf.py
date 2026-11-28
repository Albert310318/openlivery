"""Stage 5 unit tests; all persistence uses a disposable SQLite database."""

import hashlib
import io
import uuid
from decimal import Decimal

import pytest
from pypdf import PdfReader
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.database import Base
import app.models  # noqa: F401  - registers all referenced stationery tables
from app.models import Agency, Client
from app.models_stationery_quotations import (
    StationeryQuotation,
    StationeryQuotationEvent,
    StationeryQuotationPdf,
)
from app.services.stationery_quotation_pdf import (
    PrivateQuotationPdfStorage,
    StationeryQuotationPdfError,
    StationeryQuotationPdfStorageError,
    generate_approved_quotation_pdf,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    Base.metadata.drop_all(engine)
    engine.dispose()


def _snapshot(revision=1, *, description="Cuaderno A4"):
    return {
        "revision": revision,
        "approved_at": "2026-11-18T15:30:00+00:00",
        "buyer": {"name": "Cliente confirmado", "document_type": "DNI", "document_number": "12345678"},
        "price_validity": "Válida por 7 días",
        "total": "11.00",
        "lines": [{
            "line_number": 1, "code": "P-1", "description": description,
            "presentation": "UNI", "quantity": 2, "unit_price": "5.50", "subtotal": "11.00",
        }],
    }


def _quote(db, client_id=None, *, status="approved", revision=1, snapshot=None):
    quote = StationeryQuotation(
        client_id=client_id or uuid.uuid4(), seller_id=uuid.uuid4(), catalog_version_id=uuid.uuid4(),
        status=status, collection_status="closed", revision=revision,
        total=Decimal("11.00"), approved_snapshot=snapshot or _snapshot(revision),
    )
    db.add(quote)
    db.flush()
    return quote


def test_refuses_pdf_for_unapproved_quotation(db):
    quote = _quote(db, status="review")
    with pytest.raises(StationeryQuotationPdfError, match="only an approved"):
        generate_approved_quotation_pdf(db, client_id=quote.client_id, quotation_id=quote.id)
    assert db.scalar(select(StationeryQuotationPdf)) is None


def test_refuses_approved_snapshot_without_mandatory_buyer_data(db):
    snapshot = _snapshot()
    snapshot.pop("buyer")
    quote = _quote(db, snapshot=snapshot)
    with pytest.raises(StationeryQuotationPdfError, match="buyer name"):
        generate_approved_quotation_pdf(db, client_id=quote.client_id, quotation_id=quote.id)
    assert db.scalar(select(StationeryQuotationPdf)) is None


def test_pdf_uses_only_snapshot_is_idempotent_and_is_parseable(db):
    quote = _quote(db)
    first = generate_approved_quotation_pdf(db, client_id=quote.client_id, quotation_id=quote.id)
    # Simulate mutable draft data changing after approval; it must never enter
    # a Stage 5 document.  The snapshot remains the only render input.
    quote.original_text = "PRODUCTO MANIPULADO"
    quote.total = Decimal("999.99")
    second = generate_approved_quotation_pdf(db, client_id=quote.client_id, quotation_id=quote.id)

    assert first.duplicate is False
    assert second.duplicate is True
    assert second.record.id == first.record.id
    assert first.record.proforma_number == 1
    assert first.record.sha256 == hashlib.sha256(first.record.document_data).hexdigest()
    reader = PdfReader(io.BytesIO(first.record.document_data))
    text = "\n".join(page.extract_text() for page in reader.pages)
    assert "Atiende y Vende" in text
    assert "Cliente confirmado" in text and "DNI: 12345678" in text and "Vigencia de precios" in text
    assert "Cuaderno A4" in text
    assert "PRODUCTO MANIPULADO" not in text
    assert "IGV" not in text
    assert first.record.storage_key.startswith(f"stationery/{quote.client_id}/{quote.id}/v1/")
    assert db.scalars(select(StationeryQuotationEvent).where(
        StationeryQuotationEvent.quotation_id == quote.id,
        StationeryQuotationEvent.action == "pdf_registered",
    )).all()


def test_pdf_uses_only_its_company_commercial_name(db):
    agency = Agency(name="Agencia comercial", slug=f"agency-{uuid.uuid4()}")
    db.add(agency)
    db.flush()
    client = Client(
        agency_id=agency.id,
        name="Papeleria Viteri",
        commercial_name="Papelería MV",
        portal_slug=f"papeleria-{uuid.uuid4()}",
    )
    other = Client(
        agency_id=agency.id,
        name="Otra empresa",
        commercial_name="Nombre ajeno",
        portal_slug=f"otra-{uuid.uuid4()}",
    )
    db.add_all([client, other])
    db.flush()
    quote = _quote(db, client.id)

    record = generate_approved_quotation_pdf(db, client_id=client.id, quotation_id=quote.id).record
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(record.document_data)).pages)

    assert "Papelería MV" in text
    assert "Nombre ajeno" not in text


def test_multi_company_isolation_and_sequences_are_per_company(db):
    first_company = uuid.uuid4()
    second_company = uuid.uuid4()
    one = _quote(db, first_company)
    two = _quote(db, first_company)
    other = _quote(db, second_company)

    one_pdf = generate_approved_quotation_pdf(db, client_id=first_company, quotation_id=one.id).record
    two_pdf = generate_approved_quotation_pdf(db, client_id=first_company, quotation_id=two.id).record
    other_pdf = generate_approved_quotation_pdf(db, client_id=second_company, quotation_id=other.id).record
    assert (one_pdf.proforma_number, two_pdf.proforma_number, other_pdf.proforma_number) == (1, 2, 1)
    with pytest.raises(StationeryQuotationPdfError, match="not found"):
        generate_approved_quotation_pdf(db, client_id=second_company, quotation_id=one.id)


def test_tax_breakdown_is_rendered_only_when_explicitly_frozen(db):
    snapshot = _snapshot()
    snapshot["taxes"] = [{"label": "IGV confirmado", "amount": "1.68"}]
    quote = _quote(db, snapshot=snapshot)
    record = generate_approved_quotation_pdf(db, client_id=quote.client_id, quotation_id=quote.id).record
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(record.document_data)).pages)
    assert "IGV confirmado" in text


def test_numbering_is_not_derived_from_row_count_after_a_failed_storage(db):
    class BrokenStorage(PrivateQuotationPdfStorage):
        def store(self, record, document):
            raise OSError("disk unavailable")

    first = _quote(db)
    with pytest.raises(StationeryQuotationPdfStorageError, match="private PDF storage failed"):
        generate_approved_quotation_pdf(db, client_id=first.client_id, quotation_id=first.id, storage=BrokenStorage())
    failed = db.scalar(select(StationeryQuotationPdf).where(StationeryQuotationPdf.quotation_id == first.id))
    assert failed.status == "failed" and failed.proforma_number == 1 and failed.document_data is None

    second = _quote(db, first.client_id)
    generated = generate_approved_quotation_pdf(db, client_id=first.client_id, quotation_id=second.id).record
    assert generated.proforma_number == 2


def test_concurrent_safe_counter_sql_and_unique_revision_key(db):
    """Two quotations receive different allocated numbers in one transaction.

    The implementation uses INSERT .. ON CONFLICT .. RETURNING on PostgreSQL
    and SQLite; PostgreSQL serializes the same statement across sessions.
    """
    client_id = uuid.uuid4()
    one, two = _quote(db, client_id), _quote(db, client_id)
    a = generate_approved_quotation_pdf(db, client_id=client_id, quotation_id=one.id).record
    b = generate_approved_quotation_pdf(db, client_id=client_id, quotation_id=two.id).record
    assert {a.proforma_number, b.proforma_number} == {1, 2}
    duplicate = generate_approved_quotation_pdf(db, client_id=client_id, quotation_id=one.id)
    assert duplicate.duplicate is True
