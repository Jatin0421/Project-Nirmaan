"""
Phase 2B.7.1 Verification Suite: Backend EventBus Service & Secure SSE Streaming
================================================================================

Comprehensive verification covering:
A. EventBus Core Mechanics (Registration, Multi-subscriber, Bounded Queues, Overflow, Cleanup)
B. Token Authentication & Security (Bearer Verification, Rejection of Raw URL Tokens, Expired/Revoked Tokens)
C. SSE Endpoint Protocol (200 Streaming, Media-Type, Keepalive, Headers, Disconnect Cleanup)
D. Role & Relationship Isolation (Parent, Teacher, Therapist, Child, Admin Boundary Checks)
E. Data Minimization & Privacy Protection (Strict Exclusion of PII, Notes, and Rubrics)
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from app.main import app
import app.api.routes as routes_mod
import app.services.database as db_mod
from app.models.schemas import (
    ChildProfile,
    ChildProvisioningState,
    DisabilityCategory,
    User,
    UserRole,
)
from app.services.database import Database
from app.services.event_bus import (
    DEFAULT_MAX_QUEUE_SIZE,
    EventBus,
    FORBIDDEN_PAYLOAD_KEYS,
    ServerSentEvent,
    Subscriber,
    event_bus,
    resolve_learner_event_recipients,
    sanitize_event_payload,
)


# ---------------------------------------------------------------------------
# Synthetic Test Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_db(tmp_path, monkeypatch):
    """Isolated database populated with synthetic multi-role accounts and learners."""
    store_path = str(tmp_path / "sse_test_store.json")
    uid_map_path = str(tmp_path / "sse_test_uid.json")
    iso_db = Database(store_path=store_path, uid_map_path=uid_map_path)

    users = {
        "admin_1": User(
            user_id="admin_1",
            full_name="System Admin",
            email="admin@nirmaan.example.org",
            role=UserRole.ADMIN,
        ),
        "teacher_alpha": User(
            user_id="teacher_alpha",
            full_name="Teacher Alpha",
            email="teacher.a@nirmaan.example.org",
            role=UserRole.TEACHER,
        ),
        "teacher_beta": User(
            user_id="teacher_beta",
            full_name="Teacher Beta",
            email="teacher.b@nirmaan.example.org",
            role=UserRole.TEACHER,
        ),
        "therapist_alpha": User(
            user_id="therapist_alpha",
            full_name="Therapist Alpha",
            email="therapist.a@nirmaan.example.org",
            role=UserRole.THERAPIST,
        ),
        "therapist_beta": User(
            user_id="therapist_beta",
            full_name="Therapist Beta",
            email="therapist.b@nirmaan.example.org",
            role=UserRole.THERAPIST,
        ),
        "parent_alpha": User(
            user_id="parent_alpha",
            full_name="Parent Alpha",
            email="parent.a@nirmaan.example.org",
            role=UserRole.PARENT,
        ),
        "parent_beta": User(
            user_id="parent_beta",
            full_name="Parent Beta",
            email="parent.b@nirmaan.example.org",
            role=UserRole.PARENT,
        ),
        "child_1": User(
            user_id="child_1",
            full_name="Learner One",
            email="child.one@nirmaan.example.org",
            role=UserRole.CHILD,
        ),
        "child_2": User(
            user_id="child_2",
            full_name="Learner Two",
            email="child.two@nirmaan.example.org",
            role=UserRole.CHILD,
        ),
    }

    for u in users.values():
        iso_db.users[u.user_id] = u

    # Firebase UID map
    iso_db.firebase_uid_map["fb_admin_1"] = "admin_1"
    iso_db.firebase_uid_map["fb_teacher_alpha"] = "teacher_alpha"
    iso_db.firebase_uid_map["fb_teacher_beta"] = "teacher_beta"
    iso_db.firebase_uid_map["fb_therapist_alpha"] = "therapist_alpha"
    iso_db.firebase_uid_map["fb_therapist_beta"] = "therapist_beta"
    iso_db.firebase_uid_map["fb_parent_alpha"] = "parent_alpha"
    iso_db.firebase_uid_map["fb_parent_beta"] = "parent_beta"
    iso_db.firebase_uid_map["fb_child_1"] = "child_1"
    iso_db.firebase_uid_map["fb_child_2"] = "child_2"
    iso_db.save_uid_map()

    # Child 1: assigned to teacher_alpha, therapist_alpha, parent_alpha
    iso_db.child_profiles["child_1"] = ChildProfile(
        child_id="child_1",
        name="Learner One",
        age=8,
        dob="2018-05-15",
        support_context=[DisabilityCategory.AUTISM],
        teacher_id="teacher_alpha",
        therapist_id="therapist_alpha",
        parent_id="parent_alpha",
        is_active=True,
        auth_provisioning_state=ChildProvisioningState.ACTIVE,
    )

    # Child 2: assigned to teacher_beta, therapist_beta, parent_beta
    iso_db.child_profiles["child_2"] = ChildProfile(
        child_id="child_2",
        name="Learner Two",
        age=9,
        dob="2017-08-20",
        support_context=[DisabilityCategory.DYSLEXIA],
        teacher_id="teacher_beta",
        therapist_id="therapist_beta",
        parent_id="parent_beta",
        is_active=True,
        auth_provisioning_state=ChildProvisioningState.ACTIVE,
    )
    iso_db._save_to_disk()

    monkeypatch.setattr(db_mod, "db", iso_db)
    monkeypatch.setattr(routes_mod, "db", iso_db)
    fake_fb_admin = SimpleNamespace(_apps={"default": True})
    monkeypatch.setattr(routes_mod, "firebase_admin", fake_fb_admin)
    monkeypatch.setenv("NIRMAAN_SSE_HEARTBEAT_SECONDS", "0.2")
    app.dependency_overrides.clear()

    return {
        "db": iso_db,
        "users": users,
    }


@pytest.fixture(autouse=True)
def reset_global_event_bus():
    """Ensure global event_bus is cleared before and after each test."""
    event_bus.clear()
    yield
    event_bus.clear()


# ---------------------------------------------------------------------------
# SECTION A: EventBus Core Tests
# ---------------------------------------------------------------------------

class TestEventBusCore:
    """Verifies in-memory EventBus subscriber management, queue bounds, and dispatch."""

    def test_subscriber_registration_and_identity(self):
        bus = EventBus(max_queue_size=10)
        sub = bus.register("teacher_1", UserRole.TEACHER)
        assert sub.user_id == "teacher_1"
        assert sub.role == UserRole.TEACHER
        assert sub.subscriber_id.startswith("sub_")
        assert bus.get_subscriber_count() == 1
        assert bus.get_subscriber_count("teacher_1") == 1
        assert bus.get_subscriber_count("other_user") == 0

    def test_multiple_subscribers_same_and_different_users(self):
        bus = EventBus(max_queue_size=10)
        sub1 = bus.register("teacher_1", UserRole.TEACHER)
        sub2 = bus.register("teacher_1", UserRole.TEACHER)  # e.g., second browser tab
        sub3 = bus.register("parent_1", UserRole.PARENT)

        assert bus.get_subscriber_count() == 3
        assert bus.get_subscriber_count("teacher_1") == 2
        assert bus.get_subscriber_count("parent_1") == 1

        bus.unregister(sub1.subscriber_id)
        assert bus.get_subscriber_count("teacher_1") == 1
        assert bus.get_subscriber_count() == 2

        bus.unregister(sub2.subscriber_id)
        assert bus.get_subscriber_count("teacher_1") == 0
        assert bus.get_subscriber_count() == 1

    def test_successful_event_publication_and_format(self):
        bus = EventBus(max_queue_size=10)
        sub = bus.register("teacher_1", UserRole.TEACHER)

        delivered = bus.publish(
            event="learner_progress_updated",
            data={"child_id": "child_1", "activity_id": "math_counting", "timestamp": 123456.78},
            event_id="evt_001",
        )
        assert delivered == 1
        assert not sub.queue.empty()

        event = sub.queue.get_nowait()
        assert event.event == "learner_progress_updated"
        assert event.id == "evt_001"
        assert event.data["child_id"] == "child_1"

        formatted = event.format()
        assert "event: learner_progress_updated\n" in formatted
        assert "id: evt_001\n" in formatted
        assert '"child_id":"child_1"' in formatted
        assert formatted.endswith("\n\n")

    def test_recipient_isolation_unrelated_subscriber_receives_zero(self):
        bus = EventBus(max_queue_size=10)
        sub_teacher_a = bus.register("teacher_a", UserRole.TEACHER)
        sub_teacher_b = bus.register("teacher_b", UserRole.TEACHER)
        sub_parent_a = bus.register("parent_a", UserRole.PARENT)

        # Publish event strictly targeted to teacher_a and parent_a
        delivered = bus.publish(
            event="learner_progress_updated",
            data={"child_id": "child_a", "activity_id": "math_counting"},
            recipient_user_ids=["teacher_a", "parent_a"],
        )
        assert delivered == 2

        # Teacher A and Parent A got the event
        assert sub_teacher_a.queue.qsize() == 1
        assert sub_parent_a.queue.qsize() == 1

        # Unrelated Teacher B received ZERO events
        assert sub_teacher_b.queue.empty()

    def test_queue_overflow_policy_drops_oldest_event(self):
        # Create bus with small bounded queue of 3 events
        bus = EventBus(max_queue_size=3)
        sub = bus.register("slow_teacher", UserRole.TEACHER)

        # Publish 4 events without consuming
        for i in range(1, 5):
            bus.publish("event_step", {"seq": i})

        # Queue size should stay at max 3
        assert sub.queue.qsize() == 3

        # Oldest event (seq 1) was dropped; events 2, 3, 4 remain
        e1 = sub.queue.get_nowait()
        e2 = sub.queue.get_nowait()
        e3 = sub.queue.get_nowait()
        assert e1.data["seq"] == 2
        assert e2.data["seq"] == 3
        assert e3.data["seq"] == 4

    def test_publisher_never_blocked_by_slow_consumer(self):
        bus = EventBus(max_queue_size=2)
        bus.register("slow_user", UserRole.TEACHER)

        t0 = time.time()
        for i in range(20):
            bus.publish("ping", {"i": i})
        duration = time.time() - t0
        # 20 publishes into a 2-item queue must complete virtually instantaneously (< 0.2s)
        assert duration < 0.2

    def test_concurrent_subscriber_registration_and_publishing(self):
        import concurrent.futures

        bus = EventBus(max_queue_size=50)

        def _client_workflow(user_idx: int):
            user_id = f"user_{user_idx}"
            sub = bus.register(user_id, UserRole.TEACHER)
            delivered = bus.publish("heartbeat", {"from": user_id}, recipient_user_ids=[user_id])
            assert delivered == 1
            evt = sub.queue.get_nowait()
            assert evt.data["from"] == user_id
            bus.unregister(sub.subscriber_id)

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(_client_workflow, i) for i in range(20)]
            for f in concurrent.futures.as_completed(futures):
                f.result()

        assert bus.get_subscriber_count() == 0

    def test_sanitize_event_payload_strips_pii_and_clinical_fields(self):
        raw_payload = {
            "child_id": "child_123",
            "activity_id": "math_counting",
            "timestamp": 1794500000.0,
            # Forbidden sensitive fields:
            "full_name": "Aarav Patel",
            "name": "Aarav",
            "dob": "2018-05-15",
            "age": 8,
            "guardian_contact": "+91 9876543210",
            "email": "parent@example.com",
            "clinical_notes": "Diagnostic notes should never be in stream",
            "rubrics": {"formation": 4},
            "token": "secret_jwt_token",
            "password": "plain_password",
        }
        sanitized = sanitize_event_payload(raw_payload)

        # Permitted invalidation metadata is retained
        assert sanitized["child_id"] == "child_123"
        assert sanitized["activity_id"] == "math_counting"
        assert sanitized["timestamp"] == 1794500000.0

        # All sensitive PII / clinical keys are completely removed
        for forbidden in (
            "full_name", "name", "dob", "age", "guardian_contact",
            "email", "clinical_notes", "rubrics", "token", "password"
        ):
            assert forbidden not in sanitized

    def test_resolve_learner_event_recipients(self, mock_db):
        repo = routes_mod._get_repository()

        # Child 1 is linked to teacher_alpha, therapist_alpha, parent_alpha, and admin_1
        recipients_1 = resolve_learner_event_recipients(repo, "child_1")
        assert "child_1" in recipients_1
        assert "teacher_alpha" in recipients_1
        assert "therapist_alpha" in recipients_1
        assert "parent_alpha" in recipients_1
        assert "admin_1" in recipients_1

        # Unrelated staff/parent must NOT be present
        assert "teacher_beta" not in recipients_1
        assert "therapist_beta" not in recipients_1
        assert "parent_beta" not in recipients_1

        # Unknown child returns empty set
        assert resolve_learner_event_recipients(repo, "nonexistent_child") == set()


# ---------------------------------------------------------------------------
# SECTION B: Authentication & URL Token Security
# ---------------------------------------------------------------------------

class TestSSEAuthentication:
    """Verifies strict Bearer token authentication and rejection of URL parameters."""

    def test_missing_token_returns_401(self, mock_db):
        client = TestClient(app)
        resp = client.get("/api/events/stream")
        assert resp.status_code == 401
        assert "authentication required" in resp.json()["detail"].lower()

    def test_malformed_authorization_header_returns_401(self, mock_db):
        client = TestClient(app)
        resp = client.get("/api/events/stream", headers={"Authorization": "Basic some_creds"})
        assert resp.status_code == 401

    def test_invalid_token_returns_401(self, mock_db, monkeypatch):
        fake_fb_admin = SimpleNamespace(_apps={"default": True})
        fake_fb_auth = SimpleNamespace(
            verify_id_token=lambda token, check_revoked=True: (_ for _ in ()).throw(RuntimeError("Invalid JWT token")),
            ExpiredIdTokenError=type("ExpiredIdTokenError", (Exception,), {}),
            RevokedIdTokenError=type("RevokedIdTokenError", (Exception,), {}),
        )
        monkeypatch.setattr(routes_mod, "firebase_admin", fake_fb_admin)
        monkeypatch.setattr(routes_mod, "firebase_auth", fake_fb_auth)

        client = TestClient(app)
        resp = client.get("/api/events/stream", headers={"Authorization": "Bearer bogus_token"})
        assert resp.status_code == 401

    def test_expired_token_returns_401(self, mock_db, monkeypatch):
        class ExpiredError(Exception):
            pass

        fake_fb_admin = SimpleNamespace(_apps={"default": True})
        fake_fb_auth = SimpleNamespace(
            verify_id_token=lambda token, check_revoked=True: (_ for _ in ()).throw(ExpiredError("Token expired")),
            ExpiredIdTokenError=ExpiredError,
            RevokedIdTokenError=type("RevokedIdTokenError", (Exception,), {}),
        )
        monkeypatch.setattr(routes_mod, "firebase_admin", fake_fb_admin)
        monkeypatch.setattr(routes_mod, "firebase_auth", fake_fb_auth)

        client = TestClient(app)
        resp = client.get("/api/events/stream", headers={"Authorization": "Bearer expired_token"})
        assert resp.status_code == 401
        assert "expired" in resp.json()["detail"].lower()

    def test_revoked_token_returns_401(self, mock_db, monkeypatch):
        class RevokedError(Exception):
            pass

        fake_fb_admin = SimpleNamespace(_apps={"default": True})
        fake_fb_auth = SimpleNamespace(
            verify_id_token=lambda token, check_revoked=True: (_ for _ in ()).throw(RevokedError("Token revoked")),
            ExpiredIdTokenError=type("ExpiredIdTokenError", (Exception,), {}),
            RevokedIdTokenError=RevokedError,
        )
        monkeypatch.setattr(routes_mod, "firebase_admin", fake_fb_admin)
        monkeypatch.setattr(routes_mod, "firebase_auth", fake_fb_auth)

        client = TestClient(app)
        resp = client.get("/api/events/stream", headers={"Authorization": "Bearer revoked_token"})
        assert resp.status_code == 401
        assert "revoked" in resp.json()["detail"].lower()

    def test_unmapped_firebase_uid_returns_401(self, mock_db, monkeypatch):
        fake_fb_admin = SimpleNamespace(_apps={"default": True})
        fake_fb_auth = SimpleNamespace(
            verify_id_token=lambda token, check_revoked=True: {"uid": "unknown_fb_uid_999"},
            ExpiredIdTokenError=type("ExpiredIdTokenError", (Exception,), {}),
            RevokedIdTokenError=type("RevokedIdTokenError", (Exception,), {}),
        )
        monkeypatch.setattr(routes_mod, "firebase_admin", fake_fb_admin)
        monkeypatch.setattr(routes_mod, "firebase_auth", fake_fb_auth)

        client = TestClient(app)
        resp = client.get("/api/events/stream", headers={"Authorization": "Bearer unmapped_token"})
        assert resp.status_code == 401
        assert (
            "not configured" in resp.json()["detail"].lower()
            or "unmapped" in resp.json()["detail"].lower()
        )

    def test_query_parameter_token_is_rejected_without_header(self, mock_db):
        """CRITICAL: Passing ?token=... in the URL must NOT authenticate the stream."""
        client = TestClient(app)
        resp = client.get("/api/events/stream?token=some_id_token")
        assert resp.status_code == 401

    def test_query_parameter_token_is_rejected_even_with_header(self, mock_db):
        """CRITICAL: Passing ?token=... in the URL is rejected with 401 immediately."""
        teacher = mock_db["users"]["teacher_alpha"]
        app.dependency_overrides[routes_mod.get_current_user] = lambda: teacher
        client = TestClient(app)
        resp = client.get("/api/events/stream?token=forbidden_query_token")
        assert resp.status_code == 401
        assert "forbidden" in resp.json()["detail"].lower()


# ---------------------------------------------------------------------------
# SECTION C: SSE Endpoint Protocol & Streaming Tests
# ---------------------------------------------------------------------------

class TestSSEEndpointProtocol:
    """Verifies HTTP status, SSE headers, initial connection, event delivery, keepalive, and cleanup."""

    def test_authenticated_stream_connects_with_correct_headers(self, mock_db):
        async def _test():
            teacher = mock_db["users"]["teacher_alpha"]
            req = Request({"type": "http", "method": "GET", "path": "/api/events/stream", "headers": [], "query_string": b""})
            resp = await routes_mod.event_stream_route(req, teacher)

            assert resp.status_code == 200
            assert resp.media_type == "text/event-stream"
            assert resp.headers.get("Cache-Control") == "no-cache"
            assert resp.headers.get("X-Accel-Buffering") == "no"
            assert resp.headers.get("Connection") == "keep-alive"

            # Check subscriber registration
            assert event_bus.get_subscriber_count("teacher_alpha") == 1

            # Read initial connection comment
            it = aiter(resp.body_iterator)
            first_chunk = await anext(it)
            assert first_chunk == ":connected\n\n"

            # Close stream and verify clean unregister
            await it.aclose()
            assert event_bus.get_subscriber_count("teacher_alpha") == 0

        asyncio.run(_test())

    def test_event_dispatch_received_over_stream(self, mock_db):
        async def _test():
            teacher = mock_db["users"]["teacher_alpha"]
            req = Request({"type": "http", "method": "GET", "path": "/api/events/stream", "headers": [], "query_string": b""})
            resp = await routes_mod.event_stream_route(req, teacher)

            it = aiter(resp.body_iterator)
            assert await anext(it) == ":connected\n\n"

            # Publish event to teacher_alpha
            delivered = event_bus.publish_sync(
                event="learner_progress_updated",
                data={"child_id": "child_1", "activity_id": "math_counting"},
                recipient_user_ids=["teacher_alpha"],
            )
            assert delivered == 1

            # Read formatted SSE event chunk
            event_chunk = await anext(it)
            assert "event: learner_progress_updated\n" in event_chunk
            assert "data: " in event_chunk
            assert '"child_id":"child_1"' in event_chunk
            assert '"activity_id":"math_counting"' in event_chunk
            assert event_chunk.endswith("\n\n")

            await it.aclose()
            assert event_bus.get_subscriber_count("teacher_alpha") == 0

        asyncio.run(_test())

    def test_keepalive_heartbeat_sent_on_timeout(self, mock_db, monkeypatch):
        monkeypatch.setenv("NIRMAAN_SSE_HEARTBEAT_SECONDS", "0.1")

        async def _test():
            teacher = mock_db["users"]["teacher_alpha"]
            req = Request({"type": "http", "method": "GET", "path": "/api/events/stream", "headers": [], "query_string": b""})
            resp = await routes_mod.event_stream_route(req, teacher)

            it = aiter(resp.body_iterator)
            assert await anext(it) == ":connected\n\n"

            # Wait for keepalive chunk
            keepalive = await anext(it)
            assert keepalive == ":keepalive\n\n"

            await it.aclose()
            assert event_bus.get_subscriber_count("teacher_alpha") == 0

        asyncio.run(_test())


# ---------------------------------------------------------------------------
# SECTION D: Role Scoping & Child Data Isolation
# ---------------------------------------------------------------------------

class TestRoleScopingAndIsolation:
    """Verifies that events are delivered strictly to authorized relationships."""

    def test_parent_receives_linked_child_only(self, mock_db):
        repo = routes_mod._get_repository()
        bus = EventBus()

        sub_parent_a = bus.register("parent_alpha", UserRole.PARENT)
        sub_parent_b = bus.register("parent_beta", UserRole.PARENT)

        # Child 1 updates -> recipients computed from repo
        recipients_child_1 = resolve_learner_event_recipients(repo, "child_1")
        bus.publish(
            event="learner_progress_updated",
            data={"child_id": "child_1", "activity_id": "math_counting"},
            recipient_user_ids=recipients_child_1,
        )

        # Linked parent received the update
        assert sub_parent_a.queue.qsize() == 1
        # Unrelated parent beta received ZERO updates
        assert sub_parent_b.queue.empty()

    def test_teacher_receives_assigned_learner_only(self, mock_db):
        repo = routes_mod._get_repository()
        bus = EventBus()

        sub_teacher_a = bus.register("teacher_alpha", UserRole.TEACHER)
        sub_teacher_b = bus.register("teacher_beta", UserRole.TEACHER)

        recipients_child_1 = resolve_learner_event_recipients(repo, "child_1")
        bus.publish(
            event="learner_progress_updated",
            data={"child_id": "child_1", "activity_id": "lit_phonics"},
            recipient_user_ids=recipients_child_1,
        )

        assert sub_teacher_a.queue.qsize() == 1
        assert sub_teacher_b.queue.empty()

    def test_therapist_receives_assigned_learner_only(self, mock_db):
        repo = routes_mod._get_repository()
        bus = EventBus()

        sub_thp_a = bus.register("therapist_alpha", UserRole.THERAPIST)
        sub_thp_b = bus.register("therapist_beta", UserRole.THERAPIST)

        recipients_child_1 = resolve_learner_event_recipients(repo, "child_1")
        bus.publish(
            event="learner_progress_updated",
            data={"child_id": "child_1", "activity_id": "motor_trace"},
            recipient_user_ids=recipients_child_1,
        )

        assert sub_thp_a.queue.qsize() == 1
        assert sub_thp_b.queue.empty()

    def test_child_receives_own_events_never_other_children(self, mock_db):
        repo = routes_mod._get_repository()
        bus = EventBus()

        sub_child_1 = bus.register("child_1", UserRole.CHILD)
        sub_child_2 = bus.register("child_2", UserRole.CHILD)

        recipients_child_1 = resolve_learner_event_recipients(repo, "child_1")
        bus.publish(
            event="learner_progress_updated",
            data={"child_id": "child_1", "activity_id": "mem_cards"},
            recipient_user_ids=recipients_child_1,
        )

        assert sub_child_1.queue.qsize() == 1
        assert sub_child_2.queue.empty()


# ---------------------------------------------------------------------------
# SECTION E: Phase 2B.7.4 Real-Time Reliability Hardening Tests
# ---------------------------------------------------------------------------

class TestPhase2B74ReliabilityHardening:
    """Verifies connection lifetime timeout, token expiry bounds, Last-Event-ID, and worker safeguards."""

    def test_sse_stream_terminates_at_max_connection_lifetime(self, mock_db, monkeypatch):
        monkeypatch.setenv("NIRMAAN_SSE_MAX_LIFETIME_SECONDS", "0.2")
        monkeypatch.setenv("NIRMAAN_SSE_HEARTBEAT_SECONDS", "0.05")

        async def _test():
            teacher = mock_db["users"]["teacher_alpha"]
            req = Request({"type": "http", "method": "GET", "path": "/api/events/stream", "headers": [], "query_string": b""})
            resp = await routes_mod.event_stream_route(req, teacher)

            assert resp.status_code == 200
            assert event_bus.get_subscriber_count("teacher_alpha") == 1

            chunks = []
            it = aiter(resp.body_iterator)
            try:
                while True:
                    chunk = await asyncio.wait_for(anext(it), timeout=1.0)
                    chunks.append(chunk)
            except (StopAsyncIteration, asyncio.TimeoutError):
                pass
            finally:
                await it.aclose()

            # First chunk is :connected, followed by heartbeats, then generator exits
            assert len(chunks) >= 1
            assert chunks[0] == ":connected\n\n"
            # Subscriber should be cleaned up after stream termination
            assert event_bus.get_subscriber_count("teacher_alpha") == 0

        asyncio.run(_test())

    def test_sse_stream_bounds_lifetime_by_firebase_token_expiry(self, mock_db, monkeypatch):
        # Set max lifetime long, but token expires in 0.3s with 0.1s safety margin -> effective ~0.2s
        monkeypatch.setenv("NIRMAAN_SSE_MAX_LIFETIME_SECONDS", "3600")
        monkeypatch.setenv("NIRMAAN_SSE_HEARTBEAT_SECONDS", "0.05")
        monkeypatch.setenv("NIRMAAN_SSE_EXPIRY_SAFETY_MARGIN_SECONDS", "0.1")

        async def _test():
            teacher = mock_db["users"]["teacher_alpha"]
            req = Request({"type": "http", "method": "GET", "path": "/api/events/stream", "headers": [], "query_string": b""})
            req.state.firebase_token_exp = time.time() + 0.3

            resp = await routes_mod.event_stream_route(req, teacher)
            assert resp.status_code == 200

            start_t = time.monotonic()
            it = aiter(resp.body_iterator)
            try:
                while True:
                    await asyncio.wait_for(anext(it), timeout=1.0)
            except (StopAsyncIteration, asyncio.TimeoutError):
                pass
            finally:
                await it.aclose()
            elapsed = time.monotonic() - start_t

            # Terminated close to 0.2s, well before the 3600s max
            assert elapsed < 1.0
            assert event_bus.get_subscriber_count("teacher_alpha") == 0

        asyncio.run(_test())

    def test_sse_stream_accepts_last_event_id_header(self, mock_db):
        async def _test():
            teacher = mock_db["users"]["teacher_alpha"]
            req = Request({
                "type": "http",
                "method": "GET",
                "path": "/api/events/stream",
                "headers": [(b"last-event-id", b"evt_prev_999")],
                "query_string": b"",
            })
            resp = await routes_mod.event_stream_route(req, teacher)
            assert resp.status_code == 200
            it = aiter(resp.body_iterator)
            chunk = await anext(it)
            assert chunk == ":connected\n\n"
            await it.aclose()

        asyncio.run(_test())

    def test_validate_event_bus_worker_concurrency_single_worker(self, monkeypatch):
        from app.services.event_bus import validate_event_bus_worker_concurrency
        monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
        monkeypatch.delenv("UVICORN_WORKERS", raising=False)
        monkeypatch.delenv("NIRMAAN_WORKERS", raising=False)
        workers = validate_event_bus_worker_concurrency("development")
        assert workers == 1

    def test_validate_event_bus_worker_concurrency_multi_worker_warning_in_dev(self, monkeypatch):
        from app.services.event_bus import validate_event_bus_worker_concurrency
        monkeypatch.setenv("WEB_CONCURRENCY", "4")
        monkeypatch.setenv("NIRMAAN_EVENT_BUS_BACKEND", "memory")
        workers = validate_event_bus_worker_concurrency("development")
        assert workers == 4

    def test_validate_event_bus_worker_concurrency_multi_worker_fails_fast_in_prod(self, monkeypatch):
        from app.services.event_bus import validate_event_bus_worker_concurrency
        monkeypatch.setenv("WEB_CONCURRENCY", "4")
        monkeypatch.setenv("NIRMAAN_EVENT_BUS_BACKEND", "memory")
        monkeypatch.setenv("NIRMAAN_STRICT_MULTIWORKER_CHECK", "1")
        with pytest.raises(RuntimeError, match="MULTI-WORKER WARNING: Configured worker count is 4"):
            validate_event_bus_worker_concurrency("production")
