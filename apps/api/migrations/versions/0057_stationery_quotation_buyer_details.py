"""Add buyer-data workflow and frozen commercial identity for Stage 5.

Revision ID: 0057_stationery_buyer_details
Revises: 0056_stationery_pdf_generation
"""

from alembic import op
import sqlalchemy as sa


revision = "0057_stationery_buyer_details"
down_revision = "0056_stationery_pdf_generation"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("stationery_quotations", sa.Column("buyer_name", sa.String(500), nullable=True))
    op.add_column("stationery_quotations", sa.Column("buyer_document_type", sa.String(3), nullable=True))
    op.add_column("stationery_quotations", sa.Column("buyer_document_number", sa.String(11), nullable=True))
    op.add_column("stationery_quotations", sa.Column("price_validity", sa.String(255), nullable=True))
    op.add_column("stationery_quotations", sa.Column("buyer_data_confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.alter_column("stationery_quotations", "status", existing_type=sa.String(20), type_=sa.String(32))
    op.drop_constraint("ck_stationery_quotation_status", "stationery_quotations", type_="check")
    op.create_check_constraint(
        "ck_stationery_quotation_status", "stationery_quotations",
        "status IN ('draft', 'review', 'buyer_data_pending', 'buyer_data_confirmation', 'ready_for_approval', 'approved', 'sent')",
    )
    op.create_check_constraint("ck_stationery_quote_buyer_name", "stationery_quotations", "buyer_name IS NULL OR btrim(buyer_name) <> ''")
    op.create_check_constraint("ck_stationery_quote_price_validity", "stationery_quotations", "price_validity IS NULL OR btrim(price_validity) <> ''")
    op.create_check_constraint(
        "ck_stationery_quote_buyer_document", "stationery_quotations",
        "(buyer_document_type IS NULL AND buyer_document_number IS NULL) OR "
        "(buyer_document_type = 'DNI' AND buyer_document_number ~ '^[0-9]{8}$') OR "
        "(buyer_document_type = 'RUC' AND buyer_document_number ~ '^[0-9]{11}$')",
    )
    op.drop_constraint("ck_stationery_quote_event_action", "stationery_quotation_events", type_="check")
    op.create_check_constraint(
        "ck_stationery_quote_event_action", "stationery_quotation_events",
        "action IN ('created', 'source_added', 'line_changed', 'submitted_for_review', 'collection_paused', "
        "'collection_reopened', 'buyer_data_requested', 'buyer_data_submitted', 'buyer_data_confirmed', "
        "'approved', 'pdf_registered', 'delivery_prepared', 'delivery_sent', 'delivery_failed')",
    )
    op.execute(sa.text("""
        CREATE OR REPLACE FUNCTION enforce_stationery_quotation_approval() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.status IN ('approved', 'sent') AND
             (NEW.client_id, NEW.seller_id, NEW.catalog_version_id, NEW.revision, NEW.total,
              NEW.buyer_name, NEW.buyer_document_type, NEW.buyer_document_number, NEW.price_validity,
              NEW.buyer_data_confirmed_at, NEW.approved_snapshot::jsonb)
             IS DISTINCT FROM
             (OLD.client_id, OLD.seller_id, OLD.catalog_version_id, OLD.revision, OLD.total,
              OLD.buyer_name, OLD.buyer_document_type, OLD.buyer_document_number, OLD.price_validity,
              OLD.buyer_data_confirmed_at, OLD.approved_snapshot::jsonb)
          THEN RAISE EXCEPTION 'approved stationery quotation is immutable'; END IF;
          IF OLD.status = 'sent' AND NEW.status <> 'sent' THEN RAISE EXCEPTION 'sent stationery quotation is immutable'; END IF;
          IF NEW.status = 'approved' AND OLD.status <> 'ready_for_approval' AND OLD.status <> 'approved' THEN
            RAISE EXCEPTION 'buyer details must be explicitly confirmed before approval';
          END IF;
          IF NEW.status = 'approved' AND (NEW.approved_snapshot IS NULL OR NEW.approved_at IS NULL
              OR NEW.approved_by_user_id IS NULL OR NEW.buyer_data_confirmed_at IS NULL
              OR NEW.buyer_name IS NULL OR btrim(NEW.buyer_name) = ''
              OR NEW.price_validity IS NULL OR btrim(NEW.price_validity) = ''
              OR NOT ((NEW.buyer_document_type = 'DNI' AND NEW.buyer_document_number ~ '^[0-9]{8}$')
                   OR (NEW.buyer_document_type = 'RUC' AND NEW.buyer_document_number ~ '^[0-9]{11}$'))
              OR NOT EXISTS (SELECT 1 FROM stationery_quotation_lines l WHERE l.quotation_id = NEW.id AND l.client_id = NEW.client_id)
              OR EXISTS (SELECT 1 FROM stationery_quotation_lines l WHERE l.quotation_id = NEW.id AND l.client_id = NEW.client_id AND (l.review_status <> 'matched' OR l.unit_price IS NULL OR l.is_available IS DISTINCT FROM true)))
          THEN RAISE EXCEPTION 'quotation cannot be approved without confirmed buyer details and resolved lines'; END IF;
          RETURN NEW;
        END; $$;
    """))


def downgrade():
    op.execute(sa.text("""
        CREATE OR REPLACE FUNCTION enforce_stationery_quotation_approval() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.status IN ('approved', 'sent') AND (NEW.client_id, NEW.seller_id, NEW.catalog_version_id, NEW.revision, NEW.total, NEW.approved_snapshot::jsonb) IS DISTINCT FROM (OLD.client_id, OLD.seller_id, OLD.catalog_version_id, OLD.revision, OLD.total, OLD.approved_snapshot::jsonb) THEN RAISE EXCEPTION 'approved stationery quotation is immutable'; END IF;
          IF OLD.status = 'sent' AND NEW.status <> 'sent' THEN RAISE EXCEPTION 'sent stationery quotation is immutable'; END IF;
          IF NEW.status = 'approved' AND OLD.status NOT IN ('approved', 'sent') AND (NEW.approved_snapshot IS NULL OR NEW.approved_at IS NULL OR NEW.approved_by_user_id IS NULL OR NOT EXISTS (SELECT 1 FROM stationery_quotation_lines l WHERE l.quotation_id = NEW.id AND l.client_id = NEW.client_id) OR EXISTS (SELECT 1 FROM stationery_quotation_lines l WHERE l.quotation_id = NEW.id AND l.client_id = NEW.client_id AND (l.review_status <> 'matched' OR l.unit_price IS NULL OR l.is_available IS DISTINCT FROM true))) THEN RAISE EXCEPTION 'quotation cannot be approved with unresolved lines'; END IF;
          RETURN NEW;
        END; $$;
    """))
    op.drop_constraint("ck_stationery_quote_event_action", "stationery_quotation_events", type_="check")
    op.create_check_constraint("ck_stationery_quote_event_action", "stationery_quotation_events", "action IN ('created', 'source_added', 'line_changed', 'submitted_for_review', 'collection_paused', 'collection_reopened', 'approved', 'pdf_registered', 'delivery_prepared', 'delivery_sent', 'delivery_failed')")
    op.drop_constraint("ck_stationery_quote_buyer_document", "stationery_quotations", type_="check")
    op.drop_constraint("ck_stationery_quote_price_validity", "stationery_quotations", type_="check")
    op.drop_constraint("ck_stationery_quote_buyer_name", "stationery_quotations", type_="check")
    op.drop_constraint("ck_stationery_quotation_status", "stationery_quotations", type_="check")
    op.create_check_constraint("ck_stationery_quotation_status", "stationery_quotations", "status IN ('draft', 'review', 'approved', 'sent')")
    op.drop_column("stationery_quotations", "buyer_data_confirmed_at")
    op.drop_column("stationery_quotations", "price_validity")
    op.drop_column("stationery_quotations", "buyer_document_number")
    op.drop_column("stationery_quotations", "buyer_document_type")
    op.drop_column("stationery_quotations", "buyer_name")
    op.alter_column("stationery_quotations", "status", existing_type=sa.String(32), type_=sa.String(20))
