"""Narrow, fail-closed QR reception test gate for Papeleria MV.

This must never become a tenant-configurable global feature.  It exists only
to validate a controlled QR connection without retaining customer content or
starting any commercial automation.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import WhatsAppChannel, WhatsAppQrTestReceipt


PAPELERIA_MV_CLIENT_ID = uuid.UUID("f9bdf51d-f854-4c40-babd-4accd0e705f5")
PAPELERIA_MV_AGENT_ID = uuid.UUID("c24ea64c-18d9-4d19-9bc3-5c54b82a3d45")


def is_active_test_channel(channel: WhatsAppChannel) -> bool:
    """Return true only for the exact allow-listed QR channel configuration."""

    return bool(
        channel.test_mode_enabled
        and channel.client_id == PAPELERIA_MV_CLIENT_ID
        and channel.agent_id == PAPELERIA_MV_AGENT_ID
    )


def receipt_kind(media_kind: str | None) -> tuple[str, bool]:
    if media_kind == "image":
        return "image", True
    if media_kind:
        return media_kind, True
    return "text", False


def record_test_receipt(
    db: Session,
    *,
    channel: WhatsAppChannel,
    external_message_id: str,
    media_kind: str | None,
) -> None:
    """Persist only de-duplicated technical receipt metadata, never content."""

    exists = db.scalar(
        select(WhatsAppQrTestReceipt.id).where(
            WhatsAppQrTestReceipt.channel_id == channel.id,
            WhatsAppQrTestReceipt.external_message_id == external_message_id,
        )
    )
    if exists is not None:
        return
    kind, has_media = receipt_kind(media_kind)
    db.add(
        WhatsAppQrTestReceipt(
            channel_id=channel.id,
            external_message_id=external_message_id,
            message_kind=kind,
            has_media=has_media,
        )
    )
    db.commit()
