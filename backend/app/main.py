"""
NIRMAAN — Adaptive Educational & Rehabilitation Web Platform
FastAPI Application Entry Point.

Authentication:
  - Firebase Admin SDK verifies Firebase ID tokens sent as Bearer tokens.
  - The browser submits a Firebase ID token (obtained from Firebase Auth).
  - FastAPI verifies the token using firebase_admin.auth.verify_id_token().
  - After verification, the trusted Firebase UID is used to look up the
    Nirmaan user profile and role from the existing backend data store.
  - No custom token generation or plaintext password handling occurs here.
"""

from collections import deque
from contextlib import asynccontextmanager
import logging
import os
import threading
import time
from typing import Any, Callable, Deque, Dict, Optional, Tuple

import firebase_admin
from firebase_admin import credentials as fb_credentials
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import api_router
from app.services.db_factory import (
    dispose_repository_resources,
    get_active_backend_name,
    get_repository,
)
from app.services.environment import (
    get_app_environment,
    resolve_cors_origins,
    validate_runtime_configuration,
)

logger = logging.getLogger("nirmaan.app")


# ── Firebase Admin SDK Initialization ────────────────────────────────────────
# The Admin SDK is initialized once at startup.
# Credentials are loaded from GOOGLE_APPLICATION_CREDENTIALS (env var pointing
# to service account JSON) OR from individual FIREBASE_* env vars.
# NEVER place private keys in source code or frontend files.

def _build_emulator_credential():
    """Minimal credential for local Firebase Emulators; avoids ADC/metadata-server lookups."""
    from google.auth.credentials import AnonymousCredentials
    from datetime import datetime, timedelta, timezone

    class _EmulatorCredential(fb_credentials.Base):
        def get_credential(self):
            return AnonymousCredentials()

        def get_access_token(self):
            return fb_credentials.AccessTokenInfo(
                "owner",
                datetime.now(timezone.utc) + timedelta(hours=1),
            )

    return _EmulatorCredential()


def _initialize_firebase():
    """Initialize Firebase Admin SDK according to validated environment rules."""
    runtime_cfg = validate_runtime_configuration()
    app_env = runtime_cfg["environment"]

    if firebase_admin._apps:
        return  # Already initialized

    # Fail-safe Emulator Priority: strictly blocked in staging/production above.
    auth_emu = (os.environ.get("FIREBASE_AUTH_EMULATOR_HOST") or "").strip()
    fs_emu = (os.environ.get("FIRESTORE_EMULATOR_HOST") or "").strip()
    if auth_emu and fs_emu:
        emu_project = (
            os.environ.get("FIREBASE_PROJECT_ID")
            or os.environ.get("GCLOUD_PROJECT")
            or "demo-nirmaan-dev"
        ).strip()
        if not emu_project.startswith("demo-"):
            raise RuntimeError(
                f"Refusing to start emulator mode with non-demo project ID '{emu_project}'."
            )
        firebase_admin.initialize_app(
            credential=_build_emulator_credential(),
            options={"projectId": emu_project},
        )
        logger.info("Firebase Admin SDK initialized in EMULATOR mode project=%s", emu_project)
        return

    # Option 1: GOOGLE_APPLICATION_CREDENTIALS env var (service account JSON path)
    gac = (os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    if gac and os.path.exists(gac):
        cred = fb_credentials.Certificate(gac)
        firebase_admin.initialize_app(cred)
        logger.info("Firebase Admin SDK initialized via GOOGLE_APPLICATION_CREDENTIALS")
        return

    # Option 2: Individual FIREBASE_* environment variables
    project_id = (os.environ.get("FIREBASE_PROJECT_ID") or "").strip()
    client_email = (os.environ.get("FIREBASE_CLIENT_EMAIL") or "").strip()
    private_key = os.environ.get("FIREBASE_PRIVATE_KEY", "").replace("\\n", "\n")

    if project_id and client_email and private_key:
        cred = fb_credentials.Certificate({
            "type": "service_account",
            "project_id": project_id,
            "client_email": client_email,
            "private_key": private_key,
            "token_uri": "https://oauth2.googleapis.com/token",
        })
        firebase_admin.initialize_app(cred)
        logger.info("Firebase Admin SDK initialized via FIREBASE_* environment variables")
        return

    # Staging/production already raised via validate_runtime_configuration(); only dev/local reaches here
    logger.warning(
        "Firebase Admin SDK credentials not found in %s mode; running in local inspection/degraded mode.",
        app_env,
    )
    # Running in degraded mode: token verification will fail until credentials or emulators are configured
    return


# ── Request Body Size & In-Process Rate Limiting ─────────────────────────────

DEFAULT_MAX_REQUEST_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB; covers legitimate tracing/session payloads
_BODY_LIMIT_EXEMPT_PATHS = frozenset({"/", "/health", "/api/events/stream"})


def resolve_max_request_body_bytes() -> int:
    """Resolve positive maximum request body byte limit from NIRMAAN_MAX_REQUEST_BODY_BYTES."""
    raw = (os.environ.get("NIRMAAN_MAX_REQUEST_BODY_BYTES") or "").strip()
    if not raw:
        return DEFAULT_MAX_REQUEST_BODY_BYTES
    try:
        parsed = int(raw)
        return parsed if parsed > 0 else DEFAULT_MAX_REQUEST_BODY_BYTES
    except ValueError:
        return DEFAULT_MAX_REQUEST_BODY_BYTES


class _RequestBodyTooLarge(HTTPException):
    """HTTPException(413) raised as soon as streamed body bytes exceed the cap."""

    def __init__(self) -> None:
        super().__init__(status_code=413, detail="Request payload too large.")


def _contains_body_too_large(exc: BaseException) -> bool:
    if isinstance(exc, _RequestBodyTooLarge):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return any(_contains_body_too_large(sub) for sub in exc.exceptions)
    return False


class RequestBodyLimitMiddleware:
    """
    Pure ASGI middleware enforcing a streaming request-body byte limit without buffering large bodies.
    Checks Content-Length upfront when present and also enforces byte counts on chunked/incorrect streams.
    Exempts OPTIONS preflight, /, /health, and static /dist assets.
    """

    def __init__(self, app: Callable[..., Any], *, max_body_bytes: int, app_env: str) -> None:
        self.app = app
        self.max_body_bytes = max(1, int(max_body_bytes))
        self.app_env = app_env

    def _error_json(self, scope: Dict[str, Any], *, status_code: int, detail: str) -> JSONResponse:
        path = scope.get("path", "")
        headers_raw = {k.lower(): v.decode("latin-1") for k, v in scope.get("headers", ())}
        is_https = (
            scope.get("scheme") == "https"
            or headers_raw.get("x-forwarded-proto", "").strip().lower() == "https"
        )
        response = JSONResponse(status_code=status_code, content={"detail": detail})
        _apply_security_headers(response, app_env=self.app_env, is_https=is_https, path=path)
        return response

    async def __call__(self, scope: Dict[str, Any], receive: Callable[..., Any], send: Callable[..., Any]) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = (scope.get("method") or "GET").upper()
        path = scope.get("path") or ""
        if method == "OPTIONS" or path in _BODY_LIMIT_EXEMPT_PATHS or path.startswith("/dist"):
            await self.app(scope, receive, send)
            return

        cl_values = [
            v.decode("latin-1").strip()
            for k, v in scope.get("headers", ())
            if k.lower() == b"content-length"
        ]
        if cl_values:
            try:
                parsed_lengths = {int(v) for v in cl_values}
                if len(parsed_lengths) != 1:
                    raise ValueError("Conflicting Content-Length headers")
                declared_length = next(iter(parsed_lengths))
                if declared_length < 0:
                    raise ValueError("Negative Content-Length header")
            except ValueError:
                err_resp = self._error_json(scope, status_code=400, detail="Invalid Content-Length header.")
                await err_resp(scope, receive, send)
                return

            if declared_length > self.max_body_bytes:
                err_resp = self._error_json(
                    scope,
                    status_code=413,
                    detail="Request payload too large.",
                )
                await err_resp(scope, receive, send)
                return

        total_received = 0
        response_started = False
        too_large_triggered = False

        async def limited_receive() -> Dict[str, Any]:
            nonlocal total_received, too_large_triggered
            message = await receive()
            if message.get("type") == "http.request":
                chunk = message.get("body", b"")
                total_received += len(chunk)
                if total_received > self.max_body_bytes:
                    too_large_triggered = True
                    raise _RequestBodyTooLarge()
            return message

        async def tracked_send(message: Dict[str, Any]) -> None:
            nonlocal response_started
            if too_large_triggered and not response_started:
                return
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except Exception as exc:
            if not too_large_triggered and not _contains_body_too_large(exc):
                raise
            too_large_triggered = True

        if too_large_triggered and not response_started:
            err_resp = self._error_json(
                scope,
                status_code=413,
                detail="Request payload too large.",
            )
            await err_resp(scope, receive, send)


class SlidingWindowRateLimiter:
    """
    Thread-safe, process-local sliding-window API rate limiter per client IP and bucket.
    Evicts expired empty buckets cleanly and enforces a bounded max_buckets cap.
    NOTE: Multi-worker or multi-replica Staging/Production requires Redis, API Gateway, or WAF shared rate limiting.
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        window_seconds: int = 60,
        default_max_requests: int = 300,
        auth_max_requests: int = 60,
        session_write_max_requests: int = 240,
        trust_proxy_headers: bool = False,
        max_buckets: int = 10000,
        prune_interval: int = 128,
    ) -> None:
        self.enabled = enabled
        self.window_seconds = max(1, int(window_seconds))
        self.default_max_requests = max(1, int(default_max_requests))
        self.auth_max_requests = max(1, int(auth_max_requests))
        self.session_write_max_requests = max(1, int(session_write_max_requests))
        self.trust_proxy_headers = trust_proxy_headers
        self.max_buckets = max(1, int(max_buckets))
        self._prune_interval = max(1, int(prune_interval))
        self._check_ops = 0
        self._lock = threading.Lock()
        self._buckets: Dict[Tuple[str, str], Deque[float]] = {}

    @classmethod
    def from_env(cls) -> "SlidingWindowRateLimiter":
        def _env_int(key: str, default: int) -> int:
            raw = (os.environ.get(key) or "").strip()
            if not raw:
                return default
            try:
                return max(1, int(raw))
            except ValueError:
                return default

        enabled = (os.environ.get("NIRMAAN_RATE_LIMIT_ENABLED") or "true").strip().lower() != "false"
        trust_proxy = (os.environ.get("NIRMAAN_TRUST_PROXY_HEADERS") or "false").strip().lower() == "true"
        return cls(
            enabled=enabled,
            window_seconds=_env_int("NIRMAAN_RATE_LIMIT_WINDOW_SECONDS", 60),
            default_max_requests=_env_int("NIRMAAN_RATE_LIMIT_DEFAULT_MAX", 300),
            auth_max_requests=_env_int("NIRMAAN_RATE_LIMIT_AUTH_MAX", 60),
            session_write_max_requests=_env_int("NIRMAAN_RATE_LIMIT_SESSION_MAX", 240),
            trust_proxy_headers=trust_proxy,
            max_buckets=_env_int("NIRMAAN_RATE_LIMIT_MAX_BUCKETS", 10000),
        )

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
            self._check_ops = 0

    def bucket_count(self) -> int:
        with self._lock:
            return len(self._buckets)

    def _prune_expired_unlocked(self, cutoff: float) -> int:
        expired_keys = []
        for bucket_key, entries in self._buckets.items():
            while entries and entries[0] <= cutoff:
                entries.popleft()
            if not entries:
                expired_keys.append(bucket_key)
        for bucket_key in expired_keys:
            del self._buckets[bucket_key]
        return len(expired_keys)

    def prune_expired(self, now: Optional[float] = None) -> int:
        """Remove expired timestamps and delete empty buckets without dropping active windows."""
        ref_now = time.monotonic() if now is None else now
        cutoff = ref_now - self.window_seconds
        with self._lock:
            return self._prune_expired_unlocked(cutoff)

    def _classify_request(self, path: str, method: str) -> Tuple[str, int]:
        if path in {"/api/auth/register", "/api/auth/child/activate"} or (
            path.startswith("/api/admin/children/") and path.endswith(("/reset-link", "/provision-auth"))
        ):
            return ("auth_sensitive", self.auth_max_requests)
        if path.startswith("/api/activity-sessions/") and method in {"POST", "PATCH"}:
            return ("session_write", self.session_write_max_requests)
        return ("default", self.default_max_requests)

    def _client_key(self, request: Request) -> str:
        if self.trust_proxy_headers:
            forwarded = (request.headers.get("x-forwarded-for") or "").strip()
            if forwarded:
                first_ip = forwarded.split(",", 1)[0].strip()
                if first_ip:
                    return first_ip
        return request.client.host if request.client and request.client.host else "unknown"

    def check(self, request: Request) -> Tuple[bool, int, int, int]:
        """Return (allowed, limit, remaining, retry_after_seconds)."""
        if not self.enabled:
            return (True, self.default_max_requests, self.default_max_requests, 0)

        bucket_name, limit = self._classify_request(request.url.path, request.method.upper())
        key = (self._client_key(request), bucket_name)
        now = time.monotonic()
        cutoff = now - self.window_seconds

        with self._lock:
            self._check_ops += 1
            if self._check_ops >= self._prune_interval:
                self._check_ops = 0
                self._prune_expired_unlocked(cutoff)

            entries = self._buckets.get(key)
            if entries is not None:
                while entries and entries[0] <= cutoff:
                    entries.popleft()
                if not entries:
                    del self._buckets[key]
                    entries = None

            if entries is not None and len(entries) >= limit:
                retry_after = max(1, int(self.window_seconds - (now - entries[0])) + 1)
                return (False, limit, 0, retry_after)

            if entries is None:
                if len(self._buckets) >= self.max_buckets:
                    self._prune_expired_unlocked(cutoff)
                while len(self._buckets) >= self.max_buckets:
                    oldest_key = min(
                        self._buckets,
                        key=lambda k: self._buckets[k][-1] if self._buckets[k] else -1.0,
                    )
                    del self._buckets[oldest_key]
                entries = deque()
                self._buckets[key] = entries

            entries.append(now)
            remaining = max(0, limit - len(entries))
            return (True, limit, remaining, 0)


def _apply_security_headers(response, *, app_env: str, is_https: bool, path: str) -> None:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'",
    )
    if path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    if app_env in {"staging", "production"} or is_https:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")


class SecurityAndRateLimitMiddleware:
    """
    Pure ASGI middleware enforcing sliding-window rate limiting and secure response headers.
    Avoids BaseHTTPMiddleware buffering deadlocks with Starlette StreamingResponse / SSE.
    """

    def __init__(self, app: Any, *, app_env: str, rate_limiter: SlidingWindowRateLimiter) -> None:
        self.app = app
        self.app_env = app_env
        self.rate_limiter = rate_limiter

    async def __call__(self, scope: Dict[str, Any], receive: Callable[..., Any], send: Callable[..., Any]) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        path = request.url.path
        method = request.method.upper()
        is_https = (
            request.url.scheme == "https"
            or (request.headers.get("x-forwarded-proto") or "").strip().lower() == "https"
        )

        rate_info: Optional[Tuple[bool, int, int, int]] = None
        if path.startswith("/api/") and method != "OPTIONS":
            rate_info = self.rate_limiter.check(request)
            allowed, limit, remaining, retry_after = rate_info
            if not allowed:
                blocked = JSONResponse(
                    status_code=429,
                    content={"detail": "Too many requests. Please slow down and try again shortly."},
                    headers={
                        "Retry-After": str(retry_after),
                        "X-RateLimit-Limit": str(limit),
                        "X-RateLimit-Remaining": "0",
                    },
                )
                _apply_security_headers(blocked, app_env=self.app_env, is_https=is_https, path=path)
                await blocked(scope, receive, send)
                return

        async def send_wrapper(message: Dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                raw_headers = list(message.get("headers", []))
                header_keys = {k.decode("latin-1").lower() for k, v in raw_headers}

                def _append_header(name: str, value: str):
                    if name.lower() not in header_keys:
                        raw_headers.append((name.encode("latin-1"), value.encode("latin-1")))
                        header_keys.add(name.lower())

                if rate_info is not None:
                    _, limit, remaining, _ = rate_info
                    _append_header("X-RateLimit-Limit", str(limit))
                    _append_header("X-RateLimit-Remaining", str(remaining))

                _append_header("X-Content-Type-Options", "nosniff")
                _append_header("X-Frame-Options", "DENY")
                _append_header("Referrer-Policy", "strict-origin-when-cross-origin")
                _append_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
                _append_header(
                    "Content-Security-Policy",
                    "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'",
                )
                if path.startswith("/api/"):
                    _append_header("Cache-Control", "no-store")
                if self.app_env in {"staging", "production"} or is_https:
                    _append_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

                message["headers"] = raw_headers

            await send(message)

        await self.app(scope, receive, send_wrapper)


# ── FastAPI Application Factory ──────────────────────────────────────────────

def create_app() -> FastAPI:
    """Create and validate a hardened NIRMAAN FastAPI instance."""
    runtime_cfg = validate_runtime_configuration()
    app_env = runtime_cfg["environment"]
    cors_origins = runtime_cfg["allowed_origins"]
    rate_limiter = SlidingWindowRateLimiter.from_env()
    max_body_bytes = resolve_max_request_body_bytes()

    @asynccontextmanager
    async def _lifespan(_application: FastAPI):
        # Validate and initialize configured backend repository cleanly at startup;
        # PostgreSQL mode fails closed on missing/invalid configuration.
        if get_active_backend_name() in ("postgresql", "postgres"):
            get_repository()

        # Phase 2B.7.4: Validate EventBus concurrency safety against configured worker count
        from app.services.event_bus import validate_event_bus_worker_concurrency
        validate_event_bus_worker_concurrency(app_env)

        try:
            yield
        finally:
            try:
                from app.services.event_bus import event_bus
                event_bus.clear()
            except Exception:
                pass
            dispose_repository_resources()

    application = FastAPI(
        title="NIRMAAN API",
        description=(
            "Adaptive Educational & Rehabilitation Web Platform for Children with "
            "Developmental and Learning Disabilities. "
            "Authentication via Firebase Admin SDK token verification."
        ),
        version="2.0.0",
        lifespan=_lifespan,
    )
    application.state.environment = app_env
    application.state.allowed_origins = cors_origins
    application.state.rate_limiter = rate_limiter
    application.state.max_request_body_bytes = max_body_bytes

    application.add_middleware(
        SecurityAndRateLimitMiddleware,
        app_env=app_env,
        rate_limiter=rate_limiter,
    )
    application.add_middleware(
        RequestBodyLimitMiddleware,
        max_body_bytes=max_body_bytes,
        app_env=app_env,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
        allow_headers=["Authorization", "Content-Type", "Accept"],
    )

    application.include_router(api_router)

    @application.get("/")
    def root():
        return {
            "platform": "NIRMAAN",
            "description": "Adaptive Educational & Rehabilitation Web Platform",
            "status": "online",
            "authentication": "Firebase Admin SDK token verification",
            "adaptive_mode": "Transparent Rule-Based Adaptive Recommendation",
            "computer_vision": "OpenCV Geometric Path Analysis",
        }

    def _database_readiness_status() -> Tuple[bool, str]:
        backend_name = get_active_backend_name()
        try:
            repo = get_repository()
            ready = bool(repo.verify_connectivity())
            return ready, backend_name
        except Exception as exc:
            logger.warning(
                "Database readiness check failed backend=%s error_type=%s",
                backend_name,
                type(exc).__name__,
            )
            return False, backend_name

    @application.get("/health/live")
    def health_live():
        return {
            "status": "alive",
            "environment": get_app_environment(),
        }

    @application.get("/health/ready")
    @application.get("/health")
    def health():
        firebase_ready = bool(firebase_admin._apps)
        db_ready, backend_name = _database_readiness_status()
        payload = {
            "status": "healthy" if db_ready else "unhealthy",
            "liveness": "ok",
            "readiness": "ready" if db_ready else "not_ready",
            "database_backend": backend_name,
            "database": "ready" if db_ready else "unavailable",
            "environment": get_app_environment(),
            "firebase_admin": "initialized" if firebase_ready else "not_configured",
        }
        if not db_ready:
            return JSONResponse(status_code=503, content=payload)
        return payload

    frontend_dist = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "dist")
    )
    if os.path.exists(frontend_dist):
        application.mount("/dist", StaticFiles(directory=frontend_dist, html=True), name="dist")

    return application


_initialize_firebase()
allowed_origins = resolve_cors_origins()
app = create_app()


def root():
    return {
        "platform": "NIRMAAN",
        "description": "Adaptive Educational & Rehabilitation Web Platform",
        "status": "online",
        "authentication": "Firebase Admin SDK token verification",
        "adaptive_mode": "Transparent Rule-Based Adaptive Recommendation",
        "computer_vision": "OpenCV Geometric Path Analysis",
    }


def health():
    firebase_ready = bool(firebase_admin._apps)
    return {
        "status": "healthy",
        "environment": get_app_environment(),
        "firebase_admin": "initialized" if firebase_ready else "not_configured",
    }
