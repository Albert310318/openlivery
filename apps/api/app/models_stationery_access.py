"""Tenant-scoped administrators and authorized WhatsApp sellers for stationery."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base
from .models import new_uuid, now_utc


class StationeryClientAdmin(Base):
    """Explicit authorization for one administrator to manage one client."""

    __tablename__ = "stationery_client_admins"
    __table_args__ = (
        UniqueConstraint("client_id", "user_id", name="uq_stationery_client_admin_client_user"),
        Index("ix_stationery_client_admin_user_client", "user_id", "client_id"),
    )

    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class StationeryAuthorizedSeller(Base):
    """A seller allowed to use the internal stationery agent over WhatsApp."""

    __tablename__ = "stationery_authorized_sellers"
    __table_args__ = (
        # Allows child records to prove that a seller belongs to the same
        # tenant, rather than relying only on an application-side lookup.
        UniqueConstraint("id", "client_id", name="uq_stationery_seller_tenant_identity"),
        UniqueConstraint(
            "client_id",
            "whatsapp_number_normalized",
            name="uq_stationery_seller_client_whatsapp",
        ),
        Index("ix_stationery_seller_client_active", "client_id", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clients.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(160))
    whatsapp_number_normalized: Mapped[str] = mapped_column(String(16))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, onupdate=now_utc
    )
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    updated_by_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
