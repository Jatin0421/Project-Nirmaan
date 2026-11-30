"""
Centralized In-Memory EventBus Service for Project Nirmaan (Phase 2B.7.1).

Provides an in-memory event publisher and subscriber registry powering
Server-Sent Events (SSE) notification streaming to authorized Nirmaan dashboards
(Admin, Teacher, Therapist, Parent, and Child).

Architectural Invariants & Guarantees:
1. Strict Server-Side Identity:
   - Subscriber identity and roles originate strictly from trusted Firebase-verified
     authentication tokens resolved via backend database records. Client-supplied
     identities or roles in URLs/query parameters are never trusted.
2. Recipient Isolation:
   - Events are delivered exclusively to recipient user IDs computed from authoritative
     learner relationship bindings (child, parent, teacher, therapist, admin).
   - Unrelated users never receive events for children not linked or assigned to them.
3. Payload Minimization:
   - Notification events serve strictly as lightweight cache invalidation triggers.
   - PII, learner names, DOBs, clinical notes, assessment rubrics, and credentials
     are strictly forbidden and sanitized before dispatch.
4. Bounded Queues & Overflow Protection:
   - Each subscriber maintains a bounded queue (default capacity 100 events).
   - Slow or unresponsive consumers drop older events without blocking the publisher.
5. Thread-Safe and Event-Loop Resilient:
   - Uses `threading.RLock` to protect subscriber registries across worker threads.
   - Uses `loop.call_soon_threadsafe` to dispatch into each subscriber's `asyncio.Queue`
     safely regardless of whether publisher is sync or async.
6. Process-Local Boundary:
   - This in-memory implementation is process-local. Deployments with multiple
     independent worker processes or multi-instance clustering require a shared
     message broker (e.g., Redis Pub/Sub or PostgreSQL LISTEN/NOTIFY).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import logging
import os
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Set
import uuid

from app.models.schemas import UserRole
from app.services.repository import DatabaseRepository

logger = logging.getLogger("nirmaan.event_bus")

# Bounded queue size per connected subscriber
DEFAULT_MAX_QUEUE_SIZE: int = 100

# Keepalive heartbeat payload
SSE_KEEPALIVE_COMMENT: str = ":keepalive\n\n"
SSE_CONNECTED_COMMENT: str = ":connected\n\n"

# Forbidden sensitive PII / clinical keys that must NEVER appear in event stream data
FORBIDDEN_PAYLOAD_KEYS: Set[str] = {
    "full_name",
    "name",
    "dob",
    "age",
    "guardian_contact",
    "guardian_notification_email",
    "learner_login_email",
    "email",
    "notes",
    "initial_observations",
    "behavioral_observations",
    "clinical_notes",
    "token",
    "id_token",
    "password",
    "rubrics",
    "assessments",
    "qualitative_assessments",
    "baseline_assessments",
    "recommendations",
    "support_context",
    "difficulties",
    "strengths",
}


@dataclass
class ServerSentEvent:
    """Represents a structured Server-Sent Event conforming to the W3C EventSource spec."""

    event: str
    data: Dict[str, Any]
    id: Optional[str] = None
    retry: Optional[int] = None

    def format(self) -> str:
        """Serialize event into standard SSE wire protocol format."""
        parts: List[str] = []
        if self.id:
            parts.append(f"id: {self.id}")
        if self.retry is not None:
            parts.append(f"retry: {self.retry}")
        parts.append(f"event: {self.event}")
        parts.append(f"data: {json.dumps(self.data, separators=(',', ':'))}")
        return "\n".join(parts) + "\n\n"


@dataclass
class Subscriber:
    """Represents an active, authenticated SSE streaming client connection."""

    subscriber_id: str
    user_id: str
    role: UserRole
    queue: asyncio.Queue[ServerSentEvent]
    loop: Optional[asyncio.AbstractEventLoop] = None
    created_at: float = field(default_factory=time.time)
    last_heartbeat_at: float = field(default_factory=time.time)


def sanitize_event_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Sanitize an event payload to ensure strict data minimization.
    Removes any forbidden PII, credentials, or clinical assessment details.
    """
    sanitized: Dict[str, Any] = {}
    for k, v in payload.items():
        key_lower = str(k).strip().lower()
        if key_lower in FORBIDDEN_PAYLOAD_KEYS:
            logger.warning("Sanitizing forbidden sensitive key '%s' from event payload", k)
            continue
        sanitized[k] = v
    return sanitized


class EventBus:
    """
    Thread-safe, process-local in-memory publish-subscribe manager.
    Coordinates real-time notifications to authorized connected dashboard subscribers.
    """

    def __init__(self, max_queue_size: int = DEFAULT_MAX_QUEUE_SIZE) -> None:
        self.max_queue_size = max(1, max_queue_size)
        self._subscribers: Dict[str, Subscriber] = {}
        self._user_subscribers: Dict[str, Set[str]] = {}
        self._lock = threading.RLock()

    def register(self, user_id: str, role: UserRole) -> Subscriber:
        """
        Register a new authenticated subscriber stream.
        Maintains a bounded queue isolated to the subscriber's verified user identity.
        """
        clean_user_id = user_id.strip()
        if not clean_user_id:
            raise ValueError("user_id must be non-blank")

        sub_id = f"sub_{uuid.uuid4().hex[:16]}"
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        queue: asyncio.Queue[ServerSentEvent] = asyncio.Queue(maxsize=self.max_queue_size)
        subscriber = Subscriber(
            subscriber_id=sub_id,
            user_id=clean_user_id,
            role=role,
            queue=queue,
            loop=loop,
        )

        with self._lock:
            self._subscribers[sub_id] = subscriber
            self._user_subscribers.setdefault(clean_user_id, set()).add(sub_id)

        logger.info(
            "Registered SSE subscriber: id=%s user_id=%s role=%s (active total=%d)",
            sub_id,
            clean_user_id,
            role.value,
            len(self._subscribers),
        )
        return subscriber

    def unregister(self, subscriber_id: str) -> None:
        """
        Unregister a subscriber cleanly upon disconnection or stream cancellation.
        Ensures all queue memory and dictionary references are pruned.
        """
        with self._lock:
            subscriber = self._subscribers.pop(subscriber_id, None)
            if subscriber:
                user_set = self._user_subscribers.get(subscriber.user_id)
                if user_set:
                    user_set.discard(subscriber_id)
                    if not user_set:
                        self._user_subscribers.pop(subscriber.user_id, None)

        if subscriber:
            logger.info(
                "Unregistered SSE subscriber: id=%s user_id=%s (remaining total=%d)",
                subscriber_id,
                subscriber.user_id,
                len(self._subscribers),
            )

    def _put_to_subscriber_queue(self, sub: Subscriber, sse_event: ServerSentEvent) -> None:
        """Push an event to a subscriber's bounded queue with drop-oldest overflow policy."""
        try:
            sub.queue.put_nowait(sse_event)
        except asyncio.QueueFull:
            try:
                sub.queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                sub.queue.put_nowait(sse_event)
            except asyncio.QueueFull:
                logger.warning(
                    "Subscriber %s queue full; dropping event %s",
                    sub.subscriber_id,
                    sse_event.event,
                )

    def publish(
        self,
        event: str,
        data: Dict[str, Any],
        *,
        recipient_user_ids: Optional[Iterable[str]] = None,
        allowed_roles: Optional[Iterable[UserRole]] = None,
        event_id: Optional[str] = None,
    ) -> int:
        """
        Publish a sanitized notification event to authorized recipients.
        Can be safely called from any synchronous or asynchronous thread/context.
        
        Args:
            event: Event type name (e.g. 'learner_progress_updated').
            data: Sanitized event payload (must not contain PII).
            recipient_user_ids: Set of specific Nirmaan user IDs authorized to receive event.
                                If None, broadcasts to all connected users matching allowed_roles.
            allowed_roles: Optional filter on recipient roles.
            event_id: Optional unique event ID.

        Returns:
            Number of subscribers to which the event was dispatched.
        """
        sanitized_data = sanitize_event_payload(data)
        sse_event = ServerSentEvent(
            event=event,
            data=sanitized_data,
            id=event_id or f"evt_{uuid.uuid4().hex[:12]}",
        )

        target_user_ids = set(recipient_user_ids) if recipient_user_ids is not None else None
        target_roles = set(allowed_roles) if allowed_roles is not None else None

        with self._lock:
            if target_user_ids is not None:
                eligible_sub_ids: Set[str] = set()
                for uid in target_user_ids:
                    eligible_sub_ids.update(self._user_subscribers.get(uid, ()))
                subscribers_to_notify = [
                    self._subscribers[sid]
                    for sid in eligible_sub_ids
                    if sid in self._subscribers
                ]
            else:
                subscribers_to_notify = list(self._subscribers.values())

        if target_roles is not None:
            subscribers_to_notify = [s for s in subscribers_to_notify if s.role in target_roles]

        delivered = 0
        for sub in subscribers_to_notify:
            try:
                current_loop = asyncio.get_running_loop()
            except RuntimeError:
                current_loop = None

            if sub.loop and sub.loop.is_running() and sub.loop != current_loop:
                sub.loop.call_soon_threadsafe(self._put_to_subscriber_queue, sub, sse_event)
            else:
                self._put_to_subscriber_queue(sub, sse_event)
            delivered += 1

        logger.debug(
            "Event '%s' published to %d subscribers (target_users=%s)",
            event,
            delivered,
            len(target_user_ids) if target_user_ids is not None else "ALL",
        )
        return delivered

    async def publish_async(
        self,
        event: str,
        data: Dict[str, Any],
        *,
        recipient_user_ids: Optional[Iterable[str]] = None,
        allowed_roles: Optional[Iterable[UserRole]] = None,
        event_id: Optional[str] = None,
    ) -> int:
        """Async convenience alias for publish."""
        return self.publish(
            event=event,
            data=data,
            recipient_user_ids=recipient_user_ids,
            allowed_roles=allowed_roles,
            event_id=event_id,
        )

    def publish_sync(
        self,
        event: str,
        data: Dict[str, Any],
        *,
        recipient_user_ids: Optional[Iterable[str]] = None,
        allowed_roles: Optional[Iterable[UserRole]] = None,
        event_id: Optional[str] = None,
    ) -> int:
        """Synchronous publishing helper alias."""
        return self.publish(
            event=event,
            data=data,
            recipient_user_ids=recipient_user_ids,
            allowed_roles=allowed_roles,
            event_id=event_id,
        )

    def get_subscriber_count(self, user_id: Optional[str] = None) -> int:
        """Return total active subscribers or active connections for a specific user."""
        with self._lock:
            if user_id is not None:
                return len(self._user_subscribers.get(user_id, ()))
            return len(self._subscribers)

    def clear(self) -> None:
        """Reset and unregister all subscribers (test isolation & shutdown cleanup)."""
        with self._lock:
            self._subscribers.clear()
            self._user_subscribers.clear()

    async def clear_async(self) -> None:
        """Async alias for clear."""
        self.clear()


def resolve_learner_event_recipients(
    repo: DatabaseRepository,
    child_id: str,
    include_admins: bool = True,
) -> Set[str]:
    """
    Compute authoritative recipient Nirmaan user IDs for a given learner.
    Resolves strictly from backend child profile bindings:
      - Child's own user identity (`child_id`)
      - Assigned Parent (`parent_id`)
      - Assigned Teacher (`teacher_id`)
      - Assigned Therapist (`therapist_id`)
      - Active Administrative staff (`role == admin`) if include_admins is True

    Guarantees strict isolation: unrelated parents, unassigned teachers, and
    unassigned therapists are NEVER included.
    """
    clean_child_id = child_id.strip() if isinstance(child_id, str) else ""
    if not clean_child_id:
        return set()

    child = repo.get_child_profile(clean_child_id)
    if child is None:
        return set()

    recipients: Set[str] = set()

    # The learner themselves (for real-time child dashboard updates)
    recipients.add(child.child_id)

    # Linked parent
    if child.parent_id and str(child.parent_id).strip():
        recipients.add(str(child.parent_id).strip())

    # Assigned teacher
    if child.teacher_id and str(child.teacher_id).strip():
        recipients.add(str(child.teacher_id).strip())

    # Assigned therapist
    if child.therapist_id and str(child.therapist_id).strip():
        recipients.add(str(child.therapist_id).strip())

    # Administrators (have legitimate operational oversight over all learners)
    if include_admins:
        try:
            admin_users = [u for u in repo.list_users() if u.role == UserRole.ADMIN]
            for adm in admin_users:
                recipients.add(adm.user_id)
        except Exception as exc:
            logger.warning("Could not list admin users for event dispatch: %s", exc)

    return recipients


# Global process-local EventBus singleton
event_bus = EventBus()


def validate_event_bus_worker_concurrency(app_env: str = "development") -> int:
    """
    Validate that the process-local in-memory EventBus is not deployed under
    a multi-worker process configuration where notifications would be isolated between workers.

    Inspects common process-worker configuration environment variables:
      - WEB_CONCURRENCY (standard Gunicorn / Uvicorn container worker setting)
      - UVICORN_WORKERS
      - NIRMAAN_WORKERS

    Behavior:
      - workers <= 1: Valid; returns 1.
      - workers > 1:
          - in 'production' mode with strict check: logs CRITICAL warning and raises RuntimeError.
          - in other modes: logs prominent WARNING explaining that EventBus is process-local.
    """
    worker_str = (
        os.environ.get("WEB_CONCURRENCY")
        or os.environ.get("UVICORN_WORKERS")
        or os.environ.get("NIRMAAN_WORKERS")
        or "1"
    )
    try:
        worker_count = int(worker_str)
    except ValueError:
        logger.warning("Unparseable worker concurrency setting '%s'; assuming 1", worker_str)
        worker_count = 1

    if worker_count > 1:
        event_backend = os.environ.get("NIRMAAN_EVENT_BUS_BACKEND", "memory").lower()
        if event_backend == "memory":
            msg = (
                f"MULTI-WORKER WARNING: Configured worker count is {worker_count}, but "
                "NIRMAAN_EVENT_BUS_BACKEND is set to in-memory ('memory'). The in-memory EventBus is "
                "strictly process-local. Notification events published on worker A will NOT be delivered "
                "to SSE stream subscribers connected to worker B. For multi-worker deployments, set "
                "workers=1 or use a shared messaging broker (e.g., PostgreSQL LISTEN/NOTIFY or Redis Pub/Sub)."
            )
            if app_env == "production" and os.environ.get("NIRMAAN_STRICT_MULTIWORKER_CHECK", "1") == "1":
                logger.critical(msg)
                raise RuntimeError(msg)
            else:
                logger.warning(msg)

    return max(1, worker_count)
