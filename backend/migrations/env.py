from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection

from app.db.models import Base
from app.db.session import create_database_engine

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> str:
    database_url = os.environ.get("PORTFOLIO_DATABASE_URL") or config.get_main_option(
        "sqlalchemy.url"
    )
    if database_url is None:
        raise RuntimeError("Alembic database URL is not configured")
    return database_url


def _validate_foreign_key_integrity(connection: Connection) -> None:
    if (
        connection.dialect.name == "sqlite"
        and connection.exec_driver_sql("PRAGMA foreign_key_check").first() is not None
    ):
        raise RuntimeError("Database migration left foreign-key violations")


def _ensure_migration_transaction(connection: Connection) -> None:
    if connection.dialect.name == "sqlite":
        dbapi_connection = connection.connection.driver_connection
        if dbapi_connection is None:
            raise RuntimeError("SQLite migration connection is unavailable")
        if not dbapi_connection.in_transaction:
            connection.exec_driver_sql("BEGIN IMMEDIATE")


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            render_as_batch=True,
        )
        with context.begin_transaction():
            _ensure_migration_transaction(connection)
            context.run_migrations()
            _validate_foreign_key_integrity(connection)
        return

    # CLI migrations share startup's directory permissions and SQLite PRAGMAs.
    engine = create_database_engine(_database_url())
    try:
        with engine.connect() as connection:
            dbapi_connection = (
                connection.connection.driver_connection
                if connection.dialect.name == "sqlite"
                else None
            )
            try:
                if dbapi_connection is not None:
                    dbapi_connection.execute("PRAGMA foreign_keys=OFF")
                with connection.begin():
                    context.configure(
                        connection=connection,
                        target_metadata=target_metadata,
                        compare_type=True,
                        render_as_batch=True,
                    )
                    with context.begin_transaction():
                        _ensure_migration_transaction(connection)
                        context.run_migrations()
                        _validate_foreign_key_integrity(connection)
            finally:
                if dbapi_connection is not None:
                    try:
                        dbapi_connection.execute("PRAGMA legacy_alter_table=OFF")
                    finally:
                        dbapi_connection.execute("PRAGMA foreign_keys=ON")
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
