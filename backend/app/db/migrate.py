from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine


def upgrade_database(engine: Engine) -> None:
    """Run packaged Alembic migrations and preserve SQLite rows across table rebuilds."""
    backend_root = Path(__file__).resolve().parents[2]
    config = Config(str(backend_root / "alembic.ini"))
    config.set_main_option("script_location", str(backend_root / "migrations"))
    sqlite = engine.dialect.name == "sqlite"
    with engine.connect() as connection:
        dbapi_connection = connection.connection.driver_connection if sqlite else None
        try:
            if dbapi_connection is not None:
                dbapi_connection.execute("PRAGMA foreign_keys=OFF")
            with connection.begin():
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
        finally:
            if dbapi_connection is not None:
                try:
                    dbapi_connection.execute("PRAGMA legacy_alter_table=OFF")
                finally:
                    dbapi_connection.execute("PRAGMA foreign_keys=ON")
