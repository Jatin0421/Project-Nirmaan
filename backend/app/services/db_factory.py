"""
Repository factory for Project Nirmaan.

Supports JSON persistence (default) and PostgreSQL persistence via
`NIRMAAN_DB_BACKEND` while always preserving explicit isolated `Database`
test instances wrapped as `JsonDatabaseRepository`.
"""

import os
import threading
from typing import Dict, Optional, Union

import app.services.database as database_mod
from app.services.database import Database
from app.services.json_repository import JsonDatabaseRepository
from app.services.postgres_config import PostgresConfig, resolve_postgres_config
from app.services.postgres_repository import PostgresDatabaseRepository
from app.services.repository import DatabaseRepository

_PG_REPO_LOCK = threading.Lock()
_PG_REPO_CACHE: Dict[PostgresConfig, PostgresDatabaseRepository] = {}


def get_active_backend_name() -> str:
    """Return configured backend name, defaulting safely to 'json'."""
    configured = os.environ.get("NIRMAAN_DB_BACKEND", "json")
    clean = (configured or "json").strip().lower()
    return clean or "json"


def dispose_repository_resources() -> None:
    """Dispose any cached PostgreSQL repository engines/pools cleanly."""
    with _PG_REPO_LOCK:
        cached_repos = list(_PG_REPO_CACHE.values())
        _PG_REPO_CACHE.clear()
    for repo in cached_repos:
        repo.dispose()


def _get_or_create_postgres_repository() -> PostgresDatabaseRepository:
    """Resolve and cache a thread-safe PostgresDatabaseRepository for active config."""
    resolved_cfg = resolve_postgres_config()
    with _PG_REPO_LOCK:
        cached = _PG_REPO_CACHE.get(resolved_cfg)
        if cached is not None:
            return cached
        repo = PostgresDatabaseRepository(config=resolved_cfg)
        _PG_REPO_CACHE[resolved_cfg] = repo
        return repo


def get_repository(
    backend: Optional[Union[Database, DatabaseRepository]] = None,
) -> DatabaseRepository:
    """
    Resolve a DatabaseRepository instance.

    - If `backend` already satisfies DatabaseRepository (e.g., JsonDatabaseRepository
      or PostgresDatabaseRepository), return it directly.
    - If `backend` is an explicit non-singleton `Database` instance (such as an
      isolated test fixture), wrap it in JsonDatabaseRepository regardless of
      NIRMAAN_DB_BACKEND.
    - Otherwise resolve according to NIRMAAN_DB_BACKEND ('json' default or
      'postgresql'/'postgres'), failing closed on invalid/missing PostgreSQL config.
    """
    if backend is not None and not isinstance(backend, Database):
        return backend

    if isinstance(backend, Database) and not getattr(backend, "_is_default_global_singleton", False):
        return JsonDatabaseRepository(backend)

    backend_name = get_active_backend_name()
    if backend_name == "json":
        target_store = backend if isinstance(backend, Database) else database_mod.db
        return JsonDatabaseRepository(target_store)
    if backend_name in ("postgresql", "postgres"):
        return _get_or_create_postgres_repository()

    raise ValueError(
        f"Unsupported NIRMAAN_DB_BACKEND '{backend_name}'. Valid backends are 'json' and 'postgresql'."
    )


def get_default_repository() -> DatabaseRepository:
    """Return the DatabaseRepository bound to the currently active configured backend."""
    return get_repository()
