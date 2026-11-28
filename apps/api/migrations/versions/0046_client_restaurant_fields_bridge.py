"""Add restaurant client fields required by the current Client model.

Some historical databases reached the restaurant ordering revisions without
the four additive Client columns introduced alongside the restaurant model.
Keep the repair after the Marketing head so existing installations can be
upgraded safely without rewriting migrations that may already be deployed.
"""

from alembic import op
import sqlalchemy as sa

from migrations.bridge_helpers import add_column_if_missing, table_exists


revision = "0046_client_fields_bridge"
down_revision = "0045_marketing_module"
branch_labels = None
depends_on = None


def upgrade():
    if not table_exists("clients"):
        raise RuntimeError("clients does not exist; cannot add restaurant client fields")
    add_column_if_missing(
        "clients",
        sa.Column("restaurant_currency", sa.String(length=3), server_default="PEN", nullable=False),
    )
    add_column_if_missing(
        "clients",
        sa.Column("restaurant_payment_instructions", sa.Text(), server_default="", nullable=False),
    )
    add_column_if_missing(
        "clients",
        sa.Column("restaurant_kitchen_phone", sa.String(length=32), nullable=True),
    )
    add_column_if_missing(
        "clients",
        sa.Column("restaurant_delivery_phone", sa.String(length=32), nullable=True),
    )


def downgrade():
    for column in (
        "restaurant_delivery_phone",
        "restaurant_kitchen_phone",
        "restaurant_payment_instructions",
        "restaurant_currency",
    ):
        op.drop_column("clients", column)
