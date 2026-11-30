"""
Runner script for Project Nirmaan Backend.
Supports both local development and production container/process execution.
"""

import os
import uvicorn

if __name__ == "__main__":
    env = (os.environ.get("NIRMAAN_ENV") or "development").strip().lower()
    host = os.environ.get("NIRMAAN_HOST", "0.0.0.0")
    port = int(os.environ.get("PORT") or os.environ.get("NIRMAAN_PORT", 8000))
    is_prod = env in ("production", "staging")
    reload_enabled = not is_prod and os.environ.get("NIRMAAN_RELOAD", "true").strip().lower() != "false"
    trust_proxy = is_prod or os.environ.get("NIRMAAN_TRUST_PROXY_HEADERS", "false").strip().lower() == "true"

    # NOTE: Process-local SSE EventBus requires 1 worker per container/process
    # Multi-container scaling requires Redis/PostgreSQL broker.
    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        reload=reload_enabled,
        workers=1,
        proxy_headers=trust_proxy,
        forwarded_allow_ips="*" if trust_proxy else None,
    )
