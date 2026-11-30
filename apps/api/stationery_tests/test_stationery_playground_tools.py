"""Read-only Playground catalog lookup for an explicitly assigned stationery tenant."""

import asyncio
import json
import uuid
from dataclasses import replace
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.database import Base
from app.models import Agency, Agent, Client, Conversation, Lead, User
from app.models_stationery import StationeryCatalogItem, StationeryCatalogPresentation, StationeryCatalogVersion
from app.models_stationery_access import StationeryClientAdmin
from app.models_stationery_conversation_drafts import StationeryConversationDraft
from app.models_stationery_quotations import StationeryQuotation, StationeryQuotationPdf
from app.services.leads import lead_context_from_conversation
from app.services.tools.internal import StationeryCatalogLookupInput, execute_internal_tool
from app.services.tools import runner as tool_runner
from app.services.tools.loop import _record
from app.services.ai import Completion
from app.database import get_db
from app.main import app
from app.routers import conversations as conversations_router


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    Base.metadata.drop_all(engine)
    engine.dispose()


def _context(db, *, stationery=True):
    agency = Agency(name="Agency", slug=f"playground-{uuid.uuid4()}")
    db.add(agency)
    db.flush()
    client = Client(agency_id=agency.id, name="Tenant", industry="papeleria", portal_slug=f"tenant-{uuid.uuid4()}")
    db.add(client)
    db.flush()
    agent = Agent(agency_id=agency.id, client_id=client.id, name="Asesora Comercial", model="gpt-4.1-mini")
    db.add(agent)
    db.flush()
    conversation = Conversation(agency_id=agency.id, client_id=client.id, agent_id=agent.id, channel="playground")
    db.add(conversation)
    if stationery:
        from app.models import User
        admin = User(agency_id=agency.id, name="Admin", email=f"{uuid.uuid4()}@test.local", password_hash="x")
        db.add(admin)
        db.flush()
        db.add(StationeryClientAdmin(client_id=client.id, user_id=admin.id))
    version = StationeryCatalogVersion(client_id=client.id, version_number=1, status="active", source_filename="catalog.xlsx", source_sha256="a" * 64, source_sheet="Productos", row_count=4)
    db.add(version)
    db.flush()
    def add(code, description, brand, available, presentations):
        item = StationeryCatalogItem(client_id=client.id, catalog_version_id=version.id, row_number=len(presentations), code=code, description=description, description_normalized=description.casefold(), brand=brand, presentation=presentations[0][0], price=Decimal(presentations[0][2]), availability_source="S" if available else "N", is_available=available)
        db.add(item); db.flush()
        for position, (label, units, price) in enumerate(presentations):
            db.add(StationeryCatalogPresentation(client_id=client.id, item_id=item.id, label=label, quantity=units, price=Decimal(price), position=position))
    add("CUA-1", "Cuaderno cuadriculado", "Loro", True, [("UNI", 1, "5.00"), ("DOC", 12, "50.00")])
    add("CUA-12", "Cuaderno cuadriculado profesional", "Loro", True, [("DOC", 12, "72.00")])
    add("LAP-1", "Lápiz negro HB", "Faber", True, [("UNI", 1, "2.00")])
    add("LAP-2", "Lápiz negro 2B", "Faber", True, [("UNI", 1, "2.50")])
    add("BOR-1", "Borrador blanco", "Artesco", False, [("UNI", 1, "1.50")])
    db.commit()
    return client, conversation


def test_playground_school_list_uses_only_active_tenant_catalog_and_persists_only_its_conversation_draft(db):
    client, conversation = _context(db)
    result, is_error = asyncio.run(execute_internal_tool(db, "consultar_catalogo_papeleria", {
        "items": [
            {"description": "Cuaderno cuadriculado", "quantity": 2, "code": "CUA-1", "brand": "Loro", "presentation": "DOC"},
            {"description": "Lápiz negro", "quantity": 3, "brand": "Faber"},
            {"description": "Borrador blanco", "quantity": 1},
            {"description": "Regla de 30 cm", "quantity": 1},
        ],
    }, lead_context_from_conversation(conversation)))
    assert not is_error, result
    quote = json.loads(result)
    assert quote["kind"] == "preliminary_stationery_quote"
    assert quote["persistent_record_created"] is True
    assert quote["lines"][0]["selected"]["presentation"] == "DOC"
    assert quote["lines"][0]["subtotal"] == "100.0000"
    assert quote["lines"][1]["status"] == "needs_selection"
    assert quote["lines"][2]["status"] == "unavailable"
    assert quote["lines"][3]["status"] == "not_found"
    assert quote["total"] == "100.0000"
    assert db.scalar(select(func.count()).select_from(Lead).where(Lead.client_id == client.id)) == 0
    assert db.scalar(select(func.count()).select_from(StationeryQuotation).where(StationeryQuotation.client_id == client.id)) == 0
    assert db.scalar(select(func.count()).select_from(StationeryQuotationPdf).where(StationeryQuotationPdf.client_id == client.id)) == 0
    draft = db.scalar(select(StationeryConversationDraft).where(
        StationeryConversationDraft.client_id == client.id,
        StationeryConversationDraft.conversation_id == conversation.id,
    ))
    assert draft is not None
    assert len(draft.lines) == 4


def test_playground_conversation_draft_preserves_lines_package_counts_and_tenant_isolation(db):
    """Several real turns use server state, never a regenerated model quote."""
    client, conversation = _context(db)
    other_client, other_conversation = _context(db)
    agent = db.get(Agent, conversation.agent_id)

    first = asyncio.run(tool_runner.run_completion(
        db, agent, "https://provider.invalid/v1", "test-key",
        [{"role": "system", "content": "Base"}, {"role": "user", "content": "CUA-1: 2 DOC"}],
        tool_context=lead_context_from_conversation(conversation),
    ))
    assert "2 DOC de 12" in first.text
    # A later coded product extends the same conversation.  It must not erase
    # the two dozen notebooks or reinterpret them as 24 packages.
    second = asyncio.run(tool_runner.run_completion(
        db, agent, "https://provider.invalid/v1", "test-key",
        [{"role": "system", "content": "Base"}, {"role": "user", "content": "LAP-1: 3 UNI"}],
        tool_context=lead_context_from_conversation(conversation),
    ))
    assert "CUA-1" in second.text and "2 DOC de 12" in second.text
    assert "LAP-1" in second.text and "3 UNI" in second.text
    # Repeating/correcting the original row replaces that row; it is not an
    # instruction to add 24 additional packages.
    third = asyncio.run(tool_runner.run_completion(
        db, agent, "https://provider.invalid/v1", "test-key",
        [{"role": "system", "content": "Base"}, {"role": "user", "content": "CUA-1: 2 DOC"}],
        tool_context=lead_context_from_conversation(conversation),
    ))
    assert third.text.count("CUA-1") == 1

    other_agent = db.get(Agent, other_conversation.agent_id)
    isolated = asyncio.run(tool_runner.run_completion(
        db, other_agent, "https://provider.invalid/v1", "test-key",
        [{"role": "system", "content": "Base"}, {"role": "user", "content": "LAP-2: 1 UNI"}],
        tool_context=lead_context_from_conversation(other_conversation),
    ))
    assert "LAP-2" in isolated.text
    assert "CUA-1" not in isolated.text

    own = db.scalar(select(StationeryConversationDraft).where(
        StationeryConversationDraft.client_id == client.id,
        StationeryConversationDraft.conversation_id == conversation.id,
    ))
    assert own is not None
    cuaderno = next(line for line in own.lines if line.requested_code == "CUA-1")
    assert (cuaderno.commercial_quantity, cuaderno.physical_quantity, cuaderno.requested_presentation) == (2, 24, "DOC")
    assert {line.requested_code for line in own.lines} == {"CUA-1", "LAP-1"}
    # The conversational draft does not bypass the separate seller approval
    # workflow or create a final quotation/PDF.
    assert db.scalar(select(func.count()).select_from(StationeryQuotation).where(
        StationeryQuotation.client_id == client.id
    )) == 0


def test_playground_selection_replaces_pending_line_and_preserves_prior_commercial_quantity(db):
    """Provider arguments cannot turn preserved physical units into packages."""
    client, conversation = _context(db)
    version = db.scalar(select(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == client.id))

    def add(code, description, presentations):
        item = StationeryCatalogItem(
            client_id=client.id, catalog_version_id=version.id, row_number=90, code=code,
            description=description, description_normalized=description.casefold(), brand="ARTESCO",
            presentation=presentations[0][0], price=Decimal(presentations[0][2]), availability_source="S", is_available=True,
        )
        db.add(item); db.flush()
        for position, (label, units, price) in enumerate(presentations):
            db.add(StationeryCatalogPresentation(client_id=client.id, item_id=item.id, label=label, quantity=units, price=Decimal(price), position=position))

    add("LAP-295", 'LAPIZ "TREND" HB', [("DOC", 12, "4.80")])
    add("BOR-201", "BORRADOR BLANCO CHICO X 30 UNI", [("CJT", 30, "11.00"), ("UNI", 1, "0.40")])
    db.commit()
    context = lead_context_from_conversation(conversation)
    first, failed = asyncio.run(execute_internal_tool(db, "consultar_catalogo_papeleria", {
        "items": [
            {"description": 'LAPIZ "TREND" HB', "quantity": 24, "brand": "ARTESCO"},
            {"description": "BORRADORES BLANCOS CHICOS ARTESCO", "quantity": 36, "brand": "ARTESCO"},
        ],
    }, context))
    assert not failed, first
    # Playground can emit the selection in two tool calls.  The first one
    # preserves the prior DOC line and resolves the pending CJT line.
    second, failed = asyncio.run(execute_internal_tool(db, "consultar_catalogo_papeleria", {
        "items": [
            {"description": 'LAPIZ "TREND" HB', "quantity": 24, "code": "LAP-295", "presentation": "docena", "action": "preserve"},
            # Real provider output can shorten "cajita de 30" to "cajita";
            # the server must retain the size from the literal user turn.
            {"description": "BORRADOR BLANCO CHICO X 30 UNI", "quantity": 30, "code": "BOR-201", "presentation": "cajita de 30 unidades", "action": "select"},
        ],
    }, replace(context, current_user_text="Selecciona el producto BOR-201. Quiero una cajita de 30 borradores y 6 unidades sueltas. Conserva las 2 docenas de lápices de la cotización anterior y muéstrame el total completo.")))
    assert not failed, second
    # A second SELECT for the very same code but another presentation is an
    # addition, not a reason to preserve the already selected CJT row.
    third, failed = asyncio.run(execute_internal_tool(db, "consultar_catalogo_papeleria", {
        "items": [
            {"description": "BORRADOR BLANCO CHICO X 30 UNI", "quantity": 6, "code": "BOR-201", "presentation": "unidad suelta", "action": "select"},
        ],
    }, replace(context, current_user_text="Selecciona el producto BOR-201. Quiero una cajita de 30 borradores y 6 unidades sueltas. Conserva las 2 docenas de lápices de la cotización anterior y muéstrame el total completo.")))
    assert not failed, third
    quote = json.loads(third)
    assert quote["total"] == "23.0000"
    assert quote["unresolved_line_numbers"] == []
    assert [(line["selected"]["code"], line["selected"]["presentation"], line["subtotal"]) for line in quote["lines"]] == [
        ("LAP-295", "DOC", "9.6000"), ("BOR-201", "CJT", "11.0000"), ("BOR-201", "UNI", "2.4000"),
    ]


def test_stationery_operations_modify_remove_and_reject_unavailable_or_unregistered_presentations(db):
    """All operations use the durable draft; rejected requests cannot mutate it."""
    client, conversation = _context(db)
    version = db.scalar(select(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == client.id))
    def add(code, description, available, presentations):
        item = StationeryCatalogItem(client_id=client.id, catalog_version_id=version.id, row_number=99,
            code=code, description=description, description_normalized=description.casefold(), brand="ARTESCO",
            presentation=presentations[0][0], price=Decimal(presentations[0][2]), availability_source="S" if available else "N", is_available=available)
        db.add(item); db.flush()
        for pos, (label, units, price) in enumerate(presentations):
            db.add(StationeryCatalogPresentation(client_id=client.id, item_id=item.id, label=label, quantity=units, price=Decimal(price), position=pos))
    add("LAP-295", "LAPIZ TREND HB", True, [("DOC", 12, "4.80")])
    add("BOR-201", "BORRADOR BLANCO CHICO", True, [("CJT", 30, "11.00"), ("UNI", 1, "0.40")])
    add("BOR-320", "BORRADOR FIDGET", True, [("CJT", 24, "77.80")])
    add("BS7-220", "PAPEL BOND", False, [("RES", 500, "1.00")])
    db.commit(); context = lead_context_from_conversation(conversation)
    def call(items, text):
        result, failed = asyncio.run(execute_internal_tool(db, "consultar_catalogo_papeleria", {"items": items}, replace(context, current_user_text=text)))
        assert not failed, result
        return json.loads(result)
    call([
        {"description":"LAPIZ TREND HB", "quantity":2,"code":"LAP-295","presentation":"DOC","action":"add"},
        {"description":"BORRADOR BLANCO CHICO", "quantity":1,"code":"BOR-201","presentation":"CJT","action":"add"},
        {"description":"BORRADOR BLANCO CHICO", "quantity":6,"code":"BOR-201","presentation":"UNI","action":"add"},
    ], "Agrega 2 docenas LAP-295, una cajita BOR-201 y 6 unidades BOR-201")
    modified = call([
        {"description":"LAPIZ TREND HB", "quantity":5,"code":"LAP-295","presentation":"DOC","action":"modify"},
        {"description":"BORRADOR BLANCO CHICO", "quantity":10,"code":"BOR-201","presentation":"UNI","action":"modify"},
    ], "Cambia LAP-295 a 5 docenas y BOR-201 a 10 unidades")
    assert modified["total"] == "39.0000"
    with_fidget = call([{"description":"BORRADOR FIDGET", "quantity":2,"code":"BOR-320","presentation":"CJT","action":"add"}], "Agrega 2 cajitas BOR-320")
    assert with_fidget["total"] == "194.6000"
    removed = call([{"description":"BORRADOR BLANCO CHICO", "quantity":10,"code":"BOR-201","presentation":"UNI","action":"remove"}], "Elimina los 10 BOR-201 sueltos")
    assert removed["total"] == "190.6000"
    draft = db.scalar(select(StationeryConversationDraft).where(
        StationeryConversationDraft.client_id == client.id,
        StationeryConversationDraft.conversation_id == conversation.id,
    ))
    assert draft is not None
    removed_records = [line for line in draft.lines if line.review_status == "removed"]
    assert [(line.selected_code, line.selected_presentation, str(line.subtotal)) for line in removed_records] == [
        ("BOR-201", "UNI", "0"),
    ]
    persisted_after_remove = sorted(
        (line.selected_code, line.selected_presentation, line.commercial_quantity, str(line.subtotal), line.review_status)
        for line in draft.lines
    )
    invalid = call([{"description":"BORRADOR FIDGET", "quantity":5,"code":"BOR-320","presentation":"UNI","action":"add"}], "Quiero 5 unidades sueltas BOR-320")
    assert invalid["total"] == "190.6000" and invalid["rejected_requests"]
    no_stock = call([{"description":"PAPEL BOND", "quantity":1,"code":"BS7-220","presentation":"RES","action":"add"}], "Agrega BS7-220")
    assert no_stock["total"] == "190.6000" and "SIN STOCK" in no_stock["rejected_requests"][0]
    db.expire(draft, ["lines"])
    assert sorted(
        (line.selected_code, line.selected_presentation, line.commercial_quantity, str(line.subtotal), line.review_status)
        for line in draft.lines
    ) == persisted_after_remove


def test_real_playground_turn_arguments_modify_all_targeted_lines(db):
    """Replay the literal failed Playground tool calls without rewriting them.

    The prior durable draft was S/ 23.00.  The real provider then supplied
    ``5 docenas`` for LAP-295, preserved BOR-201/CJT, and modified only
    BOR-201/UNI.  It previously produced S/ 24.60 because the structured
    merge did not replace every targeted durable line.
    """
    client, conversation = _context(db)
    version = db.scalar(select(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == client.id))
    def add(code, description, presentations):
        item = StationeryCatalogItem(client_id=client.id, catalog_version_id=version.id, row_number=120,
            code=code, description=description, description_normalized=description.casefold(), brand="ARTESCO",
            presentation=presentations[0][0], price=Decimal(presentations[0][2]), availability_source="S", is_available=True)
        db.add(item); db.flush()
        for pos, (label, units, price) in enumerate(presentations):
            db.add(StationeryCatalogPresentation(client_id=client.id, item_id=item.id, label=label, quantity=units, price=Decimal(price), position=pos))
    add("LAP-295", "LAPIZ TREND HB", [("DOC", 12, "4.80")])
    add("BOR-201", "BORRADOR BLANCO CHICO", [("CJT", 30, "11.00"), ("UNI", 1, "0.40")])
    db.commit(); context = lead_context_from_conversation(conversation)
    first_arguments = {"items": [
        {"description": "lápices", "quantity": 24, "code": "LAP-295", "brand": "", "presentation": "", "action": "select"},
        {"description": "borradores", "quantity": 1, "code": "BOR-201", "brand": "", "presentation": "cajita de 30", "action": "select"},
        {"description": "borradores", "quantity": 6, "code": "BOR-201", "brand": "", "presentation": "sueltos", "action": "select"},
    ]}
    first, error = asyncio.run(execute_internal_tool(
        db, "consultar_catalogo_papeleria", first_arguments,
        replace(context, current_user_text="Cotiza 2 docenas de lápices LAP-295, una cajita de 30 borradores BOR-201 y 6 borradores sueltos del mismo código."),
    ))
    assert not error, first
    assert json.loads(first)["total"] == "23.0000"
    failed_turn_arguments = {"items": [
        {"description": "LAP-295 — LAPIZ \"TREND\" HB", "quantity": 5, "code": "LAP-295", "brand": "", "presentation": "docenas", "action": "modify"},
        {"description": "BOR-201 — BORRADOR BLANCO CHICO X 30 UNI", "quantity": 1, "code": "BOR-201", "brand": "", "presentation": "cajita", "action": "preserve"},
        {"description": "BOR-201 — BORRADOR BLANCO CHICO X 30 UNI", "quantity": 10, "code": "BOR-201", "brand": "", "presentation": "unidades", "action": "modify"},
    ]}
    result, error = asyncio.run(execute_internal_tool(
        db, "consultar_catalogo_papeleria", failed_turn_arguments,
        replace(context, current_user_text="Cambia las 2 docenas de lápices por 5 docenas y aumenta los borradores sueltos de 6 a 10 unidades. Conserva la cajita de 30 borradores."),
    ))
    assert not error, result
    quote = json.loads(result)
    assert quote["total"] == "39.0000"
    assert [(line["selected"]["code"], line["selected"]["presentation"], line["subtotal"]) for line in quote["lines"]] == [
        ("LAP-295", "DOC", "24.0000"), ("BOR-201", "CJT", "11.0000"), ("BOR-201", "UNI", "4.0000"),
    ]
    persisted = db.scalar(select(StationeryConversationDraft).where(
        StationeryConversationDraft.client_id == client.id,
        StationeryConversationDraft.conversation_id == conversation.id,
    ))
    assert persisted is not None and str(persisted.total) == "39.0000"
    assert sorted((line.selected_code, line.selected_presentation, line.commercial_quantity, str(line.subtotal)) for line in persisted.lines) == [
        ("BOR-201", "CJT", 1, "11.0000"),
        ("BOR-201", "UNI", 10, "4.0000"),
        ("LAP-295", "DOC", 5, "24.0000"),
    ]


def test_stationery_tool_rejects_unassigned_tenant_and_invalid_list_shape(db):
    _client, conversation = _context(db, stationery=False)
    result, is_error = asyncio.run(execute_internal_tool(db, "consultar_catalogo_papeleria", {"items": [{"description": "Cuaderno"}]}, lead_context_from_conversation(conversation)))
    assert is_error and "unavailable" in result
    result, is_error = asyncio.run(execute_internal_tool(db, "create_or_update_lead", {"interest": ["cuaderno"], "evidence": {"interest": "cuaderno"}}, lead_context_from_conversation(conversation)))
    assert is_error and "interest" in result


def test_stationery_tool_normalizes_blank_optional_hints_and_quotes_by_description(db):
    _client, conversation = _context(db)
    result, is_error = asyncio.run(execute_internal_tool(db, "consultar_catalogo_papeleria", {
        "items": [{
            "description": "Lápiz negro HB",
            "quantity": 2,
            "code": "",
            "brand": "",
            "presentation": "",
        }],
    }, lead_context_from_conversation(conversation)))

    assert not is_error, result
    quote = json.loads(result)
    line = quote["lines"][0]
    assert line["requested"]["code"] is None
    assert line["requested"]["brand"] is None
    assert line["requested"]["presentation"] is None
    assert line["status"] == "matched"
    assert line["match_type"] == "exact_match"
    assert line["selected"]["description"] == "Lápiz negro HB"
    assert line["selected"]["unit_price"] == "2.0000"
    assert line["selected"]["price_per_presentation"] == "2.0000"
    assert line["selected"]["presentation_units"] == 1
    assert line["subtotal"] == "4.0000"
    assert quote["total"] == "4.0000"


def test_persistent_pending_line_can_be_modified_by_description_without_duplication(db):
    """A description edit addresses its durable pending row, not a new row."""
    client, conversation = _context(db)
    context = lead_context_from_conversation(conversation)

    def call(items, text):
        result, failed = asyncio.run(execute_internal_tool(
            db, "consultar_catalogo_papeleria", {"items": items},
            replace(context, current_user_text=text),
        ))
        assert not failed, result
        return json.loads(result)

    call([{"description": "Marcador pastel lavable", "quantity": 1}], "Cotiza 1 marcador pastel lavable")
    changed = call([
        {"description": "Marcador pastel lavable", "quantity": 3, "action": "modify"},
    ], "Cambia a 3 marcadores pastel lavables")

    assert len(changed["lines"]) == 1
    assert changed["lines"][0]["requested"]["quantity"] == 3
    draft = db.scalar(select(StationeryConversationDraft).where(
        StationeryConversationDraft.client_id == client.id,
        StationeryConversationDraft.conversation_id == conversation.id,
    ))
    assert [(line.requested_description, line.commercial_quantity, line.review_status) for line in draft.lines] == [
        ("Marcador pastel lavable", 3, "not_found"),
    ]


def test_persistent_pending_line_can_be_removed_by_description(db):
    client, conversation = _context(db)
    context = lead_context_from_conversation(conversation)

    def call(items, text):
        result, failed = asyncio.run(execute_internal_tool(
            db, "consultar_catalogo_papeleria", {"items": items},
            replace(context, current_user_text=text),
        ))
        assert not failed, result
        return json.loads(result)

    call([{"description": "Regla flexible neón", "quantity": 1}], "Agrega una regla flexible neón")
    removed = call([
        {"description": "Regla flexible neón", "quantity": 1, "action": "remove"},
    ], "Elimina la regla flexible neón pendiente")

    assert removed["lines"] == []
    draft = db.scalar(select(StationeryConversationDraft).where(
        StationeryConversationDraft.client_id == client.id,
        StationeryConversationDraft.conversation_id == conversation.id,
    ))
    assert [(line.requested_description, line.review_status, line.subtotal) for line in draft.lines] == [
        ("Regla flexible neón", "removed", Decimal("0")),
    ]


def test_removing_pending_dozen_line_keeps_commercial_count_and_unrelated_total(db):
    """Removing 6 DOC cannot replay its 72 physical units as 72 DOC."""
    client, conversation = _context(db)
    version = db.scalar(select(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == client.id))
    item = StationeryCatalogItem(
        client_id=client.id, catalog_version_id=version.id, row_number=501,
        code="PEN-6", description="Producto pendiente por docena", description_normalized="producto pendiente por docena",
        brand="MV", presentation="UNI", price=Decimal("1.00"), availability_source="S", is_available=True,
    )
    db.add(item); db.flush()
    db.add(StationeryCatalogPresentation(client_id=client.id, item_id=item.id, label="UNI", quantity=1, price=Decimal("1.00"), position=0))
    db.commit()
    context = lead_context_from_conversation(conversation)

    def call(items, text):
        result, failed = asyncio.run(execute_internal_tool(
            db, "consultar_catalogo_papeleria", {"items": items},
            replace(context, current_user_text=text),
        ))
        assert not failed, result
        return json.loads(result)

    first = call([
        {"description": "Lápiz negro HB", "quantity": 2, "code": "LAP-1", "presentation": "UNI", "action": "add"},
        {"description": "Producto pendiente por docena", "quantity": 6, "code": "PEN-6", "presentation": "DOC", "action": "add"},
    ], "Agrega 2 LAP-1 y 6 docenas PEN-6")
    assert first["total"] == "4.0000"
    removed = call([
        # Empty description is a valid coded natural-language deletion.
        {"description": "", "quantity": 6, "code": "PEN-6", "presentation": "DOC", "action": "remove"},
    ], "Elimina las 6 docenas PEN-6 pendientes")
    assert removed["total"] == "4.0000"
    assert [line["selected"]["code"] for line in removed["lines"]] == ["LAP-1"]
    draft = db.scalar(select(StationeryConversationDraft).where(
        StationeryConversationDraft.client_id == client.id,
        StationeryConversationDraft.conversation_id == conversation.id,
    ))
    pending = next(line for line in draft.lines if line.requested_code == "PEN-6")
    assert (pending.commercial_quantity, pending.physical_quantity, pending.review_status, pending.subtotal) == (6, 72, "removed", Decimal("0"))


def test_catalog_lookup_accepts_coded_removal_with_blank_description_in_fourth_item():
    """Regression for provider validation error ``items.3.description``."""
    payload = StationeryCatalogLookupInput.model_validate({"items": [
        {"description": "Cuaderno", "quantity": 1},
        {"description": "Lápiz", "quantity": 1},
        {"description": "Borrador", "quantity": 1},
        {"description": "", "quantity": 1, "code": "LAP-1", "action": "remove"},
    ]})
    assert payload.items[3].description == ""
    assert payload.items[3].code == "LAP-1"


def test_stationery_tool_keeps_commercial_request_and_unit_equivalent(db):
    _client, conversation = _context(db)
    result, is_error = asyncio.run(execute_internal_tool(db, "consultar_catalogo_papeleria", {
        "items": [
            {"description": "Cuaderno cuadriculado", "quantity": 2, "presentation": "docenas"},
            {"description": "Lápiz negro HB", "quantity": 25, "presentation": "unidades"},
        ],
    }, lead_context_from_conversation(conversation)))

    assert not is_error, result
    quote = json.loads(result)
    assert [line["original_text"] for line in quote["lines"]] == [
        "2 docenas · Cuaderno cuadriculado", "25 unidades · Lápiz negro HB",
    ]
    assert [line["requested"]["unit_equivalent"] for line in quote["lines"]] == [24, 25]
    assert [line["selected"]["presentation"] for line in quote["lines"]] == ["DOC", "UNI"]
    assert quote["total"] == "150.0000"


def test_ready_stationery_quote_renders_server_total_without_another_confirmation(db):
    client, conversation = _context(db)
    version = db.scalar(select(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == client.id))

    def add(code, description, presentations):
        item = StationeryCatalogItem(
            client_id=client.id, catalog_version_id=version.id, row_number=20, code=code,
            description=description, description_normalized=description.casefold(), brand="MV",
            presentation=presentations[0][0], price=Decimal(presentations[0][2]), availability_source="S", is_available=True,
        )
        db.add(item); db.flush()
        for position, (label, units, price) in enumerate(presentations):
            db.add(StationeryCatalogPresentation(client_id=client.id, item_id=item.id, label=label, quantity=units, price=Decimal(price), position=position))

    add("LAP-295", "Lápiz escolar", [("DOC", 12, "4.80")])
    add("BOR-201", "Borrador blanco", [("CAJA", 30, "11.00"), ("UNI", 1, "0.40")])
    db.commit()
    result, is_error = asyncio.run(execute_internal_tool(db, "consultar_catalogo_papeleria", {
        "items": [
            {"description": "Lápiz escolar", "code": "LAP-295", "quantity": 2, "presentation": "DOC"},
            {"description": "Borrador blanco", "code": "BOR-201", "quantity": 1, "presentation": "CAJA"},
            {"description": "Borrador blanco", "code": "BOR-201", "quantity": 6, "presentation": "UNI"},
        ],
    }, lead_context_from_conversation(conversation)))

    assert not is_error, result
    quote = json.loads(result)
    assert quote["quote_ready"] is True
    assert [line["subtotal"] for line in quote["lines"]] == ["9.6000", "11.0000", "2.4000"]
    assert quote["total"] == "23.0000"

    calls = []
    _record(calls, "consultar_catalogo_papeleria", {}, result, False)
    response = tool_runner._completed_stationery_quote(Completion("¿Confirmas los productos?", 0, 0, tool_calls=calls))
    assert "TOTAL: S/ 23.00" in response.text
    assert "¿Confirmas" not in response.text
    assert "vendedora autorizada" in response.text


def test_playground_http_renders_server_amounts_with_a_pending_line(db, monkeypatch):
    """Exercise the actual Playground message endpoint, not only the tool."""
    client, conversation = _context(db)
    version = db.scalar(select(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == client.id))
    item = StationeryCatalogItem(
        client_id=client.id, catalog_version_id=version.id, row_number=40,
        code="BOR-201", description="Borrador blanco", description_normalized="borrador blanco",
        brand="MV", presentation="CAJA", price=Decimal("11.00"), availability_source="S", is_available=True,
    )
    db.add(item); db.flush()
    db.add_all([
        StationeryCatalogPresentation(client_id=client.id, item_id=item.id, label="CAJA", quantity=30, price=Decimal("11.00"), position=0),
        StationeryCatalogPresentation(client_id=client.id, item_id=item.id, label="UNI", quantity=1, price=Decimal("0.40"), position=1),
    ])
    db.commit()
    user = db.scalar(select(User).where(User.agency_id == client.agency_id))

    def session_override():
        yield db

    monkeypatch.setattr(conversations_router, "resolve_agent_credentials", lambda *_args: ("https://provider.invalid/v1", "test-key"))
    app.dependency_overrides[get_db] = session_override
    app.dependency_overrides[conversations_router.get_current_user] = lambda: user
    try:
        with TestClient(app) as http:
            response = http.post(
                f"/api/conversations/{conversation.id}/messages",
                json={"content": "BOR-201: 1 CAJA × S/11.00\n1 UNI Producto sin código"},
            )
        assert response.status_code == 200, response.text
        reply = response.json()["messages"][-1]["content"]
        assert "BOR-201 — Borrador blanco: 1 CAJA de 30 × S/ 11.00 = S/ 11.00" in reply
        assert "PENDIENTE DE SELECCIÓN" in reply
        assert "TOTAL PARCIAL: S/ 11.00" in reply
        assert "vendedora autorizada" in reply
    finally:
        app.dependency_overrides.clear()


def test_playground_explicit_catalog_rows_bypass_the_model_and_keep_package_counts(db, monkeypatch):
    """The real Playground completion path must not trust model tool arguments."""
    client, conversation = _context(db)
    version = db.scalar(select(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == client.id))

    def add(code, description, presentations):
        item = StationeryCatalogItem(
            client_id=client.id, catalog_version_id=version.id, row_number=30, code=code,
            description=description, description_normalized=description.casefold(), brand="MV",
            presentation=presentations[0][0], price=Decimal(presentations[0][2]), availability_source="S", is_available=True,
        )
        db.add(item); db.flush()
        for position, (label, units, price) in enumerate(presentations):
            db.add(StationeryCatalogPresentation(client_id=client.id, item_id=item.id, label=label, quantity=units, price=Decimal(price), position=position))

    add("LAP-295", "Lápiz escolar", [("DOC", 12, "4.80")])
    add("BOR-201", "Borrador blanco", [("CAJA", 30, "11.00"), ("UNI", 1, "0.40")])
    db.commit()
    agent = db.get(Agent, conversation.agent_id)

    async def must_not_call_model(*_args, **_kwargs):
        raise AssertionError("the model must not parse or price explicit stationery rows")

    monkeypatch.setattr(tool_runner, "openai_tool_loop", must_not_call_model)
    completion = asyncio.run(tool_runner.run_completion(
        db, agent, "https://provider.invalid/v1", "test-key",
        [{"role": "system", "content": "Base"}, {"role": "user", "content": (
            "LAP-295: 2 DOC × S/4.80\n"
            "BOR-201: 1 CAJA × S/11.00\n"
            "BOR-201: 6 UNI × S/0.40"
        )}],
        tool_context=lead_context_from_conversation(conversation),
    ))

    assert "2 DOC de 12 × S/ 4.80 = S/ 9.60" in completion.text
    assert "1 CAJA de 30 × S/ 11.00 = S/ 11.00" in completion.text
    assert "6 UNI × S/ 0.40 = S/ 2.40" in completion.text
    assert "TOTAL: S/ 23.00" in completion.text
    assert "¿Confirmas" not in completion.text


def test_playground_keeps_unspecified_sku_packages_as_single_v2_catalog_rows(db, monkeypatch):
    """Package sizes embedded in prose must not become separate loose-unit rows."""
    client, conversation = _context(db)
    active_version = db.scalar(select(StationeryCatalogVersion).where(
        StationeryCatalogVersion.client_id == client.id,
        StationeryCatalogVersion.status == "active",
    ))
    active_version.status = "archived"
    db.flush()
    version = StationeryCatalogVersion(
        client_id=client.id, version_number=2, status="active", source_filename="catalog-v2.xlsx",
        source_sha256="b" * 64, source_sheet="Productos", row_count=3,
    )
    db.add(version)
    db.flush()

    def add(code, description, presentation, units, price):
        item = StationeryCatalogItem(
            client_id=client.id, catalog_version_id=version.id, row_number=1, code=code,
            description=description, description_normalized=description.casefold(), brand="ARTESCO",
            presentation=presentation, price=Decimal(price), availability_source="S", is_available=True,
        )
        db.add(item)
        db.flush()
        db.add(StationeryCatalogPresentation(
            client_id=client.id, item_id=item.id, label=presentation, quantity=1,
            physical_quantity=units, price=Decimal(price), position=0,
        ))

    add("LAP-295", "LÁPIZ TREND HB", "DOC", 12, "4.80")
    add("BOR-201", "BORRADOR BLANCO CHICO", "CJT", 30, "11.00")
    add("BOR-320", "BORRADOR FIDGET SPINNER", "CJT", 24, "77.80")
    db.commit()
    agent = db.get(Agent, conversation.agent_id)

    async def must_not_call_model(*_args, **_kwargs):
        raise AssertionError("the model must not parse or price explicit stationery rows")

    monkeypatch.setattr(tool_runner, "openai_tool_loop", must_not_call_model)
    request_text = (
        "3 docenas de lápices TREND HB ARTESCO: S/14.40.\n"
        "1 caja de 30 unidades de borradores blancos chicos ARTESCO: S/11.00.\n"
        "1 caja de 24 unidades de borradores Fidget Spinner ARTESCO: S/77.80."
    )
    assert tool_runner._server_stationery_items(db, lead_context_from_conversation(conversation), request_text) == [
        {"description": "lápices TREND HB", "quantity": 3, "presentation": "docenas", "brand": "ARTESCO"},
        {"description": "borradores blancos chicos", "quantity": 1, "presentation": "caja de 30 unidades", "brand": "ARTESCO"},
        {"description": "borradores Fidget Spinner", "quantity": 1, "presentation": "caja de 24 unidades", "brand": "ARTESCO"},
    ]
    completion = asyncio.run(tool_runner.run_completion(
        db, agent, "https://provider.invalid/v1", "test-key",
        [{"role": "system", "content": "Base"}, {"role": "user", "content": request_text}],
        tool_context=lead_context_from_conversation(conversation),
    ))

    assert "3 DOC de 12 × S/ 4.80 = S/ 14.40" in completion.text
    assert "1 CJT de 30 × S/ 11.00 = S/ 11.00" in completion.text
    assert "1 CJT de 24 × S/ 77.80 = S/ 77.80" in completion.text
    assert "TOTAL: S/ 103.20" in completion.text



def test_stationery_tool_keeps_description_and_quantity_validation_strict(db):
    _client, conversation = _context(db)
    context = lead_context_from_conversation(conversation)

    result, is_error = asyncio.run(execute_internal_tool(db, "consultar_catalogo_papeleria", {
        "items": [{"description": "", "quantity": 1}],
    }, context))
    assert is_error and "description" in result

    result, is_error = asyncio.run(execute_internal_tool(db, "consultar_catalogo_papeleria", {
        "items": [{"description": "Cuaderno"}],
    }, context))
    assert is_error and "quantity" in result


def test_stationery_tool_suggests_real_equivalent_without_substituting_requested_brand(db):
    _client, conversation = _context(db)
    result, is_error = asyncio.run(execute_internal_tool(db, "consultar_catalogo_papeleria", {
        "items": [{"description": "Borrador blanco", "quantity": 1, "brand": "Faber"}],
    }, lead_context_from_conversation(conversation)))

    assert not is_error, result
    line = json.loads(result)["lines"][0]
    assert line["status"] == "needs_selection"
    assert line["selected"] is None
    assert line["candidates"] == [{
        "code": "BOR-1", "description": "Borrador blanco", "brand": "Artesco",
        "available": False, "catalog_version": 1, "match_type": "compatible_alternative",
        "presentations": [{"label": "UNI", "units": 1, "price_per_presentation": "1.5000"}],
    }]


def test_stationery_tool_offers_larger_real_presentation_without_quoting_it(db):
    _client, conversation = _context(db)
    result, is_error = asyncio.run(execute_internal_tool(db, "consultar_catalogo_papeleria", {
        "items": [{"description": "Cuaderno cuadriculado profesional", "quantity": 5}],
    }, lead_context_from_conversation(conversation)))

    assert not is_error, result
    line = json.loads(result)["lines"][0]
    assert line["status"] == "needs_presentation"
    assert line["match_type"] == "pending_selection"
    assert line["subtotal"] is None
    assert line["presentation_suggestion"] == {
        "requested_units": 5,
        "offered_units": 12,
        "presentation": "DOC",
        "presentation_count": 1,
        "units_per_presentation": 12,
        "price_per_presentation": "72.0000",
        "requires_confirmation": True,
    }


def test_stationery_tool_suggests_approximate_catalog_candidate(db):
    _client, conversation = _context(db)
    result, is_error = asyncio.run(execute_internal_tool(db, "consultar_catalogo_papeleria", {
        "items": [{"description": "Cuadernp cuadriculado", "quantity": 1, "brand": "Loro"}],
    }, lead_context_from_conversation(conversation)))

    assert not is_error, result
    line = json.loads(result)["lines"][0]
    assert any(candidate["code"] == "CUA-1" for candidate in line["candidates"])
    assert all(candidate["match_type"] == "compatible_alternative" for candidate in line["candidates"])


def test_stationery_playground_exposes_catalog_tool_not_lead_or_advisor_tools(db, monkeypatch):
    _client, conversation = _context(db)
    agent = db.get(Agent, conversation.agent_id)
    captured = {}

    async def fake_loop(*args, **kwargs):
        captured["names"] = [spec.name for spec in args[4]]
        captured["instructions"] = args[3][0]["content"]
        return Completion("Cotización preliminar", 0, 0)

    monkeypatch.setattr(tool_runner, "openai_tool_loop", fake_loop)
    asyncio.run(tool_runner.run_completion(
        db, agent, "https://provider.invalid/v1", "test-key",
        [{"role": "system", "content": "Base"}, {"role": "user", "content": "Necesito útiles"}],
        tool_context=lead_context_from_conversation(conversation),
    ))
    assert "consultar_catalogo_papeleria" in captured["names"]
    assert "create_or_update_lead" not in captured["names"]
    assert "notify_sales_advisor" not in captured["names"]
    assert "COTIZACIÓN PRELIMINAR" in captured["instructions"]


def _v9_catalog(db):
    client, conversation = _context(db)
    active_version = db.scalar(select(StationeryCatalogVersion).where(
        StationeryCatalogVersion.client_id == client.id,
        StationeryCatalogVersion.status == "active",
    ))
    active_version.status = "archived"
    db.flush()
    version = StationeryCatalogVersion(
        client_id=client.id, version_number=2, status="active", source_filename="catalog-v2.xlsx",
        source_sha256="b" * 64, source_sheet="Productos", row_count=3,
    )
    db.add(version)
    db.flush()

    def add(code, description, presentation, units, price):
        item = StationeryCatalogItem(
            client_id=client.id, catalog_version_id=version.id, row_number=1, code=code,
            description=description, description_normalized=description.casefold(), brand="ARTESCO",
            presentation=presentation, price=Decimal(price), availability_source="S", is_available=True,
        )
        db.add(item)
        db.flush()
        db.add(StationeryCatalogPresentation(
            client_id=client.id, item_id=item.id, label=presentation, quantity=1,
            physical_quantity=units, price=Decimal(price), position=0,
        ))

    add("LAP-295", "LÁPIZ TREND HB", "DOC", 12, "4.80")
    add("BOR-201", "BORRADOR BLANCO CHICO", "CJT", 30, "11.00")
    add("BOR-320", "BORRADOR FIDGET SPINNER", "CJT", 24, "77.80")
    db.commit()
    return client, conversation


def test_v9_trailing_package_size_in_natural_language(db, monkeypatch):
    client, conversation = _v9_catalog(db)
    agent = db.get(Agent, conversation.agent_id)

    async def must_not_call_model(*args, **kwargs):
        raise AssertionError("Explicit commercial quantities must be parsed locally")

    monkeypatch.setattr(tool_runner, "openai_tool_loop", must_not_call_model)
    text = "Cotiza 4 docenas de lápices TREND HB ARTESCO y 1 caja de borradores FIDGET SPINNER ARTESCO de 24 unidades."
    completion = asyncio.run(tool_runner.run_completion(
        db, agent, "https://provider.invalid/v1", "test-key",
        [{"role": "system", "content": "Base"}, {"role": "user", "content": text}],
        tool_context=lead_context_from_conversation(conversation),
    ))
    assert "4 DOC de 12 × S/ 4.80 = S/ 19.20" in completion.text
    assert "1 CJT de 24 × S/ 77.80 = S/ 77.80" in completion.text
    assert "TOTAL: S/ 97.00" in completion.text
    assert "PENDIENTE" not in completion.text


def test_v9_selection_merges_existing_sku_and_persists_edits(db):
    client, conversation = _v9_catalog(db)
    context = lead_context_from_conversation(conversation)

    def call(items, text):
        result, failed = asyncio.run(execute_internal_tool(
            db, "consultar_catalogo_papeleria", {"items": items},
            replace(context, current_user_text=text),
        ))
        assert not failed, result
        quote = json.loads(result)
        db.commit()
        db.expire_all()
        return quote

    def check(quote, total, expected):
        assert Decimal(quote["total"]) == Decimal(total)
        assert not quote["unresolved_line_numbers"]
        assert sorted((line["selected"]["code"], line["selected"]["presentation"], Decimal(line["subtotal"])) for line in quote["lines"]) == sorted(expected)
        draft = db.scalar(select(StationeryConversationDraft).where(
            StationeryConversationDraft.client_id == client.id,
            StationeryConversationDraft.conversation_id == conversation.id,
        ))
        assert sorted((line.selected_code, line.selected_presentation, Decimal(line.subtotal)) for line in draft.lines if line.review_status != "removed") == sorted(expected)

    lap = {"description": "lápices TREND HB", "brand": "ARTESCO"}
    bor = {"description": "borradores FIDGET SPINNER ARTESCO", "code": "BOR-320", "brand": "ARTESCO", "presentation": "caja de 24 unidades", "quantity": 1}
    first = call([
        {**lap, "quantity": 4, "presentation": "docenas"},
        {**bor, "code": None},
    ], "Cotiza 4 docenas de lápices TREND HB ARTESCO y 1 caja de borradores FIDGET SPINNER ARTESCO de 24 unidades.")
    check(first, "97.00", [("LAP-295", "DOC", Decimal("19.20")), ("BOR-320", "CJT", Decimal("77.80"))])
    pending = call([{"description": "lápices", "quantity": 24, "action": "add"}], "Agrega 2 docenas de lápices sin especificar marca ni modelo.")
    assert Decimal(pending["total"]) == Decimal("97.00")
    assert len(pending["unresolved_line_numbers"]) == 1
    selected = call([
        {"description": "lápices", "quantity": 6, "code": "LAP-295", "brand": "TREND", "presentation": "docenas", "action": "select"},
        {**bor, "action": "preserve"},
    ], "Selecciona el producto LAP-295 para las 2 docenas de lápices pendientes y súmalas a las 4 docenas existentes. Conserva la caja de borradores FIDGET.")
    check(selected, "106.60", [("LAP-295", "DOC", Decimal("28.80")), ("BOR-320", "CJT", Decimal("77.80"))])
    modified = call([{**lap, "code": "LAP-295", "quantity": 3, "presentation": "docenas", "action": "modify"}], "Modifica la cantidad de lápices LAP-295 a 3 docenas y conserva la caja de borradores FIDGET.")
    check(modified, "92.20", [("LAP-295", "DOC", Decimal("14.40")), ("BOR-320", "CJT", Decimal("77.80"))])
    removed = call([{**bor, "action": "remove"}], "Elimina el producto BOR-320 de la cotización y conserva las 3 docenas de lápices LAP-295.")
    check(removed, "14.40", [("LAP-295", "DOC", Decimal("14.40"))])
    final = call([{**lap, "code": "LAP-295", "quantity": 5, "presentation": "docenas", "action": "modify"}], "Cambia la cantidad de lápices LAP-295 a 5 docenas.")
    check(final, "24.00", [("LAP-295", "DOC", Decimal("24.00"))])


def test_v9_removed_product_is_not_restored_by_model_history_during_quantity_change(db, monkeypatch):
    """A provider replaying BOR-320 cannot overwrite its durable tombstone."""
    client, conversation = _v9_catalog(db)
    context = lead_context_from_conversation(conversation)

    def call(items, text):
        result, failed = asyncio.run(execute_internal_tool(
            db, "consultar_catalogo_papeleria", {"items": items},
            replace(context, current_user_text=text),
        ))
        assert not failed, result
        db.commit()
        db.expire_all()
        return json.loads(result)

    call([
        {"description": "lápices TREND HB", "code": "LAP-295", "brand": "ARTESCO", "presentation": "docenas", "quantity": 3},
        {"description": "borradores FIDGET SPINNER ARTESCO", "code": "BOR-320", "brand": "ARTESCO", "presentation": "caja de 24 unidades", "quantity": 1},
    ], "Cotiza 3 docenas de lápices LAP-295 y 1 caja de BOR-320.")
    call([
        {"description": "borradores FIDGET SPINNER ARTESCO", "code": "BOR-320", "quantity": 1, "action": "remove"},
    ], "Elimina BOR-320.")

    async def model_replays_removed_product(*args):
        tool_db, tool_context = args[7], args[8]
        # This deliberately resembles a model reconstructing its previous
        # quote: it supplies a historical BOR-320 together with the LAP-295
        # change, and even gives BOR the current product's loose description.
        # The real persistent draft must reject that stale row.
        result, failed = await execute_internal_tool(tool_db, "consultar_catalogo_papeleria", {
            "items": [
                {"description": "lápices TREND HB", "code": "LAP-295", "quantity": 5, "presentation": "docenas", "action": "modify"},
                {"description": "lápices", "code": "BOR-320", "quantity": 1, "presentation": "caja de 24 unidades", "action": "add"},
            ],
        }, tool_context)
        calls = []
        _record(calls, "consultar_catalogo_papeleria", {}, result, failed)
        return Completion("actualizado", 0, 0, tool_calls=calls)

    monkeypatch.setattr(tool_runner, "openai_tool_loop", model_replays_removed_product)
    agent = db.get(Agent, conversation.agent_id)
    completion = asyncio.run(tool_runner.run_completion(
        db, agent, "https://provider.invalid/v1", "test-key",
        [
            {"role": "system", "content": "Base"},
            {"role": "assistant", "content": "COTIZACIÓN PRELIMINAR: BOR-320 y LAP-295"},
            {"role": "user", "content": "Cambia LAP-295 a 5 docenas."},
        ],
        tool_context=context,
    ))
    assert "LAP-295" in completion.text
    assert "BOR-320" not in completion.text
    db.commit()
    db.expire_all()
    draft = db.scalar(select(StationeryConversationDraft).where(
        StationeryConversationDraft.client_id == client.id,
        StationeryConversationDraft.conversation_id == conversation.id,
    ))
    assert [(line.selected_code, line.review_status, Decimal(line.subtotal)) for line in draft.lines] == [
        ("LAP-295", "matched", Decimal("24.0000")),
        ("BOR-320", "removed", Decimal("0")),
    ]

    restored = call([
        {"description": "borradores FIDGET SPINNER ARTESCO", "code": "BOR-320", "quantity": 1, "presentation": "caja de 24 unidades", "action": "add"},
    ], "Agrega nuevamente BOR-320 a la cotización.")
    assert Decimal(restored["total"]) == Decimal("101.8000")
    assert {line["selected"]["code"] for line in restored["lines"]} == {"LAP-295", "BOR-320"}
