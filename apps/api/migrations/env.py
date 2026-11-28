from logging.config import fileConfig

from alembic import context
from sqlalchemy import inspect, text, engine_from_config, pool

from app.config import get_settings
from app.database import Base
from app import models  # noqa: F401


config = context.config
config.set_main_option("sqlalchemy.url", get_settings().database_url.replace("%", "%%"))
if config.config_file_name is not None:
    fileConfig(config.config_file_name)
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        # Alembic's historical default is VARCHAR(32), but this repository's
        # revision names from 0062 onward are longer.  Existing installations
        # at 0061 must be widened *before* Alembic writes the 0062 identifier.
        # New installations are covered in 0061 itself below.
        if connection.dialect.name == "postgresql":
            # SQLAlchemy 2 opens a transaction for the catalog inspection.
            # On a brand-new database the previous conditional commit was not
            # reached, so Alembic ran every revision within that implicit
            # transaction and the connection close rolled all DDL back.
            # End the inspection transaction before Alembic owns the one used
            # for migrations, regardless of whether alembic_version exists.
            has_alembic_version = "alembic_version" in inspect(connection).get_table_names()
            connection.commit()
            if has_alembic_version:
                connection.execute(text("ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(64)"))
                connection.commit()
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
        # Be explicit with SQLAlchemy 2 / psycopg: if Alembic joined an
        # already-open transaction, closing the connection otherwise rolls
        # back the DDL despite the revisions having been reported as run.
        connection.commit()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
