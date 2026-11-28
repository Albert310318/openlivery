"""Stage-one quotation checks against a migration-created disposable database.

The schema is migrated once before this module runs.  Each test rolls back its
own transaction, avoiding the slow and lock-prone drop/create-all fixture.
"""

import asyncio
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from app.models import Agency, Client, User
from app.models_stationery import StationeryCatalogItem, StationeryCatalogVersion
from app.models_stationery_access import StationeryAuthorizedSeller
from app.models_stationery_quotations import (
    StationeryQuotation,
    StationeryQuotationDelivery,
    StationeryQuotationLine,
    StationeryQuotationProcessingJob,
    StationeryQuotationSource,
)
from app.services.stationery_quotation_collection import collect_inbound_evidence
from app.services.stationery_quotation_pdf import generate_approved_quotation_pdf
from app.services.stationery_quotation_processing import claim_next_job, enqueue_processing, run_worker_once
from app.services.stationery_quotation_workflow import (
    StationeryQuotationWorkflowError,
    add_line,
    add_source,
    approve_quotation,
    confirm_buyer_details,
    create_draft,
    record_buyer_details,
    request_buyer_details,
)


DATABASE_URL = os.getenv("STATIONERY_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL or not any(
        name in DATABASE_URL
        for name in (
            "stationery_stage1_test", "stationery_stage5_test", "stationery_stage6_test",
            "stationery_validation_test",
        )
    ),
    reason="requires an explicitly disposable stationery stage test database",
)


@pytest.fixture
def db():
    assert DATABASE_URL
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        if transaction.is_active:
            transaction.rollback()
        connection.close()
        engine.dispose()


def _tenant(db: Session, suffix: str):
    agency = Agency(name=f"Agency {suffix}", slug=f"quote-{suffix}-{uuid.uuid4()}")
    db.add(agency)
    db.flush()
    admin = User(agency_id=agency.id, name="Admin", email=f"admin-{uuid.uuid4()}@test.local", password_hash="x", role="admin")
    client = Client(agency_id=agency.id, name=f"Papeleria {suffix}", industry="papeleria", portal_slug=f"quote-{uuid.uuid4()}")
    db.add_all([admin, client])
    db.flush()
    seller = StationeryAuthorizedSeller(
        client_id=client.id, name="Vendedora", whatsapp_number_normalized=f"+5198765{suffix:0>4}",
        created_by_user_id=admin.id, updated_by_user_id=admin.id,
    )
    version = StationeryCatalogVersion(
        client_id=client.id, version_number=1, status="active", source_filename="catalog.xlsx",
        source_sha256="a" * 64, source_sheet="Productos", row_count=1, created_by_user_id=admin.id,
    )
    db.add_all([seller, version])
    db.flush()
    item = StationeryCatalogItem(
        client_id=client.id, catalog_version_id=version.id, row_number=1, code="P-1",
        description="Cuaderno", description_normalized="cuaderno", brand="Loro", presentation="UNI",
        price=Decimal("5.50"), availability_source="S", is_available=True,
    )
    db.add(item)
    db.flush()
    return admin, client, seller, version, item


def _approved(db: Session, suffix: str = "0001"):
    admin, client, seller, version, item = _tenant(db, suffix)
    return _approve_for_tenant(db, admin, client, seller, version, item), seller


def _approve_for_tenant(db: Session, admin, client, seller, version, item):
    quote = create_draft(db, client_id=client.id, seller_id=seller.id, catalog_version_id=version.id)
    quote.collection_status = "closed"
    add_line(db, quote, line_number=1, original_text="2 cuadernos", quantity=2, review_status="matched", catalog_item_id=item.id, presentation="UNI", unit_price=Decimal("5.50"), is_available=True)
    quote.status = "review"
    request_buyer_details(db, quote)
    record_buyer_details(db, quote, name="Comprador de prueba", document_type="DNI", document_number="12345678", price_validity="Válida por 7 días")
    confirm_buyer_details(db, quote, seller_id=seller.id)
    approve_quotation(db, quote, admin)
    db.flush()
    return quote


def test_postgres_allocates_unique_proformas_under_concurrent_requests():
    """The counter upsert serializes separate quote requests for one tenant."""
    assert DATABASE_URL
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
    client_id = None
    quote_ids: list[uuid.UUID] = []
    try:
        with Session(engine) as setup:
            admin, client, seller, version, item = _tenant(setup, "9101")
            first = _approve_for_tenant(setup, admin, client, seller, version, item)
            second = _approve_for_tenant(setup, admin, client, seller, version, item)
            client_id = first.client_id
            quote_ids = [first.id, second.id]
            setup.commit()
        def generate(quotation_id: uuid.UUID) -> int:
            with Session(engine) as session:
                result = generate_approved_quotation_pdf(
                    session, client_id=client_id, quotation_id=quotation_id
                )
                session.commit()
                return result.record.proforma_number
        with ThreadPoolExecutor(max_workers=2) as pool:
            numbers = list(pool.map(generate, quote_ids))
        assert set(numbers) == {1, 2}
    finally:
        if client_id is not None:
            with Session(engine) as cleanup:
                client = cleanup.get(Client, client_id)
                if client is not None:
                    cleanup.delete(client)
                    cleanup.commit()
        engine.dispose()


def test_postgres_workers_claim_once_run_pending_work_and_recover_expired_lease():
    """Two independent sessions cannot claim the same job or duplicate its work."""
    assert DATABASE_URL
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
    client_id = None
    quote_id = None
    try:
        with Session(engine) as setup:
            _admin, client, seller, version, _item = _tenant(setup, "9102")
            quote = create_draft(setup, client_id=client.id, seller_id=seller.id, catalog_version_id=version.id)
            add_source(setup, quote, channel_key="test:worker", external_message_id="source-1", source_kind="text", text="2 cuadernos")
            quote.collection_status = "closed"
            enqueue_processing(setup, quote)
            client_id, quote_id = client.id, quote.id
            setup.commit()

        def run(worker_id: str) -> bool:
            factory = lambda: Session(engine, expire_on_commit=False)
            return asyncio.run(
                run_worker_once(factory, worker_id=worker_id, vision_factory=lambda *_: None)
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run, ("worker-a", "worker-b")))
        assert sorted(results) == [False, True]

        with Session(engine) as check:
            job = check.scalar(select(StationeryQuotationProcessingJob).where(
                StationeryQuotationProcessingJob.quotation_id == quote_id
            ))
            assert job is not None and job.status == "completed" and job.attempts == 1
            from datetime import timedelta
            from app.models import now_utc
            job.status = "processing"
            job.lease_expires_at = now_utc() - timedelta(seconds=1)
            check.commit()

        with Session(engine) as recovery:
            claimed = claim_next_job(recovery, "recovery")
            assert claimed is not None and claimed.quotation_id == quote_id
            recovery.rollback()
    finally:
        if client_id is not None:
            with Session(engine) as cleanup:
                client = cleanup.get(Client, client_id)
                if client is not None:
                    cleanup.delete(client)
                    cleanup.commit()
        engine.dispose()


def test_workflow_isolates_tenant_evidence_and_approval(db):
    admin, client, seller, version, item = _tenant(db, "0002")
    _other_admin, _other_client, other_seller, other_version, _other_item = _tenant(db, "0003")
    quote = create_draft(db, client_id=client.id, seller_id=seller.id, catalog_version_id=version.id)
    with pytest.raises(StationeryQuotationWorkflowError):
        create_draft(db, client_id=client.id, seller_id=other_seller.id, catalog_version_id=version.id)
    with pytest.raises(StationeryQuotationWorkflowError):
        create_draft(db, client_id=client.id, seller_id=seller.id, catalog_version_id=other_version.id)
    source = add_source(db, quote, channel_key="cloud:test", external_message_id="wamid.1", source_kind="image", media_data=b"evidence")
    assert add_source(db, quote, channel_key="cloud:test", external_message_id="wamid.1", source_kind="image", media_data=b"evidence").id == source.id
    add_line(db, quote, line_number=1, original_text="dudoso", quantity=1, review_status="needs_selection")
    with pytest.raises(StationeryQuotationWorkflowError, match="buyer details"):
        approve_quotation(db, quote, admin)
    assert item.client_id == client.id


def test_postgres_freezes_approved_quote_lines_total_and_catalog_version(db):
    quote, _seller = _approved(db)
    line = db.query(StationeryQuotationLine).filter_by(quotation_id=quote.id).one()
    line.unit_price = Decimal("9.00")
    with pytest.raises(ProgrammingError, match="approved stationery quotation lines are immutable"):
        db.flush()
    db.rollback()


@pytest.mark.parametrize("field, value", [
    ("total", Decimal("99.00")),
    ("catalog_version_id", uuid.uuid4()),
    ("approved_snapshot", {"tampered": True}),
    ("buyer_name", "Comprador alterado"),
    ("buyer_document_number", "87654321"),
    ("price_validity", "Sin vigencia"),
])
def test_postgres_freezes_quote_total_and_catalog_version(db, field, value):
    quote, _seller = _approved(db)
    setattr(quote, field, value)
    with pytest.raises(ProgrammingError, match="approved stationery quotation is immutable"):
        db.flush()
    db.rollback()


def test_postgres_rejects_deleting_an_approved_quote_line(db):
    quote, _seller = _approved(db)
    line = db.query(StationeryQuotationLine).filter_by(quotation_id=quote.id).one()
    db.delete(line)
    with pytest.raises(ProgrammingError, match="approved stationery quotation lines are immutable"):
        db.flush()
    db.rollback()


def test_postgres_rejects_delivery_to_a_number_other_than_the_authorized_seller(db):
    quote, seller = _approved(db)
    db.add(StationeryQuotationDelivery(
        client_id=quote.client_id, quotation_id=quote.id, seller_id=seller.id,
        channel_key="cloud:test", recipient_whatsapp_number="+51999999999", idempotency_key="delivery-1",
    ))
    with pytest.raises(ProgrammingError, match="delivery recipient must be the quotation tenant seller"):
        db.flush()
    db.rollback()


def test_database_rejects_cross_tenant_seller_foreign_key(db):
    _admin, client, _seller, version, _item = _tenant(db, "0004")
    _other_admin, _other_client, other_seller, _other_version, _other_item = _tenant(db, "0005")
    db.add(StationeryQuotation(client_id=client.id, seller_id=other_seller.id, catalog_version_id=version.id))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_postgres_collection_keeps_document_evidence_and_allows_only_one_open_session(db):
    _admin, client, seller, version, _item = _tenant(db, "0006")
    first = collect_inbound_evidence(
        db,
        client_id=client.id,
        seller_id=seller.id,
        channel_key="cloud:collection",
        external_message_id="wamid.text",
        text="2 cuadernos",
    )
    document = collect_inbound_evidence(
        db,
        client_id=client.id,
        seller_id=seller.id,
        channel_key="cloud:collection",
        external_message_id="wamid.document",
        media_kind="document",
        media_data=b"synthetic-pdf",
        media_mime="application/pdf",
        media_filename="pedido.pdf",
    )
    assert document.quotation_id == first.quotation_id
    rows = db.query(StationeryQuotationSource).filter_by(quotation_id=first.quotation_id).order_by(
        StationeryQuotationSource.source_position
    ).all()
    assert [(row.source_position, row.source_kind) for row in rows] == [(1, "text"), (2, "document")]
    assert rows[1].media_filename == "pedido.pdf"

    db.add(StationeryQuotation(
        client_id=client.id,
        seller_id=seller.id,
        catalog_version_id=version.id,
        collection_status="open",
    ))
    with pytest.raises(IntegrityError, match="uq_stationery_quotation_open_collection"):
        db.flush()
    db.rollback()
