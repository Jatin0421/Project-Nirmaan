"""
Alembic Migration Environment — Project Nirmaan (Phase 5, Step 2B-2)

Resolves migration connection configuration exclusively through
app.services.postgres_config without embedded credentials or logging DSNs.
"""

from __future__ import annotations

from logging.config import fileConfig
import os
import sys
from pathlib import Path

from alembic import context

# Ensure backend/ is importable regardless of invocation CWD
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services.postgres_config import (  # noqa: E402
    PostgresConfigurationError,
    create_postgres_engine,
    dispose_postgres_engine,
    resolve_postgres_config,
)
from app.services.postgres_schema import metadata as target_metadata  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def _resolve_migration_dsn() -> str | None:
    """Resolve optional migration-specific DSN override before general runtime DSNs."""
    return (
        os.environ.get("NIRMAAN_PG_MIGRATION_URL")
        or os.environ.get("DATABASE_URL")
        or os.environ.get("POSTGRES_DSN")
        or None
    )


def run_migrations_offline() -> None:
    """
    Generate PostgreSQL DDL scripts without opening a live DB connection (--sql mode).
    Validates any supplied DSN through resolve_postgres_config; if rendering static SQL
    offline without credentials, uses dialect='postgresql' cleanly with zero live access.
    """
    raw_dsn = _resolve_migration_dsn()
    if raw_dsn:
        pg_config = resolve_postgres_config(database_url=raw_dsn)
        context.configure(
            url=pg_config.sqlalchemy_url,
            target_metadata=target_metadata,
            output_buffer=config.stdout,
            literal_binds=True,
            dialect_opts={"paramstyle": "named"},
            compare_type=True,
            compare_server_default=True,
        )
    else:
        context.configure(
            dialect_name="postgresql",
            target_metadata=target_metadata,
            output_buffer=config.stdout,
            literal_binds=True,
            dialect_opts={"paramstyle": "named"},
            compare_type=True,
            compare_server_default=True,
        )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """
    Execute migrations against a configured PostgreSQL instance using psycopg3.
    Fails closed when required PostgreSQL URL or credentials are missing or unsafe.
    Supports in-memory connection injection via config.attributes['connection'].
    """
    conn_override = config.attributes.get("connection", None)
    if conn_override is not None:
        context.configure(
            connection=conn_override,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            transaction_per_migration=True,
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    raw_dsn = _resolve_migration_dsn()
    if not raw_dsn:
        raise PostgresConfigurationError(
            "Online Alembic migration requires NIRMAAN_PG_MIGRATION_URL, DATABASE_URL, or POSTGRES_DSN."
        )

    pg_config = resolve_postgres_config(database_url=raw_dsn)
    connectable = create_postgres_engine(pg_config)
    # Use NullPool semantics on migration runs if needed while preserving connect_args/timeout checks
    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
                compare_server_default=True,
                transaction_per_migration=True,
            )

            with context.begin_transaction():
                context.run_migrations()
    finally:
        dispose_postgres_engine(connectable)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
