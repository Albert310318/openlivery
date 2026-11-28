"""Add legal operator settings, versioned documents and user acceptances."""

from alembic import op
import sqlalchemy as sa


revision = "0047_legal_documents"
down_revision = "0046_client_fields_bridge"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "legal_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("trade_name", sa.String(180), server_default="Atiende y Vende (AYY)", nullable=False),
        sa.Column("public_legal_name", sa.String(240), nullable=True),
        sa.Column("public_tax_id", sa.String(30), nullable=True),
        sa.Column("public_address", sa.Text(), nullable=True),
        sa.Column("public_privacy_email", sa.String(320), nullable=True),
        sa.Column("public_support_email", sa.String(320), nullable=True),
        sa.Column("internal_notes", sa.Text(), server_default="", nullable=False),
        sa.Column("review_status", sa.String(30), server_default="pending", nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("review_status IN ('pending', 'reviewed')", name="ck_legal_settings_review_status"),
    )
    op.create_table(
        "legal_document_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("document_type", sa.String(40), nullable=False),
        sa.Column("version", sa.String(80), nullable=False),
        sa.Column("status", sa.String(30), server_default="draft", nullable=False),
        sa.Column("content_snapshot", sa.JSON(), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_type", "version", name="uq_legal_document_type_version"),
        sa.CheckConstraint("document_type IN ('privacy', 'terms', 'data_deletion', 'cookies')", name="ck_legal_document_type"),
        sa.CheckConstraint("status IN ('draft', 'pending_review', 'published')", name="ck_legal_document_status"),
    )
    op.create_index("ix_legal_document_versions_document_type", "legal_document_versions", ["document_type"])
    op.create_index("ix_legal_document_versions_status", "legal_document_versions", ["status"])
    op.create_table(
        "user_legal_acceptances",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("agency_id", sa.UUID(), nullable=False),
        sa.Column("terms_document_id", sa.UUID(), nullable=False),
        sa.Column("privacy_document_id", sa.UUID(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["agency_id"], ["agencies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["terms_document_id"], ["legal_document_versions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["privacy_document_id"], ["legal_document_versions.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "terms_document_id", "privacy_document_id", name="uq_user_legal_acceptance_versions"),
    )
    for column in ("user_id", "agency_id", "terms_document_id", "privacy_document_id", "accepted_at"):
        op.create_index(f"ix_user_legal_acceptances_{column}", "user_legal_acceptances", [column])


def downgrade():
    op.drop_table("user_legal_acceptances")
    op.drop_table("legal_document_versions")
    op.drop_table("legal_settings")
