"""
Configurable Transactional Email Adapter — Project Nirmaan (Phase 3)

Development / Emulator Mode:
  - Uses a mock in-memory outbox (never sends real emails).
  - Never returns password reset / activation links in HTTP responses or logs.

Staging / Production Mode:
  - Fails closed unless a centre-owned domain and explicit transactional
    provider are configured.
"""

import time
import uuid
from dataclasses import dataclass
from typing import Dict, List, Any

from app.services.environment import (
    EnvironmentIsolationError,
    get_email_prerequisite_status,
)


@dataclass(frozen=True)
class EmailDeliveryResult:
    delivered: bool
    mode: str
    delivery_status: str
    message_id: str
    recipient_domain: str


class EmailDeliveryAdapter:
    """Delivers child activation and recovery notifications without exposing action links."""

    def __init__(self) -> None:
        # Mock outbox metadata for local/emulator/automated tests ONLY.
        # Stores metadata ONLY (never stores action_link or secrets).
        self.mock_outbox: List[Dict[str, Any]] = []

    @staticmethod
    def _validate_guardian_email(email: str) -> str:
        cleaned = (email or "").strip().lower()
        if not cleaned or "@" not in cleaned or "." not in cleaned.split("@", 1)[1]:
            raise ValueError("A valid verified guardian notification email is required.")
        if cleaned.endswith("@nirmaan.local") or cleaned.endswith(".local"):
            raise ValueError(
                "Fabricated '.local' guardian addresses cannot be used for activation delivery."
            )
        return cleaned

    def send_activation_or_recovery_link(
        self,
        *,
        child_id: str,
        operation_id: str,
        guardian_email: str,
        action_link: str,
        purpose: str,
    ) -> EmailDeliveryResult:
        prereqs = get_email_prerequisite_status()
        if not prereqs["ready"]:
            raise EnvironmentIsolationError(
                "Email delivery blocked; missing prerequisites: "
                + ", ".join(prereqs["missing_prerequisites"])
            )

        clean_guardian = self._validate_guardian_email(guardian_email)
        if not (action_link or "").strip():
            raise ValueError("Activation or recovery action link must not be empty.")

        recipient_domain = clean_guardian.split("@", 1)[1]
        message_id = f"mail_{uuid.uuid4().hex[:12]}"

        if not prereqs["allow_real_provisioning"]:
            # Mock mode strictly authorized for local/emulator development
            self.mock_outbox.append({
                "message_id": message_id,
                "operation_id": operation_id,
                "child_id": child_id,
                "purpose": purpose,
                "recipient_domain": recipient_domain,
                "mode": "mock",
                "timestamp": time.time(),
            })
            return EmailDeliveryResult(
                delivered=True,
                mode="mock",
                delivery_status="MOCK_QUEUED",
                message_id=message_id,
                recipient_domain=recipient_domain,
            )

        # Real staging delivery would invoke an explicitly configured SMTP/API provider.
        raise EnvironmentIsolationError(
            "Real transactional email dispatch is disabled in this environment."
        )


email_delivery_adapter = EmailDeliveryAdapter()

