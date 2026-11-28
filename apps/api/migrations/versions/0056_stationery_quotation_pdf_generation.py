"""Add private PDF metadata and tenant-scoped proforma counters for Stage 5.

Revision ID: 0056_stationery_pdf_generation
Revises: 0055_stationery_leases
"""

from alembic import op
import sqlalchemy as sa


revision = "0056_stationery_pdf_generation"
down_revision = "0055_stationery_leases"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("uq_stationery_quote_pdf_sha256", "stationery_quotation_pdfs", type_="unique")
    op.add_column("stationery_quotation_pdfs", sa.Column("proforma_number", sa.Integer(), nullable=True))
    op.add_column("stationery_quotation_pdfs", sa.Column("snapshot_sha256", sa.String(64), nullable=True))
    op.add_column("stationery_quotation_pdfs", sa.Column("storage_key", sa.String(512), nullable=True))
    op.create_unique_constraint(
        "uq_stationery_quote_pdf_client_proforma",
        "stationery_quotation_pdfs",
        ["client_id", "proforma_number"],
    )
    op.create_table(
        "stationery_quotation_pdf_counters",
        sa.Column("client_id", sa.UUID(), nullable=False),
        sa.Column("next_number", sa.Integer(), server_default="1", nullable=False),
        sa.PrimaryKeyConstraint("client_id"),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.CheckConstraint("next_number > 0", name="ck_stationery_quote_pdf_counter_positive"),
    )


def downgrade():
    op.drop_table("stationery_quotation_pdf_counters")
    op.drop_constraint("uq_stationery_quote_pdf_client_proforma", "stationery_quotation_pdfs", type_="unique")
    op.drop_column("stationery_quotation_pdfs", "storage_key")
    op.drop_column("stationery_quotation_pdfs", "snapshot_sha256")
    op.drop_column("stationery_quotation_pdfs", "proforma_number")
    op.create_unique_constraint("uq_stationery_quote_pdf_sha256", "stationery_quotation_pdfs", ["sha256"])
