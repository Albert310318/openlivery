"""Add explicit stationery administrators and authorized sellers.

Revision ID: 0051_stationery_sellers
Revises: 0050_stationery_catalog
"""

from alembic import op
import sqlalchemy as sa


revision = "0051_stationery_sellers"
down_revision = "0050_stationery_catalog"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "stationery_client_admins",
        sa.Column("client_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("client_id", "user_id"),
        sa.UniqueConstraint("client_id", "user_id", name="uq_stationery_client_admin_client_user"),
    )
    op.create_index(
        "ix_stationery_client_admin_user_client",
        "stationery_client_admins",
        ["user_id", "client_id"],
    )
    op.execute(sa.text("""
        CREATE FUNCTION enforce_stationery_client_admin_same_agency()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM clients AS client
                JOIN users AS administrator
                  ON administrator.id = NEW.user_id
                WHERE client.id = NEW.client_id
                  AND client.agency_id = administrator.agency_id
                  AND administrator.role = 'admin'
            ) THEN
                RAISE EXCEPTION 'stationery administrator and client must belong to the same agency'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END;
        $$
    """))
    op.execute(sa.text("""
        CREATE TRIGGER trg_stationery_client_admin_same_agency
        BEFORE INSERT OR UPDATE ON stationery_client_admins
        FOR EACH ROW
        EXECUTE FUNCTION enforce_stationery_client_admin_same_agency()
    """))

    op.create_table(
        "stationery_authorized_sellers",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("client_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("whatsapp_number_normalized", sa.String(16), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by_user_id", sa.UUID(), nullable=False),
        sa.Column("updated_by_user_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "client_id",
            "whatsapp_number_normalized",
            name="uq_stationery_seller_client_whatsapp",
        ),
    )
    op.create_index(
        "ix_stationery_authorized_sellers_client_id",
        "stationery_authorized_sellers",
        ["client_id"],
    )
    op.create_index(
        "ix_stationery_authorized_sellers_created_by_user_id",
        "stationery_authorized_sellers",
        ["created_by_user_id"],
    )
    op.create_index(
        "ix_stationery_authorized_sellers_updated_by_user_id",
        "stationery_authorized_sellers",
        ["updated_by_user_id"],
    )
    op.create_index(
        "ix_stationery_seller_client_active",
        "stationery_authorized_sellers",
        ["client_id", "is_active"],
    )


def downgrade():
    op.drop_table("stationery_authorized_sellers")
    op.drop_table("stationery_client_admins")
    op.execute(sa.text("DROP FUNCTION enforce_stationery_client_admin_same_agency()"))
