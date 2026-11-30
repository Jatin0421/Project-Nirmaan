"""
Phase 4 Step 1: Backend Activity Session Foundation Tests
=========================================================

Verifies:
1. Activity Session Data Model & Validation
2. Database JSON Persistence, Atomic Commits, Rollback & Legacy File Compatibility
3. Session Lifecycle State Machine Transitions & Terminal Enforcement
4. Idempotency (Session Creation & Progress Deduplication)
5. Data Integrity & Live Data Preservation
6. Adaptive Engine Strict Isolation
"""

import copy
import json
import os
import time
import pytest
from datetime import datetime, timezone
from pydantic import ValidationError

from app.models.schemas import (
    ActivitySessionRecord,
    ActivitySessionStatus,
    ActivitySessionStartRequest,
    ActivitySessionProgressRequest,
    ChildProfile,
    DisabilityCategory,
    AttemptRecord,
)
import app.services.database as db_mod
from app.services.database import (
    Database,
    LiveDatabaseWriteBlockedError,
)
from app.services.session_tracker import SessionTrackerService


# ---------------------------------------------------------------------------
# Test Fixtures & Synthetic Isolation
# ---------------------------------------------------------------------------

@pytest.fixture
def temp_store_path(tmp_path):
    """Provide a path to a temporary isolated JSON store file."""
    return str(tmp_path / "isolated_nirmaan_store.json")


@pytest.fixture
def temp_uid_map_path(tmp_path):
    """Provide a path to a temporary isolated UID map file."""
    return str(tmp_path / "isolated_uid_map.json")


@pytest.fixture
def isolated_db(temp_store_path, temp_uid_map_path):
    """
    Create a clean isolated Database instance operating on temporary files.
    Pre-populates synthetic learners and attempts without touching live data.
    """
    test_db = Database(
        store_path=temp_store_path,
        uid_map_path=temp_uid_map_path,
    )

    # Add synthetic active and inactive children
    test_db.child_profiles["child_p4_active"] = ChildProfile(
        child_id="child_p4_active",
        name="Active Test Learner",
        age=7,
        dob="2019-01-15",
        support_context=[DisabilityCategory.AUTISM],
        is_active=True,
    )
    test_db.child_profiles["child_p4_inactive"] = ChildProfile(
        child_id="child_p4_inactive",
        name="Inactive Test Learner",
        age=8,
        dob="2018-03-20",
        support_context=[DisabilityCategory.ADHD],
        is_active=False,
    )
    test_db.child_profiles["child_p4_other"] = ChildProfile(
        child_id="child_p4_other",
        name="Other Test Learner",
        age=6,
        dob="2020-05-10",
        support_context=[DisabilityCategory.DYSLEXIA],
        is_active=True,
    )

    # Add an initial baseline attempt for active child
    test_db.attempts.append(
        AttemptRecord(
            attempt_id="att_existing_1",
            child_id="child_p4_active",
            activity_id="math_counting",
            skill="MATH_COUNTING",
            level="Level 1",
            accuracy=0.85,
            time_spent_seconds=45.0,
            attempts_count=1,
            timestamp=time.time() - 3600,
        )
    )

    test_db._save_to_disk()
    return test_db


@pytest.fixture
def tracker_service(isolated_db):
    """SessionTrackerService instance backed by isolated_db."""
    return SessionTrackerService(isolated_db)


# ---------------------------------------------------------------------------
# 1. Activity Session Data Model & Validation Tests
# ---------------------------------------------------------------------------

class TestActivitySessionDataModel:
    """Test suite for ActivitySessionRecord Pydantic validation."""

    def test_valid_session_creation(self):
        now = datetime.now(timezone.utc).timestamp()
        session = ActivitySessionRecord(
            session_id="sess_valid_1",
            child_id="child_p4_active",
            activity_id="math_counting",
            level="Level 1",
            sub_level="A",
            status=ActivitySessionStatus.STARTED,
            started_at=now,
            last_activity_at=now,
            steps_total=5,
            steps_completed=2,
            completion_percentage=40.0,
            items_attempted=3,
            items_correct=2,
            items_incorrect=1,
            score=20.0,
            max_score=30.0,
            accuracy=0.67,
            duration_seconds=25.0,
            elapsed_seconds=30.0,
        )
        assert session.session_id == "sess_valid_1"
        assert session.status == ActivitySessionStatus.STARTED
        assert session.accuracy == 0.67
        assert session.completion_percentage == 40.0

    def test_invalid_status_rejection(self):
        with pytest.raises(ValidationError):
            ActivitySessionRecord(
                session_id="sess_err_status",
                child_id="child_p4_active",
                activity_id="math_counting",
                status="INVALID_STATUS_VALUE",  # Not in enum
            )

    def test_blank_identifier_rejection(self):
        with pytest.raises(ValidationError):
            ActivitySessionRecord(
                session_id="  ",  # Blank session_id
                child_id="child_p4_active",
                activity_id="math_counting",
            )
        with pytest.raises(ValidationError):
            ActivitySessionRecord(
                session_id="sess_err_child",
                child_id="",  # Blank child_id
                activity_id="math_counting",
            )
        with pytest.raises(ValidationError):
            ActivitySessionRecord(
                session_id="sess_err_act",
                child_id="child_p4_active",
                activity_id="   ",  # Blank activity_id
            )

    def test_invalid_counter_bounds_rejection(self):
        # Negative steps total
        with pytest.raises(ValidationError):
            ActivitySessionRecord(
                session_id="sess_err_neg",
                child_id="child_p4_active",
                activity_id="math_counting",
                steps_total=-1,
            )

        # Steps completed exceeds total
        with pytest.raises(ValidationError, match="steps_completed.*cannot exceed steps_total"):
            ActivitySessionRecord(
                session_id="sess_err_steps",
                child_id="child_p4_active",
                activity_id="math_counting",
                steps_total=3,
                steps_completed=5,
            )

        # Sum of correct + incorrect exceeds items attempted
        with pytest.raises(ValidationError, match="Sum of items_correct.*cannot exceed items_attempted"):
            ActivitySessionRecord(
                session_id="sess_err_items",
                child_id="child_p4_active",
                activity_id="math_counting",
                items_attempted=3,
                items_correct=3,
                items_incorrect=2,  # 3 + 2 = 5 > 3
            )

    def test_invalid_score_and_accuracy_rejection(self):
        # Score exceeds max_score
        with pytest.raises(ValidationError, match="score.*cannot exceed max_score"):
            ActivitySessionRecord(
                session_id="sess_err_score",
                child_id="child_p4_active",
                activity_id="math_counting",
                score=50.0,
                max_score=30.0,
            )

        # Accuracy out of 0..1 range
        with pytest.raises(ValidationError):
            ActivitySessionRecord(
                session_id="sess_err_acc_high",
                child_id="child_p4_active",
                activity_id="math_counting",
                accuracy=1.2,
            )
        with pytest.raises(ValidationError):
            ActivitySessionRecord(
                session_id="sess_err_acc_neg",
                child_id="child_p4_active",
                activity_id="math_counting",
                accuracy=-0.1,
            )

    def test_invalid_completion_percentage_rejection(self):
        with pytest.raises(ValidationError):
            ActivitySessionRecord(
                session_id="sess_err_pct",
                child_id="child_p4_active",
                activity_id="math_counting",
                completion_percentage=105.0,
            )

    def test_timestamp_ordering_validation(self):
        now = time.time()
        # last_activity_at cannot precede started_at
        with pytest.raises(ValidationError, match="last_activity_at cannot precede started_at"):
            ActivitySessionRecord(
                session_id="sess_err_time1",
                child_id="child_p4_active",
                activity_id="math_counting",
                started_at=now,
                last_activity_at=now - 50.0,
            )

        # completed_at cannot precede started_at
        with pytest.raises(ValidationError, match="completed_at cannot precede started_at"):
            ActivitySessionRecord(
                session_id="sess_err_time2",
                child_id="child_p4_active",
                activity_id="math_counting",
                started_at=now,
                completed_at=now - 10.0,
            )


# ---------------------------------------------------------------------------
# 2. Database Persistence & Legacy File Compatibility Tests
# ---------------------------------------------------------------------------

class TestDatabaseSessionPersistence:
    """Test suite for session persistence, reload, and atomic rollback."""

    def test_create_and_retrieve_session(self, isolated_db):
        session = ActivitySessionRecord(
            session_id="sess_persist_1",
            child_id="child_p4_active",
            activity_id="math_counting",
            status=ActivitySessionStatus.STARTED,
        )
        created = isolated_db.create_activity_session(session)
        assert created.session_id == "sess_persist_1"

        retrieved = isolated_db.get_activity_session("sess_persist_1")
        assert retrieved is not None
        assert retrieved.child_id == "child_p4_active"
        assert retrieved.status == ActivitySessionStatus.STARTED

    def test_session_survives_database_reload(self, temp_store_path, temp_uid_map_path, isolated_db):
        session = ActivitySessionRecord(
            session_id="sess_reload_1",
            child_id="child_p4_active",
            activity_id="math_money",
            level="Level 2",
            status=ActivitySessionStatus.IN_PROGRESS,
            steps_total=3,
            steps_completed=1,
            completion_percentage=33.33,
        )
        isolated_db.create_activity_session(session)

        # Instantiate a second Database pointing to the same disk path
        reloaded_db = Database(
            store_path=temp_store_path,
            uid_map_path=temp_uid_map_path,
        )
        saved_session = reloaded_db.get_activity_session("sess_reload_1")
        assert saved_session is not None
        assert saved_session.activity_id == "math_money"
        assert saved_session.level == "Level 2"
        assert saved_session.status == ActivitySessionStatus.IN_PROGRESS
        assert saved_session.steps_completed == 1

    def test_child_history_returns_isolated_records(self, isolated_db):
        s1 = ActivitySessionRecord(
            session_id="sess_c1_a",
            child_id="child_p4_active",
            activity_id="math_counting",
            started_at=1000.0,
            last_activity_at=1000.0,
            created_at=1000.0,
            updated_at=1000.0,
        )
        s2 = ActivitySessionRecord(
            session_id="sess_c1_b",
            child_id="child_p4_active",
            activity_id="lit_phonics",
            started_at=2000.0,
            last_activity_at=2000.0,
            created_at=2000.0,
            updated_at=2000.0,
        )
        s3 = ActivitySessionRecord(
            session_id="sess_other_1",
            child_id="child_p4_other",
            activity_id="mem_cards",
            started_at=1500.0,
            last_activity_at=1500.0,
            created_at=1500.0,
            updated_at=1500.0,
        )
        isolated_db.create_activity_session(s1)
        isolated_db.create_activity_session(s2)
        isolated_db.create_activity_session(s3)

        c1_sessions = isolated_db.get_child_activity_sessions("child_p4_active")
        assert len(c1_sessions) == 2
        assert [s.session_id for s in c1_sessions] == ["sess_c1_a", "sess_c1_b"]

        other_sessions = isolated_db.get_child_activity_sessions("child_p4_other")
        assert len(other_sessions) == 1
        assert other_sessions[0].session_id == "sess_other_1"

    def test_legacy_json_without_activity_sessions_loads_cleanly(self, tmp_path):
        # Create a legacy JSON file missing the "activity_sessions" key
        legacy_data = {
            "attempts": [],
            "recommendations": [],
            "assessments": [],
            "baseline_assessments": [],
            "children": {
                "child_legacy_1": {
                    "child_id": "child_legacy_1",
                    "name": "Legacy Learner",
                    "age": 9,
                    "is_active": True,
                }
            },
            "registered_users": {},
            "audit_logs": [],
            "provisioning_ops": {},
        }
        legacy_file = str(tmp_path / "legacy_store.json")
        legacy_uid_file = str(tmp_path / "legacy_uid_map.json")
        with open(legacy_file, "w", encoding="utf-8") as f:
            json.dump(legacy_data, f)

        legacy_db = Database(store_path=legacy_file, uid_map_path=legacy_uid_file)
        assert legacy_db.activity_sessions == {}
        assert "child_legacy_1" in legacy_db.child_profiles
        assert legacy_db.child_profiles["child_legacy_1"].name == "Legacy Learner"

    def test_duplicate_session_id_rejected(self, isolated_db):
        s1 = ActivitySessionRecord(
            session_id="sess_dup_id",
            child_id="child_p4_active",
            activity_id="math_counting",
        )
        isolated_db.create_activity_session(s1)

        s2 = ActivitySessionRecord(
            session_id="sess_dup_id",  # Same ID
            child_id="child_p4_active",
            activity_id="math_money",
        )
        with pytest.raises(ValueError, match="CONFLICT.*already exists"):
            isolated_db.create_activity_session(s2)


# ---------------------------------------------------------------------------
# 3. Session Lifecycle State Machine Tests
# ---------------------------------------------------------------------------

class TestSessionLifecycleTransitions:
    """Test suite for allowed and rejected state machine transitions."""

    def test_started_to_in_progress(self, tracker_service):
        req = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="math_counting",
            steps_total=3,
        )
        session = tracker_service.start_session("child_p4_active", req)
        assert session.status == ActivitySessionStatus.STARTED

        # Transition via status update
        updated = tracker_service.update_session_status(
            session.session_id,
            ActivitySessionStatus.IN_PROGRESS,
            authenticated_child_id="child_p4_active",
        )
        assert updated.status == ActivitySessionStatus.IN_PROGRESS

    def test_started_to_completed(self, tracker_service):
        req = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="math_counting",
            steps_total=3,
        )
        session = tracker_service.start_session("child_p4_active", req)

        updated = tracker_service.update_session_status(
            session.session_id,
            ActivitySessionStatus.COMPLETED,
            attempt_id="att_test_comp_1",
            authenticated_child_id="child_p4_active",
        )
        assert updated.status == ActivitySessionStatus.COMPLETED
        assert updated.completed_at is not None
        assert updated.attempt_id == "att_test_comp_1"
        assert updated.completion_percentage == 100.0

    def test_started_to_abandoned(self, tracker_service):
        req = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="lit_phonics",
        )
        session = tracker_service.start_session("child_p4_active", req)

        updated = tracker_service.update_session_status(
            session.session_id,
            ActivitySessionStatus.ABANDONED,
            interruption_reason="USER_EXITED_BACK_BUTTON",
            authenticated_child_id="child_p4_active",
        )
        assert updated.status == ActivitySessionStatus.ABANDONED
        assert updated.interruption_reason == "USER_EXITED_BACK_BUTTON"

    def test_in_progress_to_interrupted_and_safe_resume(self, tracker_service):
        req = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="vm_fish_tap",
            steps_total=1,
        )
        session = tracker_service.start_session("child_p4_active", req)

        # Move to IN_PROGRESS
        s1 = tracker_service.update_session_status(
            session.session_id,
            ActivitySessionStatus.IN_PROGRESS,
            authenticated_child_id="child_p4_active",
        )
        assert s1.status == ActivitySessionStatus.IN_PROGRESS

        # Interrupt (tab hidden / connection timeout)
        s2 = tracker_service.update_session_status(
            session.session_id,
            ActivitySessionStatus.INTERRUPTED,
            interruption_reason="PAGE_HIDDEN_OR_UNLOAD",
            authenticated_child_id="child_p4_active",
        )
        assert s2.status == ActivitySessionStatus.INTERRUPTED
        assert s2.interruption_reason == "PAGE_HIDDEN_OR_UNLOAD"

        # Safe resume back to IN_PROGRESS
        s3 = tracker_service.update_session_status(
            session.session_id,
            ActivitySessionStatus.IN_PROGRESS,
            authenticated_child_id="child_p4_active",
        )
        assert s3.status == ActivitySessionStatus.IN_PROGRESS
        assert s3.interruption_reason is None

    def test_completed_is_terminal(self, tracker_service):
        req = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="math_counting",
            steps_total=3,
        )
        session = tracker_service.start_session("child_p4_active", req)
        tracker_service.update_session_status(
            session.session_id,
            ActivitySessionStatus.COMPLETED,
            authenticated_child_id="child_p4_active",
        )

        # Cannot return to IN_PROGRESS
        with pytest.raises(ValueError, match="INVALID_TRANSITION"):
            tracker_service.update_session_status(
                session.session_id,
                ActivitySessionStatus.IN_PROGRESS,
                authenticated_child_id="child_p4_active",
            )

        # Cannot reject progress on completed session
        prog = ActivitySessionProgressRequest(steps_completed=2)
        with pytest.raises(ValueError, match="Cannot update progress on a terminal session"):
            tracker_service.record_progress(
                session.session_id,
                prog,
                authenticated_child_id="child_p4_active",
            )

    def test_abandoned_is_terminal(self, tracker_service):
        req = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="math_counting",
        )
        session = tracker_service.start_session("child_p4_active", req)
        tracker_service.update_session_status(
            session.session_id,
            ActivitySessionStatus.ABANDONED,
            authenticated_child_id="child_p4_active",
        )

        with pytest.raises(ValueError, match="INVALID_TRANSITION"):
            tracker_service.update_session_status(
                session.session_id,
                ActivitySessionStatus.COMPLETED,
                authenticated_child_id="child_p4_active",
            )

        prog = ActivitySessionProgressRequest(steps_completed=1)
        with pytest.raises(ValueError, match="Cannot update progress on a terminal session"):
            tracker_service.record_progress(
                session.session_id,
                prog,
                authenticated_child_id="child_p4_active",
            )


# ---------------------------------------------------------------------------
# 4. Idempotency & Progress Deduplication Tests
# ---------------------------------------------------------------------------

class TestSessionIdempotency:
    """Test suite for session creation idempotency and progress deduplication."""

    def test_repeated_start_with_same_key_returns_existing_session(self, tracker_service):
        req1 = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="math_counting",
            idempotency_key="idemp_key_12345",
            steps_total=3,
        )
        sess1 = tracker_service.start_session("child_p4_active", req1)

        req2 = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="math_counting",
            idempotency_key="idemp_key_12345",  # Identical request retry
            steps_total=3,
        )
        sess2 = tracker_service.start_session("child_p4_active", req2)

        assert sess1.session_id == sess2.session_id
        assert sess1.created_at == sess2.created_at

    def test_reusing_key_for_different_activity_rejected(self, tracker_service):
        req1 = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="math_counting",
            idempotency_key="idemp_key_cross_act",
        )
        tracker_service.start_session("child_p4_active", req1)

        req2 = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="math_money",  # Different activity
            idempotency_key="idemp_key_cross_act",
        )
        with pytest.raises(ValueError, match="CONFLICT.*reused for a different activity"):
            tracker_service.start_session("child_p4_active", req2)

    def test_reusing_key_for_different_child_rejected(self, tracker_service):
        req1 = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="math_counting",
            idempotency_key="idemp_key_cross_child",
        )
        tracker_service.start_session("child_p4_active", req1)

        req2 = ActivitySessionStartRequest(
            child_id="child_p4_other",  # Different child
            activity_id="math_counting",
            idempotency_key="idemp_key_cross_child",
        )
        with pytest.raises(ValueError, match="CONFLICT.*belongs to another learner"):
            tracker_service.start_session("child_p4_other", req2)

    def test_duplicate_progress_event_does_not_inflate_counters(self, tracker_service):
        req = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="math_counting",
            steps_total=5,
        )
        session = tracker_service.start_session("child_p4_active", req)

        prog = ActivitySessionProgressRequest(
            event_id="step_event_001",
            steps_completed=1,
            items_attempted=1,
            items_correct=1,
            items_incorrect=0,
            active_duration_increment=10.0,
            error_patterns=["COUNT_MISMATCH"],
        )
        s1 = tracker_service.record_progress(session.session_id, prog, authenticated_child_id="child_p4_active")
        assert s1.steps_completed == 1
        assert s1.duration_seconds == 10.0
        assert s1.status == ActivitySessionStatus.IN_PROGRESS
        assert "step_event_001" in s1.processed_event_ids

        # Re-sending the exact same event_id
        s2 = tracker_service.record_progress(session.session_id, prog, authenticated_child_id="child_p4_active")
        # Counter and duration must NOT have increased twice
        assert s2.steps_completed == 1
        assert s2.duration_seconds == 10.0
        assert len(s2.processed_event_ids) == 1

    def test_deactivated_learner_cannot_start_session(self, tracker_service):
        req = ActivitySessionStartRequest(
            child_id="child_p4_inactive",
            activity_id="math_counting",
        )
        with pytest.raises(ValueError, match="FORBIDDEN.*deactivated"):
            tracker_service.start_session("child_p4_inactive", req)

    def test_unassignable_activity_rejected(self, tracker_service):
        req = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="unapproved_advanced_algebra",
        )
        with pytest.raises(ValueError, match="INVALID_ACTIVITY"):
            tracker_service.start_session("child_p4_active", req)


# ---------------------------------------------------------------------------
# 5. Atomic Rollback & Data Integrity Tests
# ---------------------------------------------------------------------------

class TestAtomicRollbackAndDataIntegrity:
    """Test suite ensuring persistence failures roll back cleanly in memory."""

    def test_simulated_disk_failure_rolls_back_created_session(self, isolated_db, monkeypatch):
        assert len(isolated_db.activity_sessions) == 0

        # Patch _save_to_disk to raise an error
        def failing_save():
            raise IOError("Simulated disk write failure")

        monkeypatch.setattr(isolated_db, "_save_to_disk", failing_save)

        session = ActivitySessionRecord(
            session_id="sess_fail_rollback",
            child_id="child_p4_active",
            activity_id="math_counting",
        )

        with pytest.raises(IOError, match="Simulated disk write failure"):
            isolated_db.create_activity_session(session)

        # In-memory collection must NOT contain the failed session
        assert "sess_fail_rollback" not in isolated_db.activity_sessions
        assert isolated_db.get_activity_session("sess_fail_rollback") is None

    def test_simulated_disk_failure_rolls_back_status_mutation(self, isolated_db, monkeypatch):
        # Create initial valid session
        session = ActivitySessionRecord(
            session_id="sess_mut_rollback",
            child_id="child_p4_active",
            activity_id="math_counting",
            status=ActivitySessionStatus.STARTED,
        )
        isolated_db.create_activity_session(session)
        assert isolated_db.activity_sessions["sess_mut_rollback"].status == ActivitySessionStatus.STARTED

        # Patch _save_to_disk to fail on subsequent mutations
        def failing_save():
            raise IOError("Simulated disk write failure on update")

        monkeypatch.setattr(isolated_db, "_save_to_disk", failing_save)

        with pytest.raises(IOError, match="Simulated disk write failure on update"):
            isolated_db.update_activity_session_status(
                "sess_mut_rollback",
                ActivitySessionStatus.IN_PROGRESS,
            )

        # In-memory status must have rolled back to STARTED
        assert isolated_db.activity_sessions["sess_mut_rollback"].status == ActivitySessionStatus.STARTED


# ---------------------------------------------------------------------------
# 6. Adaptive Engine Strict Isolation Tests
# ---------------------------------------------------------------------------

class TestAdaptiveEngineIsolation:
    """Ensure session activity does not trigger adaptive recommendations or mutate db.attempts."""

    def test_incomplete_sessions_never_modify_attempts_or_trigger_recommendations(
        self,
        isolated_db,
        tracker_service,
    ):
        initial_attempts_count = len(isolated_db.attempts)
        initial_recs_count = len(isolated_db.recommendations)

        # 1. Start a session
        req = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="math_counting",
            steps_total=3,
        )
        session = tracker_service.start_session("child_p4_active", req)

        # 2. Record multiple progress steps
        tracker_service.record_progress(
            session.session_id,
            ActivitySessionProgressRequest(steps_completed=1, items_attempted=1, items_correct=1),
            authenticated_child_id="child_p4_active",
        )
        tracker_service.record_progress(
            session.session_id,
            ActivitySessionProgressRequest(steps_completed=2, items_attempted=2, items_correct=2),
            authenticated_child_id="child_p4_active",
        )

        # 3. Interrupt the session
        tracker_service.update_session_status(
            session.session_id,
            ActivitySessionStatus.INTERRUPTED,
            authenticated_child_id="child_p4_active",
        )

        # 4. Abandon another session
        req2 = ActivitySessionStartRequest(
            child_id="child_p4_active",
            activity_id="math_money",
        )
        s2 = tracker_service.start_session("child_p4_active", req2)
        tracker_service.update_session_status(
            s2.session_id,
            ActivitySessionStatus.ABANDONED,
            authenticated_child_id="child_p4_active",
        )

        # Assert zero change to attempts or recommendations collections
        assert len(isolated_db.attempts) == initial_attempts_count
        assert len(isolated_db.recommendations) == initial_recs_count


class TestDurationSeparationAndAssignmentPreservation:
    """Verify wall-clock elapsed vs bounded active duration and existing assignment safety."""

    def test_elapsed_wall_clock_does_not_inflate_active_duration(self, isolated_db, tracker_service):
        old_start = time.time() - 1800.0
        session = ActivitySessionRecord(
            session_id="sess_idle_wallclock",
            child_id="child_p4_active",
            activity_id="math_counting",
            started_at=old_start,
            last_activity_at=old_start,
            created_at=old_start,
            updated_at=old_start,
        )
        isolated_db.create_activity_session(session)

        # Idle abandonment without heartbeats/active increments must NOT treat 30 min as active practice
        abandoned = tracker_service.update_session_status(
            "sess_idle_wallclock",
            ActivitySessionStatus.ABANDONED,
            authenticated_child_id="child_p4_active",
        )
        assert abandoned.elapsed_seconds >= 1799.0
        assert abandoned.duration_seconds == 0.0

    def test_heartbeat_bounds_active_duration_increment(self, isolated_db, tracker_service):
        old_start = time.time() - 120.0
        session = ActivitySessionRecord(
            session_id="sess_hb_bounded",
            child_id="child_p4_active",
            activity_id="vm_fish_tap",
            started_at=old_start,
            last_activity_at=old_start,
            created_at=old_start,
            updated_at=old_start,
        )
        isolated_db.create_activity_session(session)

        prog = ActivitySessionProgressRequest(is_heartbeat=True, event_id="hb_1")
        updated = tracker_service.record_progress(
            "sess_hb_bounded",
            prog,
            authenticated_child_id="child_p4_active",
        )
        assert updated.elapsed_seconds >= 119.0
        assert updated.duration_seconds == 30.0  # Bounded to MAX_ACTIVE_INCREMENT_SECONDS
        assert updated.last_heartbeat_at is not None

    def test_existing_assignments_and_attempts_preserved_across_lifecycle(
        self,
        isolated_db,
        tracker_service,
    ):
        child = isolated_db.child_profiles["child_p4_active"]
        child.active_assignments = [
            {
                "assignment_id": "asgn_keep_1",
                "activity_id": "math_counting",
                "level": "Level 1",
                "status": "ACTIVE",
            }
        ]
        isolated_db._save_to_disk()
        before_assignments = copy.deepcopy(child.active_assignments)
        before_attempts = copy.deepcopy(isolated_db.attempts)

        sess = tracker_service.start_session(
            "child_p4_active",
            ActivitySessionStartRequest(
                child_id="child_p4_active",
                activity_id="math_counting",
                assignment_id="asgn_keep_1",
                steps_total=2,
            ),
        )
        tracker_service.record_progress(
            sess.session_id,
            ActivitySessionProgressRequest(steps_completed=1, items_attempted=1, items_correct=1),
            authenticated_child_id="child_p4_active",
        )
        tracker_service.update_session_status(
            sess.session_id,
            ActivitySessionStatus.COMPLETED,
            authenticated_child_id="child_p4_active",
        )

        assert isolated_db.child_profiles["child_p4_active"].active_assignments == before_assignments
        assert isolated_db.attempts == before_attempts


# ---------------------------------------------------------------------------
# 7. Permanent Database Test Isolation & Canonical Live-Write Safeguards
# ---------------------------------------------------------------------------

class TestDatabaseIsolationSafeguards:
    """Verify path resolution precedence, multi-instance isolation, and live-write blocking."""

    def test_constructor_explicit_paths_override_env_and_module_constants(self, tmp_path, monkeypatch):
        decoy_store = str(tmp_path / "decoy_store.json")
        decoy_uid = str(tmp_path / "decoy_uid.json")
        explicit_store = str(tmp_path / "explicit_store.json")
        explicit_uid = str(tmp_path / "explicit_uid.json")

        monkeypatch.setenv("NIRMAAN_STORE_PATH", decoy_store)
        monkeypatch.setenv("NIRMAAN_UID_MAP_PATH", decoy_uid)
        monkeypatch.setattr(db_mod, "DATA_FILE_PATH", decoy_store)
        monkeypatch.setattr(db_mod, "UID_MAP_FILE_PATH", decoy_uid)

        db_explicit = Database(store_path=explicit_store, uid_map_path=explicit_uid)
        db_explicit._save_to_disk()
        db_explicit.firebase_uid_map["fb_uid_explicit"] = "child_explicit"
        db_explicit.save_uid_map()

        assert db_explicit.data_file_path == explicit_store
        assert db_explicit.uid_map_file_path == explicit_uid
        assert os.path.exists(explicit_store)
        assert os.path.exists(explicit_uid)
        assert not os.path.exists(decoy_store)
        assert not os.path.exists(decoy_uid)

    def test_env_changes_after_import_isolate_new_and_independent_instances(self, tmp_path, monkeypatch):
        store_1 = str(tmp_path / "inst1_store.json")
        uid_1 = str(tmp_path / "inst1_uid.json")
        store_2 = str(tmp_path / "inst2_store.json")
        uid_2 = str(tmp_path / "inst2_uid.json")

        monkeypatch.setenv("NIRMAAN_STORE_PATH", store_1)
        monkeypatch.setenv("NIRMAAN_UID_MAP_PATH", uid_1)
        db1 = Database()
        db1.child_profiles["child_iso_1"] = ChildProfile(
            child_id="child_iso_1", name="Iso Learner One", age=7, is_active=True
        )
        db1._save_to_disk()

        # Changing env vars afterward must NOT redirect db1 and must isolate db2
        monkeypatch.setenv("NIRMAAN_STORE_PATH", store_2)
        monkeypatch.setenv("NIRMAAN_UID_MAP_PATH", uid_2)
        db2 = Database()
        assert "child_iso_1" not in db2.child_profiles

        db2.child_profiles["child_iso_2"] = ChildProfile(
            child_id="child_iso_2", name="Iso Learner Two", age=8, is_active=True
        )
        db2._save_to_disk()

        # Re-saving db1 must still target store_1 only
        db1.child_profiles["child_iso_1_extra"] = ChildProfile(
            child_id="child_iso_1_extra", name="Iso Learner One Extra", age=9, is_active=True
        )
        db1._save_to_disk()

        with open(store_1, "r", encoding="utf-8") as f:
            raw_1 = json.load(f)
        with open(store_2, "r", encoding="utf-8") as f:
            raw_2 = json.load(f)

        assert "child_iso_1" in raw_1["children"]
        assert "child_iso_1_extra" in raw_1["children"]
        assert "child_iso_2" not in raw_1["children"]
        assert "child_iso_2" in raw_2["children"]
        assert "child_iso_1" not in raw_2["children"]

    def test_monkeypatched_module_constants_remain_backward_compatible(self, tmp_path, monkeypatch):
        monkeypatch.delenv("NIRMAAN_STORE_PATH", raising=False)
        monkeypatch.delenv("NIRMAAN_UID_MAP_PATH", raising=False)

        compat_store = str(tmp_path / "compat_store.json")
        compat_uid = str(tmp_path / "compat_uid.json")
        monkeypatch.setattr(db_mod, "DATA_FILE_PATH", compat_store)
        monkeypatch.setattr(db_mod, "UID_MAP_FILE_PATH", compat_uid)

        db_compat = Database()
        db_compat.firebase_uid_map["fb_compat"] = "child_compat"
        db_compat.save_uid_map()
        db_compat._save_to_disk()

        assert os.path.exists(compat_store)
        assert os.path.exists(compat_uid)

    def test_uid_map_and_store_redirected_together_without_touching_live(self, tmp_path):
        store_path = str(tmp_path / "bundle_store.json")
        uid_path = str(tmp_path / "bundle_uid.json")

        db_bundle = Database(store_path=store_path, uid_map_path=uid_path)
        db_bundle.child_profiles["child_bundle"] = ChildProfile(
            child_id="child_bundle", name="Bundle Learner", age=7, is_active=True
        )
        db_bundle.bind_child_firebase_uid("fb_bundle_uid_123", "child_bundle")
        db_bundle._save_to_disk()

        assert db_bundle.get_firebase_uid_for_child("child_bundle") == "fb_bundle_uid_123"
        with open(uid_path, "r", encoding="utf-8") as f:
            assert json.load(f)["fb_bundle_uid_123"] == "child_bundle"
        with open(store_path, "r", encoding="utf-8") as f:
            assert "child_bundle" in json.load(f)["children"]

    def test_live_store_write_blocked_during_pytest(self, monkeypatch):
        monkeypatch.delenv("NIRMAAN_STORE_PATH", raising=False)
        monkeypatch.delenv("NIRMAAN_UID_MAP_PATH", raising=False)

        db_live = Database()
        with pytest.raises(LiveDatabaseWriteBlockedError, match="Blocked test _save_to_disk"):
            db_live._save_to_disk()
        assert not os.path.exists(db_mod._DEFAULT_DATA_FILE_PATH + ".tmp")

    def test_live_uid_map_write_blocked_during_pytest(self, monkeypatch):
        monkeypatch.delenv("NIRMAAN_STORE_PATH", raising=False)
        monkeypatch.delenv("NIRMAAN_UID_MAP_PATH", raising=False)

        db_live = Database()
        with pytest.raises(LiveDatabaseWriteBlockedError, match="Blocked test save_uid_map"):
            db_live.save_uid_map()
        assert not os.path.exists(db_mod._DEFAULT_UID_MAP_FILE_PATH + ".tmp")

    def test_live_write_guard_survives_clearing_pytest_current_test_env(self, monkeypatch):
        monkeypatch.delenv("NIRMAAN_STORE_PATH", raising=False)
        monkeypatch.delenv("NIRMAAN_UID_MAP_PATH", raising=False)
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

        db_live = Database()
        with pytest.raises(LiveDatabaseWriteBlockedError):
            db_live._save_to_disk()
        with pytest.raises(LiveDatabaseWriteBlockedError):
            db_live.save_uid_map()

    def test_canonical_relative_traversal_to_live_files_blocked(self):
        live_dir = os.path.dirname(os.path.abspath(db_mod._DEFAULT_DATA_FILE_PATH))
        traversal_store = os.path.join(live_dir, "..", "data", "nirmaan_store.json")
        traversal_uid = os.path.join(live_dir, "..", "data", "firebase_uid_map.json")

        db_traversal = Database(store_path=traversal_store, uid_map_path=traversal_uid)
        with pytest.raises(LiveDatabaseWriteBlockedError):
            db_traversal._save_to_disk()
        with pytest.raises(LiveDatabaseWriteBlockedError):
            db_traversal.save_uid_map()

    def test_symlink_pointing_to_live_file_blocked(self, tmp_path):
        symlink_store = tmp_path / "symlink_to_live_store.json"
        safe_uid = tmp_path / "safe_uid.json"
        try:
            os.symlink(os.path.abspath(db_mod._DEFAULT_DATA_FILE_PATH), str(symlink_store))
        except OSError as exc:
            pytest.skip(f"Symlink creation requires elevated privileges on this host: {exc}")

        db_sym = Database(store_path=str(symlink_store), uid_map_path=str(safe_uid))
        with pytest.raises(LiveDatabaseWriteBlockedError):
            db_sym._save_to_disk()

    def test_resolved_realpath_symlink_target_blocked(self, tmp_path, monkeypatch):
        alias_store = str(tmp_path / "symlink_alias_store.json")
        safe_uid = str(tmp_path / "safe_uid.json")
        live_real = os.path.realpath(os.path.abspath(db_mod._DEFAULT_DATA_FILE_PATH))
        orig_realpath = os.path.realpath

        def fake_realpath(p):
            if os.path.abspath(p) == os.path.abspath(alias_store):
                return live_real
            return orig_realpath(p)

        monkeypatch.setattr(os.path, "realpath", fake_realpath)
        db_alias = Database(store_path=alias_store, uid_map_path=safe_uid)
        with pytest.raises(LiveDatabaseWriteBlockedError):
            db_alias._save_to_disk()
