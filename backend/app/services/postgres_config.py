"""
PostgreSQL Connection & Pool Configuration Foundation — Project Nirmaan (Phase 5, Step 2B-2)

Provides centralized, security-hardened PostgreSQL connection configuration for
future PostgreSQL repository work and Alembic migrations while keeping local
JSON persistence completely independent of DATABASE_URL.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import os
from typing import Any, Dict, Optional
from urllib.parse import parse_qsl, quote, unquote, urlparse, urlunparse

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.services.environment import get_app_environment

logger = logging.getLogger("nirmaan.postgres")

_VALID_PG_SCHEMES = frozenset({"postgresql", "postgres", "postgresql+psycopg"})
_ALLOWED_TLS_SSLMODES = frozenset({"require", "verify-ca", "verify-full"})
_INSECURE_SSLMODES = frozenset({"disable", "allow", "prefer"})
_ALL_SSLMODES = _ALLOWED_TLS_SSLMODES | _INSECURE_SSLMODES
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_PLACEHOLDER_PASSWORDS = frozenset(
    {"password", "postgres", "admin", "root", "123456", "changeme", "secret", "nirmaan"}
)


class PostgresConfigurationError(ValueError):
    """Raised when PostgreSQL connection or pool configuration is missing or unsafe."""


def _parse_int_setting(
    raw_value: Optional[str],
    *,
    name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    if raw_value is None or not str(raw_value).strip():
        return default
    try:
        parsed = int(str(raw_value).strip())
    except ValueError as exc:
        raise PostgresConfigurationError(
            f"Invalid integer for {name}; expected a number between {minimum} and {maximum}."
        ) from exc
    if parsed < minimum or parsed > maximum:
        raise PostgresConfigurationError(
            f"{name} must be between {minimum} and {maximum}."
        )
    return parsed


def _parse_bool_setting(raw_value: Optional[str], *, name: str, default: bool) -> bool:
    if raw_value is None or not str(raw_value).strip():
        return default
    normalized = str(raw_value).strip().lower()
    if normalized in {"true", "1", "yes", "on"}:
        return True
    if normalized in {"false", "0", "no", "off"}:
        return False
    raise PostgresConfigurationError(
        f"Invalid boolean for {name}; expected true or false."
    )


def sanitize_postgres_url(raw_url: Optional[str]) -> str:
    """Redact credentials and query secrets from a database URL before logging or diagnostics."""
    if not raw_url or not str(raw_url).strip():
        return "<unconfigured>"
    try:
        parsed = urlparse(str(raw_url).strip())
        if not parsed.scheme or not parsed.netloc:
            return "<redacted-invalid-dsn>"
        host = parsed.hostname or "<unknown-host>"
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port_part = f":{parsed.port}" if parsed.port else ""
        user_part = f"{unquote(parsed.username)}:***@" if parsed.username else "***@"
        safe_query = "&".join(
            f"{k}=***" if "pass" in k.lower() or "key" in k.lower() or "secret" in k.lower() else f"{k}={v}"
            for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        )
        return urlunparse((parsed.scheme, f"{user_part}{host}{port_part}", parsed.path or "", "", safe_query, ""))
    except Exception:
        return "<redacted-dsn>"


def is_postgres_configured(
    *,
    database_url: Optional[str] = None,
) -> bool:
    """Return True when DATABASE_URL / POSTGRES_DSN is non-empty without exposing credentials."""
    if database_url is not None:
        return bool(str(database_url).strip())
    return bool(
        (os.environ.get("DATABASE_URL") or "").strip()
        or (os.environ.get("POSTGRES_DSN") or "").strip()
    )


@dataclass(frozen=True)
class PostgresConfig:
    """Validated runtime configuration for PostgreSQL engine creation (credentials redacted in logs)."""

    sqlalchemy_url: str
    host: str
    port: int
    database: str
    sslmode: Optional[str]
    sslrootcert: Optional[str]
    app_env: str
    pool_size: int = 5
    max_overflow: int = 10
    pool_timeout: int = 30
    pool_recycle: int = 1800
    pool_pre_ping: bool = True
    connect_timeout: int = 10
    statement_timeout_ms: int = 15000
    application_name: str = "nirmaan-api"

    @property
    def is_remote_host(self) -> bool:
        return self.host.lower() not in _LOOPBACK_HOSTS

    @property
    def safe_summary(self) -> Dict[str, Any]:
        return {
            "host": self.host,
            "port": self.port,
            "database": self.database,
            "sslmode": self.sslmode or "default",
            "app_env": self.app_env,
            "pool_size": self.pool_size,
            "max_overflow": self.max_overflow,
            "pool_timeout": self.pool_timeout,
            "pool_recycle": self.pool_recycle,
            "pool_pre_ping": self.pool_pre_ping,
            "connect_timeout": self.connect_timeout,
            "statement_timeout_ms": self.statement_timeout_ms,
        }

    def __repr__(self) -> str:
        return (
            "PostgresConfig("
            f"host={self.host!r}, port={self.port}, database={self.database!r}, "
            f"sslmode={self.sslmode!r}, app_env={self.app_env!r}, "
            f"pool_size={self.pool_size}, max_overflow={self.max_overflow})"
        )

    __str__ = __repr__


def resolve_postgres_config(
    *,
    database_url: Optional[str] = None,
    app_env: Optional[str] = None,
    require_credentials: bool = True,
) -> PostgresConfig:
    """
    Parse and validate PostgreSQL connection & pool configuration from environment
    variables without hardcoding credentials or unsafe defaults.
    """
    resolved_env = (app_env or get_app_environment()).strip().lower()
    raw_url = (
        database_url
        if database_url is not None
        else (os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_DSN") or "")
    )
    cleaned_url = str(raw_url).strip()
    if not cleaned_url:
        raise PostgresConfigurationError(
            "PostgreSQL connection URL is not configured (set DATABASE_URL or POSTGRES_DSN)."
        )

    parsed = urlparse(cleaned_url)
    scheme = (parsed.scheme or "").strip().lower()
    if scheme not in _VALID_PG_SCHEMES:
        raise PostgresConfigurationError(
            "Unsupported database URL scheme; expected postgresql:// or postgresql+psycopg://."
        )

    host = (parsed.hostname or "").strip()
    if not host:
        raise PostgresConfigurationError("PostgreSQL URL must specify a non-empty host.")

    try:
        port = parsed.port if parsed.port is not None else 5432
    except ValueError as exc:
        raise PostgresConfigurationError("PostgreSQL URL contains an invalid port.") from exc
    if port < 1 or port > 65535:
        raise PostgresConfigurationError("PostgreSQL port must be between 1 and 65535.")

    database = unquote(parsed.path or "").lstrip("/").strip()
    if not database or "/" in database:
        raise PostgresConfigurationError("PostgreSQL URL must specify a valid database name.")

    username = unquote(parsed.username) if parsed.username is not None else ""
    password = unquote(parsed.password) if parsed.password is not None else ""

    query_pairs = dict(parse_qsl(parsed.query, keep_blank_values=False))

    has_pgpass = bool(
        os.environ.get("PGPASSFILE")
        or query_pairs.get("passfile")
        or os.path.exists(os.path.expandvars(r"%APPDATA%\postgresql\pgpass.conf"))
        or os.path.exists(os.path.expanduser("~/.pgpass"))
    )

    if require_credentials:
        if not username.strip():
            raise PostgresConfigurationError(
                "PostgreSQL connection URL is missing required username credentials."
            )
        if not password.strip() and not (host.lower() in _LOOPBACK_HOSTS and has_pgpass):
            raise PostgresConfigurationError(
                "PostgreSQL connection URL is missing required password credentials."
            )

    if resolved_env == "production" and password.strip().lower() in _PLACEHOLDER_PASSWORDS:
        raise PostgresConfigurationError(
            "Production PostgreSQL configuration rejects weak or placeholder passwords."
        )

    if resolved_env == "staging" and host.lower() not in _LOOPBACK_HOSTS and password.strip().lower() in _PLACEHOLDER_PASSWORDS:
        raise PostgresConfigurationError(
            "Remote staging PostgreSQL configuration rejects placeholder passwords."
        )

    env_sslmode = (os.environ.get("NIRMAAN_PG_SSLMODE") or "").strip().lower()
    dsn_sslmode = (query_pairs.get("sslmode") or "").strip().lower()
    if dsn_sslmode and env_sslmode and dsn_sslmode != env_sslmode:
        raise PostgresConfigurationError(
            "Conflicting sslmode values between DATABASE_URL and NIRMAAN_PG_SSLMODE."
        )
    sslmode = dsn_sslmode or env_sslmode or None
    if sslmode and sslmode not in _ALL_SSLMODES:
        raise PostgresConfigurationError(
            f"Unsupported PostgreSQL sslmode '{sslmode}'."
        )

    sslrootcert = (
        (query_pairs.get("sslrootcert") or "").strip()
        or (os.environ.get("NIRMAAN_PG_SSLROOTCERT") or "").strip()
        or None
    )

    is_remote = host.lower() not in _LOOPBACK_HOSTS
    if resolved_env == "production":
        if sslmode not in _ALLOWED_TLS_SSLMODES:
            raise PostgresConfigurationError(
                "Production PostgreSQL connections require encrypted TLS sslmode "
                "('require', 'verify-ca', or 'verify-full')."
            )
    elif resolved_env == "staging":
        if is_remote and sslmode not in _ALLOWED_TLS_SSLMODES:
            raise PostgresConfigurationError(
                "Remote staging PostgreSQL connections require encrypted TLS sslmode "
                "('require', 'verify-ca', or 'verify-full')."
            )
        if sslmode == "disable":
            raise PostgresConfigurationError(
                "sslmode=disable is forbidden in staging environments."
            )

    pool_size = _parse_int_setting(
        os.environ.get("NIRMAAN_PG_POOL_SIZE"),
        name="NIRMAAN_PG_POOL_SIZE",
        default=5,
        minimum=1,
        maximum=100,
    )
    max_overflow = _parse_int_setting(
        os.environ.get("NIRMAAN_PG_MAX_OVERFLOW"),
        name="NIRMAAN_PG_MAX_OVERFLOW",
        default=10,
        minimum=0,
        maximum=100,
    )
    pool_timeout = _parse_int_setting(
        os.environ.get("NIRMAAN_PG_POOL_TIMEOUT"),
        name="NIRMAAN_PG_POOL_TIMEOUT",
        default=30,
        minimum=1,
        maximum=300,
    )
    pool_recycle = _parse_int_setting(
        os.environ.get("NIRMAAN_PG_POOL_RECYCLE"),
        name="NIRMAAN_PG_POOL_RECYCLE",
        default=1800,
        minimum=60,
        maximum=86400,
    )
    pool_pre_ping = _parse_bool_setting(
        os.environ.get("NIRMAAN_PG_POOL_PRE_PING"),
        name="NIRMAAN_PG_POOL_PRE_PING",
        default=True,
    )
    connect_timeout = _parse_int_setting(
        os.environ.get("NIRMAAN_PG_CONNECT_TIMEOUT"),
        name="NIRMAAN_PG_CONNECT_TIMEOUT",
        default=10,
        minimum=1,
        maximum=60,
    )
    statement_timeout_ms = _parse_int_setting(
        os.environ.get("NIRMAAN_PG_STATEMENT_TIMEOUT_MS"),
        name="NIRMAAN_PG_STATEMENT_TIMEOUT_MS",
        default=15000,
        minimum=500,
        maximum=300000,
    )

    quoted_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    auth_part = quote(username, safe="")
    if password:
        auth_part = f"{auth_part}:{quote(password, safe='')}"
    normalized_netloc = f"{auth_part}@{quoted_host}:{port}"

    normalized_query_items = {
        k: v for k, v in query_pairs.items() if k not in {"sslmode", "sslrootcert", "connect_timeout"}
    }
    if sslmode:
        normalized_query_items["sslmode"] = sslmode
    if sslrootcert:
        normalized_query_items["sslrootcert"] = sslrootcert
    normalized_query = "&".join(
        f"{quote(str(k), safe='')}={quote(str(v), safe='/\\:.')}"
        for k, v in sorted(normalized_query_items.items())
    )
    sqlalchemy_url = urlunparse(
        ("postgresql+psycopg", normalized_netloc, f"/{quote(database, safe='')}", "", normalized_query, "")
    )

    return PostgresConfig(
        sqlalchemy_url=sqlalchemy_url,
        host=host,
        port=port,
        database=database,
        sslmode=sslmode,
        sslrootcert=sslrootcert,
        app_env=resolved_env,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
        pool_recycle=pool_recycle,
        pool_pre_ping=pool_pre_ping,
        connect_timeout=connect_timeout,
        statement_timeout_ms=statement_timeout_ms,
    )


def create_postgres_engine(config: PostgresConfig) -> Engine:
    """
    Create a SQLAlchemy 2.0 Core Engine using psycopg3 with explicit pool bounds
    and statement timeout. Never logs credentials or connection URLs.
    """
    connect_args: Dict[str, Any] = {
        "connect_timeout": config.connect_timeout,
        "application_name": config.application_name,
        "options": f"-c statement_timeout={config.statement_timeout_ms}",
    }
    if config.sslmode:
        connect_args["sslmode"] = config.sslmode
    if config.sslrootcert:
        connect_args["sslrootcert"] = config.sslrootcert

    logger.info(
        "postgres_engine_initialized",
        extra={
            "host": config.host,
            "port": config.port,
            "database": config.database,
            "sslmode": config.sslmode or "default",
            "pool_size": config.pool_size,
            "max_overflow": config.max_overflow,
        },
    )
    return create_engine(
        config.sqlalchemy_url,
        pool_size=config.pool_size,
        max_overflow=config.max_overflow,
        pool_timeout=config.pool_timeout,
        pool_recycle=config.pool_recycle,
        pool_pre_ping=config.pool_pre_ping,
        hide_parameters=True,
        connect_args=connect_args,
    )


def verify_postgres_connectivity(engine: Engine) -> bool:
    """Execute a lightweight SELECT 1 probe and raise sanitized configuration/runtime failure on error."""
    try:
        with engine.connect() as connection:
            value = connection.execute(text("SELECT 1")).scalar_one()
            return value == 1
    except SQLAlchemyError as exc:
        logger.error(
            "postgres_connectivity_check_failed",
            extra={"error_type": type(exc).__name__},
        )
        raise RuntimeError(f"PostgreSQL connectivity check failed ({type(exc).__name__}).") from exc


def dispose_postgres_engine(engine: Optional[Engine]) -> None:
    """Safely dispose a SQLAlchemy Engine during shutdown or test teardown."""
    if engine is None:
        return
    try:
        engine.dispose()
        logger.info("postgres_engine_disposed")
    except Exception as exc:
        logger.warning(
            "postgres_engine_dispose_warning",
            extra={"error_type": type(exc).__name__},
        )

