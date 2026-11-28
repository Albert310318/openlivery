import base64
import binascii
import hmac
import json
import uuid
from dataclasses import asdict

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..config import get_settings
from ..database import get_db
from ..deps import get_current_user
from ..models import Agent, Client, Conversation, Message, User, WhatsAppChannel, now_utc
from ..models_stationery_access import StationeryClientAdmin
from ..schemas import (
    WhatsAppChannelOut,
    WhatsAppChannelUpdate,
    WhatsAppChannelTestModeUpdate,
    WhatsAppActivationFailure,
    WhatsAppInbound,
    WhatsAppInboundResult,
    WhatsAppInternalAuth,
    WhatsAppInternalStatus,
    WhatsAppOutboundConfirm,
)
from ..security import decrypt_secret, encrypt_secret
from ..services.subscriptions import (
    TrialActivationError,
    confirm_activation_delivery,
    ensure_trial_started,
    resolve_activation_transport_failure,
)
from ..services.whatsapp import bridge_command
from ..services.whatsapp_inbound import InboundMessage, process_inbound, stationery_inbound_is_rejected
from ..services.stationery_quotation_delivery import QrWhatsAppDocumentAdapter
from ..services.stationery_access import StationeryAdminDenied, require_stationery_client_admin
from ..services.whatsapp_qr_test_mode import (
    PAPELERIA_MV_AGENT_ID,
    PAPELERIA_MV_CLIENT_ID,
    is_active_test_channel,
    record_test_receipt,
)


router = APIRouter(prefix="/whatsapp", tags=["WhatsApp"])
internal_router = APIRouter(prefix="/internal/whatsapp", tags=["WhatsApp internal"])


def _client_for_channel_user(db: Session, user: User, client_id: uuid.UUID) -> Client:
    """Resolve a channel tenant without letting an agency peer select a stationery client."""

    client = db.get(Client, client_id)
    if client is None:
        raise HTTPException(status_code=404, detail="Client not found")
    if user.is_vendiq_admin:
        return client

    is_stationery_client = db.scalar(
        select(StationeryClientAdmin.client_id)
        .where(StationeryClientAdmin.client_id == client_id)
        .limit(1)
    ) is not None
    if is_stationery_client:
        try:
            return require_stationery_client_admin(db, user, client_id)
        except StationeryAdminDenied as exc:
            raise HTTPException(status_code=404, detail="Client not found") from exc

    if client.agency_id != user.agency_id:
        raise HTTPException(status_code=404, detail="Client not found")
    if getattr(user, "restaurant_client_id", None) and client.id != user.restaurant_client_id:
        raise HTTPException(status_code=404, detail="Client not found")
    return client


def _channel_for_user(db: Session, user: User, client_id: uuid.UUID) -> WhatsAppChannel:
    client = _client_for_channel_user(db, user, client_id)
    query = select(WhatsAppChannel).where(
        WhatsAppChannel.client_id == client.id,
        WhatsAppChannel.agency_id == client.agency_id,
    )
    channel = db.scalar(query)
    if not channel:
        raise HTTPException(status_code=404, detail="This client does not have WhatsApp configured yet")
    return channel


def _public_channel(channel: WhatsAppChannel) -> dict:
    qr_code = decrypt_secret(channel.encrypted_qr) if channel.encrypted_qr else None
    return {
        "id": channel.id,
        "client_id": channel.client_id,
        "agent_id": channel.agent_id,
        "status": channel.status,
        "phone_number": channel.phone_number,
        "display_name": channel.display_name,
        "qr_code": qr_code,
        "last_error": channel.last_error,
        "is_enabled": channel.is_enabled,
        "test_mode_enabled": is_active_test_channel(channel),
        "has_session": bool(channel.encrypted_auth_state),
        "last_connected_at": channel.last_connected_at,
        "created_at": channel.created_at,
        "updated_at": channel.updated_at,
    }


def _require_bridge(x_bridge_token: str | None = Header(default=None)) -> None:
    expected = get_settings().whatsapp_bridge_token
    if not x_bridge_token or not hmac.compare_digest(x_bridge_token, expected):
        raise HTTPException(status_code=401, detail="Invalid internal token")


def _internal_channel(db: Session, channel_id: uuid.UUID) -> WhatsAppChannel:
    channel = db.scalar(
        select(WhatsAppChannel)
        .options(joinedload(WhatsAppChannel.agent).joinedload(Agent.client))
        .where(WhatsAppChannel.id == channel_id)
    )
    if not channel:
        raise HTTPException(status_code=404, detail="Channel not found")
    return channel


@router.get("/channels/{client_id}", response_model=WhatsAppChannelOut)
def get_channel(client_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _public_channel(_channel_for_user(db, user, client_id))


@router.put("/channels/{client_id}", response_model=WhatsAppChannelOut)
def configure_channel(
    client_id: uuid.UUID,
    payload: WhatsAppChannelUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    client = _client_for_channel_user(db, user, client_id)
    agent_query = select(Agent).where(
        Agent.id == payload.agent_id,
        Agent.client_id == client.id,
        Agent.agency_id == client.agency_id,
        Agent.is_active.is_(True),
    )
    agent = db.scalar(agent_query)
    if not agent:
        raise HTTPException(status_code=400, detail="Select an active agent that belongs to this client")
    channel = db.scalar(select(WhatsAppChannel).where(WhatsAppChannel.client_id == client.id))
    if channel:
        # Re-assignment always requires a fresh, explicit test-mode decision.
        # A previously enabled flag must never follow an agent change.
        if channel.agent_id != agent.id:
            channel.test_mode_enabled = False
        channel.agent_id = agent.id
        channel.is_enabled = True
    else:
        channel = WhatsAppChannel(agency_id=client.agency_id, client_id=client.id, agent_id=agent.id)
        db.add(channel)
    db.commit()
    db.refresh(channel)
    return _public_channel(channel)


@router.put("/channels/{client_id}/test-mode", response_model=WhatsAppChannelOut)
def configure_papeleria_mv_test_mode(
    client_id: uuid.UUID,
    payload: WhatsAppChannelTestModeUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Explicit, fail-closed control for the single approved QR test channel.

    Enabling is allowed only while disconnected, so the bridge obtains the
    gate before a QR session can receive media.  Disabling never replays the
    receipts captured while the gate was enabled.
    """

    if client_id != PAPELERIA_MV_CLIENT_ID:
        raise HTTPException(status_code=404, detail="Client not found")
    client = db.get(Client, client_id)
    if client is None:
        raise HTTPException(status_code=404, detail="Client not found")
    if not user.is_vendiq_admin:
        try:
            # This endpoint deliberately does not fall back to same-agency
            # channel access: it is restricted to an explicit stationery
            # client administrator.
            client = require_stationery_client_admin(db, user, client_id)
        except StationeryAdminDenied as exc:
            raise HTTPException(status_code=404, detail="Client not found") from exc
    channel = db.scalar(
        select(WhatsAppChannel).where(
            WhatsAppChannel.client_id == client.id,
            WhatsAppChannel.agency_id == client.agency_id,
        )
    )
    if channel is None:
        raise HTTPException(status_code=404, detail="This client does not have WhatsApp configured yet")
    if channel.agent_id != PAPELERIA_MV_AGENT_ID:
        raise HTTPException(status_code=409, detail="The QR channel is not assigned to the approved test agent")
    agent = db.scalar(
        select(Agent.id).where(
            Agent.id == PAPELERIA_MV_AGENT_ID,
            Agent.client_id == client.id,
            Agent.agency_id == client.agency_id,
            Agent.is_active.is_(True),
        )
    )
    if agent is None:
        raise HTTPException(status_code=409, detail="The approved test agent is unavailable")
    if payload.enabled and channel.status not in {"disconnected", "error"}:
        raise HTTPException(status_code=409, detail="Disconnect the QR channel before enabling test mode")
    channel.test_mode_enabled = payload.enabled
    channel.updated_at = now_utc()
    db.commit()
    db.refresh(channel)
    return _public_channel(channel)


@router.post("/channels/{client_id}/connect", response_model=WhatsAppChannelOut)
async def connect_channel(client_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    channel = _channel_for_user(db, user, client_id)
    # Papeleria MV's controlled QR trial is fail-closed.  This check must stay
    # before any state mutation or bridge call: otherwise an administrator
    # could obtain a QR session in the interval between channel assignment and
    # explicit test-mode activation.
    if channel.client_id == PAPELERIA_MV_CLIENT_ID and not is_active_test_channel(channel):
        raise HTTPException(
            status_code=409,
            detail="Enable the Papeleria MV QR test mode with the approved agent before connecting",
        )
    channel.status = "connecting"
    channel.last_error = None
    channel.is_enabled = True
    db.commit()
    try:
        await bridge_command("POST", f"/channels/{channel.id}/connect")
    except HTTPException as exc:
        channel.status = "error"
        channel.last_error = exc.detail
        db.commit()
        raise
    db.refresh(channel)
    return _public_channel(channel)


@router.post("/channels/{client_id}/disconnect", response_model=WhatsAppChannelOut)
async def disconnect_channel(client_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    channel = _channel_for_user(db, user, client_id)
    await bridge_command("POST", f"/channels/{channel.id}/disconnect")
    db.refresh(channel)
    return _public_channel(channel)


@internal_router.get("/channels", dependencies=[Depends(_require_bridge)])
def restorable_channels(db: Session = Depends(get_db)):
    channels = db.scalars(
        select(WhatsAppChannel).where(
            WhatsAppChannel.is_enabled.is_(True),
            WhatsAppChannel.encrypted_auth_state.is_not(None),
        )
    ).all()
    return [{"id": str(item.id)} for item in channels]


@internal_router.get("/channels/{channel_id}", dependencies=[Depends(_require_bridge)])
def internal_channel(channel_id: uuid.UUID, db: Session = Depends(get_db)):
    channel = _internal_channel(db, channel_id)
    auth_state = json.loads(decrypt_secret(channel.encrypted_auth_state)) if channel.encrypted_auth_state else None
    return {
        "id": str(channel.id),
        "client_id": str(channel.client_id),
        "agent_id": str(channel.agent_id),
        "enabled": channel.is_enabled,
        "test_mode_enabled": is_active_test_channel(channel),
        "auth_state": auth_state,
    }


@internal_router.put("/channels/{channel_id}/auth", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(_require_bridge)])
def save_auth(channel_id: uuid.UUID, payload: WhatsAppInternalAuth, db: Session = Depends(get_db)):
    channel = _internal_channel(db, channel_id)
    channel.encrypted_auth_state = encrypt_secret(json.dumps(payload.auth_state, separators=(",", ":")))
    channel.updated_at = now_utc()
    db.commit()


@internal_router.delete("/channels/{channel_id}/auth", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(_require_bridge)])
def clear_auth(channel_id: uuid.UUID, db: Session = Depends(get_db)):
    channel = _internal_channel(db, channel_id)
    channel.encrypted_auth_state = None
    channel.encrypted_qr = None
    channel.phone_number = None
    channel.display_name = None
    channel.status = "disconnected"
    channel.last_error = None
    channel.is_enabled = False
    channel.updated_at = now_utc()
    db.commit()


@internal_router.put("/channels/{channel_id}/status", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(_require_bridge)])
def update_status(channel_id: uuid.UUID, payload: WhatsAppInternalStatus, db: Session = Depends(get_db)):
    channel = _internal_channel(db, channel_id)
    channel.status = payload.status
    if payload.phone_number is not None:
        channel.phone_number = payload.phone_number
    if payload.display_name is not None:
        channel.display_name = payload.display_name
    if payload.qr_code:
        channel.encrypted_qr = encrypt_secret(payload.qr_code)
    elif payload.status in {"connected", "disconnected", "error"}:
        channel.encrypted_qr = None
    channel.last_error = payload.error
    if payload.status == "connected":
        channel.last_connected_at = now_utc()
        channel.is_enabled = True
    channel.updated_at = now_utc()
    db.commit()


@internal_router.post(
    "/channels/{channel_id}/inbound",
    response_model=WhatsAppInboundResult,
    dependencies=[Depends(_require_bridge)],
)
async def inbound_message(channel_id: uuid.UUID, payload: WhatsAppInbound, db: Session = Depends(get_db)):
    channel = _internal_channel(db, channel_id)
    if not channel.is_enabled:
        raise HTTPException(status_code=409, detail="The channel is disconnected")

    # This is deliberately before InboundMessage construction, sender checks,
    # base64 decoding and the shared pipeline.  Test receipts cannot be
    # replayed: they are not conversations, evidence, or processing jobs.
    if is_active_test_channel(channel):
        record_test_receipt(
            db,
            channel=channel,
            external_message_id=payload.external_message_id,
            media_kind=payload.media_kind,
        )
        return {"accepted": True, "mode": "qr_test"}

    inbound = InboundMessage(
        external_message_id=payload.external_message_id,
        external_chat_id=payload.remote_jid,
        trusted_sender_jid=payload.trusted_sender_jid,
        message_timestamp=payload.message_timestamp,
        is_historical=payload.is_historical,
        sender_name=payload.sender_name,
        text=payload.text,
        media_kind=payload.media_kind,
        media_mime=payload.media_mime,
        media_filename=payload.media_filename,
    )
    # Avoid even decoding media for a rejected stationery sender.  The shared
    # pipeline repeats this check so all future callers remain protected.
    if stationery_inbound_is_rejected(db, channel, inbound):
        return {"accepted": False, "mode": "stationery_unauthorized"}

    if payload.media_base64:
        try:
            inbound.media_bytes = base64.b64decode(payload.media_base64)
        except (binascii.Error, ValueError):
            inbound.media_bytes = None
    result = await process_inbound(
        db,
        channel,
        inbound,
        conversation_channel="whatsapp",
        channel_fk_field="whatsapp_channel_id",
        activation_channel="whatsapp_qr",
        stationery_document_adapter=QrWhatsAppDocumentAdapter(channel.id),
    )
    return asdict(result)


@internal_router.post("/channels/{channel_id}/outbound-confirm", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(_require_bridge)])
def confirm_outbound(channel_id: uuid.UUID, payload: WhatsAppOutboundConfirm, db: Session = Depends(get_db)):
    if payload.delivery_id is not None:
        if payload.accepted_at is None:
            raise HTTPException(status_code=409, detail="Activation callback requires accepted_at")
        try:
            confirm_activation_delivery(
                db,
                delivery_id=payload.delivery_id,
                message_id=payload.message_id,
                whatsapp_channel_id=channel_id,
                external_message_id=payload.external_message_id,
                accepted_at=payload.accepted_at,
            )
            ensure_trial_started(db, payload.delivery_id)
        except TrialActivationError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return
    message = db.scalar(
        select(Message)
        .join(Conversation)
        .where(Message.id == payload.message_id, Conversation.whatsapp_channel_id == channel_id)
    )
    if not message:
        raise HTTPException(status_code=404, detail="Message not found")
    message.external_message_id = payload.external_message_id
    db.commit()


@internal_router.post("/channels/{channel_id}/activation-failure", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(_require_bridge)])
def activation_failure(channel_id: uuid.UUID, payload: WhatsAppActivationFailure, db: Session = Depends(get_db)):
    try:
        resolve_activation_transport_failure(
            db,
            delivery_id=payload.delivery_id,
            message_id=payload.message_id,
            whatsapp_channel_id=channel_id,
            state=payload.state,
        )
    except TrialActivationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
