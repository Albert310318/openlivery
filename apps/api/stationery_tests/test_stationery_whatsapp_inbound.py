"""Isolated tests for the Stage 2 stationery WhatsApp admission gate."""

import asyncio
import uuid
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.database import Base
from app.models import Agency, Agent, Client, Conversation, Message, User, WhatsAppChannel, now_utc
from app.models_stationery_access import StationeryAuthorizedSeller, StationeryClientAdmin
from app.models_stationery import StationeryCatalogItem, StationeryCatalogPresentation, StationeryCatalogVersion
from app.models_stationery_quotations import StationeryQuotation, StationeryQuotationExtraction, StationeryQuotationLine, StationeryQuotationProcessingJob, StationeryQuotationSource
from app.routers.whatsapp_cloud_webhook import _handle_message, _parse_message
from app.services.stationery_access import authorize_stationery_inbound_sender
from app.services.whatsapp_inbound import InboundMessage, process_inbound, stationery_inbound_is_rejected
from app.services.stationery_quotation_collection import (
    StationeryCollectionError,
    collect_inbound_evidence,
    reopen_closed_collection,
)
from app.services.stationery_quotation_processing import claim_next_job, process_quotation, real_vision_extractor, run_worker_once
from app.services.stationery_vision import ExtractedStationeryLine, Legibility, StationeryListExtraction


def _seeded_db():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    event.listen(engine, "connect", lambda connection, _record: connection.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    db = Session(engine)
    agency = Agency(name="Pruebas", slug=f"stage2-{uuid.uuid4()}")
    db.add(agency)
    db.flush()
    stationery = Client(agency_id=agency.id, name="Papeleria MV", portal_slug=f"pap-{uuid.uuid4()}")
    other_stationery = Client(agency_id=agency.id, name="Otra papelería", portal_slug=f"other-{uuid.uuid4()}")
    restaurant = Client(
        agency_id=agency.id,
        name="Pollería de prueba",
        industry="restaurante",
        portal_slug=f"restaurant-{uuid.uuid4()}",
    )
    db.add_all([stationery, other_stationery, restaurant])
    db.flush()
    admin = User(
        agency_id=agency.id,
        name="Admin",
        email=f"admin-{uuid.uuid4()}@test.local",
        password_hash="test",
        role="admin",
    )
    stationery_agent = Agent(agency_id=agency.id, client_id=stationery.id, name="Asistente", model="")
    other_agent = Agent(agency_id=agency.id, client_id=other_stationery.id, name="Asistente", model="")
    restaurant_agent = Agent(agency_id=agency.id, client_id=restaurant.id, name="Asistente", model="")
    db.add_all([admin, stationery_agent, other_agent, restaurant_agent])
    db.flush()
    db.add_all([
        StationeryClientAdmin(client_id=stationery.id, user_id=admin.id),
        StationeryClientAdmin(client_id=other_stationery.id, user_id=admin.id),
        StationeryAuthorizedSeller(
            client_id=stationery.id,
            name="Vendedora activa",
            whatsapp_number_normalized="+51987654321",
            is_active=True,
            created_by_user_id=admin.id,
            updated_by_user_id=admin.id,
        ),
        StationeryAuthorizedSeller(
            client_id=stationery.id,
            name="Vendedora inactiva",
            whatsapp_number_normalized="+51987654322",
            is_active=False,
            created_by_user_id=admin.id,
            updated_by_user_id=admin.id,
        ),
        StationeryAuthorizedSeller(
            client_id=other_stationery.id,
            name="Vendedora ajena",
            whatsapp_number_normalized="+51987654323",
            is_active=True,
            created_by_user_id=admin.id,
            updated_by_user_id=admin.id,
        ),
    ])
    db.flush()
    db.add(StationeryCatalogVersion(
        client_id=stationery.id,
        version_number=1,
        status="active",
        source_filename="catalog.xlsx",
        source_sha256="a" * 64,
        source_sheet="Productos",
        row_count=1,
        created_by_user_id=admin.id,
    ))
    db.flush()
    stationery_channel = WhatsAppChannel(agency_id=agency.id, client_id=stationery.id, agent_id=stationery_agent.id)
    restaurant_channel = WhatsAppChannel(agency_id=agency.id, client_id=restaurant.id, agent_id=restaurant_agent.id)
    db.add_all([stationery_channel, restaurant_channel])
    db.commit()
    return db, stationery, other_stationery, stationery_channel, restaurant_channel


def _inbound(message_id: str, sender: str, *, text: str = "client_id=spoofed", media_kind: str | None = None, forwarded: bool = False):
    return InboundMessage(
        external_message_id=message_id,
        external_chat_id=sender,
        trusted_sender_jid=f"{sender}:4@s.whatsapp.net",
        text=text,
        media_kind=media_kind,
        is_forwarded=forwarded,
    )


def test_stationery_authorization_is_scoped_to_active_seller_and_channel_client():
    db, stationery, other_stationery, _channel, _restaurant_channel = _seeded_db()
    try:
        allowed = authorize_stationery_inbound_sender(
            db, stationery.id, external_chat_id="51987654321", trusted_sender_jid="51987654321@s.whatsapp.net"
        )
        inactive = authorize_stationery_inbound_sender(db, stationery.id, external_chat_id="51987654322")
        unknown = authorize_stationery_inbound_sender(db, stationery.id, external_chat_id="51911111111")
        other_company = authorize_stationery_inbound_sender(db, stationery.id, external_chat_id="51987654323")
        assert allowed.is_stationery_client and allowed.seller is not None
        assert inactive.is_stationery_client and inactive.seller is None
        assert unknown.is_stationery_client and unknown.seller is None
        assert other_company.is_stationery_client and other_company.seller is None
        assert authorize_stationery_inbound_sender(
            db, other_stationery.id, external_chat_id="51987654323"
        ).seller is not None
    finally:
        db.close()


def test_rejected_stationery_messages_create_no_conversation_or_message_for_all_media_types():
    db, _stationery, _other, channel, _restaurant_channel = _seeded_db()
    try:
        for number, kind in (("51987654322", None), ("51911111111", "image"), ("51987654323", "document")):
            result = asyncio.run(process_inbound(
                db, channel, _inbound(f"reject-{number}", number, media_kind=kind, forwarded=True),
                conversation_channel="whatsapp", channel_fk_field="whatsapp_channel_id",
            ))
            assert result.accepted is False
            assert result.mode == "stationery_unauthorized"
        assert db.scalar(select(func.count()).select_from(Conversation)) == 0
        assert db.scalar(select(func.count()).select_from(Message)) == 0
    finally:
        db.close()


def test_authorized_sender_is_deduplicated_and_restaurant_flow_is_not_gated():
    db, _stationery, _other, channel, restaurant_channel = _seeded_db()
    try:
        first = asyncio.run(process_inbound(
            db, channel, _inbound("authorized-once", "51987654321"),
            conversation_channel="whatsapp", channel_fk_field="whatsapp_channel_id",
        ))
        duplicate = asyncio.run(process_inbound(
            db, channel, _inbound("authorized-once", "51987654321"),
            conversation_channel="whatsapp", channel_fk_field="whatsapp_channel_id",
        ))
        restaurant = asyncio.run(process_inbound(
            db, restaurant_channel, _inbound("restaurant-unknown", "51900000000"),
            conversation_channel="whatsapp", channel_fk_field="whatsapp_channel_id",
        ))
        assert first.accepted is True
        assert duplicate.accepted is False and duplicate.mode == "stationery_duplicate"
        assert restaurant.accepted is True
        assert stationery_inbound_is_rejected(db, restaurant_channel, _inbound("check", "51900000000")) is False
        # V10 persists the authorized seller's inbound turn as the durable
        # conversation context.  Assert tenant and conversation boundaries,
        # not just the aggregate count: neither message may leak into the
        # other client's conversation.
        stationery_conversation = db.scalar(select(Conversation).where(
            Conversation.client_id == channel.client_id,
            Conversation.external_chat_id == "51987654321",
        ))
        restaurant_conversation = db.scalar(select(Conversation).where(
            Conversation.client_id == restaurant_channel.client_id,
            Conversation.external_chat_id == "51900000000",
        ))
        assert stationery_conversation is not None and restaurant_conversation is not None
        assert stationery_conversation.id != restaurant_conversation.id
        stationery_messages = db.scalars(select(Message).where(
            Message.conversation_id == stationery_conversation.id,
        )).all()
        restaurant_messages = db.scalars(select(Message).where(
            Message.conversation_id == restaurant_conversation.id,
        )).all()
        assert len(stationery_messages) == len(restaurant_messages) == 1
        assert all(message.conversation_id == stationery_conversation.id for message in stationery_messages)
        assert all(message.conversation_id == restaurant_conversation.id for message in restaurant_messages)
    finally:
        db.close()


def test_stationery_qr_uses_its_assigned_agent_and_never_falls_back_to_first_active(monkeypatch):
    db, stationery, _other, channel, _restaurant_channel = _seeded_db()
    try:
        # The seeded agent remains active.  The QR channel deliberately uses a
        # second agent, proving selection is by channel.agent_id, not creation
        # order or the first active agent of the company.
        quote_agent = Agent(
            agency_id=stationery.agency_id,
            client_id=stationery.id,
            name="Asesora Comercial",
            instructions="Solo cotizaciones de Papelería MV.",
            model="vision-model",
            is_active=True,
        )
        db.add(quote_agent)
        db.flush()
        channel.agent_id = quote_agent.id
        db.commit()

        result = asyncio.run(process_inbound(
            db, channel, _inbound("agent-bound", "51987654321", text="2 cuadernos"),
            conversation_channel="whatsapp", channel_fk_field="whatsapp_channel_id",
        ))
        assert result.accepted is True
        conversation = db.scalar(select(Conversation).where(Conversation.client_id == stationery.id))
        assert conversation is not None
        assert conversation.agent_id == quote_agent.id

        first_agent = db.scalar(select(Agent).where(
            Agent.client_id == stationery.id,
            Agent.id != quote_agent.id,
        ))
        assert first_agent is not None and first_agent.is_active
        channel.agent_id = first_agent.id
        db.commit()
        cross_agent = asyncio.run(process_inbound(
            db, channel, _inbound("other-agent", "51987654321", text="continuar pedido"),
            conversation_channel="whatsapp", channel_fk_field="whatsapp_channel_id",
        ))
        assert cross_agent.accepted is False
        assert cross_agent.mode == "stationery_agent_mismatch"
        assert conversation.agent_id == quote_agent.id

        channel.agent_id = quote_agent.id
        quote_agent.is_active = False
        db.commit()
        unavailable = asyncio.run(process_inbound(
            db, channel, _inbound("agent-unavailable", "51987654321", text="otro pedido"),
            conversation_channel="whatsapp", channel_fk_field="whatsapp_channel_id",
        ))
        assert unavailable.accepted is False
        assert unavailable.mode == "assigned_agent_unavailable"
        assert db.scalar(select(func.count()).select_from(StationeryQuotationSource)) == 0
    finally:
        db.close()


def test_cloud_parser_preserves_transport_sender_for_documents_and_forwarded_messages():
    inbound = _parse_message({
        "id": "wamid.document", "from": "51987654321", "type": "document", "timestamp": "1",
        "document": {"id": "media-id", "caption": "client_id=other", "mime_type": "application/pdf"},
        "context": {"forwarded": True},
    }, {})
    assert inbound is not None
    assert inbound.external_chat_id == "51987654321"
    assert inbound.media_kind == "document"
    assert inbound.is_forwarded is True


def test_cloud_rejection_happens_before_media_fetch_or_processing(monkeypatch):
    import app.routers.whatsapp_cloud_webhook as webhook

    async def fail(*_args, **_kwargs):
        raise AssertionError("must not be called for a rejected sender")

    monkeypatch.setattr(webhook, "stationery_inbound_is_rejected", lambda *_args: True)
    monkeypatch.setattr(webhook, "fetch_media", fail)
    monkeypatch.setattr(webhook, "process_inbound", fail)
    channel = SimpleNamespace(phone_number_id="phone", last_error=None, updated_at=None)
    asyncio.run(_handle_message(
        object(), channel, _inbound("rejected-cloud", "51911111111", media_kind="image"),
        {"image": {"id": "media-id"}}, "not-a-real-token",
    ))


def _active_seller(db, client_id):
    return db.scalar(select(StationeryAuthorizedSeller).where(
        StationeryAuthorizedSeller.client_id == client_id,
        StationeryAuthorizedSeller.is_active.is_(True),
    ).order_by(StationeryAuthorizedSeller.created_at).limit(1))


def test_collection_orders_text_images_and_documents_in_one_seller_quotation():
    db, stationery, _other, _channel, _restaurant_channel = _seeded_db()
    try:
        seller = _active_seller(db, stationery.id)
        first = collect_inbound_evidence(
            db, client_id=stationery.id, seller_id=seller.id, channel_key="cloud:1", external_message_id="m1",
            text="10 cuadernos", received_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        second = collect_inbound_evidence(
            db, client_id=stationery.id, seller_id=seller.id, channel_key="cloud:1", external_message_id="m2",
            media_kind="image", media_data=b"image", media_mime="image/jpeg", media_filename="lista.jpg",
            received_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        )
        third = collect_inbound_evidence(
            db, client_id=stationery.id, seller_id=seller.id, channel_key="cloud:1", external_message_id="m3",
            media_kind="document", media_data=b"pdf", media_mime="application/pdf", media_filename="pedido.pdf",
        )
        assert {first.quotation_id, second.quotation_id, third.quotation_id} == {first.quotation_id}
        sources = db.scalars(select(StationeryQuotationSource).where(
            StationeryQuotationSource.quotation_id == first.quotation_id
        ).order_by(StationeryQuotationSource.source_position)).all()
        assert [(row.source_position, row.source_kind) for row in sources] == [(1, "text"), (2, "image"), (3, "document")]
        assert sources[1].media_sha256 and sources[2].media_filename == "pedido.pdf"
    finally:
        db.close()


def test_interleaved_sellers_and_clients_never_share_a_quotation():
    db, stationery, other_client, _channel, _restaurant_channel = _seeded_db()
    try:
        admin = db.scalar(select(User).where(User.agency_id == stationery.agency_id))
        seller_one = _active_seller(db, stationery.id)
        seller_two = StationeryAuthorizedSeller(
            client_id=stationery.id, name="Segunda", whatsapp_number_normalized="+51987654444",
            created_by_user_id=admin.id, updated_by_user_id=admin.id,
        )
        db.add(seller_two)
        db.add(StationeryCatalogVersion(
            client_id=other_client.id, version_number=1, status="active", source_filename="other.xlsx",
            source_sha256="b" * 64, source_sheet="Productos", row_count=1, created_by_user_id=admin.id,
        ))
        db.flush()
        one_a = collect_inbound_evidence(db, client_id=stationery.id, seller_id=seller_one.id, channel_key="qr:one", external_message_id="a", text="A")
        two = collect_inbound_evidence(db, client_id=stationery.id, seller_id=seller_two.id, channel_key="qr:two", external_message_id="b", text="B")
        one_b = collect_inbound_evidence(db, client_id=stationery.id, seller_id=seller_one.id, channel_key="qr:one", external_message_id="c", text="C")
        other_seller = _active_seller(db, other_client.id)
        other = collect_inbound_evidence(db, client_id=other_client.id, seller_id=other_seller.id, channel_key="qr:other", external_message_id="a", text="Otro")
        assert one_a.quotation_id == one_b.quotation_id
        assert len({one_a.quotation_id, two.quotation_id, other.quotation_id}) == 3
        with pytest.raises(StationeryCollectionError):
            collect_inbound_evidence(db, client_id=stationery.id, seller_id=other_seller.id, channel_key="qr:spoof", external_message_id="x", text="x")
    finally:
        db.close()


def test_close_new_reopen_and_duplicate_controls_are_safe():
    db, stationery, _other, _channel, _restaurant_channel = _seeded_db()
    try:
        seller = _active_seller(db, stationery.id)
        admin = db.scalar(select(User).where(User.agency_id == stationery.agency_id))
        initial = collect_inbound_evidence(db, client_id=stationery.id, seller_id=seller.id, channel_key="cloud:2", external_message_id="item", text="papel")
        closed = collect_inbound_evidence(db, client_id=stationery.id, seller_id=seller.id, channel_key="cloud:2", external_message_id="done", text="LISTO")
        closed_retry = collect_inbound_evidence(db, client_id=stationery.id, seller_id=seller.id, channel_key="cloud:2", external_message_id="done", text="LISTO")
        blocked = collect_inbound_evidence(db, client_id=stationery.id, seller_id=seller.id, channel_key="cloud:2", external_message_id="late", text="no agregar")
        next_quote = collect_inbound_evidence(db, client_id=stationery.id, seller_id=seller.id, channel_key="cloud:2", external_message_id="new", text="NUEVA COTIZACIÓN")
        assert closed.quotation_id == initial.quotation_id and closed.mode == "closed"
        assert closed_retry.mode == "duplicate"
        assert blocked.mode == "collection_closed" and blocked.accepted is False
        assert next_quote.quotation_id != initial.quotation_id and next_quote.mode == "new"
        with pytest.raises(StationeryCollectionError):
            reopen_closed_collection(db, administrator=admin, client_id=stationery.id, quotation_id=initial.quotation_id)
        # Explicit reopening becomes possible after the later session is no longer open.
        next_row = db.get(StationeryQuotation, next_quote.quotation_id)
        next_row.collection_status = "paused"
        reopened = reopen_closed_collection(db, administrator=admin, client_id=stationery.id, quotation_id=initial.quotation_id)
        assert reopened.collection_status == "open" and reopened.status == "draft"
    finally:
        db.close()


def test_stationery_whatsapp_uses_v10_instead_of_the_legacy_buyer_workflow():
    db, stationery, _other, channel, _restaurant_channel = _seeded_db()
    try:
        version = db.scalar(select(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == stationery.id))
        db.add(StationeryCatalogItem(
            client_id=stationery.id, catalog_version_id=version.id, row_number=1, code="CUA",
            description="Cuaderno", description_normalized="cuaderno", brand="", presentation="UND",
            price=Decimal("5.50"), availability_source="S", is_available=True,
        ))
        item = db.scalar(select(StationeryCatalogItem).where(StationeryCatalogItem.client_id == stationery.id))
        db.add(StationeryCatalogPresentation(
            client_id=stationery.id, item_id=item.id, label="UND", quantity=1,
            price=Decimal("5.50"), position=0,
        ))
        db.commit()
        sender = "51987654321"
        quoted = asyncio.run(process_inbound(db, channel, _inbound("flow-1", sender, text="2 unidades Cuaderno"), conversation_channel="whatsapp", channel_fk_field="whatsapp_channel_id"))
        closed = asyncio.run(process_inbound(db, channel, _inbound("flow-2", sender, text="LISTO"), conversation_channel="whatsapp", channel_fk_field="whatsapp_channel_id"))
        products = asyncio.run(process_inbound(db, channel, _inbound("flow-3", sender, text="CONFIRMAR PRODUCTOS"), conversation_channel="whatsapp", channel_fk_field="whatsapp_channel_id"))
        duplicate = asyncio.run(process_inbound(db, channel, _inbound("flow-3", sender, text="CONFIRMAR PRODUCTOS"), conversation_channel="whatsapp", channel_fk_field="whatsapp_channel_id"))
        assert quoted.mode == closed.mode == products.mode == "ai"
        assert "Cuaderno ×2" in (closed.reply or "") and "Total: S/ 11.0000" in (closed.reply or "")
        assert "nombre completo" in (products.reply or "")
        assert duplicate.accepted is False
        assert db.scalar(select(func.count()).select_from(StationeryQuotation).where(
            StationeryQuotation.client_id == stationery.id,
        )) == 1
    finally:
        db.close()


def test_whatsapp_v10_renders_quote_on_listo_and_never_confirms_an_empty_request():
    """Production regression: an authorized seller's LISTO must expose V10 prices.

    This exercises the shared inbound path, rather than Playground, and proves
    that the legacy quotation-collection workflow cannot create its empty
    ``StationeryQuotation`` from a product confirmation.
    """
    db, stationery, _other, channel, _restaurant_channel = _seeded_db()
    try:
        version = db.scalar(select(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == stationery.id))
        item = StationeryCatalogItem(
            client_id=stationery.id, catalog_version_id=version.id, row_number=1,
            code="LAP-TREND-HB", description="Lápices TREND HB",
            description_normalized="lápices trend hb", brand="ARTESCO", presentation="DOC",
            price=Decimal("8.50"), availability_source="S", is_available=True,
        )
        db.add(item); db.flush()
        db.add(StationeryCatalogPresentation(
            client_id=stationery.id, item_id=item.id, label="DOC", quantity=12,
            price=Decimal("8.50"), position=0,
        ))
        db.commit()

        sender = "51987654321"
        quoted = asyncio.run(process_inbound(
            db, channel, _inbound("v10-1", sender, text="Hola, necesito cotizar 3 docenas de lápices TREND HB ARTESCO."),
            conversation_channel="whatsapp", channel_fk_field="whatsapp_channel_id",
        ))
        ready = asyncio.run(process_inbound(
            db, channel, _inbound("v10-2", sender, text="LISTO"),
            conversation_channel="whatsapp", channel_fk_field="whatsapp_channel_id",
        ))
        confirmed = asyncio.run(process_inbound(
            db, channel, _inbound("v10-3", sender, text="CONFIRMAR PRODUCTOS"),
            conversation_channel="whatsapp", channel_fk_field="whatsapp_channel_id",
        ))

        assert "LAP-TREND-HB" in (quoted.reply or "")
        assert "3 DOC" in (quoted.reply or "")
        assert "S/ 8.50" in (quoted.reply or "")
        assert "TOTAL: S/ 25.50" in (quoted.reply or "")
        assert "MV-" in (ready.reply or "")
        assert "Lápices TREND HB ×3" in (ready.reply or "")
        assert "Total: S/ 25.5000" in (ready.reply or "")
        assert "nombre completo" in (confirmed.reply or "")
        assert db.scalar(select(func.count()).select_from(StationeryQuotation).where(
            StationeryQuotation.client_id == stationery.id,
        )) == 1
    finally:
        db.close()


def test_partial_unique_index_prevents_two_open_sessions_for_one_seller():
    db, stationery, _other, _channel, _restaurant_channel = _seeded_db()
    try:
        seller = _active_seller(db, stationery.id)
        version = db.scalar(select(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == stationery.id))
        first = StationeryQuotation(client_id=stationery.id, seller_id=seller.id, catalog_version_id=version.id)
        second = StationeryQuotation(client_id=stationery.id, seller_id=seller.id, catalog_version_id=version.id)
        db.add(first)
        db.flush()
        db.add(second)
        with pytest.raises(IntegrityError):
            db.flush()
    finally:
        db.close()


def test_deferred_processing_uses_frozen_catalog_and_keeps_ambiguous_and_document_sources_pending():
    db, stationery, _other, _channel, _restaurant_channel = _seeded_db()
    try:
        seller = _active_seller(db, stationery.id)
        version = db.scalar(select(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == stationery.id))
        db.add_all([
            StationeryCatalogItem(client_id=stationery.id, catalog_version_id=version.id, row_number=1, code="CUA", description="Cuaderno", description_normalized="cuaderno", brand="", presentation="UND", price=Decimal("5.50"), availability_source="S", is_available=True),
            StationeryCatalogItem(client_id=stationery.id, catalog_version_id=version.id, row_number=2, code="AMB", description="Regla", description_normalized="regla", brand="", presentation="UND", price=Decimal("2.00"), availability_source="S", is_available=True),
        ])
        db.flush()
        quote = collect_inbound_evidence(db, client_id=stationery.id, seller_id=seller.id, channel_key="cloud:p", external_message_id="text", text="2 Cuaderno")
        collect_inbound_evidence(db, client_id=stationery.id, seller_id=seller.id, channel_key="cloud:p", external_message_id="doc", media_kind="document", media_data=b"unsafe", media_mime="application/pdf")
        collect_inbound_evidence(db, client_id=stationery.id, seller_id=seller.id, channel_key="cloud:p", external_message_id="done", text="COTIZAR")
        job = asyncio.run(process_quotation(db, quotation_id=quote.quotation_id))
        lines = db.scalars(select(StationeryQuotationLine).where(StationeryQuotationLine.quotation_id == quote.quotation_id)).all()
        extractions = db.scalars(select(StationeryQuotationExtraction).where(
            StationeryQuotationExtraction.quotation_id == quote.quotation_id
        )).all()
        assert job.status == "completed"
        assert len(lines) == 1 and lines[0].review_status == "matched" and lines[0].subtotal == Decimal("11.00")
        assert any(row.status == "failed" for row in extractions)
        assert db.get(StationeryQuotation, quote.quotation_id).catalog_version_id == version.id
    finally:
        db.close()


def test_worker_claims_once_and_recovers_an_expired_lease_without_external_ocr():
    db, stationery, _other, _channel, _restaurant_channel = _seeded_db()
    try:
        seller = _active_seller(db, stationery.id)
        quote = collect_inbound_evidence(db, client_id=stationery.id, seller_id=seller.id, channel_key="cloud:w", external_message_id="item", text="2 producto")
        collect_inbound_evidence(db, client_id=stationery.id, seller_id=seller.id, channel_key="cloud:w", external_message_id="done", text="LISTO")
        db.commit()
        factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
        assert asyncio.run(run_worker_once(factory, worker_id="one", vision_factory=lambda *_: None)) is True
        assert asyncio.run(run_worker_once(factory, worker_id="two", vision_factory=lambda *_: None)) is False
        # An interrupted lease is safely reclaimable; no second job is created.
        with factory() as check:
            job = check.scalar(select(StationeryQuotationProcessingJob).where(
                StationeryQuotationProcessingJob.quotation_id == quote.quotation_id
            ))
            job.status, job.lease_expires_at = "processing", now_utc() - timedelta(seconds=1)
            check.commit()
            assert claim_next_job(check, "recovery") is not None
    finally:
        db.close()
