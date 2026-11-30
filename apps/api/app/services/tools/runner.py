"""Single entry point for generating an agent reply, with or without tools.

Drop-in replacement for chat_completion at the chat call sites: same error
semantics (HTTPException 502 on provider failure), same Completion result —
plus tool_calls metadata when tools ran.
"""

import json
import re
from dataclasses import replace

import httpx
from decimal import Decimal, InvalidOperation
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...models import Agent, AgentTool, Client, Lead, LeadConversation, Message
from ...models_stationery import StationeryCatalogItem, StationeryCatalogVersion
from ...models_stationery_access import StationeryClientAdmin
from ...models_stationery_conversation_drafts import StationeryConversationDraft
from ..stationery_catalog import normalize_search_text
from ..ai import Completion, chat_completion
from ..leads import LeadContext, trusted_whatsapp_phone
from ..lead_handoffs import handoff_available
from ..calendar import calendar_connected
from ..restaurant import is_restaurant_client
from .internal import (
    CALENDAR_AVAILABILITY_TOOL_SCHEMA,
    CALENDAR_CANCEL_TOOL_SCHEMA,
    CALENDAR_CREATE_TOOL_SCHEMA,
    CALENDAR_RESCHEDULE_TOOL_SCHEMA,
    CALENDAR_RULES,
    LEAD_CAPTURE_RULES,
    LEAD_TOOL_SCHEMA,
    RESTAURANT_ADD_ITEM_TOOL_SCHEMA,
    RESTAURANT_CONFIRM_TOOL_SCHEMA,
    RESTAURANT_DETAILS_TOOL_SCHEMA,
    RESTAURANT_MENU_TOOL_SCHEMA,
    RESTAURANT_ORDER_RULES,
    RESTAURANT_PAYMENT_TOOL_SCHEMA,
    RESTAURANT_REMOVE_ITEM_TOOL_SCHEMA,
    SALES_ADVISOR_RULES,
    SALES_ADVISOR_TOOL_SCHEMA,
    TRUSTED_WHATSAPP_LEAD_RULE,
    RESTAURANT_ORDER_TOOL_SCHEMA,
    RESTAURANT_PAYMENT_REPORT_TOOL_SCHEMA,
    STATIONERY_CATALOG_RULES,
    STATIONERY_CATALOG_TOOL_SCHEMA,
    pending_restaurant_payment_message,
)
from .loop import _record, anthropic_tool_loop, openai_tool_loop
from .internal import execute_internal_tool
from .specs import ToolSpec, build_tool_specs

# Injected whenever the agent has tools: a failing tool must never be papered
# over with the model's own knowledge.
TOOL_FAILURE_RULE = (
    "Tool usage rules: when the user's request depends on a tool and the tool call fails or returns an error, "
    "do not answer from memory and do not invent data. Tell the user that the information or action is not "
    "available right now and that they can try again later."
)


def _with_tool_rules(messages: list[dict]) -> list[dict]:
    amended = list(messages)
    for index, message in enumerate(amended):
        if message["role"] == "system":
            amended[index] = {**message, "content": f"{message['content']}\n\n{TOOL_FAILURE_RULE}"}
            return amended
    return [{"role": "system", "content": TOOL_FAILURE_RULE}, *amended]


def _with_lead_rules(messages: list[dict], rules: str) -> list[dict]:
    amended = list(messages)
    for index, message in enumerate(amended):
        if message["role"] == "system":
            amended[index] = {**message, "content": f"{message['content']}\n\n{rules}"}
            return amended
    return [{"role": "system", "content": rules}, *amended]


def _enforce_restaurant_payment_continuation(
    db: Session,
    agent: Agent,
    context: LeadContext | None,
    completion: Completion,
) -> Completion:
    """Keep a pending restaurant order in the payment flow.

    The model is still responsible for the natural wording, but a provider
    response must not be allowed to close the conversation or claim pickup
    readiness after the order tool has returned ``pending_payment``.  This is
    shared by Playground and WhatsApp because both call ``run_completion``.
    """

    if context is None or (agent.client.industry or "").strip().casefold() != "restaurante":
        return completion
    create_succeeded = any(
        call.get("name") == "create_restaurant_order"
        and not call.get("is_error")
        and '"status":"pending_payment"' in call.get("result_preview", "")
        for call in completion.tool_calls or []
    )
    report_pending = any(
        call.get("name") == "report_restaurant_payment"
        and not call.get("is_error")
        and '"payment_review_status":"review"' in call.get("result_preview", "")
        for call in completion.tool_calls or []
    )
    mandatory = pending_restaurant_payment_message(db, context, verification_failed=report_pending)
    if mandatory is None:
        return completion

    lowered = completion.text.casefold()
    closing_or_ready = any(
        phrase in lowered
        for phrase in (
            "puedes recoger",
            "puede recoger",
            "te esperamos",
            "listo para recoger",
            "pedido está listo",
            "pedido esta listo",
            "hasta luego",
            "hasta pronto",
            "que tengas",
            "buen provecho",
            "gracias por tu pedido",
            "desped",
        )
    )
    contains_payment_details = "pendiente de pago" in lowered and "número para pagos" in lowered
    if create_succeeded or report_pending or closing_or_ready:
        text = mandatory
    elif not contains_payment_details:
        text = f"{completion.text.rstrip()}\n\n{mandatory}"
    else:
        text = completion.text
    return Completion(text, completion.input_tokens, completion.output_tokens, tool_calls=completion.tool_calls)


def _stationery_money(value: object) -> str | None:
    try:
        return f"{Decimal(str(value)).quantize(Decimal('0.01')):.2f}"
    except (InvalidOperation, TypeError, ValueError):
        return None


def _completed_stationery_quote(completion: Completion) -> Completion:
    """Render server-calculated stationery amounts, including partial quotes.

    The catalog tool is the pricing authority.  Resolved lines and the total
    must be rendered even when other lines await a product/presentation
    selection.  Pending lines never receive an invented amount.
    """

    quote = next(
        (call.get("stationery_quote") for call in reversed(completion.tool_calls or []) if call.get("stationery_quote")),
        None,
    )
    if not isinstance(quote, dict) or not isinstance(quote.get("lines"), list):
        return completion
    total = _stationery_money(quote.get("total"))
    if total is None:
        return completion

    rows = ["COTIZACIÓN PRELIMINAR", ""]
    has_pending = False
    for line in quote["lines"]:
        if not isinstance(line, dict):
            return completion
        if not line.get("included_in_total"):
            has_pending = True
            requested = line.get("requested")
            original = line.get("original_text")
            status = line.get("status")
            label = original if isinstance(original, str) and original else None
            if label is None and isinstance(requested, dict):
                label = requested.get("description")
            if not isinstance(label, str) or not label:
                return completion
            rows.append(f"- PENDIENTE DE SELECCIÓN — {label}" + (f" ({status})" if isinstance(status, str) else ""))
            continue
        selected = line.get("selected")
        subtotal = _stationery_money(line.get("subtotal"))
        if not isinstance(selected, dict) or subtotal is None:
            return completion
        code = selected.get("code")
        description = selected.get("description")
        breakdown = selected.get("presentation_breakdown")
        if not isinstance(code, str) or not isinstance(description, str) or not isinstance(breakdown, list) or not breakdown:
            return completion
        presentations: list[str] = []
        for part in breakdown:
            if not isinstance(part, dict):
                return completion
            count, label, units, price = part.get("commercial_quantity"), part.get("presentation"), part.get("units_per_presentation"), _stationery_money(part.get("price_per_presentation"))
            if not isinstance(count, int) or count < 1 or not isinstance(label, str) or not isinstance(units, int) or units < 1 or price is None:
                return completion
            unit_note = f" de {units}" if units > 1 else ""
            presentations.append(f"{count} {label}{unit_note} × S/ {price}")
        rows.append(f"- {code} — {description}: {' + '.join(presentations)} = S/ {subtotal}")
    for rejection in quote.get("rejected_requests", []):
        if isinstance(rejection, str) and rejection:
            rows.append(f"- NO INCORPORADO — {rejection}")
    total_label = "TOTAL PARCIAL" if has_pending else "TOTAL"
    rows.extend([
        "",
        f"{total_label}: S/ {total}",
        *( ["Hay líneas pendientes de selección; sus importes no se han incluido."] if has_pending else [] ),
        "Sujeta a verificación de disponibilidad. La aprobación final de la vendedora autorizada sigue siendo obligatoria antes de generar el PDF.",
    ])
    return Completion("\n".join(rows), completion.input_tokens, completion.output_tokens, tool_calls=completion.tool_calls)


_STATIONERY_CODE = r"[A-ZÁÉÍÓÚÑ]{2,16}-\d{1,12}"
_STATIONERY_PRESENTATION = r"DOC(?:ENA(?:S)?)?|CAJA(?:S)?|PAQ(?:UETE(?:S)?)?|UNI(?:DAD(?:ES)?)?"
_STATIONERY_LINE = re.compile(
    rf"^\s*(?:(?P<before>{_STATIONERY_CODE})\s*[:—–-]?\s*)?"
    rf"(?P<quantity>\d+)\s*(?P<presentation>{_STATIONERY_PRESENTATION})\b"
    r"(?P<presentation_size>\s+de\s+(?P<presentation_units>\d+)\s+unidades?)?"
    rf"(?:\s*(?P<after>{_STATIONERY_CODE}))?(?:\s*(?:×|x)\s*(?:S/\s*)?[\d.,]+)?"
    r"(?:\s*[-—–:]\s*|\s+de\s+)?(?P<description>.*)$",
    re.IGNORECASE,
)


def _server_stationery_items(db: Session, context: LeadContext, text: str) -> list[dict] | None:
    """Parse explicit list rows without trusting the model's tool arguments.

    A commercial presentation is a count of packages, not a physical-unit
    conversion.  Codes are resolved again from the active tenant snapshot so
    client text cannot select a product or a price from another company.
    """
    version = db.scalar(select(StationeryCatalogVersion).where(
        StationeryCatalogVersion.client_id == context.client_id,
        StationeryCatalogVersion.status == "active",
    ).order_by(StationeryCatalogVersion.version_number.desc()).limit(1))
    if version is None:
        return None
    catalog = {
        item.code.casefold(): item.description
        for item in db.scalars(select(StationeryCatalogItem).where(
            StationeryCatalogItem.client_id == context.client_id,
            StationeryCatalogItem.catalog_version_id == version.id,
        ))
    }
    items: list[dict] = []
    # Lists arrive as prose too.  Split only on a new explicit commercial
    # quantity, never on arbitrary words, so each catalog lookup remains
    # traceable to one customer line.
    rows: list[str] = []
    # ``30 unidades`` in ``1 caja de 30 unidades`` is the size of the
    # first package, not a second commercial row.  A new row therefore
    # cannot start immediately after ``de ``.
    marker = rf"(?<!de )(?=\b\d+\s+(?:{_STATIONERY_PRESENTATION}|cajitas?|sueltos?)\b)"
    for raw in re.split(r"[\n;]+", text):
        # An explicit catalog code binds the commercial quantity to this row.
        # Splitting its ``1 CAJA``/``6 UNIDADES`` fragment would discard that
        # code and turn an otherwise verifiable row into a description-only
        # lookup.  The prose splitter remains for uncoded multi-item input.
        if re.search(_STATIONERY_CODE, raw, re.I):
            rows.append(raw.strip(" .,-"))
        else:
            rows.extend(piece.strip(" .,-") for piece in re.split(marker, raw, flags=re.I) if piece.strip(" .,-"))
    brands = [value for value in db.scalars(select(StationeryCatalogItem.brand).where(
        StationeryCatalogItem.client_id == context.client_id,
        StationeryCatalogItem.catalog_version_id == version.id,
    ).distinct()).all() if value]
    for raw in rows:
        # The prefix trimming is only for prose that preceded an uncoded
        # commercial list.  On a coded row it would remove the very catalog
        # identifier needed to keep the presentation bound to its item.
        if not re.search(_STATIONERY_CODE, raw, re.I):
            raw = re.sub(
                rf"^.*?(?=\b\d+\s+(?:{_STATIONERY_PRESENTATION}|cajitas?|sueltos?)\b)",
                "", raw, count=1,
                flags=re.I,
            )
        raw = re.sub(r"\bcajitas?\b", "CAJA", raw, flags=re.I)
        raw = re.sub(r"\bsueltos?\b", "UNIDADES", raw, flags=re.I)
        match = _STATIONERY_LINE.match(raw.strip())
        if not match:
            continue
        code = (match.group("before") or match.group("after") or "").upper()
        # A coded line resolves its description exclusively from the active
        # catalog.  This deliberately ignores a model/user paraphrase.
        description = catalog.get(code.casefold()) if code else match.group("description").strip()
        # A trailing amount is customer context, never catalog input.  Remove
        # it before the description lookup so it cannot make an otherwise
        # exact V2 product look like a different item.
        if not code:
            description = re.sub(r"\s*[:×x-]?\s*S/\s*[\d.,]+\s*\.?\s*$", "", description, flags=re.I)
        if not description:
            continue
        brand = next((value for value in brands if normalize_search_text(value) in normalize_search_text(description)), None)
        if brand:
            description = re.sub(re.escape(brand), "", description, flags=re.I).strip(" ,.-")
        presentation = match.group("presentation")
        presentation_units = match.group("presentation_units")

        # Normalize trailing package size in uncoded requests.
        if not code:
            description = re.sub(
                r"\s+y\s*$", "", description, flags=re.I
            ).strip(" ,.-")
            if not presentation_units and normalize_search_text(
                presentation
            ) in {"caja", "cajita", "paquete", "paquetito"}:
                size = re.search(
                    r"\s+de\s+(\d+)\s+unidades?\s*$",
                    description, flags=re.I,
                )
                if size:
                    presentation_units = size.group(1)
                    description = description[:size.start()].strip()
        if presentation_units:
            presentation = f"{presentation} de {presentation_units} unidades"
        items.append({
            "description": description,
            "quantity": int(match.group("quantity")),
            "presentation": presentation,
            **({"brand": brand} if brand else {}),
            **({"code": code} if code else {}),
        })
    return items or None


async def _server_stationery_completion(
    db: Session, context: LeadContext, text: str,
) -> Completion | None:
    # Directed edits must reach the agent instead of the list parser.
    normalized = normalize_search_text(text)
    if re.search(
        r"\b(cambia|cambiar|modifica|modificar|modifique|"
        r"actualiza|actualizar|elimina|eliminar|quita|quitar|"
        r"retira|retirar|conserva|conservar|manten|mantener|"
        r"reemplaza|reemplazar|corrige|corregir|"
        r"aumenta|aumentar|reduce|reducir)\b",
        normalized,
    ):
        return None

    items = _server_stationery_items(db, context, text)
    if not items:
        return None
    result, is_error = await execute_internal_tool(
        db, "consultar_catalogo_papeleria", {"items": items}, context,
    )
    calls: list[dict] = []
    _record(calls, "consultar_catalogo_papeleria", {"items": items}, result, is_error)
    if is_error:
        return Completion("No pude validar esa lista contra el catálogo activo.", 0, 0, tool_calls=calls)
    # Do not let a model rewrite the server result or ask to reconfirm a
    # resolved product/presentation.  The renderer uses only tool metadata.
    return _completed_stationery_quote(Completion("", 0, 0, tool_calls=calls))


async def stationery_whatsapp_quote(db: Session, context: LeadContext, text: str) -> Completion | None:
    """Run the V10 catalog engine for an authenticated WhatsApp turn.

    This deliberately bypasses a provider when the turn is an explicit
    commercial row.  It keeps the quantity, price and tenant checks identical
    to Playground while making the inbound channel independent of model
    credentials for a deterministic quote.
    """
    return await _server_stationery_completion(db, context, text)


def stationery_whatsapp_draft_quote(db: Session, context: LeadContext) -> Completion | None:
    """Render the already server-validated V10 draft for ``LISTO``.

    Never reconstruct prices from message history.  The durable draft is
    scoped by both tenant and conversation and is the sole source here.
    """
    draft = db.scalar(select(StationeryConversationDraft).where(
        StationeryConversationDraft.client_id == context.client_id,
        StationeryConversationDraft.conversation_id == context.conversation_id,
    ))
    if draft is None or not draft.lines:
        return None
    lines = []
    for line in draft.lines:
        included = bool(line.included_in_total)
        row = {
            "included_in_total": included,
            "original_text": line.requested_description,
            "status": line.review_status,
        }
        if included:
            if not line.selected_code or not line.selected_presentation or line.price_per_presentation is None:
                return None
            row.update({
                "selected": {
                    "code": line.selected_code,
                    "description": line.requested_description,
                    "presentation_breakdown": [{
                        "commercial_quantity": line.commercial_quantity,
                        "presentation": line.selected_presentation,
                        "units_per_presentation": line.presentation_units or 1,
                        "price_per_presentation": str(line.price_per_presentation),
                    }],
                },
                "subtotal": str(line.subtotal),
            })
        lines.append(row)
    quote = {
        "lines": lines,
        "total": str(draft.total),
        "quote_ready": all(line.included_in_total for line in draft.lines),
    }
    return _completed_stationery_quote(Completion("", 0, 0, tool_calls=[{"stationery_quote": quote}]))


def _sales_qualification_rules(db: Session, agent: Agent, context: LeadContext) -> str:
    """Guide WhatsApp sales agents to qualify progressively before handoff."""
    if context.channel not in ("whatsapp", "whatsapp_cloud"):
        return ""

    lead = db.scalar(
        select(Lead)
        .join(LeadConversation)
        .where(LeadConversation.conversation_id == context.conversation_id)
    )
    known: list[str] = []
    missing: list[str] = []
    fields = (
        ("name", "nombre"),
        ("interest", "interés"),
        ("budget", "presupuesto"),
        ("preferred_contact_time", "horario preferido de contacto"),
    )
    for attr, label in fields:
        value = getattr(lead, attr, None) if lead else None
        (known if value else missing).append(label)

    assistant_count = db.scalar(
        select(func.count(Message.id)).where(
            Message.conversation_id == context.conversation_id,
            Message.role == "assistant",
        )
    ) or 0

    intro = (
        f"Esta es la primera respuesta del agente en esta conversación. Preséntate brevemente como {agent.name}, "
        f"asesora virtual de {agent.client.name}, antes de continuar. "
        if assistant_count == 0
        else ""
    )
    known_text = ", ".join(known) if known else "ninguno"
    missing_text = ", ".join(missing) if missing else "ninguno"

    return (
        "Flujo comercial por WhatsApp: responde primero la pregunta actual del prospecto y luego continúa "
        "la conversación para completar la calificación, sin convertir la respuesta en un formulario. "
        f"{intro}"
        f"Datos ya registrados: {known_text}. Datos aún faltantes: {missing_text}. "
        "Haz como máximo una pregunta de calificación por turno, priorizando en este orden: nombre, interés, "
        "presupuesto y horario preferido de contacto. No insertes preguntas adicionales de calificación, como plazo de compra, "
        "antes de completar ese orden salvo que las instrucciones del negocio lo exijan expresamente. "
        "No vuelvas a preguntar datos ya registrados. Si una respuesta parece claramente absurda, imposible, contradictoria "
        "o una broma (por ejemplo un presupuesto simbólico para un inmueble o un plazo de cientos de años), no la trates como "
        "dato comercial válido ni la guardes: haz una sola pregunta breve para confirmar o corregir ese dato. "
        "El número de WhatsApp ya es una identidad válida del contacto: no pidas su teléfono solo para crear el lead. "
        "Cuando el prospecto aporte un dato nuevo, llama create_or_update_lead en ese mismo turno con evidencia literal. "
        "El lead debe existir desde el contacto por WhatsApp; aceptar hablar con un asesor NO es requisito para ser lead. "
        "No ofrezcas ni notifiques al asesor antes de intentar completar nombre, interés, presupuesto y horario de contacto, "
        "salvo que el prospecto pida explícitamente hablar con un asesor. Si el prospecto rechaza proporcionar un dato, "
        "no insistas repetidamente: continúa ayudando y registra los datos que sí entregue. "
        "Cuando ya exista información suficiente y corresponda el handoff, pide una confirmación clara antes de notificar al asesor."
    )


async def run_completion(
    db: Session,
    agent: Agent,
    base_url: str,
    api_key: str,
    messages: list[dict],
    *,
    tool_context: LeadContext | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> Completion:
    model = agent.model.strip()
    rows = db.scalars(select(AgentTool).where(AgentTool.agent_id == agent.id, AgentTool.enabled.is_(True))).all()
    specs = build_tool_specs(list(rows))
    if tool_context is not None:
        # The client comes only from the authenticated conversation context.
        # A stationery client is an explicit tenant assignment, never a name
        # or a model-supplied identifier.
        client = db.scalar(select(Client).where(
            Client.id == tool_context.client_id,
            Client.agency_id == tool_context.agency_id,
        ))
        stationery_mode = client is not None and db.scalar(
            select(StationeryClientAdmin.client_id).where(
                StationeryClientAdmin.client_id == tool_context.client_id,
            )
        ) is not None
        if stationery_mode:
            # Playground reaches this shared completion entry point.  Resolve
            # explicit commercial rows here, before a provider can convert a
            # package count (for example 2 DOC) into a different count.
            user_text = next(
                (str(message.get("content", "")) for message in reversed(messages)
                 if message.get("role") == "user"),
                "",
            )
            # All internal stationery calls made by the provider loop receive
            # the literal current turn.  This lets the backend enforce
            # CONSERVAR/SELECCIONAR/etc. instead of trusting transformed tool
            # arguments such as "24 docenas".
            tool_context = replace(tool_context, current_user_text=user_text)
            server_quote = await _server_stationery_completion(db, tool_context, user_text)
            if server_quote is not None:
                return server_quote
            specs.insert(
                0,
                ToolSpec(
                    name="consultar_catalogo_papeleria",
                    description=(
                        "Build a read-only PRELIMINARY stationery quote from this conversation's active tenant catalog. "
                        "Use it for every school-supply list before giving prices or availability. It never creates "
                        "a lead, order, final quote, PDF, or message delivery."
                    ),
                    input_schema=STATIONERY_CATALOG_TOOL_SCHEMA,
                    internal_name="consultar_catalogo_papeleria",
                ),
            )
            messages = _with_lead_rules(messages, STATIONERY_CATALOG_RULES)
        else:
            has_trusted_whatsapp_phone = trusted_whatsapp_phone(db, tool_context) is not None
            identity_description = (
                "The server already has the validated WhatsApp sender phone, so an explicit user-provided identity "
                "is not required for a new lead. Do not include the channel phone in arguments or evidence and do not "
                "ask for the same number merely to create the lead."
                if has_trusted_whatsapp_phone else
                "A new lead requires an explicitly provided name, phone, or email; do not call this tool for an "
                "anonymous interest-only first turn."
            )
            specs.insert(
                0,
                ToolSpec(
                    name="create_or_update_lead",
                    description=(
                        "Create or update the current prospect's lead record using only information explicitly stated "
                        "in user messages. Assistant recommendations or statements are not prospect data. Make one "
                        "consolidated call per user turn. Include one exact user quote or a list of exact user quotes in "
                        "evidence for every supplied data field. Multiple quotes may consolidate facts from several user "
                        f"turns. {identity_description} Interest, budget, or notes may be sent without "
                        "repeating identity when a lead is already linked. Call it again when the prospect provides new "
                        "or corrected information."
                    ),
                    input_schema=LEAD_TOOL_SCHEMA,
                    internal_name="create_or_update_lead",
                ),
            )
            restaurant_mode = is_restaurant_client(client)
            if restaurant_mode:
                specs = [spec for spec in specs if spec.name != "create_or_update_lead"]
            restaurant_specs = [
                ToolSpec(
                    name="consultar_menu",
                    description="Read the restaurant's active structured menu and server-side prices.",
                    input_schema=RESTAURANT_MENU_TOOL_SCHEMA,
                    internal_name="consultar_menu",
                ),
                ToolSpec(
                    name="agregar_item_pedido",
                    description="Add an explicitly requested menu item and quantity to the current order; totals are calculated by the server.",
                    input_schema=RESTAURANT_ADD_ITEM_TOOL_SCHEMA,
                    internal_name="agregar_item_pedido",
                ),
                ToolSpec(
                    name="quitar_item_pedido",
                    description="Remove or reduce an explicitly requested item from the current editable order.",
                    input_schema=RESTAURANT_REMOVE_ITEM_TOOL_SCHEMA,
                    internal_name="quitar_item_pedido",
                ),
                ToolSpec(
                    name="configurar_entrega_pedido",
                    description="Save explicit customer name, delivery/table/pickup mode, table identifier, or delivery address for the current order.",
                    input_schema=RESTAURANT_DETAILS_TOOL_SCHEMA,
                    internal_name="configurar_entrega_pedido",
                ),
                ToolSpec(
                    name="ver_pedido",
                    description="Return the current order with server-calculated prices and total.",
                    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                    internal_name="ver_pedido",
                ),
                ToolSpec(
                    name="confirmar_pedido",
                    description="Confirm the complete order only after the customer explicitly accepts the itemized order and total.",
                    input_schema=RESTAURANT_CONFIRM_TOOL_SCHEMA,
                    internal_name="confirmar_pedido",
                ),
                ToolSpec(
                    name="registrar_pago_reportado",
                    description="Record that the customer says they paid. This never confirms payment; human verification is still required.",
                    input_schema=RESTAURANT_PAYMENT_TOOL_SCHEMA,
                    internal_name="registrar_pago_reportado",
                ),
            ]
            if restaurant_mode:
                specs[0:0] = restaurant_specs
            calendar_is_connected = bool(client and calendar_connected(client)) and not restaurant_mode
            calendar_specs = [
                ToolSpec(
                    name="consultar_disponibilidad",
                    description="Consult the client's real Google Calendar and return only appointment slots that are currently available.",
                    input_schema=CALENDAR_AVAILABILITY_TOOL_SCHEMA,
                    internal_name="consultar_disponibilidad",
                ),
                ToolSpec(
                    name="crear_cita",
                    description="Create a Google Calendar appointment only after the prospect explicitly confirms one exact offered time.",
                    input_schema=CALENDAR_CREATE_TOOL_SCHEMA,
                    internal_name="crear_cita",
                ),
                ToolSpec(
                    name="reprogramar_cita",
                    description="Move the current conversation's confirmed Google Calendar appointment after explicit confirmation of the new time.",
                    input_schema=CALENDAR_RESCHEDULE_TOOL_SCHEMA,
                    internal_name="reprogramar_cita",
                ),
                ToolSpec(
                    name="cancelar_cita",
                    description="Cancel the current conversation's confirmed appointment only when the prospect explicitly asks to cancel it.",
                    input_schema=CALENDAR_CANCEL_TOOL_SCHEMA,
                    internal_name="cancelar_cita",
                ),
            ]
            if calendar_is_connected:
                specs[1:1] = calendar_specs
            if not restaurant_mode and handoff_available(db, tool_context):
                specs.insert(
                    1,
                    ToolSpec(
                        name="notify_sales_advisor",
                        description=(
                            "Notify this client's configured sales advisor after explicit acceptance, or after an "
                            "unequivocal contact time/day/method response to the immediately preceding advisor-contact "
                            "coordination question. Supply only the exact literal prospect quote."
                        ),
                        input_schema=SALES_ADVISOR_TOOL_SCHEMA,
                        internal_name="notify_sales_advisor",
                    ),
                )
            if restaurant_mode:
                specs.insert(
                    0,
                    ToolSpec(
                        name="create_restaurant_order",
                        description=(
                            "Create the confirmed order for the current restaurant conversation. "
                            "Call only after the customer explicitly confirms all items and the product subtotal. "
                            "The server validates the structured menu; delivery is coordinated externally and is never added to the restaurant order total."
                        ),
                        input_schema=RESTAURANT_ORDER_TOOL_SCHEMA,
                        internal_name="create_restaurant_order",
                    ),
                )
                specs.insert(
                    1,
                    ToolSpec(
                        name="report_restaurant_payment",
                        description=(
                            "Record the operation and amount explicitly reported by the customer for the current pending order. "
                            "This never confirms payment; it sends the voucher and payment data to manual administrator review."
                        ),
                        input_schema=RESTAURANT_PAYMENT_REPORT_TOOL_SCHEMA,
                        internal_name="report_restaurant_payment",
                    ),
                )
            lead_rules = LEAD_CAPTURE_RULES
            if has_trusted_whatsapp_phone:
                lead_rules = f"{lead_rules} {TRUSTED_WHATSAPP_LEAD_RULE}"
            if handoff_available(db, tool_context):
                lead_rules = f"{lead_rules} {SALES_ADVISOR_RULES}"
            if restaurant_mode:
                lead_rules = f"{lead_rules} {RESTAURANT_ORDER_RULES}"
            if not restaurant_mode:
                if calendar_is_connected:
                    lead_rules = f"{lead_rules} {CALENDAR_RULES}"
                qualification_rules = _sales_qualification_rules(db, agent, tool_context)
                if qualification_rules:
                    lead_rules = f"{lead_rules} {qualification_rules}"
            messages = _with_lead_rules(messages, lead_rules)
    if not specs:
        return await chat_completion(agent.provider, base_url, api_key, model, messages, temperature=temperature, max_tokens=max_tokens)
    messages = _with_tool_rules(messages)
    try:
        if agent.provider == "anthropic":
            completion = await anthropic_tool_loop(
                base_url, api_key, model, messages, specs, temperature, max_tokens, db, tool_context
            )
        else:
            completion = await openai_tool_loop(
                base_url, api_key, model, messages, specs, temperature, max_tokens, db, tool_context
            )
        completion = _completed_stationery_quote(completion)
        return _enforce_restaurant_payment_continuation(db, agent, tool_context, completion)
    except HTTPException:
        raise
    except (httpx.HTTPError, KeyError, ValueError, IndexError) as exc:
        raise HTTPException(
            status_code=502,
            detail="Could not get a valid response from the AI provider. Check the API key and the model.",
        ) from exc
