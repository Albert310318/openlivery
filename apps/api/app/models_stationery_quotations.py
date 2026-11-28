"""Persistent, tenant-bound stationery quotation evidence.

This module deliberately contains no WhatsApp transport or document rendering.
Every child carries ``client_id`` and uses composite foreign keys so a record
from one stationery client cannot be attached to another client's quotation.
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint,
    Index, Integer, JSON, LargeBinary, Numeric, String, Text, UniqueConstraint, text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .models import new_uuid, now_utc


class StationeryQuotation(Base):
    __tablename__ = "stationery_quotations"
    __table_args__ = (
        UniqueConstraint("id", "client_id", name="uq_stationery_quotation_tenant_identity"),
        ForeignKeyConstraint(
            ["seller_id", "client_id"],
            ["stationery_authorized_sellers.id", "stationery_authorized_sellers.client_id"],
            ondelete="RESTRICT", name="fk_stationery_quotation_seller_tenant",
        ),
        ForeignKeyConstraint(
            ["catalog_version_id", "client_id"],
            ["stationery_catalog_versions.id", "stationery_catalog_versions.client_id"],
            ondelete="RESTRICT", name="fk_stationery_quotation_catalog_tenant",
        ),
        # review = product review; the following states keep buyer PII and
        # final approval separate from unfinished product corrections.
        CheckConstraint("status IN ('draft', 'review', 'buyer_data_pending', 'buyer_data_confirmation', 'ready_for_approval', 'approved', 'sent')", name="ck_stationery_quotation_status"),
        CheckConstraint("collection_status IN ('open', 'paused', 'closed')", name="ck_stationery_quotation_collection_status"),
        Index("ix_stationery_quotation_client_seller_status", "client_id", "seller_id", "status"),
        # A seller can have at most one active inbound collection.  Paused
        # drafts are retained when the seller explicitly starts another one.
        Index(
            "uq_stationery_quotation_open_collection",
            "client_id", "seller_id",
            unique=True,
            postgresql_where=text("collection_status = 'open'"),
            sqlite_where=text("collection_status = 'open'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    # WhatsApp-originated quotations retain the exact channel agent that
    # collected them.  Legacy/manual quotations may not have an agent.
    agent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agents.id", ondelete="RESTRICT"), index=True, nullable=True)
    seller_id: Mapped[uuid.UUID] = mapped_column(index=True)
    catalog_version_id: Mapped[uuid.UUID] = mapped_column(index=True)
    status: Mapped[str] = mapped_column(String(32), default="draft", server_default="draft")
    collection_status: Mapped[str] = mapped_column(String(20), default="open", server_default="open")
    collection_closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    original_text: Mapped[str] = mapped_column(Text, default="", server_default="")
    total: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"), server_default="0")
    buyer_name: Mapped[str | None] = mapped_column(String(500), nullable=True)
    buyer_document_type: Mapped[str | None] = mapped_column(String(3), nullable=True)
    buyer_document_number: Mapped[str | None] = mapped_column(String(11), nullable=True)
    buyer_whatsapp_number: Mapped[str | None] = mapped_column(String(16), nullable=True)
    price_validity: Mapped[str | None] = mapped_column(String(255), nullable=True)
    buyer_data_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    buyer_collection_step: Mapped[str | None] = mapped_column(String(16), nullable=True)
    approved_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)

    lines: Mapped[list["StationeryQuotationLine"]] = relationship(back_populates="quotation", cascade="all, delete-orphan")
    sources: Mapped[list["StationeryQuotationSource"]] = relationship(back_populates="quotation", cascade="all, delete-orphan")
    pdfs: Mapped[list["StationeryQuotationPdf"]] = relationship(back_populates="quotation", cascade="all, delete-orphan")
    deliveries: Mapped[list["StationeryQuotationDelivery"]] = relationship(back_populates="quotation", cascade="all, delete-orphan")
    events: Mapped[list["StationeryQuotationEvent"]] = relationship(back_populates="quotation", cascade="all, delete-orphan")
    processing_jobs: Mapped[list["StationeryQuotationProcessingJob"]] = relationship(back_populates="quotation", cascade="all, delete-orphan")


class StationeryQuotationLine(Base):
    __tablename__ = "stationery_quotation_lines"
    __table_args__ = (
        ForeignKeyConstraint(["quotation_id", "client_id"], ["stationery_quotations.id", "stationery_quotations.client_id"], ondelete="CASCADE", name="fk_stationery_quote_line_tenant"),
        ForeignKeyConstraint(["catalog_item_id", "client_id"], ["stationery_catalog_items.id", "stationery_catalog_items.client_id"], ondelete="RESTRICT", name="fk_stationery_quote_line_item_tenant"),
        UniqueConstraint("quotation_id", "line_number", name="uq_stationery_quote_line_number"),
        CheckConstraint("quantity > 0", name="ck_stationery_quote_line_quantity_positive"),
        CheckConstraint("unit_price IS NULL OR unit_price >= 0", name="ck_stationery_quote_line_price_nonnegative"),
        CheckConstraint("review_status IN ('matched', 'needs_selection', 'needs_presentation', 'needs_review', 'unreadable', 'not_found', 'unavailable', 'removed')", name="ck_stationery_quote_line_review_status"),
        Index("ix_stationery_quote_line_client_quote", "client_id", "quotation_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    quotation_id: Mapped[uuid.UUID] = mapped_column(index=True)
    line_number: Mapped[int] = mapped_column(Integer)
    catalog_item_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True, index=True)
    original_text: Mapped[str] = mapped_column(Text)
    product_code: Mapped[str | None] = mapped_column(String(180), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    brand: Mapped[str | None] = mapped_column(String(255), nullable=True)
    presentation: Mapped[str | None] = mapped_column(String(255), nullable=True)
    quantity: Mapped[int] = mapped_column(Integer)
    presentation_quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    subtotal: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"), server_default="0")
    is_available: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    review_status: Mapped[str] = mapped_column(String(32), default="needs_review", server_default="needs_review")
    notes: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)

    quotation: Mapped[StationeryQuotation] = relationship(back_populates="lines")


class StationeryQuotationSource(Base):
    __tablename__ = "stationery_quotation_sources"
    __table_args__ = (
        ForeignKeyConstraint(["quotation_id", "client_id"], ["stationery_quotations.id", "stationery_quotations.client_id"], ondelete="CASCADE", name="fk_stationery_quote_source_tenant"),
        UniqueConstraint("client_id", "channel_key", "external_message_id", name="uq_stationery_quote_source_external"),
        UniqueConstraint("quotation_id", "source_position", name="uq_stationery_quote_source_position"),
        CheckConstraint("source_kind IN ('text', 'image', 'document')", name="ck_stationery_quote_source_kind"),
        Index("ix_stationery_quote_source_client_quote", "client_id", "quotation_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    quotation_id: Mapped[uuid.UUID] = mapped_column(index=True)
    source_position: Mapped[int] = mapped_column(Integer)
    channel_key: Mapped[str] = mapped_column(String(80))
    external_message_id: Mapped[str] = mapped_column(String(255))
    source_kind: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text, default="", server_default="")
    is_control: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    media_mime: Mapped[str | None] = mapped_column(String(120), nullable=True)
    media_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    media_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    media_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    quotation: Mapped[StationeryQuotation] = relationship(back_populates="sources")


class StationeryQuotationExtraction(Base):
    __tablename__ = "stationery_quotation_extractions"
    __table_args__ = (
        UniqueConstraint("source_id", name="uq_stationery_quote_extraction_source"),
        ForeignKeyConstraint(["quotation_id", "client_id"], ["stationery_quotations.id", "stationery_quotations.client_id"], ondelete="CASCADE", name="fk_stationery_quote_extraction_tenant"),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    quotation_id: Mapped[uuid.UUID] = mapped_column(index=True)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stationery_quotation_sources.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    extraction: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StationeryQuotationProcessingJob(Base):
    __tablename__ = "stationery_quotation_processing_jobs"
    __table_args__ = (
        UniqueConstraint("quotation_id", "revision", name="uq_stationery_quote_processing_revision"),
        ForeignKeyConstraint(["quotation_id", "client_id"], ["stationery_quotations.id", "stationery_quotations.client_id"], ondelete="CASCADE", name="fk_stationery_quote_processing_tenant"),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    quotation_id: Mapped[uuid.UUID] = mapped_column(index=True)
    revision: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(160), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    quotation: Mapped[StationeryQuotation] = relationship(back_populates="processing_jobs")


class StationeryQuotationPdf(Base):
    __tablename__ = "stationery_quotation_pdfs"
    __table_args__ = (
        ForeignKeyConstraint(["quotation_id", "client_id"], ["stationery_quotations.id", "stationery_quotations.client_id"], ondelete="CASCADE", name="fk_stationery_quote_pdf_tenant"),
        UniqueConstraint("quotation_id", "revision", name="uq_stationery_quote_pdf_revision"),
        UniqueConstraint("client_id", "proforma_number", name="uq_stationery_quote_pdf_client_proforma"),
        # Content hashes are integrity metadata, not globally unique IDs:
        # two tenants can legitimately receive byte-identical PDFs.
        CheckConstraint("status IN ('pending', 'generated', 'failed')", name="ck_stationery_quote_pdf_status"),
        Index("ix_stationery_quote_pdf_client_quote", "client_id", "quotation_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    quotation_id: Mapped[uuid.UUID] = mapped_column(index=True)
    revision: Mapped[int] = mapped_column(Integer)
    # The human-facing sequence is deliberately scoped to the stationery
    # company.  It is allocated by the Stage 5 service, never inferred from a
    # count of existing PDF rows.
    proforma_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    snapshot_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # This is an opaque private-storage key, not a public URL.  The bytes are
    # currently held in the private database column below.
    storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    document_data: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    quotation: Mapped[StationeryQuotation] = relationship(back_populates="pdfs")


class StationeryQuotationPdfCounter(Base):
    """One locked, monotonically increasing proforma sequence per tenant."""

    __tablename__ = "stationery_quotation_pdf_counters"

    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True
    )
    next_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


class StationeryQuotationDelivery(Base):
    __tablename__ = "stationery_quotation_deliveries"
    __table_args__ = (
        ForeignKeyConstraint(["quotation_id", "client_id"], ["stationery_quotations.id", "stationery_quotations.client_id"], ondelete="CASCADE", name="fk_stationery_quote_delivery_tenant"),
        ForeignKeyConstraint(["seller_id", "client_id"], ["stationery_authorized_sellers.id", "stationery_authorized_sellers.client_id"], ondelete="RESTRICT", name="fk_stationery_quote_delivery_seller_tenant"),
        UniqueConstraint("quotation_id", "idempotency_key", name="uq_stationery_quote_delivery_idempotency"),
        UniqueConstraint("channel_key", "external_delivery_id", name="uq_stationery_quote_delivery_external"),
        CheckConstraint("status IN ('pending', 'sent', 'failed', 'unknown')", name="ck_stationery_quote_delivery_status"),
        Index("ix_stationery_quote_delivery_client_quote", "client_id", "quotation_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    quotation_id: Mapped[uuid.UUID] = mapped_column(index=True)
    seller_id: Mapped[uuid.UUID] = mapped_column(index=True)
    pdf_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stationery_quotation_pdfs.id", ondelete="RESTRICT"), nullable=True)
    channel_key: Mapped[str] = mapped_column(String(80))
    recipient_whatsapp_number: Mapped[str] = mapped_column(String(16))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    external_delivery_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    quotation: Mapped[StationeryQuotation] = relationship(back_populates="deliveries")


class StationeryQuotationEvent(Base):
    __tablename__ = "stationery_quotation_events"
    __table_args__ = (
        ForeignKeyConstraint(["quotation_id", "client_id"], ["stationery_quotations.id", "stationery_quotations.client_id"], ondelete="CASCADE", name="fk_stationery_quote_event_tenant"),
        CheckConstraint("action IN ('created', 'source_added', 'line_changed', 'submitted_for_review', 'collection_paused', 'collection_reopened', 'buyer_data_requested', 'buyer_data_submitted', 'buyer_data_confirmed', 'approved', 'pdf_registered', 'delivery_prepared', 'delivery_sent', 'delivery_failed', 'delivery_unknown')", name="ck_stationery_quote_event_action"),
        Index("ix_stationery_quote_event_client_quote_created", "client_id", "quotation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    quotation_id: Mapped[uuid.UUID] = mapped_column(index=True)
    action: Mapped[str] = mapped_column(String(40))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)

    quotation: Mapped[StationeryQuotation] = relationship(back_populates="events")
