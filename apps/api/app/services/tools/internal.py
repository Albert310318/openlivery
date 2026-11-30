import json
import hashlib
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...models import Client, Lead, LeadConversation, Message, now_utc
from ...models_orders import PaymentNotification, RestaurantOrder
from ...models_restaurant import RestaurantPaymentMethod
from ...models_stationery import StationeryCatalogVersion
from ...models_stationery_conversation_drafts import StationeryConversationDraft, StationeryConversationDraftLine
from ...models_stationery_access import StationeryClientAdmin
from ...schemas_leads import LeadCaptureInput, LeadToolInput
from ..leads import (
    LeadCaptureError,
    LeadContext,
    LeadIdentityRequired,
    create_or_update_lead,
    trusted_whatsapp_phone,
    validate_lead_context,
)
from ..lead_handoffs import LeadHandoffError, notify_sales_advisor
from ..restaurant_orders import create_order, resolve_whatsapp_items
from ..calendar import CalendarError, availability, cancel_appointment, create_appointment, reschedule_appointment
from ..leads import budget_needs_clarification, notes_need_clarification
from ..stationery_catalog import DatabaseStationeryCatalogProvider, normalize_search_text
from ..stationery_quotation import StationeryQuotationEngine
from ..stationery_vision import ExtractedStationeryLine, Legibility, StationeryListExtraction


LEAD_CAPTURE_RULES = (
    "Lead capture rules: persisted lead data must come exclusively from facts explicitly stated by the prospect "
    "in user messages. Never use the assistant's recommendations, business knowledge, questions, inferences, or "
    "own statements as lead data. Make one consolidated create_or_update_lead call per user turn whenever possible. "
    "For every supplied data field, include in evidence one exact user quote or a list of exact user quotes that "
    "together support the full value. "
    "For interest and notes, use the supporting user quote verbatim as the field value; do not summarize, paraphrase, change grammatical person, or convert \"estoy/mi\" into \"está/su\". "
    "Only supply a lead field when the current user turn explicitly provides or corrects that field; omit previously known fields that the current turn does not change. A budget or request to be contacted is not interest. "
    "Keep notes literal or very close to the prospect's wording; never add labels "
    "or interpretations such as 'the prospect requests' or 'customer interested in'. Never invent or "
    "infer a name, phone, email, interest, budget, preferred contact time, or notes. Call create_or_update_lead "
    "again whenever the prospect provides new or corrected information. "
    "A new lead requires at least one explicitly provided identity field: name, phone, or email. Do not call "
    "create_or_update_lead for an anonymous prospect who provides only interest, budget, preferred contact time, "
    "or notes. Those fields may be sent without repeating identity only when a lead is already linked to the "
    "conversation. If the tool returns skipped=true, do not mention lead capture or storage; continue answering "
    "the prospect's original request normally. "
    "Never claim that data was registered, saved, or noted unless create_or_update_lead returned ok=true. If the "
    "tool returns an error, do not claim persistence. "
    "Never ask for, accept, expose, or provide internal agency, client, agent, conversation, or lead IDs."
)

TRUSTED_WHATSAPP_LEAD_RULE = (
    "This is a validated WhatsApp conversation and the server has the sender's trusted WhatsApp phone. "
    "It can satisfy identity when creating a new lead, so call create_or_update_lead for explicit interest, "
    "budget, preferred contact time, or notes even when the prospect did not state a name, phone, or email. "
    "Do not put that channel phone in the tool arguments or evidence, and do not ask the prospect to provide "
    "the same WhatsApp/phone number merely to create the lead. Ask for another contact number only when the "
    "prospect explicitly wants to provide one or business logic genuinely requires it."
)


LEAD_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "Name exactly as explicitly provided by the prospect."},
        "phone": {"type": "string", "description": "Phone explicitly provided by the prospect."},
        "email": {"type": "string", "description": "Email explicitly provided by the prospect."},
        "interest": {"type": "string", "description": "Interest or need explicitly stated by the prospect."},
        "budget": {"type": "string", "description": "Budget exactly as stated, preserving range and currency."},
        "preferred_contact_time": {
            "type": "string",
            "description": "Preferred contact time exactly as stated by the prospect.",
        },
        "notes": {"type": "string", "description": "Relevant factual notes explicitly provided by the prospect."},
        "status": {"type": "string", "enum": ["new", "qualified", "follow_up"]},
        "evidence": {
            "type": "object",
            "description": (
                "Exact verbatim quotes from user/prospect messages supporting each supplied data field. "
                "Assistant messages are never valid evidence."
            ),
            "properties": {
                field: {
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    ]
                }
                for field in ("name", "phone", "email", "interest", "budget", "preferred_contact_time", "notes")
            },
            "additionalProperties": False,
        },
    },
    "required": ["evidence"],
    "additionalProperties": False,
}


class StationeryCatalogLookupLine(BaseModel):
    """One explicitly supplied line for a read-only preliminary quotation."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # A code is sufficient to address an existing durable line.  In
    # particular, tool providers commonly serialize "elimina LAP-123" with
    # an empty description.  Do not turn that into a schema error before the
    # tenant-scoped draft can resolve the target.
    description: str = Field(default="", max_length=500)
    quantity: int = Field(ge=1, le=100_000)
    code: str | None = Field(default=None, min_length=1, max_length=180)
    brand: str | None = Field(default=None, min_length=1, max_length=200)
    presentation: str | None = Field(default=None, min_length=1, max_length=200)
    action: Literal["preserve", "select", "add", "modify", "remove", "upsert"] = "upsert"

    @field_validator("code", "brand", "presentation", mode="before")
    @classmethod
    def blank_optional_values_are_none(cls, value: object) -> object:
        """Accept omitted optional catalog hints without weakening required fields."""

        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def description_or_code_is_required(self):
        if not self.description and not self.code:
            raise ValueError("description or code is required")
        return self


class StationeryCatalogLookupInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[StationeryCatalogLookupLine] = Field(min_length=1, max_length=100)


STATIONERY_CATALOG_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "minItems": 1,
            "maxItems": 100,
            "description": "Items transcribed from the school list. Do not infer missing brand, code, or presentation.",
            "items": {
                "type": "object",
                "properties": {
                    "description": {"type": "string", "description": "Literal requested product description."},
                    "quantity": {"type": "integer", "minimum": 1, "description": "Explicit requested quantity."},
                    "code": {"type": "string", "description": "Optional literal catalog code."},
                    "brand": {"type": "string", "description": "Optional literal requested brand."},
                    "presentation": {"type": "string", "description": "Optional literal requested presentation."},
                    "action": {"type": "string", "enum": ["preserve", "select", "add", "modify", "remove", "upsert"], "description": "Operation stated by the customer: preserve leaves an existing line intact; select resolves its pending line; add creates only a new line; modify changes its matching line; remove only removes the indicated line. Never convert physical units to commercial quantity."},
                },
                "required": ["description", "quantity"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["items"],
    "additionalProperties": False,
}

STATIONERY_CATALOG_RULES = (
    "Flujo de Papelería: para listas escolares usa consultar_catalogo_papeleria antes de dar precios, "
    "disponibilidad o subtotales. Presenta siempre el resultado como COTIZACIÓN PRELIMINAR. "
    "Transcribe descripciones comunes de los útiles y su cantidad; los códigos internos no se solicitan ni "
    "son necesarios. Marca y presentación sólo se incluyen cuando la lista las indica. Reconoce 1 docena=12 "
    "unidades y 1 gruesa=144 unidades; conserva la cantidad y presentación escritas (incluidas 1/2 y 1/4 de "
    "gruesa) y comunica su equivalente en unidades. "
    "Sólo menciona productos, marcas, presentaciones y precios devueltos por la herramienta. "
    "Distingue el producto solicitado de alternativas del catálogo. No inventes otras equivalencias ni sustituyas "
    "automáticamente un candidato ambiguo; pide la aclaración necesaria y no lo sumes. "
    "Si la herramienta devuelve quote_ready=true, todos los productos, cantidades y presentaciones están "
    "identificados inequívocamente: entrega de inmediato la COTIZACIÓN PRELIMINAR con sus subtotales y total. "
    "No pidas una confirmación de productos, ni vuelvas a consultar o seleccionar esas líneas. Conserva en el "
    "contexto de la conversación los productos y presentaciones ya confirmados; sólo pide una aclaración cuando "
    "una línea nueva no identifique inequívocamente el producto. "
    "Para una modificación llama la herramienta sólo con las líneas afectadas: preserve conserva sin recalcular; "
    "select resuelve y reemplaza la línea pendiente; add agrega solamente una línea nueva; modify actualiza su "
    "línea correspondiente; remove únicamente retira la indicada. upsert existe solo por compatibilidad. "
    "No crees prospectos, pedidos, cotizaciones definitivas, PDFs ni envíos desde este flujo. "
    "La revisión y CONFIRMO de la vendedora autorizada se realizan únicamente por el flujo de WhatsApp."
)

SALES_ADVISOR_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "consent_evidence": {
            "type": "string",
            "description": "Exact literal quote from the prospect's latest message explicitly or contextually accepting advisor contact.",
        },
    },
    "required": ["consent_evidence"],
    "additionalProperties": False,
}

CALENDAR_AVAILABILITY_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "date": {"type": "string", "description": "Local date in YYYY-MM-DD."},
        "part_of_day": {
            "type": "string",
            "enum": ["morning", "afternoon", "evening"],
            "description": "Optional part of day requested by the prospect.",
        },
    },
    "required": ["date"],
    "additionalProperties": False,
}

CALENDAR_CREATE_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "start_iso": {
            "type": "string",
            "description": "Exact confirmed appointment start in ISO 8601 including timezone offset.",
        },
        "confirmation_evidence": {
            "type": "string",
            "description": "Exact quote from the prospect's latest message confirming this appointment time.",
        },
    },
    "required": ["start_iso", "confirmation_evidence"],
    "additionalProperties": False,
}

CALENDAR_RESCHEDULE_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "start_iso": {
            "type": "string",
            "description": "Exact new appointment start in ISO 8601 including timezone offset.",
        },
        "confirmation_evidence": {
            "type": "string",
            "description": "Exact quote from the prospect's latest message confirming the new appointment time.",
        },
    },
    "required": ["start_iso", "confirmation_evidence"],
    "additionalProperties": False,
}

CALENDAR_CANCEL_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "confirmation_evidence": {
            "type": "string",
            "description": "Exact quote from the prospect's latest message requesting appointment cancellation.",
        },
    },
    "required": ["confirmation_evidence"],
    "additionalProperties": False,
}

CALENDAR_RULES = (
    "Calendar rules: never invent availability. Use consultar_disponibilidad before offering appointment times. "
    "Offer only slots returned by the tool. Before crear_cita or reprogramar_cita, require an explicit prospect "
    "confirmation of one exact offered date and time; pass an exact quote from the latest prospect message as "
    "confirmation_evidence. Never create or move a booking from an ambiguous answer. Use cancelar_cita only when "
    "the prospect explicitly asks to cancel. After any successful calendar action, state the exact confirmed local "
    "date and time returned by the tool. If availability changed, apologize briefly and offer fresh slots."
)


def _latest_user_message(db: Session, context: LeadContext) -> Message | None:
    return db.scalar(
        select(Message)
        .where(Message.conversation_id == context.conversation_id, Message.role == "user")
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(1)
    )


def _require_latest_user_evidence(db: Session, context: LeadContext, evidence: object) -> str:
    if not isinstance(evidence, str) or not evidence.strip():
        raise CalendarError("Exact confirmation evidence from the latest prospect message is required")
    latest = _latest_user_message(db, context)
    value = evidence.strip()
    if not latest or value not in latest.content:
        raise CalendarError("Calendar confirmation evidence must be quoted from the latest prospect message")
    return value


RESTAURANT_MENU_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Optional product/category search text."},
    },
    "additionalProperties": False,
}

RESTAURANT_ADD_ITEM_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "item_name": {"type": "string", "description": "Menu item name as requested by the customer."},
        "quantity": {"type": "integer", "minimum": 1, "maximum": 99},
        "notes": {"type": "string", "description": "Only explicit preparation notes from the customer."},
        "evidence": {"type": "string", "description": "Exact quote from the latest customer message supporting this addition."},
    },
    "required": ["item_name", "quantity", "evidence"],
    "additionalProperties": False,
}

RESTAURANT_REMOVE_ITEM_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "item_name": {"type": "string"},
        "quantity": {"type": "integer", "minimum": 1, "maximum": 99},
        "evidence": {"type": "string", "description": "Exact quote from the latest customer message supporting this change."},
    },
    "required": ["item_name", "evidence"],
    "additionalProperties": False,
}

RESTAURANT_DETAILS_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "customer_name": {"type": "string"},
        "fulfillment_type": {"type": "string", "enum": ["delivery", "table", "pickup"]},
        "table_label": {"type": "string"},
        "delivery_address": {"type": "string"},
        "evidence": {"type": "string", "description": "Exact quote from the latest customer message supporting the supplied details."},
    },
    "required": ["evidence"],
    "additionalProperties": False,
}

RESTAURANT_CONFIRM_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "confirmation_evidence": {
            "type": "string",
            "description": "Exact quote from the latest customer message explicitly confirming the complete order.",
        },
    },
    "required": ["confirmation_evidence"],
    "additionalProperties": False,
}

RESTAURANT_PAYMENT_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "method": {"type": "string", "description": "Payment method explicitly stated by the customer."},
        "reference": {"type": "string", "description": "Optional operation/reference explicitly provided by the customer."},
        "evidence": {
            "type": "string",
            "description": "Exact quote from the latest customer message saying payment was made/reported.",
        },
    },
    "required": ["method", "evidence"],
    "additionalProperties": False,
}

RESTAURANT_ORDER_RULES = (
    "Restaurant order rules: act as a waiter, not as a sales-lead qualifier. Never invent menu items, prices, "
    "discounts or totals. Use consultar_menu for menu/price questions and agregar_item_pedido for each customer "
    "addition; the server is the only authority for arithmetic and totals. After changes, use ver_pedido when needed "
    "and present a concise itemized summary. Before confirming the order, make sure delivery mode is known: delivery "
    "requires an address; table requires a table identifier. Ask only for missing order information. "
    "Do not mark an order paid merely because the customer says they paid. registrar_pago_reportado means payment "
    "is awaiting human verification. Never say payment is confirmed or that the order went to kitchen until the "
    "system status explicitly says so. A restaurant customer is an order/customer, not a CRM sales lead, so do not "
    "ask for budget or preferred advisor-contact time and do not offer sales-advisor handoff. "
)


SALES_ADVISOR_RULES = (
    "Sales advisor handoff rules: you may offer advisor contact when the prospect shows sufficient commercial "
    "intent. Call notify_sales_advisor after the prospect explicitly accepts being contacted, or when the immediately "
    "previous assistant message explicitly coordinates advisor contact and the prospect replies with an unequivocal "
    "contact time, day, or method. The same operational phrase without that immediately preceding context is not "
    "consent. A bare or ambiguous yes is otherwise insufficient. Pass only an exact literal quote from that latest prospect "
    "message as consent_evidence. Never provide or request internal IDs, destination numbers, lead fields, or a "
    "summary. If the current turn also contains new lead data, call create_or_update_lead first. Never claim that "
    "the advisor was notified unless the tool returns ok=true."
)

RESTAURANT_ORDER_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "modality": {"type": "string", "enum": ["dine_in", "pickup", "delivery"]},
        "customer_name": {"type": "string"},
        "customer_phone": {"type": "string"},
        "address": {"type": "string"},
        "address_reference": {"type": "string"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "product_name": {"type": "string"},
                    "quantity": {"type": "integer", "minimum": 1},
                    "variant_names": {"type": "array", "items": {"type": "string"}},
                    "extra_names": {"type": "array", "items": {"type": "string"}},
                    "observations": {"type": "string"},
                },
                "required": ["product_name", "quantity"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["modality", "items"],
    "additionalProperties": False,
}

RESTAURANT_ORDER_RULES = (
    "Restaurant order rules: only call create_restaurant_order after the customer explicitly confirms the complete order. "
    "Use only product, variant, extra, modality and configured payment data present in the structured restaurant context. The configured payment number is the destination/receptor; the customer's origin bank or wallet is irrelevant and must not cause rejection. "
    "Never invent prices or availability. For delivery first collect name, phone, exact address, reference and any pending variants. "
    "For dine_in do not ask for an address. A digital payment or receipt never confirms payment automatically; the tool returns pending manual confirmation. "
    "After create_restaurant_order returns a pending_payment order, that tool call is not the end of the conversation: the very next response MUST say that the order is registered and pending payment, give the exact total, give the configured Datos para pagos (número para pagos and titular, plus instructions when present), request the abono and request the comprobante after paying. Never say the order is ready, that the customer can pick it up, or that the restaurant is waiting for them while payment_status is pending. "
    "If the customer says ok, thanks, or otherwise tries to close while a restaurant order is pending payment, do not say goodbye; remind them naturally that the abono and verification are still missing. "
    "When the customer reports a payment operation and amount, call report_restaurant_payment only with those explicit values. A voucher never confirms payment: the tool records the evidence and moves the order to manual payment review. Tell the customer that an administrator must review it. "
    "For delivery, charge only the product subtotal and tell the customer that delivery is not included and will be coordinated directly by the delivery staff. "
    "The tool result is the only confirmation that the order was created."
)

RESTAURANT_PAYMENT_REPORT_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "operation_id": {"type": "string", "minLength": 1, "maxLength": 180},
        "amount": {"type": "number", "exclusiveMinimum": 0},
    },
    "required": ["operation_id", "amount"],
    "additionalProperties": False,
}

_RESTAURANT_ORDER_CHANNELS = {"playground", "whatsapp", "whatsapp_cloud"}
_RESTAURANT_ORDER_ARGUMENTS = {
    "modality", "customer_name", "customer_phone", "address", "address_reference",
    "delivery_zone", "items", "payment_method",  # accepted only for old callers; ignored
}


_DATA_FIELDS = ("name", "phone", "email", "interest", "budget", "preferred_contact_time", "notes")
_STOP_WORDS = {
    "con", "del", "desde", "el", "ella", "en", "la", "las", "los", "para", "por", "que", "una", "uno",
    "unos", "unas", "the", "and", "for", "from", "with",
}
_TOKEN_EQUIVALENTS = (
    {"busco", "buscar", "buscando", "compra", "comprar"},
)
_FIELD_STRUCTURAL_TOKENS = {
    "interest": {"interes", "interesa", "interesado", "interesada"},
}


def _normalized_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.findall(r"[a-z0-9@.+]+", plain))


def _significant_tokens(value: str) -> set[str]:
    return {token for token in _normalized_text(value).split() if len(token) >= 3 and token not in _STOP_WORDS}


def _token_is_supported(token: str, evidence_tokens: set[str]) -> bool:
    # A five-character common prefix tolerates light inflection (comprar/compra)
    # without allowing new product or project names into the stored value.
    if any(token in group and evidence_tokens.intersection(group) for group in _TOKEN_EQUIVALENTS):
        return True
    return any(token == other or (len(token) >= 5 and len(other) >= 5 and token[:5] == other[:5]) for other in evidence_tokens)


def _validate_user_evidence(db: Session, context: LeadContext, payload: LeadToolInput) -> None:
    user_messages = list(
        db.scalars(
            select(Message.content).where(
                Message.conversation_id == context.conversation_id,
                Message.role == "user",
            )
        ).all()
    )
    normalized_messages = [_normalized_text(message) for message in user_messages]
    existing_lead = db.scalar(
        select(Lead)
        .join(LeadConversation)
        .where(
            LeadConversation.conversation_id == context.conversation_id,
            Lead.agency_id == context.agency_id,
            Lead.client_id == context.client_id,
        )
    )
    supplied = {
        field for field in _DATA_FIELDS
        if field in payload.model_fields_set and getattr(payload, field) is not None
    }
    errors: list[str] = []
    for field in _DATA_FIELDS:
        if field not in supplied:
            continue
        raw_evidence = payload.evidence.get(field)
        quotes = raw_evidence if isinstance(raw_evidence, list) else [raw_evidence] if raw_evidence else []
        quotes = [quote.strip() for quote in quotes if quote and quote.strip()]
        if not quotes:
            errors.append(f"missing user evidence for '{field}'")
            continue
        evidence_tokens: set[str] = set()
        invalid_quote = False
        for quote in quotes:
            normalized_quote = _normalized_text(quote)
            if not normalized_quote or not any(normalized_quote in message for message in normalized_messages):
                errors.append(f"evidence for '{field}' was not found in a user message")
                invalid_quote = True
                break
            evidence_tokens.update(_significant_tokens(quote))
        if invalid_quote:
            continue
        if field == "budget" and any(
            _normalized_text(str(getattr(payload, field))) in _normalized_text(quote)
            for quote in quotes
        ):
            continue
        # Values already persisted on this conversation passed this same evidence
        # gate previously, so they remain trusted when a later user turn adds more
        # explicit information without repeating every historical quote.
        if existing_lead is not None:
            existing_value = getattr(existing_lead, field)
            if existing_value is not None:
                evidence_tokens.update(_significant_tokens(str(existing_value)))
        structural_tokens = _FIELD_STRUCTURAL_TOKENS.get(field, set())
        unsupported = {
            token for token in _significant_tokens(str(getattr(payload, field)))
            if token not in structural_tokens and not _token_is_supported(token, evidence_tokens)
        }
        if unsupported:
            errors.append(f"the value for '{field}' contains information not supported by its user evidence")
    if errors:
        raise LeadCaptureError("; ".join(errors))


def enforce_lead_confirmation(text: str, tool_calls: list[dict]) -> str:
    """Never let a provider claim persistence when the last lead write failed."""
    lead_calls = [call for call in tool_calls if call.get("name") == "create_or_update_lead"]
    if lead_calls and lead_calls[-1].get("is_error"):
        return (
            "No pude guardar o actualizar los datos del prospecto en este momento. "
            "La información no quedó confirmada como registrada; por favor, inténtalo nuevamente."
        )
    return text


def _configured_payment_details(db: Session, client_id) -> dict | None:
    """Read the single customer-facing payment destination.

    The database still has the old payment-method table for compatibility with
    the onboarding API and historical orders.  The agent must never select a
    method from it: this helper only reads the active row containing the
    restaurant's canonical ``Datos para pagos``.  Existing installations may
    identify that row as ``other`` or by its display name.
    """

    rows = db.scalars(
        select(RestaurantPaymentMethod)
        .where(RestaurantPaymentMethod.client_id == client_id, RestaurantPaymentMethod.is_active.is_(True))
        .order_by(RestaurantPaymentMethod.updated_at.desc(), RestaurantPaymentMethod.created_at.desc())
    ).all()
    if not rows:
        return None
    payment = next(
        (
            row for row in rows
            if (row.display_name or "").strip().casefold() == "datos para pagos"
            or row.method == "other"
        ),
        rows[0],
    )
    return {
        "number": (payment.account_number or "").strip(),
        "holder": (payment.account_name or "").strip(),
        "instructions": (payment.instructions or "").strip(),
        "receipt_required": bool(payment.receipt_required),
    }


def pending_restaurant_payment_message(
    db: Session,
    context: LeadContext,
    *,
    verification_failed: bool = False,
) -> str | None:
    """Build the mandatory customer continuation for an unpaid order."""

    order = db.scalar(
        select(RestaurantOrder)
        .where(
            RestaurantOrder.client_id == context.client_id,
            RestaurantOrder.conversation_id == context.conversation_id,
            RestaurantOrder.source == "whatsapp",
            RestaurantOrder.order_status == "pending_payment",
            RestaurantOrder.payment_status == "pending",
        )
        .order_by(RestaurantOrder.created_at.desc())
    )
    if order is None:
        return None
    payment = _configured_payment_details(db, context.client_id)
    total = Decimal(order.total).quantize(Decimal("0.01"))
    lines = [
        f"Tu pedido {order.order_number} está registrado y pendiente de pago.",
        f"Total exacto: S/ {total:.2f}.",
    ]
    if payment and payment["number"]:
        lines.append(f"Número para pagos: {payment['number']}.")
        if payment["holder"]:
            lines.append(f"Titular: {payment['holder']}.")
        if payment["instructions"]:
            lines.append(f"Instrucciones: {payment['instructions']}")
        lines.append("Realiza el abono por el total indicado y envíame el comprobante después del pago.")
    else:
        lines.append("El restaurante aún no tiene configurado un número para pagos visible para este pedido.")
        lines.append("Cuando realices el abono, envíame el comprobante para poder verificarlo.")
    if verification_failed:
        lines.append("Recibí el comprobante y los datos del pago; el pedido quedó en revisión manual y un administrador debe confirmar el abono.")
    else:
        lines.append("El pedido no estará listo para recoger hasta que un administrador confirme manualmente el pago.")
    return " ".join(lines)


def _stationery_original_text(item: StationeryCatalogLookupLine) -> str:
    """Keep the model's literal request separate from catalog-selected values."""

    quantity = str(item.quantity)
    if item.presentation:
        quantity = f"{quantity} {item.presentation}"
    parts = [quantity, item.description or item.code or "Artículo sin descripción"]
    if item.brand:
        parts.append(item.brand)
    return " · ".join(parts)


def _stationery_same_family(left: str, right: str) -> bool:
    """Conservative family comparison used only to replace a pending row."""
    left_tokens = normalize_search_text(left).split()
    right_tokens = normalize_search_text(right).split()
    return any(a[:6] == b[:6] for a in left_tokens for b in right_tokens if len(a) >= 6 and len(b) >= 6)


def _stationery_durable_target(
    item: StationeryCatalogLookupLine,
    existing: list[StationeryCatalogLookupLine],
) -> StationeryCatalogLookupLine | None:
    """Find one existing row for a directed edit without guessing a product.

    Code is the strongest identity.  Description-only edits are supported only
    when one durable description matches; an ambiguous reference is left
    unresolved instead of becoming a new pending line.  The returned durable
    identity deliberately retains its commercial presentation and quantity is
    never used as an identity (``6 DOC`` is not ``72 DOC``).
    """
    candidates = existing
    if item.code:
        candidates = [row for row in candidates if row.code and row.code.casefold() == item.code.casefold()]
    elif item.description:
        wanted = normalize_search_text(item.description)
        candidates = [
            row for row in candidates
            if normalize_search_text(row.description) == wanted
            or _stationery_same_family(row.description, item.description)
        ]
    else:
        return None
    if item.presentation:
        wanted_presentation = normalize_search_text(item.presentation)
        presentation_matches = [
            row for row in candidates
            if normalize_search_text(row.presentation or "") == wanted_presentation
        ]
        # A natural-language alias ("docena") is canonicalized later.  Keep
        # the uniquely identified durable row available for that step.
        if len(presentation_matches) == 1:
            candidates = presentation_matches
    return candidates[0] if len(candidates) == 1 else None


def _stationery_turn_count(text: str, presentation: str | None, fallback: int) -> int:
    """Keep commercial package count written by the user, never an LLM unit conversion."""
    normalized = normalize_search_text(text)
    requested = normalize_search_text(presentation or "")
    if "docena" in requested:
        # A correction turn normally mentions both the previous and desired
        # quantity ("de 2 docenas a 5 docenas").  When recovery from a
        # physical provider count is necessary, the final stated commercial
        # quantity is the requested replacement, not the historical value.
        matches = re.findall(r"\b(\d+)\s+docenas?\b", normalized)
        if matches:
            return int(matches[-1])
    if any(word in requested for word in ("caja", "cajita", "paquete", "pack", "conjunto", "cjt")):
        # Providers occasionally abbreviate "una cajita de 30" to
        # ``presentation: cajita``.  The literal user turn still contains
        # the commercial count and must remain the source of truth.
        pattern = r"\b(\d+|un|una)\s+(?:caja|cajita|paquete|pack|conjunto|cjt)(?:s)?\s+de\s+\d+\b"
        match = re.search(pattern, normalized)
        if match:
            return 1 if match.group(1) in {"un", "una"} else int(match.group(1))
    return fallback


def _stationery_canonical_item(
    db: Session, client_id, item: StationeryCatalogLookupLine, turn_text: str | None,
) -> StationeryCatalogLookupLine:
    """Map explicit natural-language presentation to one literal catalog option."""
    if not item.code:
        return item
    product = DatabaseStationeryCatalogProvider(db).get_by_code(client_id, item.code)
    if product is None:
        return item
    if not item.presentation:
        # The provider may send the physical equivalent (60) while omitting
        # the customer's literal "5 docenas".  The current user turn is the
        # authoritative commercial request, never the provider conversion.
        if "docena" in normalize_search_text(turn_text or ""):
            matches = [row for row in product.presentations if row.physical_quantity == 12 or row.quantity == 12]
            if len(matches) == 1:
                return item.model_copy(update={
                    "presentation": matches[0].label,
                    "quantity": _stationery_turn_count(turn_text or "", "docena", item.quantity),
                })
        return item
    wanted = normalize_search_text(item.presentation)
    matches = [row for row in product.presentations if normalize_search_text(row.label) == wanted]
    # Catalog labels are compact commercial abbreviations (DOC/GSA) whereas
    # the customer normally says "docena".  Normalize that explicit synonym
    # before building the durable line identity used by CONSERVAR.
    if not matches and "docena" in wanted:
        matches = [row for row in product.presentations if row.physical_quantity == 12 or row.quantity == 12]
    amount = re.search(r"\b(\d+)\b", wanted)
    if amount is None and any(word in wanted for word in ("caja", "cajita", "paquete", "pack", "conjunto", "cjt")):
        # Keep a package's physical size tied to the customer's exact turn,
        # rather than the model's shortened presentation label.
        amount = re.search(r"\b(?:caja|cajita|paquete|pack|conjunto|cjt)(?:s)?\s+de\s+(\d+)\b", normalize_search_text(turn_text or ""))
    if not matches and amount:
        number = int(amount.group(1))
        matches = [row for row in product.presentations if row.physical_quantity == number or row.quantity == number]
    # Evaluate an explicit package size before the word "unidades":
    # "cajita de 30 unidades" is a package, not 30 loose units.
    if not matches and any(word in wanted for word in ("unidad", "suelta", "uni")):
        matches = [row for row in product.presentations if row.physical_quantity == 1 or row.quantity == 1]
    if len(matches) != 1:
        return item
    is_package_request = any(word in wanted for word in ("caja", "cajita", "paquete", "pack", "conjunto", "cjt"))
    return item.model_copy(update={
        "presentation": matches[0].label,
        # A provider that explicitly sends a commercial presentation and a
        # commercial count (5 + "docenas") is already structured.  Do not
        # re-parse the whole conversational sentence, which may also contain
        # the old quantity ("cambia 2 docenas por 5").  The turn text is used
        # only when the presentation/count itself was omitted or physical.
        # Package tool arguments often carry their physical size (30) while
        # the customer says "una cajita de 30".  Unlike DOC, the package
        # count is consequently recovered from that literal package phrase.
        "quantity": _stationery_turn_count(turn_text or "", item.presentation, item.quantity)
        if is_package_request else item.quantity,
    })


def _stationery_item_is_in_current_turn(item: StationeryCatalogLookupLine, turn_text: str) -> bool:
    """Do not let a model replay historical quote lines as a new operation."""
    text = normalize_search_text(turn_text)
    if not text:
        return True
    if item.code:
        code = normalize_search_text(item.code)
        code_forms = {code, code.replace("-", " "), code.replace(" ", "-")}
        compact_text = re.sub(r"[^a-z0-9]", "", text)
        compact_code = re.sub(r"[^a-z0-9]", "", code)
        if any(form and form in text for form in code_forms) or (compact_code and compact_code in compact_text):
            return True
    meaningful = [token for token in normalize_search_text(item.description).split() if len(token) >= 5]
    return len(set(meaningful) & set(text.split())) >= min(2, len(meaningful))


def _stationery_item_is_explicit_readdition(item: StationeryCatalogLookupLine, turn_text: str) -> bool:
    """Require the actual removed product to be named before restoring it.

    ``_stationery_item_is_in_current_turn`` intentionally accepts a loose
    description for ordinary catalog discovery.  That is too permissive for a
    tombstone: a provider can pair the description of the item being edited
    with a historical SKU.  A removed coded product therefore needs its own
    code in the current turn; uncoded pending rows retain the conservative
    description check.
    """
    text = normalize_search_text(turn_text)
    if not text:
        return False
    if item.code:
        code = normalize_search_text(item.code)
        compact_text = re.sub(r"[^a-z0-9]", "", text)
        compact_code = re.sub(r"[^a-z0-9]", "", code)
        return bool(compact_code and compact_code in compact_text)
    return _stationery_item_is_in_current_turn(item, turn_text)


def _stationery_targets_removed_line(
    item: StationeryCatalogLookupLine,
    removed_records: list[StationeryConversationDraftLine],
) -> bool:
    """Resolve a possible reactivation against tenant-scoped tombstones."""
    for record in removed_records:
        record_code = (record.selected_code or record.requested_code or "").casefold()
        if item.code and record_code and item.code.casefold() == record_code:
            return True
        if not item.code and item.description and (
            normalize_search_text(item.description) == normalize_search_text(record.requested_description)
        ):
            return True
    return False


def _stationery_rejection_for_item(
    db: Session, client_id, item: StationeryCatalogLookupLine,
) -> str | None:
    """Reject unavailable/missing literal presentations without changing the draft."""
    if not item.code:
        return None
    product = DatabaseStationeryCatalogProvider(db).get_by_code(client_id, item.code)
    if product is None:
        return None
    if not product.is_available:
        return f"{item.code}: no está disponible (SIN STOCK) y no se incorporó a la cotización."
    if not item.presentation:
        return None
    wanted = normalize_search_text(item.presentation)
    labels = {normalize_search_text(row.label) for row in product.presentations if row.catalog_status == "VALIDADO"}
    if wanted in labels:
        return None
    # Canonical package/unit aliases are handled before this guard.  Anything
    # still unmatched is an explicit presentation that the catalog does not sell.
    if any(word in wanted for word in ("unidad", "suelta", "uni", "caja", "cajita", "paquete", "pack", "docena")):
        available = ", ".join(row.label for row in product.presentations if row.catalog_status == "VALIDADO")
        return f"{item.code}: la presentación solicitada no está registrada; se vende únicamente en {available}."
    return None


def _stationery_line_out(line) -> dict:
    candidates = [
        {
            "code": candidate.code,
            "description": candidate.description,
            "brand": candidate.brand,
            "available": candidate.is_available,
            "catalog_version": candidate.catalog_version,
            "match_type": candidate.match_type,
            "presentations": [
                ({
                    "label": presentation.label,
                    "units": presentation.units_per_presentation,
                    "price_per_presentation": str(presentation.price),
                } | ({
                    "commercial_units": presentation.commercial_quantity,
                    "physical_units": presentation.physical_units,
                    "catalog_status": presentation.catalog_status,
                    "content_kind": "same_article_units" if presentation.physical_units is not None else "requires_review",
                } if presentation.physical_units is not None or presentation.catalog_status != "VALIDADO" or presentation.commercial_quantity != presentation.units_per_presentation else {}))
                for presentation in candidate.presentations
            ],
        }
        for candidate in line.candidates
    ]
    selected = None
    if line.selected_code:
        selected = {
            "code": line.selected_code,
            "description": line.selected_description,
            "brand": line.selected_brand,
            "presentation": line.selected_presentation,
            "presentation_units": line.presentation_quantity,
            "available": line.availability_source == "S",
            "price_per_presentation": str(line.unit_price) if line.unit_price is not None else None,
            "unit_price": (
                str(line.unit_price)
                if line.unit_price is not None and line.presentation_quantity == 1
                else None
            ),
            "presentation_breakdown": [
                {
                    "presentation": selection.presentation.label,
                    "units_per_presentation": selection.presentation.units_per_presentation,
                    "commercial_units_per_presentation": selection.presentation.commercial_quantity,
                    "physical_units": selection.presentation.physical_units,
                    "commercial_quantity": selection.count,
                    "price_per_presentation": str(selection.presentation.price),
                    "catalog_status": selection.presentation.catalog_status,
                }
                for selection in line.selected_presentations
            ],
        }
    presentation_suggestion = None
    if line.suggested_presentation is not None:
        presentation_suggestion = {
            "requested_units": line.requested_units,
            "offered_units": line.suggested_quantity,
            "presentation": line.suggested_presentation.label,
            "presentation_count": line.suggested_presentation_count,
            "units_per_presentation": line.suggested_presentation.units_per_presentation,
            "price_per_presentation": str(line.suggested_presentation.price),
            "requires_confirmation": True,
        }
    return {
        "line_number": line.line_number,
        "original_text": line.original_text,
        "requested": {
            "description": line.original_description,
            "quantity": line.quantity,
            "unit_equivalent": line.requested_units,
            "code": line.original_code,
            "brand": line.original_brand,
            "presentation": line.original_presentation,
        },
        "status": str(line.review_status),
        "match_type": "exact_match" if line.included_in_total else "pending_selection",
        "selected": selected,
        "presentation_suggestion": presentation_suggestion,
        "candidates": candidates,
        "subtotal": str(line.subtotal) if line.included_in_total else None,
        "included_in_total": line.included_in_total,
        "observations": list(line.notes),
    }


def _consult_stationery_catalog(
    db: Session, context: LeadContext, args: dict
) -> dict:
    """Update one tenant conversation's server-validated preliminary draft."""

    validate_lead_context(db, context)
    client = db.scalar(select(Client).where(
        Client.id == context.client_id,
        Client.agency_id == context.agency_id,
    ))
    is_stationery_client = client is not None and db.scalar(select(StationeryClientAdmin.client_id).where(
        StationeryClientAdmin.client_id == context.client_id,
    )) is not None
    if not is_stationery_client:
        raise ValueError("The stationery catalog tool is unavailable for this conversation")
    active_version = db.scalar(select(StationeryCatalogVersion).where(
        StationeryCatalogVersion.client_id == context.client_id,
        StationeryCatalogVersion.status == "active",
    ))
    if active_version is None:
        raise ValueError("No active stationery catalog is available")
    payload = StationeryCatalogLookupInput.model_validate(args)
    # The model can interpret the latest request, but it is never the source
    # of the complete quote.  Merge that request with the durable server draft
    # for this exact tenant conversation before catalog validation.
    draft_record = db.scalar(select(StationeryConversationDraft).where(
        StationeryConversationDraft.client_id == context.client_id,
        StationeryConversationDraft.conversation_id == context.conversation_id,
    ))
    removed_records = (
        [line for line in draft_record.lines if line.review_status == "removed"]
        if draft_record is not None else []
    )
    existing: list[StationeryCatalogLookupLine] = []
    if draft_record is not None:
        for stored in draft_record.lines:
            if stored.review_status == "removed":
                continue
            existing.append(StationeryCatalogLookupLine(
                description=stored.requested_description,
                quantity=stored.commercial_quantity,
                # A first turn may match by description and therefore have no
                # requested code.  Preserve the server-selected SKU so later
                # CONSERVAR/MODIFICAR operations address the same durable row.
                code=stored.requested_code or stored.selected_code,
                brand=stored.requested_brand,
                # Use the catalog presentation once a row is resolved.  A
                # first-turn description match may have no literal requested
                # presentation (for example 24 pencils resolved as 2 DOC),
                # but a later CONSERVAR must still identify that exact row.
                presentation=(stored.selected_presentation if stored.included_in_total and stored.selected_presentation else stored.requested_presentation or stored.selected_presentation),
            ))

    # Structured durable-state update for providers that serialize a DOC
    # modification as its physical equivalent (for example 60).  It occurs
    # before any tool-call filtering, is restricted to an existing SKU/DOC
    # line and requires an exact 12-unit multiple, so it cannot create or
    # reprice a line.
    for requested in payload.items:
        if requested.action != "modify" or not requested.code or requested.presentation:
            continue
        for index, stored in enumerate(existing):
            if stored.code != requested.code or normalize_search_text(stored.presentation or "") != "doc":
                continue
            if requested.quantity % 12 == 0:
                existing[index] = stored.model_copy(update={"quantity": requested.quantity // 12, "presentation": "DOC"})

    def identity(item: StationeryCatalogLookupLine) -> tuple[str, str, str]:
        # A literal code is authoritative.  The presentation distinguishes
        # real simultaneous requests such as a box and individual units.
        key = (item.code or item.description).casefold().strip()
        return (key, (item.presentation or "").casefold().strip(), "" if item.code else (item.brand or "").casefold().strip())

    turn_text = context.current_user_text or ""
    # The literal user turn is authoritative for commercial quantities.  When
    # a provider reduces "5 docenas de SKU" to ``quantity: 60`` without a
    # presentation, normalize the existing DOC row first.  This is generic
    # to any SKU with exactly one validated 12-unit presentation and cannot
    # add a product or derive a price.
    turn_for_match = normalize_search_text(turn_text)
    if "cambia" in turn_for_match or "modifica" in turn_for_match:
        for index, stored in enumerate(existing):
            if not stored.code:
                continue
            code_position = turn_text.upper().find(stored.code.upper())
            if code_position < 0:
                continue
            counts = re.findall(r"\b(\d+)\s+docenas?\b", turn_text[:code_position], re.IGNORECASE)
            if not counts:
                continue
            product = DatabaseStationeryCatalogProvider(db).get_by_code(context.client_id, stored.code)
            doc_rows = [row for row in product.presentations if row.catalog_status == "VALIDADO" and (row.quantity == 12 or row.physical_quantity == 12)] if product else []
            if len(doc_rows) == 1:
                existing[index] = stored.model_copy(update={"presentation": doc_rows[0].label, "quantity": int(counts[-1])})
    incoming_rows = [
        _stationery_canonical_item(db, context.client_id, item, turn_text)
        for item in payload.items
    ]
    # Resolve directed edits against the durable row before merging.  This is
    # what makes "cambia cuaderno rayado a 3" and "elimina LAP-123" work for
    # pending as well as priced rows.  Reusing the durable identity prevents a
    # description edit from being appended as a second pending request.
    addressed_rows: list[StationeryCatalogLookupLine] = []
    for item in incoming_rows:
        if item.action not in {"modify", "remove"}:
            addressed_rows.append(item)
            continue
        target = _stationery_durable_target(item, existing)
        if target is None:
            addressed_rows.append(item)
            continue
        # The presentation is an identity of a commercial line.  It may only
        # be inherited when absent or already canonicalized to that same line;
        # a request for a different presentation is not silently redirected.
        if item.presentation and normalize_search_text(item.presentation) != normalize_search_text(target.presentation or ""):
            requested = normalize_search_text(item.presentation)
            stored = normalize_search_text(target.presentation or "")
            package_alias = (
                requested in {"caja", "cajita"}
                and stored.startswith(("caja", "cajita", "cjt"))
            )
            if not (item.action == "remove" and package_alias):
                addressed_rows.append(item)
                continue
        addressed_rows.append(item.model_copy(update={
            "description": target.description,
            "code": target.code,
            "brand": target.brand,
            "presentation": target.presentation,
        }))
    incoming_rows = addressed_rows
    # Provider arguments can carry physical units for an existing commercial
    # row.  Resolve only the unambiguous case from durable state: one DOC row,
    # exact multiple of 12, and no registered unit-sale presentation.  This
    # updates that row; it never introduces a presentation the catalog lacks.
    normalized_rows: list[StationeryCatalogLookupLine] = []
    for item in incoming_rows:
        if item.action == "modify" and item.code and not item.presentation:
            matching_rows = [row for row in existing if row.code == item.code and normalize_search_text(row.presentation or "") == "doc"]
            product = DatabaseStationeryCatalogProvider(db).get_by_code(context.client_id, item.code)
            doc_rows = [row for row in product.presentations if row.catalog_status == "VALIDADO" and (row.quantity == 12 or row.physical_quantity == 12)] if product else []
            unit_rows = [row for row in product.presentations if row.catalog_status == "VALIDADO" and (row.quantity == 1 or row.physical_quantity == 1)] if product else []
            if len(matching_rows) == 1 and len(doc_rows) == 1 and not unit_rows and item.quantity % 12 == 0:
                item = item.model_copy(update={"presentation": doc_rows[0].label, "quantity": item.quantity // 12})
        normalized_rows.append(item)
    incoming_rows = normalized_rows
    # If the model omitted a literal SKU that appears once in this user turn,
    # recover only that explicit identifier; never search conversation history.
    turn_codes = list(dict.fromkeys(re.findall(r"\b[A-Z]{2,16}-\d{1,12}\b", turn_text.upper())))
    # Infer an omitted code only for a single requested line.  In a multi-line
    # turn, assigning the one visible SKU to an uncoded neighbour would be an
    # unauthorized product selection.
    if len(turn_codes) == 1 and len(incoming_rows) == 1:
        incoming_rows = [
            item.model_copy(update={"code": turn_codes[0]}) if not item.code else item
            for item in incoming_rows
        ]
    rejected_requests: list[str] = []
    accepted_rows: list[StationeryCatalogLookupLine] = []
    for item in incoming_rows:
        # The durable draft, not conversation history or the provider's
        # reconstructed quote, decides whether a product exists.  A tombstone
        # may only be restored by an ADD that names that same product in this
        # current user turn.  In particular, a MODIFY of LAP-295 cannot
        # revive historical BOR-320 even if the provider sends both rows.
        if _stationery_targets_removed_line(item, removed_records):
            if item.action != "add" or not _stationery_item_is_explicit_readdition(item, turn_text):
                continue
        # ADD/MODIFY/SELECT must be grounded in this turn.  PRESERVE and
        # REMOVE are allowed to refer to an existing durable row only.
        # A directed MODIFICAR is safe when it targets a durable SKU: it can
        # only replace that existing line and never create a new one.  This
        # avoids losing a valid SKU because provider/token normalizers render
        # its hyphen differently from the literal user message.
        # A coded modification is resolved exclusively against ``existing``
        # below; it cannot create a product because unmatched MODIFY entries
        # are discarded after merging.  Do not discard it due to provider
        # punctuation/tokenization of an otherwise explicit SKU.
        coded_modify = item.action == "modify" and bool(item.code)
        # Description-only edits can be inflected in natural language
        # ("marcador" -> "marcadores").  Once they have resolved to exactly
        # one tenant-scoped durable row above, they are as safe as a coded
        # modification and must not be dropped by the replay guard.
        durable_directed_operation = (
            item.action in {"modify", "remove"}
            and _stationery_durable_target(item, existing) is not None
        )
        if item.action not in {"preserve", "remove"} and not coded_modify and not durable_directed_operation and not _stationery_item_is_in_current_turn(item, turn_text):
            continue
        rejection = (
            None if item.action in {"remove", "preserve"}
            else _stationery_rejection_for_item(db, context.client_id, item)
        )
        if rejection is not None:
            rejected_requests.append(rejection)
            continue
        accepted_rows.append(item)
    incoming_rows = accepted_rows
    incoming = {identity(item): item for item in incoming_rows}
    # Apply every directed modification to the durable row before generic
    # merge handling.  The identity is SKU + canonical commercial
    # presentation, so a 60-unit provider argument normalized from an
    # explicit "5 docenas" replaces 5 DOC, never adds another line.
    consumed_modifications: set[tuple[str, str, str]] = set()
    for position, stored in enumerate(existing):
        matching = [
            candidate for candidate in incoming_rows
            if candidate.action == "modify" and candidate.code and candidate.code == stored.code
            and identity(candidate)[1] == identity(stored)[1]
        ]
        if len(matching) == 1:
            existing[position] = matching[0]
            consumed_modifications.add(identity(matching[0]))
    for key in consumed_modifications:
        incoming.pop(key, None)
    turn_normalized = normalize_search_text(turn_text)
    selected_codes = {
        item.code for item in incoming_rows
        if item.code and (
            item.action == "select"
            or ("seleccion" in turn_normalized and normalize_search_text(item.code) in turn_normalized)
        )
    }
    # Preserve is deliberately line-scoped, never code-scoped: a shopper can
    # keep one BOR-201 presentation while adding another presentation of that
    # same product in a later tool call.  This also prevents a provider that
    # emits separate calls for CJT and UNI from losing the second line.
    preserved_identities = {
        identity(item) for item in incoming_rows if item.action == "preserve"
    }
    substituted_keys = set()
    merged: list[StationeryCatalogLookupLine] = []
    for item in existing:
        # CONSERVAR is an explicit server-side instruction: values already
        # stored in the draft cannot be reinterpreted from a provider's tool
        # arguments (e.g. 2 DOC becoming 24 DOC).
        if identity(item) in preserved_identities:
            merged.append(item)
            incoming.pop(identity(item), None)
            continue
        # SELECCIONAR replaces the corresponding unresolved line, rather than
        # appending a second SKU next to it.
        if not item.code and len(selected_codes) == 1 and any(
            _stationery_same_family(item.description, candidate.description)
            and sum(
                1 for row in existing
                if not row.code and _stationery_same_family(
                    row.description, candidate.description
                )
            ) == 1
            for candidate in incoming_rows if candidate.code in selected_codes
        ):
            substituted_keys.add(identity(item)[:2])
            continue
        replacement = incoming.pop(identity(item), None)
        if replacement is None and item.code:
            # A provider may omit or paraphrase a presentation while the
            # server has already canonicalized the commercial row.  A MODIFY
            # may target that row only when there is exactly one compatible
            # durable line for this SKU; otherwise leave the draft intact.
            compatible = [
                (key, candidate) for key, candidate in incoming.items()
                if candidate.action == "modify" and candidate.code == item.code
            ]
            if len(compatible) == 1:
                key, replacement = compatible[0]
                incoming.pop(key)
        if replacement is None:
            merged.append(item)
        elif replacement.action == "preserve":
            merged.append(item)
        elif replacement.action != "remove":
            merged.append(replacement)
    # A removal cannot create a new product.  Every other explicit operation
    # is a server-validated add/update to this conversation's draft.
    # MODIFY is never an implicit add.  Only ADD/SELECT/legacy UPSERT may
    # append a line that did not match the durable draft.
    merged.extend(item for item in incoming.values() if item.action not in {"remove", "preserve", "modify"})
    # Final structured safeguard: apply a physical-unit MODIFY to its durable
    # commercial DOC line.  At this point ``merged`` is the only input to
    # pricing, so the change is atomic and cannot coexist with a duplicate.
    for requested in payload.items:
        if requested.action != "modify" or not requested.code or requested.presentation or requested.quantity % 12:
            continue
        for index, row in enumerate(merged):
            if row.code == requested.code and normalize_search_text(row.presentation or "") == "doc":
                merged[index] = row.model_copy(update={"quantity": requested.quantity // 12, "presentation": "DOC"})
    extraction = StationeryListExtraction(
        lines=[
            ExtractedStationeryLine(
                line_number=index,
                original_text=_stationery_original_text(item),
                quantity=item.quantity,
                description=item.description,
                brand=item.brand,
                presentation=item.presentation,
                code_hint=item.code,
                legibility=Legibility.READABLE,
                needs_review=False,
            )
            for index, item in enumerate(merged, start=1)
        ],
        partially_legible=False,
    )
    draft = StationeryQuotationEngine(DatabaseStationeryCatalogProvider(db)).create_draft(
        context.client_id,
        extraction,
    )
    if draft_record is None:
        draft_record = StationeryConversationDraft(
            client_id=context.client_id,
            conversation_id=context.conversation_id,
            catalog_version_id=active_version.id,
        )
        db.add(draft_record)
        db.flush()
    # Apply server-calculated operations to durable rows.  Removed rows remain
    # as tombstones so a later partial/historical provider call cannot revive
    # them; only an explicit ADD can create a fresh row.
    draft_record.catalog_version_id = active_version.id
    draft_record.total = draft.total
    def record_key(record):
        code = (record.selected_code or record.requested_code or "").casefold()
        # Pending/unmatched lines have no SKU; they still need an independent
        # durable identity and must never collapse into one another.
        return (code or (record.requested_description or "").casefold(), (record.selected_presentation or record.requested_presentation or "").casefold())
    records = {record_key(record): record for record in draft_record.lines}
    removed_keys = {identity(item)[:2] for item in incoming_rows if item.action == "remove"}
    removed_keys.update(substituted_keys)
    for record in draft_record.lines:
        requested_key = (
            (record.requested_code or record.selected_code or record.requested_description or "").casefold().strip(),
            (record.requested_presentation or record.selected_presentation or "").casefold().strip(),
        )
        if requested_key in removed_keys or record_key(record) in removed_keys:
            record.review_status = "removed"
            record.included_in_total = False
            record.subtotal = Decimal("0")
    next_number = max((record.line_number for record in draft_record.lines), default=0) + 1
    for line in draft.lines:
        # The engine may resolve a physical quantity without an explicit
        # presentation (24 pencils -> 2 DOC).  Persist that resolved single
        # commercial presentation/count for later CONSERVAR so the next turn
        # does not replay 24 as 24 docenas.  Multi-presentation plans remain
        # expressed by their literal original request and are recalculated.
        single_selection = line.selected_presentations[0] if len(line.selected_presentations) == 1 else None
        key = ((line.selected_code or line.original_code or line.original_description or "").casefold(), (line.selected_presentation or line.original_presentation or "").casefold())
        record = records.get(key)
        if record is None:
            record = StationeryConversationDraftLine(client_id=context.client_id, draft_id=draft_record.id, line_number=next_number, physical_quantity=1, commercial_quantity=1, requested_description="")
            next_number += 1; draft_record.lines.append(record); records[key] = record
        record.physical_quantity=line.requested_units
        record.commercial_quantity=single_selection.count if single_selection is not None else line.quantity
        record.requested_presentation=line.original_presentation or (single_selection.presentation.label if single_selection else None)
        record.requested_code=line.original_code
        record.requested_description=line.original_description or ""
        record.requested_brand=line.original_brand
        record.selected_code=line.selected_code
        record.selected_presentation=line.selected_presentation
        record.presentation_units=line.presentation_quantity
        record.price_per_presentation=line.unit_price
        record.subtotal=line.subtotal
        record.review_status=str(line.review_status)
        record.included_in_total=line.included_in_total
        """legacy constructor retained below for patch context"""
        '''draft_record.lines.append(StationeryConversationDraftLine(
            client_id=context.client_id,
            line_number=line.line_number,
            physical_quantity=line.requested_units,
            commercial_quantity=single_selection.count if single_selection is not None else line.quantity,
            requested_presentation=line.original_presentation or (single_selection.presentation.label if single_selection else None),
            requested_code=line.original_code,
            requested_description=line.original_description or "",
            requested_brand=line.original_brand,
            selected_code=line.selected_code,
            selected_presentation=line.selected_presentation,
            presentation_units=line.presentation_quantity,
            price_per_presentation=line.unit_price,
            subtotal=line.subtotal,
            review_status=str(line.review_status),
            included_in_total=line.included_in_total,
        ))'''
    db.flush()
    unresolved = [line.line_number for line in draft.lines if not line.included_in_total]
    return {
        "ok": True,
        "kind": "preliminary_stationery_quote",
        "catalog_version": active_version.version_number,
        "lines": [_stationery_line_out(line) for line in draft.lines],
        "total": str(draft.total),
        "unresolved_line_numbers": unresolved,
        # This is a server-calculated transition, not an instruction for the
        # model to infer.  It lets the conversation render a quote immediately
        # once every literal product/presentation selection is resolved.
        "quote_ready": not unresolved,
        "requires_seller_review": True,
        "rejected_requests": rejected_requests,
        "persistent_record_created": True,
    }


async def execute_internal_tool(db: Session, name: str, args: dict, context: LeadContext) -> tuple[str, bool]:
    if name == "consultar_catalogo_papeleria":
        try:
            if not isinstance(args, dict):
                raise ValueError("Invalid stationery catalog arguments")
            return json.dumps(
                _consult_stationery_catalog(db, context, args),
                ensure_ascii=False,
                separators=(",", ":"),
            ), False
        except (ValidationError, LeadCaptureError, ValueError) as exc:
            return f"Error: {exc}", True
    if name == "create_restaurant_order":
        try:
            # Playground and WhatsApp both use the same tenant-scoped conversation
            # context. The conversation channel is the origin; it is not a
            # reason to reject an otherwise valid restaurant order.
            validate_lead_context(db, context)
            if (
                context.channel not in _RESTAURANT_ORDER_CHANNELS
                or not isinstance(args, dict)
                or set(args) - _RESTAURANT_ORDER_ARGUMENTS
                or not {"modality", "items"}.issubset(args)
            ):
                raise ValueError("Invalid restaurant order context")
            items = args.get("items")
            if not isinstance(items, list) or not items:
                raise ValueError("At least one item is required")
            # A legacy payment_method must not change idempotency identity and
            # create a second copy of the same conversational order.
            idempotency_args = {key: value for key, value in args.items() if key != "payment_method"}
            normalized = json.dumps(idempotency_args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            namespace = "whatsapp" if context.channel in {"whatsapp", "whatsapp_cloud"} else context.channel
            key = f"{namespace}:{context.conversation_id}:{hashlib.sha256(normalized.encode()).hexdigest()}"
            phone = args.get("customer_phone") or trusted_whatsapp_phone(db, context)
            order_items = resolve_whatsapp_items(db, context.client_id, items)
            order = create_order(
                db,
                client_id=context.client_id,
                # Keep the existing operational source so pending-payment
                # visibility and payment verification continue to use the
                # established conversational-order path. The true channel
                # remains on Conversation.channel.
                source="whatsapp",
                modality=args["modality"],
                items=order_items,
                customer_name=args.get("customer_name"),
                customer_phone=phone,
                address=args.get("address"),
                address_reference=args.get("address_reference"),
                # ``delivery_zone`` is accepted only for old serialized tool
                # calls; it is deliberately ignored for new orders.
                delivery_zone_name=None,
                # Legacy callers may still include payment_method.  It is
                # intentionally ignored: customer payments use the single
                # configured destination number.
                payment_method=None,
                conversation_id=context.conversation_id,
                idempotency_key=key,
            )
            return json.dumps({"ok": True, "order_number": order.order_number, "status": order.order_status, "payment_status": order.payment_status, "subtotal": str(order.subtotal), "total": str(order.total), "delivery_fee": str(order.delivery_fee), "amount_due_for_products": str(order.subtotal), "payment_details": _configured_payment_details(db, context.client_id)}, separators=(",", ":")), False
        except (LeadCaptureError, ValueError, HTTPException) as exc:
            return f"Error: {getattr(exc, 'detail', str(exc))}", True
    if name == "report_restaurant_payment":
        try:
            validate_lead_context(db, context)
            if not isinstance(args, dict) or set(args) != {"operation_id", "amount"}:
                raise ValueError("The payment operation and amount are required")
            operation_id = str(args["operation_id"]).strip()
            if not operation_id or len(operation_id) > 180:
                raise ValueError("Invalid payment operation")
            try:
                amount = Decimal(str(args["amount"]))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise ValueError("Invalid payment amount") from exc
            if amount <= 0:
                raise ValueError("Invalid payment amount")
            pending_orders = db.scalars(
                select(RestaurantOrder)
                .where(
                    RestaurantOrder.client_id == context.client_id,
                    RestaurantOrder.conversation_id == context.conversation_id,
                    RestaurantOrder.source == "whatsapp",
                    RestaurantOrder.order_status == "pending_payment",
                    RestaurantOrder.payment_status == "pending",
                )
                .order_by(RestaurantOrder.created_at.desc())
            ).all()
            if not pending_orders:
                raise ValueError("There is no pending restaurant order for this conversation")
            matching_amount = [order for order in pending_orders if Decimal(order.subtotal) == amount]
            if len(pending_orders) == 1:
                order = pending_orders[0]
            elif len(matching_amount) == 1:
                order = matching_amount[0]
            else:
                raise ValueError("The payment report does not identify one pending restaurant order")
            used_operation = db.scalar(
                select(RestaurantOrder.id).where(
                    RestaurantOrder.client_id == context.client_id,
                    RestaurantOrder.id != order.id,
                    func.lower(func.btrim(RestaurantOrder.payment_reference)) == operation_id.casefold(),
                )
            )
            used_notification = db.scalar(
                select(PaymentNotification.id).where(
                    PaymentNotification.client_id == context.client_id,
                    func.lower(func.btrim(PaymentNotification.external_operation_id)) == operation_id.casefold(),
                )
            )
            if used_operation or used_notification:
                raise ValueError("This payment operation has already been used")
            order.payment_reference = operation_id
            order.reported_payment_amount = amount
            order.receipt_submitted = True
            order.payment_reported_at = order.payment_reported_at or now_utc()
            order.payment_review_status = "review"
            order.payment_rejection_reason = None
            db.commit()
            return json.dumps(
                {
                    "ok": True,
                    "order_number": order.order_number,
                    "status": order.order_status,
                    "payment_status": order.payment_status,
                    "payment_review_status": order.payment_review_status,
                    "reported_operation_id": operation_id,
                    "reported_amount": str(amount),
                },
                separators=(",", ":"),
            ), False
        except (LeadCaptureError, ValueError, HTTPException) as exc:
            return f"Error: {getattr(exc, 'detail', str(exc))}", True
    if name == "consultar_disponibilidad":
        try:
            if not isinstance(args, dict):
                raise CalendarError("Invalid calendar arguments")
            result = await availability(
                db,
                context,
                date=str(args.get("date") or ""),
                part_of_day=args.get("part_of_day"),
            )
            return json.dumps(result, ensure_ascii=False, separators=(",", ":")), False
        except (CalendarError, ValueError) as exc:
            return f"Error: {exc}", True
    if name == "crear_cita":
        try:
            if not isinstance(args, dict):
                raise CalendarError("Invalid calendar arguments")
            _require_latest_user_evidence(db, context, args.get("confirmation_evidence"))
            result = await create_appointment(db, context, start_iso=str(args.get("start_iso") or ""))
            return json.dumps(result, ensure_ascii=False, separators=(",", ":")), False
        except (CalendarError, ValueError) as exc:
            return f"Error: {exc}", True
    if name == "reprogramar_cita":
        try:
            if not isinstance(args, dict):
                raise CalendarError("Invalid calendar arguments")
            _require_latest_user_evidence(db, context, args.get("confirmation_evidence"))
            result = await reschedule_appointment(db, context, start_iso=str(args.get("start_iso") or ""))
            return json.dumps(result, ensure_ascii=False, separators=(",", ":")), False
        except (CalendarError, ValueError) as exc:
            return f"Error: {exc}", True
    if name == "cancelar_cita":
        try:
            if not isinstance(args, dict):
                raise CalendarError("Invalid calendar arguments")
            _require_latest_user_evidence(db, context, args.get("confirmation_evidence"))
            result = await cancel_appointment(db, context)
            return json.dumps(result, ensure_ascii=False, separators=(",", ":")), False
        except (CalendarError, ValueError) as exc:
            return f"Error: {exc}", True
    if name == "notify_sales_advisor":
        try:
            evidence = args.get("consent_evidence") if isinstance(args, dict) else None
            if not isinstance(evidence, str) or set(args) != {"consent_evidence"}:
                raise LeadHandoffError("Only consent_evidence is accepted")
            result = await notify_sales_advisor(db, context, evidence)
            return json.dumps(result, separators=(",", ":")), False
        except (LeadHandoffError, ValueError) as exc:
            return f"Error: {exc}", True
    if name != "create_or_update_lead":
        return f"Error: unknown internal tool '{name}'", True
    try:
        tool_payload = LeadToolInput.model_validate(args)
        _validate_user_evidence(db, context, tool_payload)
        client = db.scalar(
            select(Client).where(
                Client.id == context.client_id,
                Client.agency_id == context.agency_id,
            )
        )
        if "budget" in tool_payload.model_fields_set and tool_payload.budget is not None:
            if client and budget_needs_clarification(client.industry, tool_payload.budget):
                return json.dumps(
                    {
                        "ok": False,
                        "skipped": True,
                        "reason": "budget_needs_clarification",
                        "instruction": (
                            "The stated budget is clearly implausible for this business context. "
                            "Do not save it as a real budget. Ask one brief clarification question."
                        ),
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                ), False
        if "notes" in tool_payload.model_fields_set and tool_payload.notes is not None:
            if client and notes_need_clarification(client.industry, tool_payload.notes):
                return json.dumps(
                    {
                        "ok": False,
                        "skipped": True,
                        "reason": "qualification_value_needs_clarification",
                        "instruction": (
                            "The stated purchase horizon is clearly implausible. Do not save it as a real "
                            "qualification fact. Ask one brief clarification question."
                        ),
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                ), False
        payload = LeadCaptureInput.model_validate(tool_payload.model_dump(exclude={"evidence"}))
        result = create_or_update_lead(db, context, payload)
    except LeadIdentityRequired:
        return json.dumps(
            {
                "ok": False,
                "skipped": True,
                "reason": "identity_required",
                "instruction": "Do not mention lead storage. Continue answering the user's request normally.",
            },
            separators=(",", ":"),
        ), False
    except (LeadCaptureError, ValueError) as exc:
        return f"Error: {exc}", True
    return json.dumps(
        {
            "ok": True,
            "created": result.created,
            "updated_fields": result.updated_fields,
        },
        separators=(",", ":"),
    ), False
