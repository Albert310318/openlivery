"""Durable, tenant-scoped working drafts for stationery conversations.

These records are deliberately separate from the seller-approved quotation
workflow.  They retain only the server-validated commercial state used while
a customer is still editing a list in Playground or WhatsApp.
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .models import new_uuid, now_utc


class StationeryConversationDraft(Base):
    __tablename__ = "stationery_conversation_drafts"
    __table_args__ = (
        UniqueConstraint("id", "client_id", name="uq_stationery_conversation_draft_tenant_identity"),
        UniqueConstraint("conversation_id", "client_id", name="uq_stationery_conversation_draft_tenant"),
        Index("ix_stationery_conversation_draft_client_conversation", "client_id", "conversation_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    catalog_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stationery_catalog_versions.id", ondelete="RESTRICT"), index=True)
    total: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"), server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)

    lines: Mapped[list["StationeryConversationDraftLine"]] = relationship(
        back_populates="draft", cascade="all, delete-orphan", order_by="StationeryConversationDraftLine.line_number"
    )


class StationeryConversationDraftLine(Base):
    __tablename__ = "stationery_conversation_draft_lines"
    __table_args__ = (
        ForeignKeyConstraint(["draft_id", "client_id"], ["stationery_conversation_drafts.id", "stationery_conversation_drafts.client_id"], ondelete="CASCADE", name="fk_stationery_conversation_draft_line_tenant"),
        UniqueConstraint("draft_id", "line_number", name="uq_stationery_conversation_draft_line_number"),
        CheckConstraint("physical_quantity > 0", name="ck_stationery_conversation_draft_physical_quantity"),
        CheckConstraint("commercial_quantity > 0", name="ck_stationery_conversation_draft_commercial_quantity"),
        CheckConstraint("price_per_presentation IS NULL OR price_per_presentation >= 0", name="ck_stationery_conversation_draft_price"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    draft_id: Mapped[uuid.UUID] = mapped_column(index=True)
    line_number: Mapped[int] = mapped_column(Integer)
    # Request values stay distinct: physical units are never substituted for
    # package count, and no package price is treated as a unit price.
    physical_quantity: Mapped[int] = mapped_column(Integer)
    commercial_quantity: Mapped[int] = mapped_column(Integer)
    requested_presentation: Mapped[str | None] = mapped_column(String(255), nullable=True)
    requested_code: Mapped[str | None] = mapped_column(String(180), nullable=True)
    requested_description: Mapped[str] = mapped_column(Text)
    requested_brand: Mapped[str | None] = mapped_column(String(255), nullable=True)
    selected_code: Mapped[str | None] = mapped_column(String(180), nullable=True)
    selected_presentation: Mapped[str | None] = mapped_column(String(255), nullable=True)
    presentation_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    price_per_presentation: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"), server_default="0")
    review_status: Mapped[str] = mapped_column(String(32), default="needs_review", server_default="needs_review")
    included_in_total: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)

    draft: Mapped[StationeryConversationDraft] = relationship(back_populates="lines")
