"""Versioned stationery catalogs, isolated from restaurant commerce models."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, JSON, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .models import new_uuid, now_utc


class StationeryCatalogVersion(Base):
    """An immutable, validated snapshot imported for one client."""

    __tablename__ = "stationery_catalog_versions"
    __table_args__ = (
        UniqueConstraint("client_id", "version_number", name="uq_stationery_catalog_client_version"),
        UniqueConstraint("id", "client_id", name="uq_stationery_catalog_version_tenant_identity"),
        CheckConstraint(
            "status IN ('validated', 'active', 'archived')",
            name="ck_stationery_catalog_version_status",
        ),
        Index("ix_stationery_catalog_client_status", "client_id", "status"),
        Index(
            "uq_stationery_catalog_one_active_per_client",
            "client_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
            sqlite_where=text("status = 'active'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    version_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="validated", server_default="validated")
    source_filename: Mapped[str] = mapped_column(String(255))
    source_sha256: Mapped[str] = mapped_column(String(64))
    source_sheet: Mapped[str] = mapped_column(String(255))
    row_count: Mapped[int] = mapped_column(Integer)
    import_metadata: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    items: Mapped[list["StationeryCatalogItem"]] = relationship(
        back_populates="catalog_version",
        cascade="all, delete-orphan",
        order_by="StationeryCatalogItem.row_number",
    )
    audit_events: Mapped[list["StationeryCatalogAudit"]] = relationship(
        back_populates="catalog_version", cascade="all, delete-orphan", order_by="StationeryCatalogAudit.created_at"
    )


class StationeryCatalogItem(Base):
    """One product exactly as validated in a catalog snapshot."""

    __tablename__ = "stationery_catalog_items"
    __table_args__ = (
        UniqueConstraint("catalog_version_id", "code", name="uq_stationery_catalog_version_code"),
        UniqueConstraint("id", "client_id", name="uq_stationery_catalog_item_tenant_identity"),
        ForeignKeyConstraint(
            ["catalog_version_id", "client_id"],
            ["stationery_catalog_versions.id", "stationery_catalog_versions.client_id"],
            ondelete="CASCADE",
            name="fk_stationery_item_version_tenant",
        ),
        Index("ix_stationery_item_client_code", "client_id", "code"),
        Index("ix_stationery_item_client_description", "client_id", "description_normalized"),
        CheckConstraint("price >= 0", name="ck_stationery_catalog_item_price_nonnegative"),
        CheckConstraint("availability_source IN ('S', 'N')", name="ck_stationery_catalog_item_availability_source"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    catalog_version_id: Mapped[uuid.UUID] = mapped_column(index=True)
    row_number: Mapped[int] = mapped_column(Integer)
    code: Mapped[str] = mapped_column(String(180))
    description: Mapped[str] = mapped_column(Text)
    description_normalized: Mapped[str] = mapped_column(Text)
    brand: Mapped[str] = mapped_column(String(255), default="", server_default="")
    presentation: Mapped[str] = mapped_column(String(255), default="", server_default="")
    price: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    availability_source: Mapped[str] = mapped_column(String(1))
    is_available: Mapped[bool] = mapped_column(Boolean)
    source_data: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)

    catalog_version: Mapped[StationeryCatalogVersion] = relationship(back_populates="items")
    presentations: Mapped[list["StationeryCatalogPresentation"]] = relationship(
        back_populates="item", cascade="all, delete-orphan", order_by="StationeryCatalogPresentation.position"
    )


class StationeryCatalogPresentation(Base):
    """A price for one literal presentation and quantity from the source."""

    __tablename__ = "stationery_catalog_presentations"
    __table_args__ = (
        # A normalized source can retain several historical offers with the
        # same label/count.  Position is the immutable source-row identity;
        # the quotation engine treats duplicate commercial offers as pending
        # rather than choosing one price silently.
        UniqueConstraint("item_id", "label", "quantity", "position", name="uq_stationery_item_presentation_quantity_position"),
        ForeignKeyConstraint(
            ["item_id", "client_id"],
            ["stationery_catalog_items.id", "stationery_catalog_items.client_id"],
            ondelete="CASCADE",
            name="fk_stationery_presentation_item_tenant",
        ),
        CheckConstraint("quantity > 0", name="ck_stationery_presentation_quantity_positive"),
        CheckConstraint("price >= 0", name="ck_stationery_presentation_price_nonnegative"),
        CheckConstraint("catalog_status IN ('VALIDADO', 'REVISAR', 'SIN STOCK')", name="ck_stationery_presentation_catalog_status"),
        Index("ix_stationery_presentation_client_label", "client_id", "label"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[uuid.UUID] = mapped_column(index=True)
    label: Mapped[str] = mapped_column(String(40))
    quantity: Mapped[int] = mapped_column(Integer)
    price: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    source_column: Mapped[str] = mapped_column(String(80), default="", server_default="")
    source_text: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Normalized V2 values.  ``quantity`` remains the literal commercial
    # count from the source; physical_quantity is only set when validated.
    physical_quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    catalog_status: Mapped[str] = mapped_column(String(16), default="VALIDADO", server_default="VALIDADO")
    observation: Mapped[str] = mapped_column(Text, default="", server_default="")
    unit_sale_registered: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    item: Mapped[StationeryCatalogItem] = relationship(back_populates="presentations")


class StationeryCatalogAudit(Base):
    """Append-only evidence for imports, edits, activation and recovery."""

    __tablename__ = "stationery_catalog_audit"
    __table_args__ = (
        ForeignKeyConstraint(
            ["catalog_version_id", "client_id"],
            ["stationery_catalog_versions.id", "stationery_catalog_versions.client_id"],
            ondelete="CASCADE",
            name="fk_stationery_audit_version_tenant",
        ),
        ForeignKeyConstraint(
            ["item_id", "client_id"],
            ["stationery_catalog_items.id", "stationery_catalog_items.client_id"],
            ondelete="RESTRICT",
            name="fk_stationery_audit_item_tenant",
        ),
        Index("ix_stationery_audit_client_created", "client_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    catalog_version_id: Mapped[uuid.UUID] = mapped_column(index=True)
    item_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True, index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    action: Mapped[str] = mapped_column(String(40))
    details: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)

    catalog_version: Mapped[StationeryCatalogVersion] = relationship(back_populates="audit_events")
