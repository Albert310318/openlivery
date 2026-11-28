"""One-shot, staging-only repair for the historical 0027 payment-method table.

This is intentionally not an Alembic revision.  A database already stamped at
``0031_restaurant_staff`` would not execute a change added to that revision,
and the repair must never become part of the normal production upgrade path.
The caller must opt in explicitly and identify the expected staging database
and role; all DDL runs in one PostgreSQL transaction.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.engine import Connection


TABLE_NAME = "restaurant_payment_methods"
INDEX_NAME = "ix_restaurant_payment_methods_client_id"
UNIQUE_NAME = "uq_restaurant_payment_methods_client_method"
CHECK_NAME = "ck_restaurant_payment_methods_method"
REPAIR_CONFIRMATION = "RECREATE_RESTAURANT_PAYMENT_METHODS_STAGING"


@dataclass(frozen=True)
class RepairResult:
    action: str
    table: str = TABLE_NAME


def _payment_methods_table() -> tuple[sa.MetaData, sa.Table, sa.Index]:
    metadata = sa.MetaData()
    table = sa.Table(
        TABLE_NAME,
        metadata,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("method", sa.String(length=30), nullable=False),
        sa.Column("display_name", sa.String(length=180), server_default="", nullable=False),
        sa.Column("instructions", sa.Text(), server_default="", nullable=False),
        sa.Column("account_name", sa.String(length=180), server_default="", nullable=False),
        sa.Column("account_number", sa.String(length=180), server_default="", nullable=False),
        sa.Column("qr_image_url", sa.Text(), nullable=True),
        sa.Column("receipt_required", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["clients.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client_id", "method", name=UNIQUE_NAME),
        sa.CheckConstraint(
            "method IN ('cash', 'yape', 'plin', 'transfer', 'card', 'other')",
            name=CHECK_NAME,
        ),
        schema="public",
    )
    index = sa.Index(INDEX_NAME, table.c.client_id)
    return metadata, table, index


def _relation_kind(connection: Connection, table_name: str) -> str | None:
    return connection.execute(
        sa.text(
            """
            SELECT relkind
            FROM pg_class
            JOIN pg_namespace ON pg_namespace.oid = pg_class.relnamespace
            WHERE pg_namespace.nspname = 'public'
              AND pg_class.relname = :table_name
            """
        ),
        {"table_name": table_name},
    ).scalar_one_or_none()


def _assert_staging_target(connection: Connection) -> None:
    if os.environ.get("AYV_STAGING_REPAIR_CONFIRMATION") != REPAIR_CONFIRMATION:
        raise RuntimeError(
            "staging repair is disabled; set AYV_STAGING_REPAIR_CONFIRMATION "
            f"to {REPAIR_CONFIRMATION!r} explicitly"
        )
    if os.environ.get("ENVIRONMENT", "").strip().lower() != "staging":
        raise RuntimeError("staging repair requires ENVIRONMENT=staging")

    expected_database = os.environ.get("AYV_STAGING_DB", "").strip()
    expected_user = os.environ.get("AYV_STAGING_USER", "").strip()
    if not expected_database or not expected_user:
        raise RuntimeError("AYV_STAGING_DB and AYV_STAGING_USER are required")

    actual_database, actual_user = connection.execute(
        sa.text("SELECT current_database(), current_user")
    ).one()
    if actual_database != expected_database or actual_user != expected_user:
        raise RuntimeError(
            "refusing repair: connected target does not match the declared "
            f"staging target ({actual_database!r}, {actual_user!r})"
        )


def _normalize_sql(value: str | None) -> str:
    cast_free = re.sub(r"::(?:character varying|text|boolean)", "", (value or "").lower())
    return "".join(cast_free.split())


def _column_report(connection: Connection) -> dict[str, tuple[str, bool, str | None]]:
    rows = connection.execute(
        sa.text(
            """
            SELECT
                attribute.attname,
                format_type(attribute.atttypid, attribute.atttypmod),
                NOT attribute.attnotnull AS nullable,
                pg_get_expr(default_value.adbin, default_value.adrelid)
            FROM pg_attribute AS attribute
            JOIN pg_class AS relation ON relation.oid = attribute.attrelid
            JOIN pg_namespace AS namespace ON namespace.oid = relation.relnamespace
            LEFT JOIN pg_attrdef AS default_value
              ON default_value.adrelid = attribute.attrelid
             AND default_value.adnum = attribute.attnum
            WHERE namespace.nspname = 'public'
              AND relation.relname = :table_name
              AND attribute.attnum > 0
              AND NOT attribute.attisdropped
            ORDER BY attribute.attnum
            """
        ),
        {"table_name": TABLE_NAME},
    )
    return {
        name: (column_type, bool(nullable), default)
        for name, column_type, nullable, default in rows
    }


def _validate_definition(connection: Connection) -> None:
    if _relation_kind(connection, TABLE_NAME) not in {"r", "p"}:
        raise RuntimeError(f"public.{TABLE_NAME} is not a table")

    expected_columns = {
        "id": ("uuid", False, None),
        "client_id": ("uuid", False, None),
        "method": ("character varying(30)", False, None),
        "display_name": ("character varying(180)", False, "''"),
        "instructions": ("text", False, "''"),
        "account_name": ("character varying(180)", False, "''"),
        "account_number": ("character varying(180)", False, "''"),
        "qr_image_url": ("text", True, None),
        "receipt_required": ("boolean", False, "false"),
        "is_active": ("boolean", False, "true"),
        "created_at": ("timestamp with time zone", False, None),
        "updated_at": ("timestamp with time zone", False, None),
    }
    actual_columns = _column_report(connection)
    missing = sorted(set(expected_columns) - set(actual_columns))
    if missing:
        raise RuntimeError(f"{TABLE_NAME} is missing columns: {', '.join(missing)}")
    for name, (expected_type, expected_nullable, expected_default) in expected_columns.items():
        actual_type, actual_nullable, actual_default = actual_columns[name]
        if actual_type != expected_type or actual_nullable != expected_nullable:
            raise RuntimeError(
                f"{TABLE_NAME}.{name} is incompatible: "
                f"{actual_type};nullable={str(actual_nullable).lower()}"
            )
        if _normalize_sql(actual_default) != _normalize_sql(expected_default):
            raise RuntimeError(
                f"{TABLE_NAME}.{name} has an incompatible default: {actual_default!r}"
            )

    inspector = inspect(connection)
    primary_key = inspector.get_pk_constraint(TABLE_NAME)
    if primary_key.get("constrained_columns") != ["id"]:
        raise RuntimeError(f"{TABLE_NAME} must have primary key (id)")

    unique_constraints = inspector.get_unique_constraints(TABLE_NAME)
    if not any(
        row.get("name") == UNIQUE_NAME
        and row.get("column_names") == ["client_id", "method"]
        for row in unique_constraints
    ):
        raise RuntimeError(f"{TABLE_NAME} is missing unique constraint {UNIQUE_NAME}")

    check_constraints = inspector.get_check_constraints(TABLE_NAME)
    if not any(
        row.get("name") == CHECK_NAME
        and all(
            token in _normalize_sql(row.get("sqltext"))
            for token in ("method", "cash", "yape", "plin", "transfer", "card", "other")
        )
        for row in check_constraints
    ):
        raise RuntimeError(f"{TABLE_NAME} is missing check constraint {CHECK_NAME}")

    foreign_keys = inspector.get_foreign_keys(TABLE_NAME)
    if not any(
        row.get("constrained_columns") == ["client_id"]
        and row.get("referred_table") == "clients"
        and row.get("referred_columns") == ["id"]
        and (row.get("options") or {}).get("ondelete", "").upper() == "CASCADE"
        for row in foreign_keys
    ):
        raise RuntimeError(f"{TABLE_NAME} is missing clients(id) ON DELETE CASCADE")

    indexes = inspector.get_indexes(TABLE_NAME)
    if not any(
        row.get("name") == INDEX_NAME
        and row.get("column_names") == ["client_id"]
        and not row.get("unique", False)
        for row in indexes
    ):
        raise RuntimeError(f"{TABLE_NAME} is missing index {INDEX_NAME}")


def repair(connection: Connection) -> RepairResult:
    """Create the missing 0027 table, or validate it without changing it."""

    _assert_staging_target(connection)
    relation_kind = _relation_kind(connection, TABLE_NAME)
    if relation_kind is not None:
        _validate_definition(connection)
        return RepairResult(action="already_present")

    if _relation_kind(connection, "clients") not in {"r", "p"}:
        raise RuntimeError("cannot repair payment methods without public.clients")
    if "id" not in {column["name"] for column in inspect(connection).get_columns("clients")}:
        raise RuntimeError("cannot repair payment methods without clients.id")

    _, table, index = _payment_methods_table()
    table.create(connection, checkfirst=False)
    index.create(connection, checkfirst=False)
    _validate_definition(connection)
    return RepairResult(action="created")


def main() -> int:
    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        raise SystemExit("DATABASE_URL is required; refusing to use a local default")
    password_file = os.environ.get("AYV_STAGING_DB_PASSWORD_FILE", "").strip()
    if not password_file:
        raise SystemExit(
            "AYV_STAGING_DB_PASSWORD_FILE is required; refusing passwordless repair"
        )
    password_path = Path(password_file)
    if not password_path.is_file():
        raise SystemExit(f"database password file does not exist: {password_file}")
    database_password = password_path.read_text(encoding="utf-8").rstrip("\r\n")
    if not database_password:
        raise SystemExit("database password file is empty")

    engine = sa.create_engine(
        database_url,
        connect_args={"password": database_password},
        pool_pre_ping=True,
    )
    try:
        with engine.begin() as connection:
            result = repair(connection)
    finally:
        engine.dispose()

    print(f"STAGING_REPAIR|table={result.table}|action={result.action}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
