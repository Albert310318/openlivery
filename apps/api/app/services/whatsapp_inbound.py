"""Channel-agnostic inbound WhatsApp pipeline.

Shared by the Baileys bridge endpoint and the Cloud API webhook: dedupe by
external message id, find or create the conversation, resolve media into text,
store the visitor message, and produce the AI reply unless a human operator has
taken over. The caller is responsible for actually delivering the reply.
"""

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import String, select
from sqlalchemy.orm import Session, selectinload

from ..config import trial_activation_eligible_since
from ..models import Agent, Conversation, Message, now_utc
from .knowledge import build_system_prompt, retrieve_knowledge
from .ai import Completion
from .leads import ensure_whatsapp_contact_lead, lead_context_from_conversation
from .media import describe_image, transcribe_audio
from .payment_reviews import attach_payment_receipt
from .providers import resolve_agent_credentials, resolve_provider_credentials
from .restaurant import is_restaurant_client
from .stationery_access import authorize_stationery_inbound_sender
from .stationery_quotation_bridge import draft_quotation_for_seller
from .stationery_quotation_conversation import handle_stationery_text, requests_public_quote_link
from .stationery_public_review import correct_public_line, review_summary
from ..models_stationery_quotations import StationeryQuotation
from ..config import get_settings
from ..security import stationery_quote_path
from .subscriptions import prepare_activation_delivery
from .tools import run_completion
from .tools.runner import stationery_whatsapp_draft_quote, stationery_whatsapp_quote
from .usage import record_usage
from .welcome_flyer import create_welcome_flyer_message, flyer_transport_payload

logger = logging.getLogger(__name__)


@dataclass
class InboundMessage:
    external_message_id: str
    external_chat_id: str
    trusted_sender_jid: str | None = None
    sender_name: str | None = None
    text: str = ""
    message_timestamp: datetime | None = None
    is_historical: bool = False
    media_kind: str | None = None
    media_bytes: bytes | None = None
    media_mime: str | None = None
    media_filename: str | None = None
    # Informational only.  Authorization always uses the transport sender.
    is_forwarded: bool = False


@dataclass
class InboundResult:
    accepted: bool
    reply: str | None = None
    conversation_id: uuid.UUID | None = None
    mode: str | None = None
    outbound_message_id: uuid.UUID | None = None
    delivery_id: uuid.UUID | None = None
    welcome_flyer_message_id: uuid.UUID | None = None
    welcome_flyer_data: str | None = None
    welcome_flyer_mime: str | None = None
    welcome_flyer_caption: str | None = None


LUCIA_NEW_SESSION_AFTER = timedelta(hours=12)
LUCIA_INTRO = "Hola, soy Lucía, asesora virtual de Chiclayo Tours 😊"


def _automation_block_reason(inbound: InboundMessage) -> str | None:
    if inbound.is_historical:
        return "historical_event"
    cutoff = trial_activation_eligible_since()
    if cutoff is None:
        return "missing_or_invalid_cutoff"
    if inbound.message_timestamp is None:
        return "missing_message_timestamp"
    if inbound.message_timestamp.tzinfo is None or inbound.message_timestamp.utcoffset() is None:
        return "invalid_message_timestamp"
    if inbound.message_timestamp.astimezone(cutoff.tzinfo) < cutoff:
        return "message_before_cutoff"
    return None


def _starts_new_lucia_session(conversation: Conversation | None, agent: Agent, received_at: datetime) -> bool:
    if agent.client.name != "Chiclayo Tours" or not agent.name.startswith("Lucía"):
        return False
    return conversation is None or received_at - conversation.updated_at >= LUCIA_NEW_SESSION_AFTER


def _with_lucia_session_intro(text: str, should_introduce: bool) -> str:
    if not should_introduce or "soy lucía" in text.casefold():
        return text
    return f"{LUCIA_INTRO}\n\n{text}"


def _media_placeholder(kind: str) -> str:
    if kind == "image":
        return "[El cliente envió una imagen]"
    if kind == "document":
        return "[El cliente envió un documento]"
    return "[El cliente envió una nota de voz]"


def stationery_inbound_is_rejected(db: Session, channel, inbound: InboundMessage) -> bool:
    """Fail closed for stationery before any conversation or content work."""

    authorization = authorize_stationery_inbound_sender(
        db,
        channel.client_id,
        external_chat_id=inbound.external_chat_id,
        trusted_sender_jid=inbound.trusted_sender_jid,
    )
    return authorization.is_stationery_client and authorization.seller is None


def assigned_channel_agent(db: Session, channel) -> Agent | None:
    """Return the channel's own active tenant agent, never a client fallback."""

    return db.scalar(select(Agent).where(
        Agent.id == channel.agent_id,
        Agent.client_id == channel.client_id,
        Agent.agency_id == channel.agency_id,
        Agent.is_active.is_(True),
    ))


async def _inbound_content(db: Session, agent: Agent, inbound: InboundMessage) -> str:
    """Resolve the effective user text, transcribing/describing media when the
    agent's capabilities allow it. Best-effort: falls back to a placeholder."""
    text = (inbound.text or "").strip()
    if not inbound.media_kind:
        return text
    if not inbound.media_bytes:
        return text or _media_placeholder(inbound.media_kind)
    enabled = (inbound.media_kind == "image" and agent.image_enabled) or (
        inbound.media_kind == "audio" and agent.audio_enabled
    )
    credentials = resolve_provider_credentials(db, agent.agency_id, "openai")
    if not enabled or not credentials:
        return text or _media_placeholder(inbound.media_kind)
    try:
        data = inbound.media_bytes
        base_url, api_key = credentials
        if inbound.media_kind == "image":
            model = agent.image_model.strip() or agent.model.strip()
            instruction = (
                "Describe con detalle el contenido de esta imagen para que un asistente pueda responder al cliente."
                + (f" El cliente escribió: {text}" if text else "")
            )
            description = await describe_image(base_url, api_key, model, data, inbound.media_mime or "image/jpeg", instruction)
            return (f"{text}\n\n" if text else "") + f"[Imagen recibida] {description}"
        model = agent.audio_model.strip() or "whisper-1"
        transcript = await transcribe_audio(base_url, api_key, model, data, "audio.ogg", inbound.media_mime or "audio/ogg")
        return (f"{text}\n\n" if text else "") + (transcript or _media_placeholder("audio"))
    except (HTTPException, ValueError):
        return text or _media_placeholder(inbound.media_kind)


async def process_inbound(
    db: Session,
    channel,
    inbound: InboundMessage,
    *,
    conversation_channel: str,
    channel_fk_field: str,
    activation_channel: str | None = None,
    stationery_document_adapter: object | None = None,
) -> InboundResult:
    """Run the shared pipeline for one inbound message.

    ``channel`` is a WhatsAppChannel or WhatsAppCloudChannel; both expose the
    same fields used here. ``conversation_channel`` and ``channel_fk_field``
    select the Conversation channel label and FK column for the caller.
    """
    agent = assigned_channel_agent(db, channel)
    if agent is None:
        logger.warning("Rejected inbound message for unavailable assigned channel agent")
        return InboundResult(accepted=False, mode="assigned_agent_unavailable")

    stationery_authorization = authorize_stationery_inbound_sender(
        db,
        channel.client_id,
        external_chat_id=inbound.external_chat_id,
        trusted_sender_jid=inbound.trusted_sender_jid,
    )
    if stationery_authorization.is_stationery_client and stationery_authorization.seller is None:
        # Do not create a conversation/message, retrieve media, invoke an AI
        # provider, or prepare an outbound delivery for an unauthorized sender.
        logger.warning("Rejected unauthorized stationery inbound message")
        return InboundResult(accepted=False, mode="stationery_unauthorized")

    if stationery_authorization.is_stationery_client:
        # Seller commands can be handled before the generic conversation
        # branch (for public-link requests), so dedupe them here as well.
        existing_stationery = db.scalar(
            select(Message).join(Conversation).where(
                getattr(Conversation, channel_fk_field) == channel.id,
                Message.external_message_id == inbound.external_message_id,
            )
        )
        if existing_stationery:
            return InboundResult(accepted=False, conversation_id=existing_stationery.conversation_id, mode="stationery_duplicate")
        seller = stationery_authorization.seller
        # Public-link requests and their review/approval commands are always
        # bound to this authenticated seller and tenant.
        review = re.fullmatch(r"\s*REVISAR\s+(MV-[0-9A-Fa-f]{8})\s*", inbound.text or "", re.I)
        correction = re.fullmatch(r"\s*CORREGIR\s+(MV-[0-9A-Fa-f]{8})\s+(\d+)\s+(CODIGO|CANTIDAD|PRESENTACION)\s+(.+?)\s*", inbound.text or "", re.I)
        if review or correction:
            reply = review_summary(db, channel.client_id, seller.id, review.group(1)) if review else correct_public_line(
                db, channel.client_id, seller.id, correction.group(1), int(correction.group(2)), correction.group(3), correction.group(4)
            )
            db.commit()
            return InboundResult(accepted=True, reply=reply, mode="stationery_public_review")
        product_confirmation = re.fullmatch(r"\s*(?:CONFIRMAR|CONFIRMO)\s+PRODUCTOS(?:\s+(MV-[0-9A-Fa-f]{8}))?\s*", inbound.text or "", re.I)
        public_quote = None
        if product_confirmation and product_confirmation.group(1):
            prefix = product_confirmation.group(1).split("-", 1)[1]
            public_quote = db.scalar(select(StationeryQuotation).where(
                StationeryQuotation.client_id == channel.client_id,
                StationeryQuotation.seller_id == seller.id,
                StationeryQuotation.id.cast(String).ilike(prefix + "%"),
            ).order_by(StationeryQuotation.created_at.desc()).limit(1))
        elif not inbound.media_kind:
            public_quote = db.scalar(select(StationeryQuotation).where(
                StationeryQuotation.client_id == channel.client_id,
                StationeryQuotation.seller_id == seller.id,
                StationeryQuotation.status.in_({"buyer_data_pending", "buyer_data_confirmation", "ready_for_approval", "approved", "sent"}),
            ).order_by(StationeryQuotation.created_at.desc()).limit(1))
        if public_quote is not None:
            reply = await handle_stationery_text(
                db, client_id=channel.client_id, seller_id=seller.id, quotation_id=public_quote.id,
                text=inbound.text, channel_key=f"{conversation_channel}:{channel.id}", adapter=stationery_document_adapter,
            )
            db.commit()
            return InboundResult(accepted=True, reply=reply, mode="stationery_public_approval")
        if not inbound.media_kind and requests_public_quote_link(inbound.text):
            path = stationery_quote_path(str(seller.id), str(channel.client_id))
            return InboundResult(accepted=True, reply=f"Este es tu enlace personal para clientes: {get_settings().frontend_url.rstrip('/')}{path}", mode="stationery_quote_link")

    fk_column = getattr(Conversation, channel_fk_field)
    received_at = now_utc()

    existing = db.scalar(
        select(Message)
        .join(Conversation)
        .where(
            fk_column == channel.id,
            Message.external_message_id == inbound.external_message_id,
        )
    )
    if existing:
        return InboundResult(
            accepted=False, conversation_id=existing.conversation_id,
            mode="stationery_duplicate" if stationery_authorization.is_stationery_client else None,
        )

    conversation = db.scalar(
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(
            fk_column == channel.id,
            Conversation.external_chat_id == inbound.external_chat_id,
        )
    )
    is_new_conversation = conversation is None
    new_lucia_session = _starts_new_lucia_session(conversation, agent, received_at)
    if not conversation:
        title = (inbound.sender_name or inbound.external_chat_id.split("@")[0])[:240]
        conversation = Conversation(
            agency_id=channel.agency_id,
            client_id=channel.client_id,
            agent_id=channel.agent_id,
            external_chat_id=inbound.external_chat_id,
            contact_name=inbound.sender_name,
            title=title,
            channel=conversation_channel,
            **{channel_fk_field: channel.id},
        )
        db.add(conversation)
        db.flush()
    elif stationery_authorization.is_stationery_client and conversation.agent_id != agent.id:
        # A seller's V10 draft is bound to the channel agent that owns the
        # conversation.  Do not let a later channel reassignment reuse it.
        return InboundResult(accepted=False, conversation_id=conversation.id, mode="stationery_agent_mismatch")
    elif inbound.sender_name:
        conversation.contact_name = inbound.sender_name

    content = await _inbound_content(db, agent, inbound)
    if inbound.media_kind == "image" and inbound.media_bytes:
        attach_payment_receipt(
            db,
            conversation_id=conversation.id,
            data=inbound.media_bytes,
            filename="whatsapp-comprobante",
            mime=inbound.media_mime or "image/jpeg",
        )
    visitor_message = Message(
        conversation_id=conversation.id,
        role="user",
        content=content,
        sender_type="visitor",
        sender_name=inbound.sender_name or "WhatsApp contact",
        external_message_id=inbound.external_message_id,
    )
    conversation.updated_at = now_utc()
    db.add(visitor_message)
    db.commit()
    blocked_reason = _automation_block_reason(inbound)
    # Authorized stationery sellers use the deterministic V10 engine below;
    # unlike general AI automation it has no provider side effect and must not
    # be skipped merely because an older bridge omitted a timestamp.
    if blocked_reason and not stationery_authorization.is_stationery_client:
        logger.warning(
            "Inbound automation skipped: reason=%s external_message_id=%s",
            blocked_reason,
            inbound.external_message_id,
        )
        return InboundResult(
            accepted=True,
            conversation_id=conversation.id,
            mode="historical" if inbound.is_historical else "ineligible",
        )
    lead_context = lead_context_from_conversation(
        conversation,
        trusted_sender_jid=inbound.trusted_sender_jid,
    )
    restaurant_mode = is_restaurant_client(agent.client)
    if not restaurant_mode:
        try:
            ensure_whatsapp_contact_lead(db, lead_context)
            db.commit()
        except Exception:
            logger.exception("Could not ensure WhatsApp lead for conversation_id=%s", conversation.id)
            db.rollback()

    if conversation.mode == "human":
        return InboundResult(accepted=True, conversation_id=conversation.id, mode="human")

    stationery_mode = stationery_authorization.is_stationery_client
    stationery_command = " ".join((content or "").upper().split())
    completion = None
    if stationery_mode and not inbound.media_kind:
        marker = f"WhatsApp quotation draft:{conversation.id}"
        quote = db.scalar(select(StationeryQuotation).where(
            StationeryQuotation.client_id == channel.client_id,
            StationeryQuotation.seller_id == stationery_authorization.seller.id,
            StationeryQuotation.original_text == marker,
        ).order_by(StationeryQuotation.created_at.desc()).limit(1))
        if stationery_command in {"LISTO", "COTIZAR"}:
            try:
                quote = draft_quotation_for_seller(db, context=lead_context, seller_id=stationery_authorization.seller.id)
                completion = Completion(
                    review_summary(db, channel.client_id, stationery_authorization.seller.id, f"MV-{str(quote.id).split('-')[0].upper()}"), 0, 0,
                )
            except Exception:
                completion = Completion("Aún no hay productos cotizados o falta seleccionar una presentación. Envía o corrige la lista antes de escribir LISTO.", 0, 0)
        elif quote is not None:
            response = await handle_stationery_text(
                db, client_id=channel.client_id, seller_id=stationery_authorization.seller.id,
                quotation_id=quote.id, text=content,
                channel_key=f"{conversation_channel}:{channel.id}", adapter=stationery_document_adapter,
            )
            completion = Completion(response, 0, 0)
        elif stationery_command in {"CONFIRMAR PRODUCTOS", "CONFIRMO PRODUCTOS", "CONFIRMO", "CONFIRMAR"}:
            completion = Completion("No puedo confirmar una cotización sin productos. Envía primero la lista para cotizarla.", 0, 0)
        else:
            completion = await stationery_whatsapp_quote(db, lead_context, content)

    credentials = resolve_agent_credentials(db, agent)
    if completion is None and (not agent.is_active or not credentials or not agent.model.strip()):
        channel.last_error = "A message was received, but the assigned agent is not ready (model or provider key missing)."
        channel.updated_at = now_utc()
        db.commit()
        return InboundResult(accepted=True, conversation_id=conversation.id, mode="ai")

    knowledge = await retrieve_knowledge(db, agent, content) if completion is None else None
    db.refresh(conversation)
    history = db.scalars(
        select(Message)
        .where(Message.conversation_id == conversation.id)
        .order_by(Message.created_at.desc())
        .limit(agent.memory_limit)
    ).all()
    history = list(reversed(history))
    messages = [
        {"role": "system", "content": build_system_prompt(agent, knowledge.text, db) if knowledge else ""},
        *[{"role": item.role, "content": item.content} for item in history],
    ]
    base_url, api_key = credentials or ("", "")
    try:
        if completion is None:
            completion = await run_completion(
                db, agent, base_url, api_key, messages, tool_context=lead_context,
                temperature=agent.temperature, max_tokens=agent.max_tokens,
            )
    except Exception as exc:
        channel.last_error = f"Message received, but the agent could not reply: {str(exc)[:400]}"
        channel.updated_at = now_utc()
        db.commit()
        return InboundResult(accepted=True, conversation_id=conversation.id, mode="ai")

    db.refresh(conversation)
    if conversation.mode == "human":
        return InboundResult(accepted=True, conversation_id=conversation.id, mode="human")

    reply_text = _with_lucia_session_intro(completion.text, new_lucia_session)
    outbound = Message(
        conversation_id=conversation.id,
        role="assistant",
        content=reply_text,
        sources=knowledge.sources if knowledge else [],
        tool_calls=completion.tool_calls,
        sender_type="ai",
        sender_name=agent.name,
    )
    record_usage(db, agent.agency_id, agent.id, agent.provider, agent.model.strip(), completion)
    conversation.updated_at = now_utc()
    channel.last_error = None
    db.add(outbound)
    flyer_message = create_welcome_flyer_message(db, conversation, only_new=is_new_conversation)
    delivery_id = None
    if activation_channel == "whatsapp_qr":
        # The assistant message and its PREPARED evidence must become visible
        # together, before the caller starts the network send.
        db.flush()
        delivery = prepare_activation_delivery(
            db,
            client_id=channel.client_id,
            message_id=outbound.id,
            whatsapp_channel_id=channel.id,
            recipient=inbound.external_chat_id,
            trusted_recipient=inbound.trusted_sender_jid,
            source_message_timestamp=inbound.message_timestamp,
        )
        db.add(delivery)
        db.flush()
        delivery_id = delivery.id
    db.commit()
    flyer_payload = flyer_transport_payload(flyer_message) if flyer_message and conversation_channel.startswith("whatsapp") else None
    return InboundResult(
        accepted=True,
        reply=reply_text,
        conversation_id=conversation.id,
        mode="ai",
        outbound_message_id=outbound.id,
        delivery_id=delivery_id,
        welcome_flyer_message_id=flyer_payload["message_id"] if flyer_payload else None,
        welcome_flyer_data=flyer_payload["data"] if flyer_payload else None,
        welcome_flyer_mime=flyer_payload["mime"] if flyer_payload else None,
        welcome_flyer_caption=flyer_payload["caption"] if flyer_payload else None,
    )
