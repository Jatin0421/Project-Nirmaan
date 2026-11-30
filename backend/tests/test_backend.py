"""
Automated Tests for Project Nirmaan Backend.

NOTE ON AUTHENTICATION TESTS:
  The backend authentication has been migrated to Firebase Authentication.
  Tests that previously used /api/auth/login with nirmaan123 passwords
  cannot be run without real Firebase credentials (ID tokens from Firebase Auth).

  Authentication-related tests (test_login_*, test_invalid_credentials_*,
  test_logout_*, test_human_in_the_loop_*) are skipped until Firebase is
  configured with: GOOGLE_APPLICATION_CREDENTIALS or FIREBASE_* env vars.

  Tests that do NOT require authentication (adaptive engine, vision tracker)
  are unaffected and run normally.

Tests requiring no auth:
  1. Rule-Based Adaptive Recommendation Engine (Thresholds: 80% / 60%)
  2. OpenCV Geometric Path Deviation Analysis

Tests requiring Firebase credentials (marked skip):
  3. Authentication for all five roles
  4. Invalid credentials handling (401)
  5. /api/auth/me session verification
  6. Token logout and invalidation
  7. Missing authentication checks (401)
  8. Role-based authorization enforcement (403)
  9. Student data isolation (403)
  10. End-to-End Personalization Lifecycle

To run auth tests, set GOOGLE_APPLICATION_CREDENTIALS to your service account JSON
and provide test Firebase ID tokens generated from actual Firebase user sessions.
"""

import asyncio
import pytest
import os
import time
import httpx
from app.services.adaptive_engine import AdaptiveEngine
from app.services.vision_tracker import VisionTracker
from app.models.schemas import (
    AdaptiveRecommendation,
    AssessmentRubricRecord,
    AssessmentRubricSubmission,
    AttemptRecord,
    AttemptSubmission,
    BaselineAssessmentRecord,
    BaselineAssessmentSubmission,
    ChildProfile,
    RecommendationAction,
    User,
    UserRole,
)
from app.main import app, health, allowed_origins
from app.api.routes import (
    get_children,
    get_child_profile,
    submit_attempt,
    get_child_attempts,
    get_recommendations,
    review_recommendation,
    submit_professional_assessment,
    get_child_assessments,
    submit_baseline_assessment,
    get_child_baseline_assessments,
    get_child_report,
    _verify_firebase_token,
    require_roles,
)
from app.services.database import db
from fastapi import HTTPException
from pydantic import ValidationError

# Detect if Firebase is configured for auth tests
FIREBASE_CONFIGURED = bool(
    os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or
    (os.environ.get("FIREBASE_PROJECT_ID") and
     os.environ.get("FIREBASE_CLIENT_EMAIL") and
     os.environ.get("FIREBASE_PRIVATE_KEY"))
)

requires_firebase = pytest.mark.skipif(
    not FIREBASE_CONFIGURED,
    reason="Firebase credentials required. Set GOOGLE_APPLICATION_CREDENTIALS or FIREBASE_* env vars."
)


# ── Health & CORS Tests (No network or auth required) ────────────────────────

def test_api_health():
    """Test API health status directly."""
    res = health()
    assert res["status"] == "healthy"
    assert "firebase_admin" in res


def test_cors_configuration():
    """Verify that CORS allowed origins are properly parsed and not wildcard."""
    assert "*" not in allowed_origins
    assert "http://localhost:5173" in allowed_origins
    assert "http://127.0.0.1:5173" in allowed_origins


def test_missing_auth_returns_401():
    """Verify that missing or malformed Authorization headers raise HTTP 401."""
    for header in [None, "", "InvalidHeader", "Bearer", "Bearer "]:
        with pytest.raises(HTTPException) as exc_info:
            _verify_firebase_token(header)
        assert exc_info.value.status_code == 401


def test_invalid_token_handling():
    """Verify that an unrecognized or unverified token is safely rejected."""
    with pytest.raises(HTTPException) as exc_info:
        _verify_firebase_token("Bearer definitely-invalid-token-12345")
    # In test environments without live Firebase keys, returns 503 (unconfigured) or 401
    assert exc_info.value.status_code in (401, 503)


# ── Learner Authorization Unit Tests (Task 1.1) ──────────────────────────────

def test_teacher_authorization_authorized_learners():
    """Teacher sees only children explicitly assigned to their teacher_id."""
    teacher = User(
        user_id="teacher_afc3dd",
        full_name="Assigned Teacher",
        email="teacher@nirmaan.local",
        role=UserRole.TEACHER,
    )
    res = get_children(current_user=teacher)
    assert len(res) >= 1
    for child in res:
        assert child.teacher_id == "teacher_afc3dd"


def test_teacher_authorization_unassigned_learners():
    """Unassigned teacher sees an empty list, not all learners."""
    unassigned = User(
        user_id="teacher_unassigned_999",
        full_name="Unassigned Teacher",
        email="unassigned@nirmaan.local",
        role=UserRole.TEACHER,
    )
    res = get_children(current_user=unassigned)
    assert len(res) == 0


def test_teacher_authorization_forged_query_id():
    """Teacher cannot access another teacher's learners by spoofing query param."""
    teacher = User(
        user_id="teacher_afc3dd",
        full_name="Assigned Teacher",
        email="teacher@nirmaan.local",
        role=UserRole.TEACHER,
    )
    # Even if client sends ?user_id=teacher_1 or empty user_id, authenticated teacher_id is enforced
    res_spoofed = get_children(user_id="teacher_1", current_user=teacher)
    assert len(res_spoofed) >= 1
    for child in res_spoofed:
        assert child.teacher_id == "teacher_afc3dd"


def test_therapist_authorization_authorized_learners():
    """Therapist sees only children explicitly assigned to their therapist_id."""
    therapist = User(
        user_id="therapist_3ae614",
        full_name="Assigned Therapist",
        email="therapist@nirmaan.local",
        role=UserRole.THERAPIST,
    )
    res = get_children(current_user=therapist)
    assert len(res) >= 1
    for child in res:
        assert child.therapist_id == "therapist_3ae614"


def test_therapist_authorization_unassigned_learners():
    """Unassigned therapist sees an empty list."""
    unassigned = User(
        user_id="therapist_unassigned_999",
        full_name="Unassigned Therapist",
        email="unassigned_th@nirmaan.local",
        role=UserRole.THERAPIST,
    )
    res = get_children(current_user=unassigned)
    assert len(res) == 0


def test_admin_authorization_all_learners():
    """Admin has visibility across all learners."""
    admin = User(
        user_id="admin_1",
        full_name="Platform Admin",
        email="admin@nirmaan.local",
        role=UserRole.ADMIN,
    )
    res = get_children(current_user=admin)
    assert len(res) >= 1


def test_role_guard_blocks_unauthorized_access():
    """require_roles blocks unauthorized user roles with HTTP 403."""
    teacher = User(
        user_id="teacher_1",
        full_name="Teacher",
        email="t@nirmaan.local",
        role=UserRole.TEACHER,
    )
    admin_guard = require_roles(UserRole.ADMIN)
    with pytest.raises(HTTPException) as exc_info:
        admin_guard(current_user=teacher)
    assert exc_info.value.status_code == 403


# ── Recommendation Review Tests (Task 1.6) ───────────────────────────────────

def test_review_recommendation_modify_invalid_level_rejected():
    """Modifying a recommendation with an invalid level raises HTTP 400."""
    teacher = User(
        user_id="teacher_1",
        full_name="Teacher",
        email="t@nirmaan.local",
        role=UserRole.TEACHER,
    )
    with pytest.raises(HTTPException) as exc_info:
        review_recommendation(
            rec_id="any_rec_id",
            action="MODIFY",
            custom_level="Level 999",
            current_user=teacher,
        )
    assert exc_info.value.status_code == 400
    assert "Invalid target level" in exc_info.value.detail


def test_review_recommendation_modify_empty_level_rejected():
    """Modifying a recommendation without specifying a level raises HTTP 400."""
    teacher = User(
        user_id="teacher_1",
        full_name="Teacher",
        email="t@nirmaan.local",
        role=UserRole.TEACHER,
    )
    with pytest.raises(HTTPException) as exc_info:
        review_recommendation(
            rec_id="any_rec_id",
            action="MODIFY",
            custom_level="",
            current_user=teacher,
        )
    assert exc_info.value.status_code == 400
    assert "valid target level must be specified" in exc_info.value.detail


# ── Adaptive Engine Tests (No auth required, pure unit tests) ─────────────────

def test_adaptive_engine_remediation():
    """Verify that <60% on 2 consecutive attempts triggers branching to easier sub-level."""
    engine = AdaptiveEngine(advance_threshold=0.80, remediate_threshold=0.60)
    attempts = [
        AttemptRecord(
            attempt_id="t1",
            child_id="child_test",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.50,
            time_spent_seconds=40.0,
            timestamp=time.time() - 200
        ),
        AttemptRecord(
            attempt_id="t2",
            child_id="child_test",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.55,
            time_spent_seconds=45.0,
            timestamp=time.time() - 100
        )
    ]
    rec = engine.evaluate_attempts("child_test", "math_money", "MATH_CHANGE", "Level 1", None, attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.BRANCH_SUBLEVEL_EASIER
    assert rec.target_sub_level == "A"
    assert "below 60%" in rec.reason


def test_adaptive_engine_advance():
    """Verify that >=80% on 3 consecutive attempts triggers advancing to next level."""
    engine = AdaptiveEngine(advance_threshold=0.80, remediate_threshold=0.60)
    attempts = [
        AttemptRecord(
            attempt_id="t1",
            child_id="child_test",
            activity_id="lit_phonics",
            skill="LIT_SOUNDS",
            level="Level 1",
            accuracy=0.85,
            time_spent_seconds=30.0,
            timestamp=time.time() - 300
        ),
        AttemptRecord(
            attempt_id="t2",
            child_id="child_test",
            activity_id="lit_phonics",
            skill="LIT_SOUNDS",
            level="Level 1",
            accuracy=0.90,
            time_spent_seconds=28.0,
            timestamp=time.time() - 200
        ),
        AttemptRecord(
            attempt_id="t3",
            child_id="child_test",
            activity_id="lit_phonics",
            skill="LIT_SOUNDS",
            level="Level 1",
            accuracy=0.85,
            time_spent_seconds=25.0,
            timestamp=time.time() - 100
        )
    ]
    rec = engine.evaluate_attempts("child_test", "lit_phonics", "LIT_SOUNDS", "Level 1", None, attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.ADVANCE_LEVEL
    assert rec.target_level == "Level 2"
    assert "meeting the 80% mastery threshold" in rec.reason


def test_adaptive_engine_maintain():
    """Verify that 60%-79% accuracy maintains current level with practice variance."""
    engine = AdaptiveEngine(advance_threshold=0.80, remediate_threshold=0.60)
    attempts = [
        AttemptRecord(
            attempt_id="t1",
            child_id="child_test",
            activity_id="lit_phonics",
            skill="LIT_SOUNDS",
            level="Level 1",
            accuracy=0.70,
            time_spent_seconds=35.0,
            timestamp=time.time()
        )
    ]
    rec = engine.evaluate_attempts("child_test", "lit_phonics", "LIT_SOUNDS", "Level 1", None, attempts)
    assert rec is not None
    assert rec.recommended_action == RecommendationAction.MAINTAIN_LEVEL
    assert rec.target_level == "Level 1"
    assert "within steady practice corridor 60%–79%" in rec.reason


def test_adaptive_engine_identical_timestamp_tie_breaker():
    """Verify deterministic insertion-order tie-breaking when timestamps are identical."""
    engine = AdaptiveEngine(advance_threshold=0.80, remediate_threshold=0.60)
    fixed_ts = 1794419391.1750827

    # Lexically reverse IDs ensure ordering uses insertion sequence, not attempt_id strings.
    remediate_attempts = [
        AttemptRecord(
            attempt_id="z_old",
            child_id="child_tie",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.80,
            time_spent_seconds=30.0,
            timestamp=fixed_ts,
        ),
        AttemptRecord(
            attempt_id="m_low1",
            child_id="child_tie",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.50,
            time_spent_seconds=18.0,
            timestamp=fixed_ts,
        ),
        AttemptRecord(
            attempt_id="a_low2",
            child_id="child_tie",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.45,
            time_spent_seconds=15.0,
            timestamp=fixed_ts,
        ),
    ]
    rec_rem = engine.evaluate_attempts(
        "child_tie", "math_money", "MATH_CHANGE", "Level 1", None, remediate_attempts
    )
    assert rec_rem is not None
    assert rec_rem.recommended_action == RecommendationAction.BRANCH_SUBLEVEL_EASIER
    assert rec_rem.target_sub_level == "A"

    advance_attempts = [
        AttemptRecord(
            attempt_id="z_old_low",
            child_id="child_tie_adv",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.45,
            time_spent_seconds=20.0,
            timestamp=fixed_ts,
        ),
        AttemptRecord(
            attempt_id="a_hi1",
            child_id="child_tie_adv",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.85,
            time_spent_seconds=20.0,
            timestamp=fixed_ts,
        ),
        AttemptRecord(
            attempt_id="b_hi2",
            child_id="child_tie_adv",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.90,
            time_spent_seconds=20.0,
            timestamp=fixed_ts,
        ),
        AttemptRecord(
            attempt_id="c_hi3",
            child_id="child_tie_adv",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.82,
            time_spent_seconds=20.0,
            timestamp=fixed_ts,
        ),
    ]
    rec_adv = engine.evaluate_attempts(
        "child_tie_adv", "math_money", "MATH_CHANGE", "Level 1", None, advance_attempts
    )
    assert rec_adv is not None
    assert rec_adv.recommended_action == RecommendationAction.ADVANCE_LEVEL
    assert rec_adv.target_level == "Level 2"

    # Primary chronological timestamp still overrides later list index when timestamps differ.
    mixed_ts = [
        AttemptRecord(
            attempt_id="newer_high",
            child_id="child_ts_pri",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.72,
            time_spent_seconds=20.0,
            timestamp=fixed_ts + 10.0,
        ),
        AttemptRecord(
            attempt_id="older_low",
            child_id="child_ts_pri",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.40,
            time_spent_seconds=20.0,
            timestamp=fixed_ts,
        ),
    ]
    rec_pri = engine.evaluate_attempts(
        "child_ts_pri", "math_money", "MATH_CHANGE", "Level 1", None, mixed_ts
    )
    assert rec_pri is not None
    assert rec_pri.recommended_action == RecommendationAction.MAINTAIN_LEVEL


def test_opencv_vision_path_tracker():
    """Verify that OpenCV contour distance transform correctly scores stroke points."""
    tracker = VisionTracker(default_width=500, default_height=500)
    radius = int(500 * 0.35)
    cx, cy = 250, 250
    circle_points = []
    for theta in range(0, 360, 10):
        rad = theta * 3.14159 / 180.0
        circle_points.append({"x": cx + radius * float(_cos(rad)), "y": cy + radius * float(_sin(rad))})

    res = tracker.analyze_stroke("circle", circle_points, 500, 500)
    assert res["path_accuracy"] > 0.75
    assert res["mean_deviation_pixels"] < 15.0
    assert "Wonderful" in res["feedback_message"] or "Good" in res["feedback_message"]


def _cos(rad):
    import math
    return math.cos(rad)


def _sin(rad):
    import math
    return math.sin(rad)


# ── Endpoint Learner Isolation Regression Tests (Isolated Synthetic Store) ────
# Unit-level tests using monkeypatched synthetic users and synthetic learners.
# Never reads or writes real learner files on disk.

@pytest.fixture
def synthetic_isolation_store(monkeypatch):
    """Provide an isolated in-memory store with synthetic learners and no disk writes."""
    syn_child_a = ChildProfile(
        child_id="syn_child_a",
        name="Synthetic Learner A",
        age=7,
        teacher_id="syn_teacher_a",
        therapist_id="syn_therapist_a",
        parent_id="syn_parent_a",
    )
    syn_child_b = ChildProfile(
        child_id="syn_child_b",
        name="Synthetic Learner B",
        age=8,
        teacher_id="syn_teacher_b",
        therapist_id="syn_therapist_b",
        parent_id="syn_parent_b",
    )
    syn_profiles = {
        "syn_child_a": syn_child_a,
        "syn_child_b": syn_child_b,
    }
    syn_attempts = [
        AttemptRecord(
            attempt_id="syn_att_a",
            child_id="syn_child_a",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.80,
            time_spent_seconds=30.0,
        ),
        AttemptRecord(
            attempt_id="syn_att_b",
            child_id="syn_child_b",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.60,
            time_spent_seconds=40.0,
        ),
    ]
    syn_recs = [
        AdaptiveRecommendation(
            recommendation_id="syn_rec_a",
            child_id="syn_child_a",
            activity_id="math_money",
            skill="MATH_CHANGE",
            current_level="Level 1",
            recommended_action=RecommendationAction.MAINTAIN_LEVEL,
            target_level="Level 1",
            reason="Synthetic test recommendation A",
            metrics_summary={"average_accuracy": 0.80},
        ),
        AdaptiveRecommendation(
            recommendation_id="syn_rec_b",
            child_id="syn_child_b",
            activity_id="math_money",
            skill="MATH_CHANGE",
            current_level="Level 1",
            recommended_action=RecommendationAction.MAINTAIN_LEVEL,
            target_level="Level 1",
            reason="Synthetic test recommendation B",
            metrics_summary={"average_accuracy": 0.60},
        ),
    ]
    syn_assessments = [
        AssessmentRubricRecord(
            assessment_id="syn_asmt_a",
            child_id="syn_child_a",
            evaluator_id="syn_therapist_a",
            evaluator_role=UserRole.THERAPIST,
            skill="MOTOR_LINE_TRACE",
            intervention_notes="Synthetic note A",
        ),
        AssessmentRubricRecord(
            assessment_id="syn_asmt_b",
            child_id="syn_child_b",
            evaluator_id="syn_therapist_b",
            evaluator_role=UserRole.THERAPIST,
            skill="MOTOR_LINE_TRACE",
            intervention_notes="Synthetic note B",
        ),
    ]
    syn_baselines = [
        BaselineAssessmentRecord(
            assessment_id="syn_base_a",
            child_id="syn_child_a",
            evaluator_id="syn_teacher_a",
            evaluator_role=UserRole.TEACHER,
            math_score=3,
            literacy_score=3,
            motor_score=3,
            visual_motor_score=3,
            strengths=[],
            difficulties=[],
            recommendation_ids=[],
            observations="Synthetic baseline A",
        ),
        BaselineAssessmentRecord(
            assessment_id="syn_base_b",
            child_id="syn_child_b",
            evaluator_id="syn_teacher_b",
            evaluator_role=UserRole.TEACHER,
            math_score=3,
            literacy_score=3,
            motor_score=3,
            visual_motor_score=3,
            strengths=[],
            difficulties=[],
            recommendation_ids=[],
            observations="Synthetic baseline B",
        ),
    ]

    monkeypatch.setattr(db, "child_profiles", syn_profiles)
    monkeypatch.setattr(db, "attempts", syn_attempts)
    monkeypatch.setattr(db, "recommendations", syn_recs)
    monkeypatch.setattr(db, "assessments", syn_assessments)
    monkeypatch.setattr(db, "baseline_assessments", syn_baselines)

    def _no_disk_add_attempt(record):
        syn_attempts.append(record)

    def _no_disk_add_rec(rec):
        syn_recs.append(rec)

    def _no_disk_update_rec(rec_id, status, reviewer_id, new_target_level=None):
        for r in syn_recs:
            if r.recommendation_id == rec_id:
                r.status = status
                r.reviewed_by = reviewer_id
                if new_target_level:
                    r.target_level = new_target_level
                return r
        return None

    def _no_disk_add_assessment(record):
        syn_assessments.append(record)

    def _no_disk_save_baseline(submission):
        rec = BaselineAssessmentRecord(
            assessment_id="syn_base_new",
            child_id=submission.child_id,
            evaluator_id=submission.evaluator_id,
            evaluator_role=submission.evaluator_role,
            math_score=submission.math_score,
            literacy_score=submission.literacy_score,
            motor_score=submission.motor_score,
            visual_motor_score=submission.visual_motor_score,
            strengths=[],
            difficulties=[],
            recommendation_ids=[],
            observations=submission.observations or "",
        )
        syn_baselines.append(rec)
        return rec

    monkeypatch.setattr(db, "add_attempt", _no_disk_add_attempt)
    monkeypatch.setattr(db, "add_recommendation", _no_disk_add_rec)
    monkeypatch.setattr(db, "update_recommendation_status", _no_disk_update_rec)
    monkeypatch.setattr(db, "add_assessment", _no_disk_add_assessment)
    monkeypatch.setattr(db, "save_baseline_assessment", _no_disk_save_baseline)

    return {
        "teacher_a": User(user_id="syn_teacher_a", full_name="Teacher A", email="ta@syn.local", role=UserRole.TEACHER),
        "therapist_a": User(user_id="syn_therapist_a", full_name="Therapist A", email="tha@syn.local", role=UserRole.THERAPIST),
        "parent_a": User(user_id="syn_parent_a", full_name="Parent A", email="pa@syn.local", role=UserRole.PARENT),
        "child_a": User(user_id="syn_child_a", full_name="Child A", email="ca@syn.local", role=UserRole.CHILD),
        "admin": User(user_id="syn_admin", full_name="Admin", email="adm@syn.local", role=UserRole.ADMIN),
    }


def test_direct_child_profile_isolation_all_roles(synthetic_isolation_store):
    """GET /api/children/{child_id} enforces assignment and ownership across all roles."""
    u = synthetic_isolation_store
    # Authorized access
    assert get_child_profile("syn_child_a", current_user=u["teacher_a"]).child_id == "syn_child_a"
    assert get_child_profile("syn_child_a", current_user=u["therapist_a"]).child_id == "syn_child_a"
    assert get_child_profile("syn_child_a", current_user=u["parent_a"]).child_id == "syn_child_a"
    assert get_child_profile("syn_child_a", current_user=u["child_a"]).child_id == "syn_child_a"
    assert get_child_profile("syn_child_a", current_user=u["admin"]).child_id == "syn_child_a"
    assert get_child_profile("syn_child_b", current_user=u["admin"]).child_id == "syn_child_b"

    # Cross-learner / unassigned rejection (403)
    for unauthorized_user in (u["teacher_a"], u["therapist_a"], u["parent_a"], u["child_a"]):
        with pytest.raises(HTTPException) as exc_info:
            get_child_profile("syn_child_b", current_user=unauthorized_user)
        assert exc_info.value.status_code == 403


def test_attempts_and_reports_isolation(synthetic_isolation_store):
    """Attempt GET/POST and longitudinal report endpoints enforce learner isolation."""
    u = synthetic_isolation_store
    # Authorized reads
    assert len(get_child_attempts("syn_child_a", current_user=u["teacher_a"])) == 1
    assert len(get_child_attempts("syn_child_a", current_user=u["therapist_a"])) == 1
    assert len(get_child_attempts("syn_child_a", current_user=u["parent_a"])) == 1
    assert len(get_child_attempts("syn_child_a", current_user=u["child_a"])) == 1
    assert get_child_report("syn_child_a", current_user=u["teacher_a"])["child_info"]["child_id"] == "syn_child_a"
    assert get_child_report("syn_child_a", current_user=u["therapist_a"])["child_info"]["child_id"] == "syn_child_a"
    assert get_child_report("syn_child_b", current_user=u["admin"])["child_info"]["child_id"] == "syn_child_b"

    # Authorized attempt submit
    sub_ok = AttemptSubmission(
        child_id="syn_child_a",
        activity_id="math_money",
        skill="MATH_CHANGE",
        level="Level 1",
        accuracy=0.75,
        time_spent_seconds=20.0,
    )
    assert submit_attempt(sub_ok, current_user=u["child_a"])["status"] == "success"

    # Unauthorized reads & writes (403)
    sub_bad = AttemptSubmission(
        child_id="syn_child_b",
        activity_id="math_money",
        skill="MATH_CHANGE",
        level="Level 1",
        accuracy=0.75,
        time_spent_seconds=20.0,
    )
    for unauthorized_user in (u["teacher_a"], u["therapist_a"], u["parent_a"], u["child_a"]):
        for fn in (get_child_attempts, get_child_report):
            with pytest.raises(HTTPException) as exc_info:
                fn("syn_child_b", current_user=unauthorized_user)
            assert exc_info.value.status_code == 403

        with pytest.raises(HTTPException) as exc_info:
            submit_attempt(sub_bad, current_user=unauthorized_user)
        assert exc_info.value.status_code == 403


def test_assessments_and_baseline_isolation(synthetic_isolation_store):
    """Qualitative and baseline assessment GET/POST endpoints enforce assignment isolation."""
    u = synthetic_isolation_store
    # Authorized reads
    assert len(get_child_assessments("syn_child_a", current_user=u["teacher_a"])) == 1
    assert len(get_child_assessments("syn_child_a", current_user=u["therapist_a"])) == 1
    assert len(get_child_assessments("syn_child_a", current_user=u["parent_a"])) == 1
    assert len(get_child_assessments("syn_child_b", current_user=u["admin"])) == 1
    assert len(get_child_baseline_assessments("syn_child_a", current_user=u["teacher_a"])) == 1
    assert len(get_child_baseline_assessments("syn_child_b", current_user=u["admin"])) == 1

    # Unauthorized reads (403)
    for unauthorized_user in (u["teacher_a"], u["therapist_a"], u["parent_a"]):
        for fn in (get_child_assessments, get_child_baseline_assessments):
            with pytest.raises(HTTPException) as exc_info:
                fn("syn_child_b", current_user=unauthorized_user)
            assert exc_info.value.status_code == 403

    # POST qualitative & baseline checks
    bad_qual = AssessmentRubricSubmission(
        child_id="syn_child_b",
        evaluator_id="syn_therapist_a",
        evaluator_role=UserRole.THERAPIST,
        skill="MOTOR_LINE_TRACE",
        intervention_notes="Cross-learner test",
    )
    for staff in (u["teacher_a"], u["therapist_a"]):
        with pytest.raises(HTTPException) as exc_info:
            submit_professional_assessment(bad_qual, current_user=staff)
        assert exc_info.value.status_code == 403

    ok_qual = AssessmentRubricSubmission(
        child_id="syn_child_a",
        evaluator_id="syn_therapist_a",
        evaluator_role=UserRole.THERAPIST,
        skill="MOTOR_LINE_TRACE",
        intervention_notes="Authorized therapist note",
    )
    assert submit_professional_assessment(ok_qual, current_user=u["therapist_a"]).child_id == "syn_child_a"

    bad_base = BaselineAssessmentSubmission(
        child_id="syn_child_b",
        evaluator_id="syn_teacher_a",
        evaluator_role=UserRole.TEACHER,
        math_score=3,
        literacy_score=3,
        motor_score=3,
        visual_motor_score=3,
    )
    with pytest.raises(HTTPException) as exc_info:
        submit_baseline_assessment(bad_base, current_user=u["teacher_a"])
    assert exc_info.value.status_code == 403

    ok_base = BaselineAssessmentSubmission(
        child_id="syn_child_a",
        evaluator_id="syn_teacher_a",
        evaluator_role=UserRole.TEACHER,
        math_score=3,
        literacy_score=3,
        motor_score=3,
        visual_motor_score=3,
    )
    assert submit_baseline_assessment(ok_base, current_user=u["teacher_a"]).child_id == "syn_child_a"


def test_recommendations_endpoints_isolation(synthetic_isolation_store):
    """Recommendation listing and review endpoints enforce learner assignment."""
    u = synthetic_isolation_store
    # Unfiltered GET scopes to assigned learners for Teacher/Therapist, all for Admin
    teacher_recs = get_recommendations(child_id=None, status=None, current_user=u["teacher_a"])
    assert [r.child_id for r in teacher_recs] == ["syn_child_a"]

    therapist_recs = get_recommendations(child_id=None, status=None, current_user=u["therapist_a"])
    assert [r.child_id for r in therapist_recs] == ["syn_child_a"]

    admin_recs = get_recommendations(child_id=None, status=None, current_user=u["admin"])
    assert {r.child_id for r in admin_recs} == {"syn_child_a", "syn_child_b"}

    # Explicit ?child_id= for unassigned learner raises 403
    for staff in (u["teacher_a"], u["therapist_a"]):
        with pytest.raises(HTTPException) as exc_info:
            get_recommendations(child_id="syn_child_b", status=None, current_user=staff)
        assert exc_info.value.status_code == 403

    # Review of unassigned learner's recommendation raises 403
    for staff in (u["teacher_a"], u["therapist_a"]):
        with pytest.raises(HTTPException) as exc_info:
            review_recommendation(rec_id="syn_rec_b", action="APPROVE", current_user=staff)
        assert exc_info.value.status_code == 403

    # Review of assigned learner's recommendation succeeds
    res = review_recommendation(rec_id="syn_rec_a", action="APPROVE", current_user=u["teacher_a"])
    assert res["status"] == "success"

    # Non-staff roles blocked by recommendation review guard
    rec_guard = require_roles(UserRole.TEACHER, UserRole.THERAPIST, UserRole.ADMIN)
    for non_staff in (u["child_a"], u["parent_a"]):
        with pytest.raises(HTTPException) as exc_info:
            rec_guard(current_user=non_staff)
        assert exc_info.value.status_code == 403


def test_attempt_submissions_strictly_child_only_and_validated(synthetic_isolation_store):
    """Task 1 & 3 regression: POST /api/attempts allows own CHILD only and enforces schema bounds."""
    u = synthetic_isolation_store
    child_guard = require_roles(UserRole.CHILD)

    valid_payload = AttemptSubmission(
        child_id="syn_child_a",
        activity_id="math_money",
        skill="MATH_CHANGE",
        level="Level 1",
        accuracy=0.50,
        time_spent_seconds=18.0,
    )

    # Non-CHILD roles blocked by BOTH require_roles(CHILD) dependency and endpoint runtime check
    for non_child in (u["teacher_a"], u["therapist_a"], u["parent_a"], u["admin"]):
        with pytest.raises(HTTPException) as guard_exc:
            child_guard(current_user=non_child)
        assert guard_exc.value.status_code == 403

        with pytest.raises(HTTPException) as route_exc:
            submit_attempt(valid_payload, current_user=non_child)
        assert route_exc.value.status_code == 403

    # Cross-learner and forged child_id submissions blocked (403)
    for bad_target in ("syn_child_b", "forged_child_999"):
        bad_payload = AttemptSubmission(
            child_id=bad_target,
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.75,
            time_spent_seconds=12.0,
        )
        with pytest.raises(HTTPException) as exc_info:
            submit_attempt(bad_payload, current_user=u["child_a"])
        assert exc_info.value.status_code == 403

    # Empty and whitespace child_id rejected by schema (422) and runtime endpoint check (400)
    for blank_id in ("", "   "):
        with pytest.raises(ValidationError):
            AttemptSubmission(
                child_id=blank_id,
                activity_id="math_money",
                skill="MATH_CHANGE",
                level="Level 1",
                accuracy=0.75,
                time_spent_seconds=12.0,
            )

        bypassed = AttemptSubmission.model_construct(
            child_id=blank_id,
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            sub_level=None,
            accuracy=0.75,
            time_spent_seconds=12.0,
            attempts_count=1,
            error_patterns=[],
            path_points=None,
            notes=None,
        )
        with pytest.raises(HTTPException) as exc_info:
            submit_attempt(bypassed, current_user=u["child_a"])
        assert exc_info.value.status_code == 400

    # Missing authenticated Child identity rejected (401)
    for missing_uid in ("", "   "):
        missing_child = User(
            user_id=missing_uid,
            full_name="Nameless Child",
            email="missing@syn.local",
            role=UserRole.CHILD,
        )
        with pytest.raises(HTTPException) as exc_info:
            submit_attempt(valid_payload, current_user=missing_child)
        assert exc_info.value.status_code == 401

    # Authenticated CHILD without profile record returns 404
    ghost_child = User(
        user_id="syn_ghost_child",
        full_name="Ghost Child",
        email="ghost@syn.local",
        role=UserRole.CHILD,
    )
    ghost_payload = AttemptSubmission(
        child_id="syn_ghost_child",
        activity_id="math_money",
        skill="MATH_CHANGE",
        level="Level 1",
        accuracy=0.75,
        time_spent_seconds=12.0,
    )
    with pytest.raises(HTTPException) as exc_info:
        submit_attempt(ghost_payload, current_user=ghost_child)
    assert exc_info.value.status_code == 404

    # Numeric bounds and game payload compatibility
    with pytest.raises(ValidationError):
        AttemptSubmission(
            child_id="syn_child_a",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.75,
            time_spent_seconds=-1.0,
        )
    with pytest.raises(ValidationError):
        AttemptSubmission(
            child_id="syn_child_a",
            activity_id="math_money",
            skill="MATH_CHANGE",
            level="Level 1",
            accuracy=0.75,
            time_spent_seconds=10.0,
            attempts_count=0,
        )

    # TracingActivity shape (optional error_patterns omitted) & adaptive trigger intact
    first_low = submit_attempt(valid_payload, current_user=u["child_a"])
    assert first_low["status"] == "success"
    tracing_payload = AttemptSubmission(
        child_id="syn_child_a",
        activity_id="math_money",
        skill="MATH_CHANGE",
        level="Level 1",
        sub_level=None,
        accuracy=0.45,
        time_spent_seconds=15.0,
        attempts_count=1,
        path_points=None,
        notes="circle",
    )
    second_low = submit_attempt(tracing_payload, current_user=u["child_a"])
    assert second_low["status"] == "success"
    assert second_low["attempt"]["child_id"] == "syn_child_a"
    assert second_low["recommendation"] is not None
    assert second_low["recommendation"]["recommended_action"] == RecommendationAction.BRANCH_SUBLEVEL_EASIER.value


def test_assessment_evaluator_identity_server_enforced(synthetic_isolation_store):
    """Task 2 regression: evaluator_id and evaluator_role come solely from current_user."""
    u = synthetic_isolation_store

    # Teacher spoofing Therapist on qualitative assessment -> recorded as Teacher
    teacher_spoof_qual = AssessmentRubricSubmission(
        child_id="syn_child_a",
        evaluator_id="therapist_spoof_999",
        evaluator_role=UserRole.THERAPIST,
        skill="MOTOR_LINE_TRACE",
        intervention_notes="Genuine teacher observation",
    )
    saved_teacher_qual = submit_professional_assessment(teacher_spoof_qual, current_user=u["teacher_a"])
    assert saved_teacher_qual.evaluator_id == "syn_teacher_a"
    assert saved_teacher_qual.evaluator_role == UserRole.TEACHER

    # Therapist spoofing Teacher on qualitative assessment -> recorded as Therapist
    therapist_spoof_qual = AssessmentRubricSubmission(
        child_id="syn_child_a",
        evaluator_id="teacher_spoof_999",
        evaluator_role=UserRole.TEACHER,
        skill="MOTOR_LINE_TRACE",
        intervention_notes="Genuine therapist observation",
    )
    saved_therapist_qual = submit_professional_assessment(therapist_spoof_qual, current_user=u["therapist_a"])
    assert saved_therapist_qual.evaluator_id == "syn_therapist_a"
    assert saved_therapist_qual.evaluator_role == UserRole.THERAPIST

    # Admin spoofing Teacher on qualitative assessment -> recorded as Admin
    admin_spoof_qual = AssessmentRubricSubmission(
        child_id="syn_child_a",
        evaluator_id="teacher_spoof_999",
        evaluator_role=UserRole.TEACHER,
        skill="MOTOR_LINE_TRACE",
        intervention_notes="Admin observation",
    )
    saved_admin_qual = submit_professional_assessment(admin_spoof_qual, current_user=u["admin"])
    assert saved_admin_qual.evaluator_id == "syn_admin"
    assert saved_admin_qual.evaluator_role == UserRole.ADMIN

    # Teacher spoofing Therapist on baseline assessment -> recorded as Teacher
    teacher_spoof_base = BaselineAssessmentSubmission(
        child_id="syn_child_a",
        evaluator_id="therapist_spoof_999",
        evaluator_role=UserRole.THERAPIST,
        math_score=3,
        literacy_score=3,
        motor_score=3,
        visual_motor_score=3,
    )
    saved_teacher_base = submit_baseline_assessment(teacher_spoof_base, current_user=u["teacher_a"])
    assert saved_teacher_base.evaluator_id == "syn_teacher_a"
    assert saved_teacher_base.evaluator_role == UserRole.TEACHER

    # Admin spoofing Teacher on baseline assessment -> recorded as Admin
    admin_spoof_base = BaselineAssessmentSubmission(
        child_id="syn_child_b",
        evaluator_id="teacher_spoof_999",
        evaluator_role=UserRole.TEACHER,
        math_score=4,
        literacy_score=4,
        motor_score=4,
        visual_motor_score=4,
    )
    saved_admin_base = submit_baseline_assessment(admin_spoof_base, current_user=u["admin"])
    assert saved_admin_base.evaluator_id == "syn_admin"
    assert saved_admin_base.evaluator_role == UserRole.ADMIN


# ── Firebase Integration Tests (Requires Real Firebase ID Tokens) ─────────────
# Distinct from unit tests above: exercises FastAPI app + CORSMiddleware + real
# Firebase ID token verification over an in-process ASGI transport (httpx).
# Limitation in restricted Windows sandboxes: asyncio event loops using
# socketpair() may block; skip behavior is preserved without real tokens.

async def _asgi_get_async(path: str, headers: dict, timeout_seconds: float = 10.0) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        timeout=timeout_seconds,
    ) as asgi_client:
        return await asgi_client.get(path, headers=headers)


def _asgi_get(path: str, headers: dict, timeout_seconds: float = 10.0) -> httpx.Response:
    return asyncio.run(
        asyncio.wait_for(_asgi_get_async(path, headers, timeout_seconds), timeout=timeout_seconds)
    )


@requires_firebase
def test_authenticated_children_endpoint():
    """Integration: verify authenticated access to /api/children requires a valid Firebase token."""
    teacher_token = os.environ.get("NIRMAAN_TEST_TEACHER_TOKEN", "")
    if not teacher_token:
        pytest.skip("NIRMAAN_TEST_TEACHER_TOKEN not set")

    res = _asgi_get("/api/children", headers={"Authorization": f"Bearer {teacher_token}"})
    assert res.status_code == 200
    children = res.json()
    assert len(children) >= 3


@requires_firebase
def test_student_data_isolation():
    """Integration: verify student cannot access another student's data via real Firebase auth."""
    child_token = os.environ.get("NIRMAAN_TEST_CHILD_TOKEN", "")
    if not child_token:
        pytest.skip("NIRMAAN_TEST_CHILD_TOKEN not set")

    res = _asgi_get("/api/children/child_2", headers={"Authorization": f"Bearer {child_token}"})
    assert res.status_code == 403
    assert "Students may only access their own profile" in res.json()["detail"]
