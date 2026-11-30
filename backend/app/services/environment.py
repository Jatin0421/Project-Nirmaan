"""
Environment Isolation & Prerequisite Guards — Project Nirmaan (Phase 3)

Ensures local development and automated testing use local Firebase Emulators
and synthetic email delivery only, failing closed before any accidental call
to production Firebase Auth or Cloud Firestore.
"""

import os
from typing import Dict, Any, List, Optional
from urllib.parse import urlparse

try:
    import firebase_admin
except ImportError:
    firebase_admin = None


class EnvironmentIsolationError(RuntimeError):
    """Raised when Firebase environment isolation or staging prerequisites fail."""


def is_emulator_configured() -> bool:
    """Return True only when both Firebase Auth and Firestore emulators are configured."""
    auth_emu = (os.environ.get("FIREBASE_AUTH_EMULATOR_HOST") or "").strip()
    fs_emu = (os.environ.get("FIRESTORE_EMULATOR_HOST") or "").strip()
    return bool(auth_emu and fs_emu)


def get_configured_project_id() -> str:
    """Resolve the active Firebase project ID from Admin SDK or environment variables."""
    if firebase_admin and firebase_admin._apps:
        try:
            app = firebase_admin.get_app()
            if app and app.project_id:
                return str(app.project_id)
        except Exception:
            pass
    return (
        os.environ.get("FIREBASE_PROJECT_ID")
        or os.environ.get("GCLOUD_PROJECT")
        or os.environ.get("GOOGLE_CLOUD_PROJECT")
        or ""
    ).strip()


def is_demo_project_id(project_id: str) -> bool:
    """Firebase recommends 'demo-*' project IDs for isolated local emulator runs."""
    return bool(project_id and project_id.startswith("demo-"))


def get_email_prerequisite_status(
    child_email_domain: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Evaluate whether email domain and transactional email delivery prerequisites
    are satisfied for the active mode (mock in emulator, real provider in staging).
    """
    allow_real = (os.environ.get("NIRMAAN_ALLOW_REAL_PROVISIONING") or "false").strip().lower() == "true"
    domain = (
        child_email_domain
        if child_email_domain is not None
        else (os.environ.get("NIRMAAN_CHILD_EMAIL_DOMAIN") or ("demo-centre.nirmaan.example" if not allow_real else ""))
    ).strip().lower()
    email_mode = (os.environ.get("NIRMAAN_EMAIL_MODE") or ("mock" if not allow_real else "")).strip().lower()
    provider_ready = (
        (email_mode == "mock" and not allow_real)
        or (
            email_mode in {"smtp", "transactional_api"}
            and (os.environ.get("NIRMAAN_EMAIL_PROVIDER_CONFIGURED") or "").strip().lower() == "true"
        )
    )

    missing = []
    if not domain or domain == "nirmaan.local" or domain.endswith(".local"):
        missing.append("centre_owned_email_domain")
    if not provider_ready:
        missing.append("transactional_email_provider")

    return {
        "allow_real_provisioning": allow_real,
        "email_mode": email_mode or "unconfigured",
        "child_email_domain": domain or None,
        "ready": len(missing) == 0,
        "missing_prerequisites": missing,
    }


def assert_safe_provisioning_environment(allow_mock_sdk: bool = False) -> Dict[str, Any]:
    """
    Fail closed unless provisioning is explicitly locked to local Firebase Emulators
    with a demo-* project ID (or isolated mock SDK during unit tests).
    """
    allow_real = (os.environ.get("NIRMAAN_ALLOW_REAL_PROVISIONING") or "false").strip().lower() == "true"
    project_id = get_configured_project_id()
    emulator_ready = is_emulator_configured()

    if not allow_real:
        if not emulator_ready and not allow_mock_sdk:
            raise EnvironmentIsolationError(
                "Child provisioning blocked: FIREBASE_AUTH_EMULATOR_HOST and "
                "FIRESTORE_EMULATOR_HOST must both be configured for local development."
            )
        if project_id and not is_demo_project_id(project_id):
            raise EnvironmentIsolationError(
                f"Child provisioning blocked: non-demo Firebase project '{project_id}' "
                "cannot be targeted while NIRMAAN_ALLOW_REAL_PROVISIONING is false."
            )
        if not project_id and not allow_mock_sdk:
            raise EnvironmentIsolationError(
                "Child provisioning blocked: a 'demo-*' FIREBASE_PROJECT_ID is required in emulator mode."
            )
    else:
        if emulator_ready or is_demo_project_id(project_id):
            raise EnvironmentIsolationError(
                "Real provisioning cannot execute against emulator or demo-* configuration."
            )
        prereqs = get_email_prerequisite_status()
        if not prereqs["ready"]:
            raise EnvironmentIsolationError(
                "Staging provisioning blocked: missing prerequisites: "
                + ", ".join(prereqs["missing_prerequisites"])
            )

    return {
        "mode": "real" if allow_real else ("emulator" if emulator_ready else "mock_sdk"),
        "project_id": project_id or "demo-nirmaan-dev",
        "emulator_configured": emulator_ready,
    }


_DEFAULT_DEV_ORIGINS = (
    "http://localhost:5173,http://127.0.0.1:5173,"
    "http://localhost:3000,http://127.0.0.1:3000"
)
_VALID_APP_ENVIRONMENTS = frozenset({"development", "local", "staging", "production"})


def get_app_environment() -> str:
    """Return normalized deployment mode ('development', 'local', 'staging', or 'production')."""
    raw = (os.environ.get("NIRMAAN_ENV") or "development").strip().lower()
    if raw not in _VALID_APP_ENVIRONMENTS:
        raise EnvironmentIsolationError(
            f"Invalid NIRMAAN_ENV '{raw}'. Allowed values: development, local, staging, production."
        )
    return raw


def has_firebase_admin_credentials() -> bool:
    """Return True when real Firebase Admin SDK credentials are configured on this host."""
    gac = (os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    if gac and os.path.exists(gac):
        return True
    project_id = (os.environ.get("FIREBASE_PROJECT_ID") or "").strip()
    client_email = (os.environ.get("FIREBASE_CLIENT_EMAIL") or "").strip()
    private_key = (os.environ.get("FIREBASE_PRIVATE_KEY") or "").strip()
    return bool(project_id and client_email and private_key)


def resolve_cors_origins(
    raw_origins: Optional[str] = None,
    app_env: Optional[str] = None,
) -> List[str]:
    """
    Parse environment-driven CORS origins and reject unsafe wildcards.
    Staging and Production fail closed when ALLOWED_ORIGINS is missing or contains '*'.
    """
    env = (app_env or get_app_environment()).strip().lower()
    env_value = raw_origins if raw_origins is not None else os.environ.get("ALLOWED_ORIGINS")

    if env in {"production", "staging"}:
        if not env_value or not env_value.strip():
            raise EnvironmentIsolationError(
                f"ALLOWED_ORIGINS must be explicitly configured when NIRMAAN_ENV='{env}'."
            )
        candidates = [orig.strip() for orig in env_value.split(",") if orig.strip()]
    else:
        effective = env_value if (env_value is not None and env_value.strip()) else _DEFAULT_DEV_ORIGINS
        candidates = [orig.strip() for orig in effective.split(",") if orig.strip()]

    if not candidates:
        raise EnvironmentIsolationError("At least one valid CORS origin is required.")

    for origin in candidates:
        if origin == "*" or "*" in origin:
            raise EnvironmentIsolationError(
                "Wildcard CORS origins ('*') are forbidden when credentialed requests are enabled."
            )
        if env in {"production", "staging"}:
            lower_origin = origin.lower()
            parsed = urlparse(lower_origin)
            is_loopback = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            allow_local_staging_http = (
                env == "staging"
                and (os.environ.get("NIRMAAN_ALLOW_LOCAL_STAGING_HTTP") or "false").strip().lower() == "true"
                and parsed.scheme == "http"
                and is_loopback
            )
            if parsed.scheme != "https" and not allow_local_staging_http:
                raise EnvironmentIsolationError(
                    f"{env.capitalize()} CORS origin '{origin}' must use HTTPS."
                )
            if is_loopback and not allow_local_staging_http:
                raise EnvironmentIsolationError(
                    f"{env.capitalize()} CORS origin '{origin}' must not target localhost or loopback addresses."
                )

    return candidates


def validate_runtime_configuration(
    *,
    app_env: Optional[str] = None,
    raw_origins: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Validate runtime startup prerequisites cleanly by environment:
      - development / local: permits emulators (demo-*) or degraded inspection mode.
      - staging / production: requires Firebase Admin credentials, forbids emulators/demo-*,
        and enforces explicit non-wildcard CORS origins (HTTPS in production).
    """
    env = (app_env or get_app_environment()).strip().lower()
    origins = resolve_cors_origins(raw_origins=raw_origins, app_env=env)
    emulator_ready = is_emulator_configured()
    project_id = get_configured_project_id()
    creds_ready = has_firebase_admin_credentials()

    if env in {"production", "staging"}:
        if emulator_ready or is_demo_project_id(project_id):
            raise EnvironmentIsolationError(
                f"Firebase emulator or 'demo-*' project configuration is forbidden in '{env}' mode."
            )
        if not creds_ready:
            raise EnvironmentIsolationError(
                f"Firebase Admin SDK credentials are required to start NIRMAAN in '{env}' mode."
            )
        allow_real = (os.environ.get("NIRMAAN_ALLOW_REAL_PROVISIONING") or "false").strip().lower() == "true"
        if allow_real:
            prereqs = get_email_prerequisite_status()
            if not prereqs["ready"]:
                raise EnvironmentIsolationError(
                    "Real child provisioning requires verified email prerequisites: "
                    + ", ".join(prereqs["missing_prerequisites"])
                )

    return {
        "environment": env,
        "allowed_origins": origins,
        "emulator_configured": emulator_ready,
        "firebase_credentials_configured": creds_ready,
        "project_id": project_id or None,
    }

