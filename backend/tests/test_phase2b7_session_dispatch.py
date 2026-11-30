"""
Phase 2B.7.2 Verification Suite: Atomic Session Completion Event Dispatch
==========================================================================

Covers:
1. Session Completion Success & Atomicity:
   - Session is persisted before EventBus publication
   - Exactly one AttemptRecord is created per completion
   - Exactly one real-time event ('learner_progress_updated') is published
   - Event payload is minimal and serves strictly as an invalidation signal
2. Atomic Rollback & Failure Isolation:
   - Failed disk persistence produces zero events
   - Adaptive recommendation failure produces zero events and preserves rollback
   - EventBus publication failure never rolls back or undoes a committed session
3. Idempotency & Duplicate Protection:
   - Replaying completion on an already completed session generates no duplicate attempts
   - Replaying completion publishes no duplicate real-time events
4. Recipient Scoping & Relationship Isolation:
   - Associated parent, teacher, therapist, admin, and child receive the event
   - Unrelated parents, unassigned teachers, and unassigned therapists receive zero events
5. End Session Integration (ABANDONED / INTERRUPTED):
   - Graceful session end emits 'learner_session_ended' without creating attempts
   - Replaying end_session with the same status produces zero duplicate events
   - End session persistence failure produces zero events
6. Privacy & Data Minimization:
   - Payloads strictly exclude PII, DOB, contacts, scores, accuracy, and clinical notes
"""

from __future__ import annotations

import concurrent.futures
import copy
from datetime import datetime, timezone
import json
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app.main import app
import app.api.routes as routes_mod
import app.services.database as db_mod
from app.models.schemas import (
    ActivitySessionApiStartRequest,
    ActivitySessionCompleteRequest,
    ActivitySessionEndRequest,
    ActivitySessionRecord,
    ActivitySessionStartRequest,
    ActivitySessionStatus,
    ChildProfile,
    ChildProvisioningState,
    DisabilityCategory,
    User,
    UserRole,
)
from app.services.database import Database
from app.services.event_bus import (
    EventBus,
    ServerSentEvent,
    Subscriber,
    event_bus,
    resolve_learner_event_recipients,
)
from app.services.session_tracker import SessionTrackerService, session_tracker


# ---------------------------------------------------------------------------
# Isolated Database & Synthetic Accounts Fixture
# ---------------------------------------------------------------------------

@pytest.fixture
def dispatch_env(tmp_path, monkeypatch):
    """Provide isolated Database, EventBus, and SessionTrackerService."""
    store_path = str(tmp_path / "dispatch_test_store.json")
    uid_map_path = str(tmp_path / "dispatch_test_uid.json")
    iso_db = Database(store_path=store_path, uid_map_path=uid_map_path)

    users = {
        "admin_1": User(
            user_id="admin_1",
            full_name="Admin Director",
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
    for uid, u in users.items():
        iso_db.firebase_uid_map[f"fb_{uid}"] = uid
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
        active_assignments=[
            {
                "assignment_id": "asgn_counting_1",
                "activity_id": "math_counting",
                "assigned_by": "teacher_alpha",
                "assigned_to": "child_1",
                "assigned_at": datetime.now(timezone.utc).isoformat(),
                "status": "ACTIVE",
                "level": "Level 1",
                "sub_level": None,
                "notes": "Practice counting up to 5",
            }
        ],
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
    iso_db.attempts.clear()
    iso_db.activity_sessions.clear()
    iso_db.recommendations.clear()
    iso_db._save_to_disk()

    # Wire isolated DB into modules
    monkeypatch.setattr(db_mod, "db", iso_db)
    monkeypatch.setattr(routes_mod, "db", iso_db)
    fake_fb_admin = SimpleNamespace(_apps={"default": True})
    monkeypatch.setattr(routes_mod, "firebase_admin", fake_fb_admin)

    # Use global event_bus singleton consistently across services and HTTP routes
    event_bus.clear()
    tracker = SessionTrackerService(db_instance=iso_db, event_bus=event_bus)

    return {
        "db": iso_db,
        "users": users,
        "event_bus": event_bus,
        "tracker": tracker,
    }


@pytest.fixture(autouse=True)
def clean_global_event_bus():
    event_bus.clear()
    yield
    event_bus.clear()


# ===========================================================================
# 1. Atomic Completion Event Dispatch & Idempotency
# ===========================================================================

class TestSessionCompletionEventDispatch:
    """Verify complete_session() event emission, atomicity, and duplicate suppression."""

    def test_session_completion_emits_event_to_authorized_recipients(self, dispatch_env):
        tracker: SessionTrackerService = dispatch_env["tracker"]
        bus: EventBus = dispatch_env["event_bus"]
        db: Database = dispatch_env["db"]

        # Register subscribers across authorized and unauthorized parties
        sub_parent_a = bus.register("parent_alpha", UserRole.PARENT)
        sub_teacher_a = bus.register("teacher_alpha", UserRole.TEACHER)
        sub_therapist_a = bus.register("therapist_alpha", UserRole.THERAPIST)
        sub_admin = bus.register("admin_1", UserRole.ADMIN)
        sub_child_1 = bus.register("child_1", UserRole.CHILD)

        # Unrelated staff/parent
        sub_parent_b = bus.register("parent_beta", UserRole.PARENT)
        sub_teacher_b = bus.register("teacher_beta", UserRole.TEACHER)
        sub_therapist_b = bus.register("therapist_beta", UserRole.THERAPIST)

        # Start a real session for child_1
        start_req = ActivitySessionApiStartRequest(
            activity_id="math_counting",
            assignment_id="asgn_counting_1",
            level="Level 1",
            steps_total=3,
            max_score=30,
        )
        session = tracker.start_authorized_child_session("child_1", start_req)
        assert session.status == ActivitySessionStatus.STARTED

        # Complete the session
        comp_req = ActivitySessionCompleteRequest(
            steps_total=3,
            steps_completed=3,
            items_attempted=3,
            items_correct=3,
            items_incorrect=0,
            score=30,
            max_score=30,
            accuracy=1.0,
            attempts_count=1,
        )
        result = tracker.complete_session(
            session_id=session.session_id,
            authenticated_child_id="child_1",
            complete_req=comp_req,
            adaptive_evaluator=None,
        )

        assert result["already_completed"] is False
        assert result["session"].status == ActivitySessionStatus.COMPLETED
        assert result["attempt"] is not None
        assert len(db.attempts) == 1

        # Check authorized subscribers received the event
        for sub in (sub_parent_a, sub_teacher_a, sub_therapist_a, sub_admin, sub_child_1):
            assert sub.queue.qsize() == 1, f"Subscriber {sub.user_id} did not receive event"
            evt = sub.queue.get_nowait()
            assert evt.event == "learner_progress_updated"
            assert evt.data["event_type"] == "activity_completed"
            assert evt.data["child_id"] == "child_1"
            assert evt.data["activity_id"] == "math_counting"
            assert evt.data["session_id"] == session.session_id
            assert evt.data["assignment_id"] == "asgn_counting_1"
            assert evt.data["status"] == "COMPLETED"
            assert "timestamp" in evt.data

        # Check unrelated staff received ZERO events
        assert sub_parent_b.queue.empty(), "Unrelated parent received event!"
        assert sub_teacher_b.queue.empty(), "Unassigned teacher received event!"
        assert sub_therapist_b.queue.empty(), "Unassigned therapist received event!"

    def test_repeated_completion_replay_does_not_emit_duplicate_event(self, dispatch_env):
        tracker: SessionTrackerService = dispatch_env["tracker"]
        bus: EventBus = dispatch_env["event_bus"]
        db: Database = dispatch_env["db"]

        sub = bus.register("teacher_alpha", UserRole.TEACHER)

        # Start and complete session
        start_req = ActivitySessionApiStartRequest(
            activity_id="math_counting",
            assignment_id="asgn_counting_1",
        )
        session = tracker.start_authorized_child_session("child_1", start_req)
        comp_req = ActivitySessionCompleteRequest(accuracy=0.9, score=25, max_score=30)
        
        # 1st completion
        res1 = tracker.complete_session(session.session_id, "child_1", comp_req, None)
        assert res1["already_completed"] is False
        assert sub.queue.qsize() == 1
        _ = sub.queue.get_nowait()  # Drain queue

        # 2nd completion (idempotent replay)
        res2 = tracker.complete_session(session.session_id, "child_1", comp_req, None)
        assert res2["already_completed"] is True
        assert len(db.attempts) == 1  # Exactly one attempt preserved

        # Queue must remain empty: ZERO duplicate events published!
        assert sub.queue.empty(), "Duplicate completion event was published on replay!"

    def test_concurrent_completion_requests_emit_single_event(self, dispatch_env):
        tracker: SessionTrackerService = dispatch_env["tracker"]
        bus: EventBus = dispatch_env["event_bus"]
        db: Database = dispatch_env["db"]

        sub = bus.register("teacher_alpha", UserRole.TEACHER)

        start_req = ActivitySessionApiStartRequest(
            activity_id="math_counting",
            assignment_id="asgn_counting_1",
        )
        session = tracker.start_authorized_child_session("child_1", start_req)
        comp_req = ActivitySessionCompleteRequest(accuracy=1.0, score=30, max_score=30)

        # Concurrently issue 6 completion requests
        results = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
            futures = [
                executor.submit(
                    tracker.complete_session,
                    session.session_id,
                    "child_1",
                    comp_req,
                    None,
                )
                for _ in range(6)
            ]
            for f in concurrent.futures.as_completed(futures):
                results.append(f.result())

        # Exactly 1 result had already_completed=False (first-time success), remaining 5 had True
        first_time_completions = [r for r in results if not r["already_completed"]]
        replayed_completions = [r for r in results if r["already_completed"]]

        assert len(first_time_completions) == 1
        assert len(replayed_completions) == 5

        # Exactly 1 attempt record created in database
        assert len(db.attempts) == 1

        # Exactly 1 real-time event dispatched
        assert sub.queue.qsize() == 1
        evt = sub.queue.get_nowait()
        assert evt.data["session_id"] == session.session_id


# ===========================================================================
# 2. Transactional Atomicity & Failure Isolation
# ===========================================================================

class TestSessionDispatchAtomicity:
    """Verify that event dispatch is strictly conditioned on persistence success."""

    def test_disk_persistence_failure_emits_zero_events(self, dispatch_env, monkeypatch):
        tracker: SessionTrackerService = dispatch_env["tracker"]
        bus: EventBus = dispatch_env["event_bus"]
        db: Database = dispatch_env["db"]

        sub = bus.register("teacher_alpha", UserRole.TEACHER)

        start_req = ActivitySessionApiStartRequest(
            activity_id="math_counting",
            assignment_id="asgn_counting_1",
        )
        session = tracker.start_authorized_child_session("child_1", start_req)

        # Simulate catastrophic disk write failure during completion
        def _failing_save():
            raise OSError("Synthetic simulated disk failure during atomic commit")

        monkeypatch.setattr(db, "_save_to_disk", _failing_save)

        comp_req = ActivitySessionCompleteRequest(accuracy=0.9, score=25, max_score=30)
        with pytest.raises(OSError, match="Synthetic simulated disk failure"):
            tracker.complete_session(session.session_id, "child_1", comp_req, None)

        # Zero events must be emitted when persistence fails
        assert sub.queue.empty(), "Event was emitted despite database persistence failure!"

        # Session was rolled back to STARTED in memory
        reloaded = db.activity_sessions[session.session_id]
        assert reloaded.status == ActivitySessionStatus.STARTED
        assert len(db.attempts) == 0

    def test_adaptive_evaluator_failure_emits_zero_events(self, dispatch_env):
        tracker: SessionTrackerService = dispatch_env["tracker"]
        bus: EventBus = dispatch_env["event_bus"]
        db: Database = dispatch_env["db"]

        sub = bus.register("teacher_alpha", UserRole.TEACHER)

        start_req = ActivitySessionApiStartRequest(
            activity_id="math_counting",
            assignment_id="asgn_counting_1",
        )
        session = tracker.start_authorized_child_session("child_1", start_req)

        # Adaptive evaluator raises an unexpected error
        def _failing_evaluator(**kwargs):
            raise RuntimeError("Synthetic adaptive engine crash")

        comp_req = ActivitySessionCompleteRequest(accuracy=0.9, score=25, max_score=30)
        with pytest.raises(RuntimeError, match="Synthetic adaptive engine crash"):
            tracker.complete_session(session.session_id, "child_1", comp_req, _failing_evaluator)

        # Zero events emitted
        assert sub.queue.empty(), "Event was emitted despite adaptive evaluator failure!"
        assert len(db.attempts) == 0

    def test_event_publication_failure_does_not_rollback_committed_session(self, dispatch_env, monkeypatch):
        tracker: SessionTrackerService = dispatch_env["tracker"]
        bus: EventBus = dispatch_env["event_bus"]
        db: Database = dispatch_env["db"]

        start_req = ActivitySessionApiStartRequest(
            activity_id="math_counting",
            assignment_id="asgn_counting_1",
        )
        session = tracker.start_authorized_child_session("child_1", start_req)

        # Simulate failure in the EventBus during publication
        def _failing_publish(*args, **kwargs):
            raise RuntimeError("EventBus internal queue failure")

        monkeypatch.setattr(tracker.event_bus, "publish", _failing_publish)

        comp_req = ActivitySessionCompleteRequest(accuracy=1.0, score=30, max_score=30)
        # Must NOT raise: committed database transaction is preserved!
        result = tracker.complete_session(session.session_id, "child_1", comp_req, None)

        assert result["already_completed"] is False
        assert result["session"].status == ActivitySessionStatus.COMPLETED
        assert len(db.attempts) == 1
        assert db.activity_sessions[session.session_id].status == ActivitySessionStatus.COMPLETED

    def test_postgres_repository_failure_emits_zero_events(self, dispatch_env, monkeypatch):
        """Verify that when repository raises database transaction failure, zero events are emitted."""
        tracker: SessionTrackerService = dispatch_env["tracker"]
        bus: EventBus = dispatch_env["event_bus"]

        sub = bus.register("teacher_alpha", UserRole.TEACHER)

        start_req = ActivitySessionApiStartRequest(
            activity_id="math_counting",
            assignment_id="asgn_counting_1",
        )
        session = tracker.start_authorized_child_session("child_1", start_req)

        # Mock repository atomic completion to raise a PostgreSQL transaction rollback error
        def _failing_pg_atomic(*args, **kwargs):
            raise RuntimeError("PostgreSQL transaction rolled back: integrity constraint violated")

        monkeypatch.setattr(dispatch_env["db"], "complete_activity_session_atomic", _failing_pg_atomic)

        comp_req = ActivitySessionCompleteRequest(accuracy=1.0, score=30, max_score=30)
        with pytest.raises(RuntimeError, match="PostgreSQL transaction rolled back"):
            tracker.complete_session(session.session_id, "child_1", comp_req, None)

        # Zero events emitted
        assert sub.queue.empty(), "Event was emitted despite PostgreSQL transaction rollback!"


# ===========================================================================
# 3. End Session Integration (ABANDONED / INTERRUPTED)
# ===========================================================================

class TestEndSessionEventDispatch:
    """Verify end_session() state transitions, zero attempt creation, and event dispatch."""

    def test_abandon_session_emits_learner_session_ended_without_attempt(self, dispatch_env):
        tracker: SessionTrackerService = dispatch_env["tracker"]
        bus: EventBus = dispatch_env["event_bus"]
        db: Database = dispatch_env["db"]

        sub_parent = bus.register("parent_alpha", UserRole.PARENT)
        sub_teacher = bus.register("teacher_alpha", UserRole.TEACHER)
        sub_unrelated = bus.register("teacher_beta", UserRole.TEACHER)

        start_req = ActivitySessionApiStartRequest(
            activity_id="math_counting",
            assignment_id="asgn_counting_1",
        )
        session = tracker.start_authorized_child_session("child_1", start_req)

        # End session cleanly as ABANDONED (e.g. child navigated away)
        ended = tracker.end_session(
            session_id=session.session_id,
            authenticated_child_id="child_1",
            outcome=ActivitySessionStatus.ABANDONED,
            reason="BACK_EXIT",
        )

        assert ended.status == ActivitySessionStatus.ABANDONED
        assert ended.interruption_reason == "BACK_EXIT"
        assert len(db.attempts) == 0  # CRUCIAL: Zero AttemptRecords created!

        # Check authorized subscribers got the event
        for s in (sub_parent, sub_teacher):
            assert s.queue.qsize() == 1
            evt = s.queue.get_nowait()
            assert evt.event == "learner_session_ended"
            assert evt.data["event_type"] == "learner_session_ended"
            assert evt.data["child_id"] == "child_1"
            assert evt.data["activity_id"] == "math_counting"
            assert evt.data["session_id"] == session.session_id
            assert evt.data["status"] == "ABANDONED"
            assert "timestamp" in evt.data

        # Unrelated staff received zero
        assert sub_unrelated.queue.empty()

    def test_interrupted_session_emits_learner_session_ended(self, dispatch_env):
        tracker: SessionTrackerService = dispatch_env["tracker"]
        bus: EventBus = dispatch_env["event_bus"]
        db: Database = dispatch_env["db"]

        sub = bus.register("teacher_alpha", UserRole.TEACHER)

        start_req = ActivitySessionApiStartRequest(
            activity_id="math_counting",
            assignment_id="asgn_counting_1",
        )
        session = tracker.start_authorized_child_session("child_1", start_req)

        ended = tracker.end_session(
            session_id=session.session_id,
            authenticated_child_id="child_1",
            outcome=ActivitySessionStatus.INTERRUPTED,
            reason="NETWORK_DROPOUT",
        )

        assert ended.status == ActivitySessionStatus.INTERRUPTED
        assert len(db.attempts) == 0

        assert sub.queue.qsize() == 1
        evt = sub.queue.get_nowait()
        assert evt.event == "learner_session_ended"
        assert evt.data["status"] == "INTERRUPTED"

    def test_repeated_end_session_does_not_emit_duplicate_event(self, dispatch_env):
        tracker: SessionTrackerService = dispatch_env["tracker"]
        bus: EventBus = dispatch_env["event_bus"]

        sub = bus.register("teacher_alpha", UserRole.TEACHER)

        start_req = ActivitySessionApiStartRequest(
            activity_id="math_counting",
            assignment_id="asgn_counting_1",
        )
        session = tracker.start_authorized_child_session("child_1", start_req)

        # 1st end
        tracker.end_session(session.session_id, "child_1", ActivitySessionStatus.ABANDONED)
        assert sub.queue.qsize() == 1
        _ = sub.queue.get_nowait()

        # 2nd end (idempotent replay of same status)
        tracker.end_session(session.session_id, "child_1", ActivitySessionStatus.ABANDONED)

        # Must not dispatch duplicate event
        assert sub.queue.empty(), "Duplicate end_session event was dispatched on replay!"

    def test_end_session_persistence_failure_emits_zero_events(self, dispatch_env, monkeypatch):
        tracker: SessionTrackerService = dispatch_env["tracker"]
        bus: EventBus = dispatch_env["event_bus"]
        db: Database = dispatch_env["db"]

        sub = bus.register("teacher_alpha", UserRole.TEACHER)

        start_req = ActivitySessionApiStartRequest(
            activity_id="math_counting",
            assignment_id="asgn_counting_1",
        )
        session = tracker.start_authorized_child_session("child_1", start_req)

        def _failing_save():
            raise OSError("Disk full")

        monkeypatch.setattr(db, "_save_to_disk", _failing_save)

        with pytest.raises(OSError, match="Disk full"):
            tracker.end_session(session.session_id, "child_1", ActivitySessionStatus.ABANDONED)

        assert sub.queue.empty(), "Event was dispatched despite end_session persistence failure!"


# ===========================================================================
# 4. Privacy & Data Minimization
# ===========================================================================

class TestEventPrivacyAndDataMinimization:
    """Verify payloads contain zero PII, scores, rubrics, or clinical notes."""

    PROHIBITED_KEYS = {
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
        "score",
        "accuracy",
        "error_patterns",
        "token",
        "id_token",
        "password",
        "rubrics",
        "assessments",
    }

    def test_completion_payload_contains_zero_sensitive_data(self, dispatch_env):
        tracker: SessionTrackerService = dispatch_env["tracker"]
        bus: EventBus = dispatch_env["event_bus"]

        sub = bus.register("teacher_alpha", UserRole.TEACHER)

        start_req = ActivitySessionApiStartRequest(
            activity_id="math_counting",
            assignment_id="asgn_counting_1",
        )
        session = tracker.start_authorized_child_session("child_1", start_req)

        comp_req = ActivitySessionCompleteRequest(
            score=28,
            max_score=30,
            accuracy=0.93,
            notes="Clinical note that must never leak",
            error_patterns=["COUNTING_TARGET_MISMATCH"],
        )
        tracker.complete_session(session.session_id, "child_1", comp_req, None)

        evt = sub.queue.get_nowait()
        data = evt.data

        for forbidden in self.PROHIBITED_KEYS:
            assert forbidden not in data, f"Sensitive key '{forbidden}' found in event payload!"

        # Validate that serialized string representation has no leakage
        raw_json = json.dumps(data)
        assert "Clinical note" not in raw_json
        assert "COUNTING_TARGET_MISMATCH" not in raw_json
        assert "0.93" not in raw_json


# ===========================================================================
# 5. Full HTTP Route End-to-End Integration
# ===========================================================================

class TestHttpRouteEndToEndDispatch:
    """Verify API POST /api/activity-sessions/... dispatches events to SSE subscribers."""

    def test_http_complete_route_dispatches_realtime_event(self, dispatch_env, monkeypatch):
        db: Database = dispatch_env["db"]
        bus: EventBus = dispatch_env["event_bus"]

        # Monkeypatch global event_bus used by default singleton tracker
        monkeypatch.setattr(session_tracker, "_event_bus", bus)

        # Register teacher subscriber on bus
        sub = bus.register("teacher_alpha", UserRole.TEACHER)

        # Set current user in routes to child_1
        child_user = dispatch_env["users"]["child_1"]
        app.dependency_overrides[routes_mod.get_current_user] = lambda: child_user

        with TestClient(app) as client:
            # 1. Start session
            start_resp = client.post(
                "/api/activity-sessions/start",
                json={
                    "activity_id": "math_counting",
                    "assignment_id": "asgn_counting_1",
                    "level": "Level 1",
                },
            )
            assert start_resp.status_code == 200
            session_id = start_resp.json()["session_id"]

            # 2. Complete session
            comp_resp = client.post(
                f"/api/activity-sessions/{session_id}/complete",
                json={
                    "steps_total": 3,
                    "steps_completed": 3,
                    "items_attempted": 3,
                    "items_correct": 3,
                    "items_incorrect": 0,
                    "score": 30,
                    "max_score": 30,
                    "accuracy": 1.0,
                },
            )
            assert comp_resp.status_code == 200
            assert comp_resp.json()["status"] == "success"
            assert comp_resp.json()["already_completed"] is False

            # 3. Verify real-time event arrived at subscriber
            assert sub.queue.qsize() == 1
            evt = sub.queue.get_nowait()
            assert evt.event == "learner_progress_updated"
            assert evt.data["child_id"] == "child_1"
            assert evt.data["session_id"] == session_id

            # 4. Replay completion: verify already_completed is True and 0 new events
            replay_resp = client.post(
                f"/api/activity-sessions/{session_id}/complete",
                json={"accuracy": 1.0},
            )
            assert replay_resp.status_code == 200
            assert replay_resp.json()["already_completed"] is True
            assert sub.queue.empty()

        app.dependency_overrides.clear()

    def test_http_end_route_dispatches_realtime_event(self, dispatch_env, monkeypatch):
        db: Database = dispatch_env["db"]
        bus: EventBus = dispatch_env["event_bus"]

        monkeypatch.setattr(session_tracker, "_event_bus", bus)

        sub = bus.register("teacher_alpha", UserRole.TEACHER)
        child_user = dispatch_env["users"]["child_1"]
        app.dependency_overrides[routes_mod.get_current_user] = lambda: child_user

        with TestClient(app) as client:
            # Start session
            start_resp = client.post(
                "/api/activity-sessions/start",
                json={"activity_id": "math_counting", "assignment_id": "asgn_counting_1"},
            )
            assert start_resp.status_code == 200
            session_id = start_resp.json()["session_id"]

            # End session
            end_resp = client.post(
                f"/api/activity-sessions/{session_id}/end",
                json={"outcome": "ABANDONED", "reason": "BACK_EXIT"},
            )
            assert end_resp.status_code == 200
            assert end_resp.json()["status"] == "success"

            # Verify event dispatched
            assert sub.queue.qsize() == 1
            evt = sub.queue.get_nowait()
            assert evt.event == "learner_session_ended"
            assert evt.data["status"] == "ABANDONED"
            assert evt.data["session_id"] == session_id

        app.dependency_overrides.clear()
