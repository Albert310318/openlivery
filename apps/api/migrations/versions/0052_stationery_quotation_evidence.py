"""Persist tenant-isolated stationery quotation evidence.

Revision ID: 0052_stationery_quotations
Revises: 0051_stationery_sellers
"""

from alembic import op
import sqlalchemy as sa


revision = "0052_stationery_quotations"
down_revision = "0051_stationery_sellers"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint("uq_stationery_seller_tenant_identity", "stationery_authorized_sellers", ["id", "client_id"])
    op.create_table(
        "stationery_quotations",
        sa.Column("id", sa.UUID(), nullable=False), sa.Column("client_id", sa.UUID(), nullable=False),
        sa.Column("seller_id", sa.UUID(), nullable=False), sa.Column("catalog_version_id", sa.UUID(), nullable=False),
        sa.Column("status", sa.String(20), server_default="draft", nullable=False), sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("original_text", sa.Text(), server_default="", nullable=False), sa.Column("total", sa.Numeric(18, 4), server_default="0", nullable=False),
        sa.Column("approved_snapshot", sa.JSON(), nullable=True), sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by_user_id", sa.UUID(), nullable=True), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("id", "client_id", name="uq_stationery_quotation_tenant_identity"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["approved_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["seller_id", "client_id"], ["stationery_authorized_sellers.id", "stationery_authorized_sellers.client_id"], ondelete="RESTRICT", name="fk_stationery_quotation_seller_tenant"),
        sa.ForeignKeyConstraint(["catalog_version_id", "client_id"], ["stationery_catalog_versions.id", "stationery_catalog_versions.client_id"], ondelete="RESTRICT", name="fk_stationery_quotation_catalog_tenant"),
        sa.CheckConstraint("status IN ('draft', 'review', 'approved', 'sent')", name="ck_stationery_quotation_status"),
    )
    op.create_index("ix_stationery_quotations_client_id", "stationery_quotations", ["client_id"])
    op.create_index("ix_stationery_quotations_seller_id", "stationery_quotations", ["seller_id"])
    op.create_index("ix_stationery_quotations_catalog_version_id", "stationery_quotations", ["catalog_version_id"])
    op.create_index("ix_stationery_quotation_client_seller_status", "stationery_quotations", ["client_id", "seller_id", "status"])
    op.create_table(
        "stationery_quotation_lines",
        sa.Column("id", sa.UUID(), nullable=False), sa.Column("client_id", sa.UUID(), nullable=False), sa.Column("quotation_id", sa.UUID(), nullable=False), sa.Column("line_number", sa.Integer(), nullable=False), sa.Column("catalog_item_id", sa.UUID(), nullable=True),
        sa.Column("original_text", sa.Text(), nullable=False), sa.Column("product_code", sa.String(180), nullable=True), sa.Column("description", sa.Text(), nullable=True), sa.Column("brand", sa.String(255), nullable=True), sa.Column("presentation", sa.String(255), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False), sa.Column("presentation_quantity", sa.Integer(), nullable=True), sa.Column("unit_price", sa.Numeric(18, 4), nullable=True), sa.Column("subtotal", sa.Numeric(18, 4), server_default="0", nullable=False), sa.Column("is_available", sa.Boolean(), nullable=True), sa.Column("review_status", sa.String(32), server_default="needs_review", nullable=False), sa.Column("notes", sa.JSON(), server_default="{}", nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("quotation_id", "line_number", name="uq_stationery_quote_line_number"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["quotation_id", "client_id"], ["stationery_quotations.id", "stationery_quotations.client_id"], ondelete="CASCADE", name="fk_stationery_quote_line_tenant"),
        sa.ForeignKeyConstraint(["catalog_item_id", "client_id"], ["stationery_catalog_items.id", "stationery_catalog_items.client_id"], ondelete="RESTRICT", name="fk_stationery_quote_line_item_tenant"),
        sa.CheckConstraint("quantity > 0", name="ck_stationery_quote_line_quantity_positive"), sa.CheckConstraint("unit_price IS NULL OR unit_price >= 0", name="ck_stationery_quote_line_price_nonnegative"),
        sa.CheckConstraint("review_status IN ('matched', 'needs_selection', 'needs_presentation', 'needs_review', 'unreadable', 'not_found', 'unavailable', 'removed')", name="ck_stationery_quote_line_review_status"),
    )
    op.create_index("ix_stationery_quotation_lines_client_id", "stationery_quotation_lines", ["client_id"])
    op.create_index("ix_stationery_quotation_lines_quotation_id", "stationery_quotation_lines", ["quotation_id"])
    op.create_index("ix_stationery_quote_line_client_quote", "stationery_quotation_lines", ["client_id", "quotation_id"])
    op.create_table(
        "stationery_quotation_sources",
        sa.Column("id", sa.UUID(), nullable=False), sa.Column("client_id", sa.UUID(), nullable=False), sa.Column("quotation_id", sa.UUID(), nullable=False), sa.Column("source_position", sa.Integer(), nullable=False), sa.Column("channel_key", sa.String(80), nullable=False), sa.Column("external_message_id", sa.String(255), nullable=False), sa.Column("source_kind", sa.String(20), nullable=False), sa.Column("text", sa.Text(), server_default="", nullable=False), sa.Column("media_mime", sa.String(120), nullable=True), sa.Column("media_sha256", sa.String(64), nullable=True), sa.Column("media_data", sa.LargeBinary(), nullable=True), sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("client_id", "channel_key", "external_message_id", name="uq_stationery_quote_source_external"), sa.UniqueConstraint("quotation_id", "source_position", name="uq_stationery_quote_source_position"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"), sa.ForeignKeyConstraint(["quotation_id", "client_id"], ["stationery_quotations.id", "stationery_quotations.client_id"], ondelete="CASCADE", name="fk_stationery_quote_source_tenant"), sa.CheckConstraint("source_kind IN ('text', 'image')", name="ck_stationery_quote_source_kind"),
    )
    op.create_index("ix_stationery_quotation_sources_client_id", "stationery_quotation_sources", ["client_id"])
    op.create_index("ix_stationery_quotation_sources_quotation_id", "stationery_quotation_sources", ["quotation_id"])
    op.create_index("ix_stationery_quote_source_client_quote", "stationery_quotation_sources", ["client_id", "quotation_id"])
    op.create_table(
        "stationery_quotation_pdfs",
        sa.Column("id", sa.UUID(), nullable=False), sa.Column("client_id", sa.UUID(), nullable=False), sa.Column("quotation_id", sa.UUID(), nullable=False), sa.Column("revision", sa.Integer(), nullable=False), sa.Column("status", sa.String(20), server_default="pending", nullable=False), sa.Column("filename", sa.String(255), nullable=False), sa.Column("sha256", sa.String(64), nullable=True), sa.Column("document_data", sa.LargeBinary(), nullable=True), sa.Column("generated_at", sa.DateTime(timezone=True), nullable=True), sa.Column("error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("quotation_id", "revision", name="uq_stationery_quote_pdf_revision"), sa.UniqueConstraint("sha256", name="uq_stationery_quote_pdf_sha256"), sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"), sa.ForeignKeyConstraint(["quotation_id", "client_id"], ["stationery_quotations.id", "stationery_quotations.client_id"], ondelete="CASCADE", name="fk_stationery_quote_pdf_tenant"), sa.CheckConstraint("status IN ('pending', 'generated', 'failed')", name="ck_stationery_quote_pdf_status"),
    )
    op.create_index("ix_stationery_quotation_pdfs_client_id", "stationery_quotation_pdfs", ["client_id"])
    op.create_index("ix_stationery_quotation_pdfs_quotation_id", "stationery_quotation_pdfs", ["quotation_id"])
    op.create_index("ix_stationery_quote_pdf_client_quote", "stationery_quotation_pdfs", ["client_id", "quotation_id"])
    op.create_table(
        "stationery_quotation_deliveries",
        sa.Column("id", sa.UUID(), nullable=False), sa.Column("client_id", sa.UUID(), nullable=False), sa.Column("quotation_id", sa.UUID(), nullable=False), sa.Column("seller_id", sa.UUID(), nullable=False), sa.Column("pdf_id", sa.UUID(), nullable=True), sa.Column("channel_key", sa.String(80), nullable=False), sa.Column("recipient_whatsapp_number", sa.String(16), nullable=False), sa.Column("idempotency_key", sa.String(128), nullable=False), sa.Column("external_delivery_id", sa.String(255), nullable=True), sa.Column("status", sa.String(20), server_default="pending", nullable=False), sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=True), sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True), sa.Column("error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("quotation_id", "idempotency_key", name="uq_stationery_quote_delivery_idempotency"), sa.UniqueConstraint("channel_key", "external_delivery_id", name="uq_stationery_quote_delivery_external"), sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"), sa.ForeignKeyConstraint(["pdf_id"], ["stationery_quotation_pdfs.id"], ondelete="RESTRICT"), sa.ForeignKeyConstraint(["quotation_id", "client_id"], ["stationery_quotations.id", "stationery_quotations.client_id"], ondelete="CASCADE", name="fk_stationery_quote_delivery_tenant"), sa.ForeignKeyConstraint(["seller_id", "client_id"], ["stationery_authorized_sellers.id", "stationery_authorized_sellers.client_id"], ondelete="RESTRICT", name="fk_stationery_quote_delivery_seller_tenant"), sa.CheckConstraint("status IN ('pending', 'sent', 'failed')", name="ck_stationery_quote_delivery_status"),
    )
    op.create_index("ix_stationery_quotation_deliveries_client_id", "stationery_quotation_deliveries", ["client_id"])
    op.create_index("ix_stationery_quotation_deliveries_quotation_id", "stationery_quotation_deliveries", ["quotation_id"])
    op.create_index("ix_stationery_quotation_deliveries_seller_id", "stationery_quotation_deliveries", ["seller_id"])
    op.create_index("ix_stationery_quote_delivery_client_quote", "stationery_quotation_deliveries", ["client_id", "quotation_id"])
    op.create_table(
        "stationery_quotation_events",
        sa.Column("id", sa.UUID(), nullable=False), sa.Column("client_id", sa.UUID(), nullable=False), sa.Column("quotation_id", sa.UUID(), nullable=False), sa.Column("action", sa.String(40), nullable=False), sa.Column("actor_user_id", sa.UUID(), nullable=True), sa.Column("details", sa.JSON(), server_default="{}", nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"), sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"), sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"), sa.ForeignKeyConstraint(["quotation_id", "client_id"], ["stationery_quotations.id", "stationery_quotations.client_id"], ondelete="CASCADE", name="fk_stationery_quote_event_tenant"), sa.CheckConstraint("action IN ('created', 'source_added', 'line_changed', 'submitted_for_review', 'approved', 'pdf_registered', 'delivery_prepared', 'delivery_sent', 'delivery_failed')", name="ck_stationery_quote_event_action"),
    )
    op.create_index("ix_stationery_quotation_events_client_id", "stationery_quotation_events", ["client_id"])
    op.create_index("ix_stationery_quotation_events_quotation_id", "stationery_quotation_events", ["quotation_id"])
    op.create_index("ix_stationery_quote_event_client_quote_created", "stationery_quotation_events", ["client_id", "quotation_id", "created_at"])
    op.execute(sa.text("""
        CREATE FUNCTION enforce_stationery_quotation_approval() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.status IN ('approved', 'sent') AND (NEW.client_id, NEW.seller_id, NEW.catalog_version_id, NEW.revision, NEW.total, NEW.approved_snapshot::jsonb) IS DISTINCT FROM (OLD.client_id, OLD.seller_id, OLD.catalog_version_id, OLD.revision, OLD.total, OLD.approved_snapshot::jsonb) THEN RAISE EXCEPTION 'approved stationery quotation is immutable'; END IF;
          IF OLD.status = 'sent' AND NEW.status <> 'sent' THEN RAISE EXCEPTION 'sent stationery quotation is immutable'; END IF;
          IF NEW.status = 'approved' AND OLD.status NOT IN ('approved', 'sent') AND (NEW.approved_snapshot IS NULL OR NEW.approved_at IS NULL OR NEW.approved_by_user_id IS NULL OR NOT EXISTS (SELECT 1 FROM stationery_quotation_lines l WHERE l.quotation_id = NEW.id AND l.client_id = NEW.client_id) OR EXISTS (SELECT 1 FROM stationery_quotation_lines l WHERE l.quotation_id = NEW.id AND l.client_id = NEW.client_id AND (l.review_status <> 'matched' OR l.unit_price IS NULL OR l.is_available IS DISTINCT FROM true))) THEN RAISE EXCEPTION 'quotation cannot be approved with unresolved lines'; END IF;
          RETURN NEW;
        END; $$;
        CREATE TRIGGER trg_stationery_quotation_approval BEFORE UPDATE ON stationery_quotations FOR EACH ROW EXECUTE FUNCTION enforce_stationery_quotation_approval();
        CREATE FUNCTION enforce_stationery_quotation_line_immutable() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF TG_OP = 'DELETE' THEN IF EXISTS (SELECT 1 FROM stationery_quotations q WHERE q.id = OLD.quotation_id AND q.client_id = OLD.client_id AND q.status IN ('approved', 'sent')) THEN RAISE EXCEPTION 'approved stationery quotation lines are immutable'; END IF; RETURN OLD; END IF; IF EXISTS (SELECT 1 FROM stationery_quotations q WHERE q.id = NEW.quotation_id AND q.client_id = NEW.client_id AND q.status IN ('approved', 'sent')) THEN RAISE EXCEPTION 'approved stationery quotation lines are immutable'; END IF; RETURN NEW; END; $$;
        CREATE TRIGGER trg_stationery_quotation_line_immutable BEFORE UPDATE OR DELETE ON stationery_quotation_lines FOR EACH ROW EXECUTE FUNCTION enforce_stationery_quotation_line_immutable();
        CREATE FUNCTION enforce_stationery_delivery_recipient() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NOT EXISTS (SELECT 1 FROM stationery_authorized_sellers s WHERE s.id = NEW.seller_id AND s.client_id = NEW.client_id AND s.whatsapp_number_normalized = NEW.recipient_whatsapp_number) THEN RAISE EXCEPTION 'delivery recipient must be the quotation tenant seller'; END IF; RETURN NEW; END; $$;
        CREATE TRIGGER trg_stationery_delivery_recipient BEFORE INSERT OR UPDATE ON stationery_quotation_deliveries FOR EACH ROW EXECUTE FUNCTION enforce_stationery_delivery_recipient();
    """))


def downgrade():
    op.execute(sa.text("DROP FUNCTION enforce_stationery_delivery_recipient()"))
    op.execute(sa.text("DROP FUNCTION enforce_stationery_quotation_line_immutable()"))
    op.execute(sa.text("DROP FUNCTION enforce_stationery_quotation_approval()"))
    op.drop_table("stationery_quotation_events")
    op.drop_table("stationery_quotation_deliveries")
    op.drop_table("stationery_quotation_pdfs")
    op.drop_table("stationery_quotation_sources")
    op.drop_table("stationery_quotation_lines")
    op.drop_table("stationery_quotations")
    op.drop_constraint("uq_stationery_seller_tenant_identity", "stationery_authorized_sellers", type_="unique")
