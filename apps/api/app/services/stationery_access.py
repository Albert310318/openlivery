"""Fail-closed administration and authorization for stationery sellers.

This module is deliberately independent from WhatsApp handlers, catalog access,
quotation persistence, and AI providers.  A future inbound WhatsApp flow must
call ``authorize_stationery_message`` before any catalog or model operation.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Client, User
from ..models_stationery_access import StationeryAuthorizedSeller, StationeryClientAdmin


_PHONE_INPUT = re.compile(r"^[+0-9 ()-]+$")
_E164 = re.compile(r"^\+[1-9][0-9]{7,14}$")


class StationeryAccessError(ValueError):
    pass


class InvalidPhoneNumber(StationeryAccessError):
    pass


class StationeryAdminDenied(StationeryAccessError):
    pass


class DuplicateStationerySeller(StationeryAccessError):
    pass


class StationerySellerNotFound(StationeryAccessError):
    pass


@dataclass(frozen=True)
class StationeryInboundAuthorization:
    """Authorization result for a transport-authenticated inbound sender.

    ``is_stationery_client`` deliberately comes from the explicit Stage 1
    client/admin assignment.  It must never be inferred from a display name,
    message text, or an identifier supplied by the sender.
    """

    is_stationery_client: bool
    seller: StationeryAuthorizedSeller | None


def normalize_e164(value: str) -> str:
    """Return canonical E.164 or reject malformed/ambiguous input."""

    if not isinstance(value, str):
        raise InvalidPhoneNumber("invalid international phone number")
    raw = value.strip()
    if not raw or not _PHONE_INPUT.fullmatch(raw) or raw.count("+") > 1 or ("+" in raw and not raw.startswith("+")):
        raise InvalidPhoneNumber("invalid international phone number")
    digits = re.sub(r"[^0-9]", "", raw)
    normalized = f"+{digits}"
    if not _E164.fullmatch(normalized):
        raise InvalidPhoneNumber("phone number must be a valid E.164 number")
    return normalized


def create_stationery_client_admin(
    db: Session, client_id: uuid.UUID, user_id: uuid.UUID
) -> StationeryClientAdmin:
    """Create an explicit assignment only when admin and client share an agency."""

    client = db.get(Client, client_id)
    user = db.get(User, user_id)
    if client is None or user is None or user.role != "admin" or user.agency_id != client.agency_id:
        raise StationeryAdminDenied("administrator and client must belong to the same agency")
    existing = db.get(StationeryClientAdmin, (client_id, user_id))
    if existing is not None:
        return existing
    assignment = StationeryClientAdmin(client_id=client_id, user_id=user_id)
    db.add(assignment)
    db.flush()
    return assignment


def require_stationery_client_admin(
    db: Session, administrator: User, client_id: uuid.UUID
) -> Client:
    """Resolve an explicitly assigned same-agency administrator, or fail closed."""

    if administrator.role != "admin":
        raise StationeryAdminDenied("stationery client administrator required")
    client = db.get(Client, client_id)
    if client is None or client.agency_id != administrator.agency_id:
        raise StationeryAdminDenied("stationery client administrator required")
    assignment = db.get(StationeryClientAdmin, (client_id, administrator.id))
    if assignment is None:
        raise StationeryAdminDenied("stationery client administrator required")
    return client


def list_stationery_admin_clients(db: Session, administrator: User) -> list[Client]:
    """Return only clients explicitly assigned to this same-agency admin."""

    if administrator.role != "admin":
        return []
    return list(db.scalars(
        select(Client)
        .join(
            StationeryClientAdmin,
            StationeryClientAdmin.client_id == Client.id,
        )
        .where(
            StationeryClientAdmin.user_id == administrator.id,
            Client.agency_id == administrator.agency_id,
        )
        .order_by(Client.name, Client.id)
    ).all())


def register_stationery_seller(
    db: Session,
    administrator: User,
    client_id: uuid.UUID,
    *,
    name: str,
    whatsapp_number: str,
    is_active: bool = True,
) -> StationeryAuthorizedSeller:
    require_stationery_client_admin(db, administrator, client_id)
    clean_name = name.strip()
    if not clean_name or len(clean_name) > 160:
        raise StationeryAccessError("seller name is required")
    normalized = normalize_e164(whatsapp_number)
    duplicate = db.scalar(select(StationeryAuthorizedSeller.id).where(
        StationeryAuthorizedSeller.client_id == client_id,
        StationeryAuthorizedSeller.whatsapp_number_normalized == normalized,
    ))
    if duplicate is not None:
        raise DuplicateStationerySeller("WhatsApp number already exists for this client")
    seller = StationeryAuthorizedSeller(
        client_id=client_id,
        name=clean_name,
        whatsapp_number_normalized=normalized,
        is_active=is_active,
        created_by_user_id=administrator.id,
        updated_by_user_id=administrator.id,
    )
    db.add(seller)
    db.flush()
    return seller


def update_stationery_seller(
    db: Session,
    administrator: User,
    client_id: uuid.UUID,
    seller_id: uuid.UUID,
    *,
    name: str,
    whatsapp_number: str,
) -> StationeryAuthorizedSeller:
    require_stationery_client_admin(db, administrator, client_id)
    seller = _seller(db, client_id, seller_id)
    clean_name = name.strip()
    if not clean_name or len(clean_name) > 160:
        raise StationeryAccessError("seller name is required")
    normalized = normalize_e164(whatsapp_number)
    duplicate = db.scalar(select(StationeryAuthorizedSeller.id).where(
        StationeryAuthorizedSeller.client_id == client_id,
        StationeryAuthorizedSeller.whatsapp_number_normalized == normalized,
        StationeryAuthorizedSeller.id != seller.id,
    ))
    if duplicate is not None:
        raise DuplicateStationerySeller("WhatsApp number already exists for this client")
    seller.name = clean_name
    seller.whatsapp_number_normalized = normalized
    seller.updated_by_user_id = administrator.id
    db.flush()
    return seller


def set_stationery_seller_active(
    db: Session,
    administrator: User,
    client_id: uuid.UUID,
    seller_id: uuid.UUID,
    *,
    is_active: bool,
) -> StationeryAuthorizedSeller:
    require_stationery_client_admin(db, administrator, client_id)
    seller = _seller(db, client_id, seller_id)
    seller.is_active = is_active
    seller.updated_by_user_id = administrator.id
    db.flush()
    return seller


def list_stationery_sellers(
    db: Session, administrator: User, client_id: uuid.UUID
) -> list[StationeryAuthorizedSeller]:
    require_stationery_client_admin(db, administrator, client_id)
    return list(db.scalars(select(StationeryAuthorizedSeller).where(
        StationeryAuthorizedSeller.client_id == client_id
    ).order_by(StationeryAuthorizedSeller.created_at, StationeryAuthorizedSeller.id)).all())


def authorize_stationery_message(
    db: Session, client_id: uuid.UUID, whatsapp_number: str
) -> StationeryAuthorizedSeller | None:
    """Fail closed unless an active seller matches this exact client and number."""

    try:
        normalized = normalize_e164(whatsapp_number)
    except InvalidPhoneNumber:
        return None
    return db.scalar(select(StationeryAuthorizedSeller).where(
        StationeryAuthorizedSeller.client_id == client_id,
        StationeryAuthorizedSeller.whatsapp_number_normalized == normalized,
        StationeryAuthorizedSeller.is_active.is_(True),
    ))


def authorize_stationery_inbound_sender(
    db: Session,
    client_id: uuid.UUID,
    *,
    external_chat_id: str,
    trusted_sender_jid: str | None = None,
) -> StationeryInboundAuthorization:
    """Authorize a sender only for a known stationery client.

    The sender is derived solely from transport metadata.  Baileys JIDs can
    contain a device suffix and a domain; Cloud sends a bare WhatsApp ID.
    Neither message text nor forwarded-message metadata participates in this
    decision, so a sender cannot select or impersonate a client.
    """

    is_stationery_client = db.scalar(
        select(StationeryClientAdmin.client_id).where(
            StationeryClientAdmin.client_id == client_id
        )
    ) is not None
    if not is_stationery_client:
        return StationeryInboundAuthorization(False, None)

    sender = _transport_sender_e164(trusted_sender_jid, external_chat_id)
    seller = authorize_stationery_message(db, client_id, sender) if sender else None
    return StationeryInboundAuthorization(True, seller)


def _transport_sender_e164(*candidates: str | None) -> str | None:
    """Return the canonical E.164 sender from trusted channel metadata only."""

    for candidate in candidates:
        if not isinstance(candidate, str) or not candidate.strip():
            continue
        # ``519...:12@s.whatsapp.net`` is a device-qualified Baileys JID.
        local_part = candidate.strip().split("@", 1)[0].split(":", 1)[0]
        try:
            return normalize_e164(local_part if local_part.startswith("+") else f"+{local_part}")
        except InvalidPhoneNumber:
            continue
    return None


def _seller(db: Session, client_id: uuid.UUID, seller_id: uuid.UUID) -> StationeryAuthorizedSeller:
    seller = db.scalar(select(StationeryAuthorizedSeller).where(
        StationeryAuthorizedSeller.id == seller_id,
        StationeryAuthorizedSeller.client_id == client_id,
    ))
    if seller is None:
        raise StationerySellerNotFound("seller not found for this client")
    return seller
