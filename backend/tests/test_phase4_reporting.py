"""
Phase 4 Step 5: Centralized Progress Reporting Service & API Tests
====================================================================

Covers:
1. Authoritative session status counts (STARTED, IN_PROGRESS, COMPLETED, ABANDONED, INTERRUPTED).
2. Completion rate denominator rules (excludes active sessions; None when zero ended).
3. Null safety on empty accuracy/ratios (no fabricated 0% values).
4. Zero double-counting between session-linked duration and legacy unlinked AttemptRecords.
5. Date range (date_from/date_to), activity_id, status, child_id filtering + invalid date 422s.
6. /api/activity-sessions/child/{child_id} filtering & pagination.
7. Skills breakdown, daily practice, assignment & goal progress, real milestones.
8. Rehabilitation metrics across ALL motor_trace & vm_fish_tap records (not just recent 5).
9. Child privacy sanitization & Admin overview privacy sanitization.
10. Strict RBAC enforcement across Admin, Teacher, Therapist, Parent, and Child roles.
11. Thread-safe report snapshot reads during concurrent database mutations.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import time

import pytest
from fastapi.testclient import TestClient

from app.main import app
import app.api.routes as routes_mod
import app.services.database as db_mod
from app.services.database import Database
from app.services.reporting import build_child_report, build_admin_overview_report
from app.models.schemas import (
    ActivityCategory,
    ActivitySessionRecord,
    ActivitySessionStatus,
    AdaptiveRecommendation,
    AssessmentRubricRecord,
    AttemptRecord,
    BaselineAssessmentRecord,
    ChildGoal,
    ChildProfile,
    ChildProvisioningState,
    DisabilityCategory,
    RecommendationAction,
    User,
    UserRole,
)


def _utc_epoch(year: int, month: int, day: int, hour: int = 12) -> float:
    return datetime(year, month, day, hour, 0, 0, tzinfo=timezone.utc).timestamp()


@pytest.fixture
def report_env(tmp_path, monkeypatch):
    """Create an isolated temporary Database wired into FastAPI routes."""
    store_path = str(tmp_path / "p4_step5_report_store.json")
    uid_map_path = str(tmp_path / "p4_step5_report_uid_map.json")
    iso_db = Database(store_path=store_path, uid_map_path=uid_map_path)
    # Clear demo seeds for pure synthetic reporting assertions
    iso_db.users.clear()
    iso_db.child_profiles.clear()
    iso_db.attempts.clear()
    iso_db.activity_sessions.clear()
    iso_db.assessments.clear()
    iso_db.baseline_assessments.clear()
    iso_db.recommendations.clear()

    users = {
        "rep_admin": User(
            user_id="rep_admin",
            full_name="Report Admin",
            email="admin@nirmaan.example.org",
            role=UserRole.ADMIN,
        ),
        "rep_teacher_a": User(
            user_id="rep_teacher_a",
            full_name="Report Teacher A",
            email="teacher.a@nirmaan.example.org",
            role=UserRole.TEACHER,
        ),
        "rep_teacher_b": User(
            user_id="rep_teacher_b",
            full_name="Report Teacher B",
            email="teacher.b@nirmaan.example.org",
            role=UserRole.TEACHER,
        ),
        "rep_therapist_a": User(
            user_id="rep_therapist_a",
            full_name="Report Therapist A",
            email="therapist.a@nirmaan.example.org",
            role=UserRole.THERAPIST,
        ),
        "rep_therapist_b": User(
            user_id="rep_therapist_b",
            full_name="Report Therapist B",
            email="therapist.b@nirmaan.example.org",
            role=UserRole.THERAPIST,
        ),
        "rep_parent_a": User(
            user_id="rep_parent_a",
            full_name="Report Parent A",
            email="parent.a@nirmaan.example.org",
            role=UserRole.PARENT,
        ),
        "rep_parent_b": User(
            user_id="rep_parent_b",
            full_name="Report Parent B",
            email="parent.b@nirmaan.example.org",
            role=UserRole.PARENT,
        ),
        "rep_child_a": User(
            user_id="rep_child_a",
            full_name="Aarav Test Learner",
            email="child.a@nirmaan.example.org",
            role=UserRole.CHILD,
        ),
        "rep_child_b": User(
            user_id="rep_child_b",
            full_name="Empty History Learner",
            email="child.b@nirmaan.example.org",
            role=UserRole.CHILD,
        ),
        "rep_child_inactive": User(
            user_id="rep_child_inactive",
            full_name="Inactive Learner",
            email="child.inactive@nirmaan.example.org",
            role=UserRole.CHILD,
        ),
    }

    for u in users.values():
        iso_db.users[u.user_id] = u

    iso_db.child_profiles["rep_child_a"] = ChildProfile(
        child_id="rep_child_a",
        name="Aarav Test Learner",
        age=8,
        dob="2018-05-14",
        guardian_contact="parent-secret@example.org",
        guardian_notification_email="parent-notify@example.org",
        initial_observations="Confidential clinical observation note.",
        support_context=[DisabilityCategory.AUTISM, DisabilityCategory.DYSGRAPHIA],
        difficulties=["Fine motor control"],
        teacher_id="rep_teacher_a",
        therapist_id="rep_therapist_a",
        parent_id="rep_parent_a",
        is_active=True,
        auth_provisioning_state=ChildProvisioningState.ACTIVE,
        goals=[
            ChildGoal(
                goal_id="goal_counting_1",
                title="Counting Accuracy & Practice",
                category=ActivityCategory.MATHEMATICS,
                target_date="2026-12-01",
                status="IN_PROGRESS",
            )
        ],
        active_assignments=[
            {
                "assignment_id": "asgn_counting",
                "activity_id": "math_counting",
                "level": "Level 1",
                "sub_level": None,
                "status": "ACTIVE",
                "goal_id": "goal_counting_1",
                "assigned_by": "rep_teacher_a",
            },
            {
                "assignment_id": "asgn_trace",
                "activity_id": "motor_trace",
                "level": "Level 1",
                "sub_level": None,
                "status": "ACTIVE",
                "assigned_by": "rep_therapist_a",
            },
        ],
    )

    iso_db.child_profiles["rep_child_b"] = ChildProfile(
        child_id="rep_child_b",
        name="Empty History Learner",
        age=7,
        dob="2019-06-01",
        teacher_id="rep_teacher_b",
        therapist_id="rep_therapist_b",
        parent_id="rep_parent_b",
        is_active=True,
        auth_provisioning_state=ChildProvisioningState.ACTIVE,
    )

    iso_db.child_profiles["rep_child_inactive"] = ChildProfile(
        child_id="rep_child_inactive",
        name="Inactive Learner",
        age=9,
        teacher_id="rep_teacher_b",
        is_active=False,
        auth_provisioning_state=ChildProvisioningState.ACTIVE,
    )

    ts_day1 = _utc_epoch(2026, 11, 1, 10)
    ts_day2 = _utc_epoch(2026, 11, 5, 11)
    ts_day3 = _utc_epoch(2026, 11, 10, 14)

    # Sessions for rep_child_a:
    # 2 COMPLETED (60s linked to attempt, 120s motor_trace linked to attempt)
    # 1 ABANDONED (25s), 1 INTERRUPTED (15s), 1 IN_PROGRESS (10s)
    # Completion rate should be 2 / (2 + 1 + 1) = 0.5 (50.0%), NOT divided by 5!
    sessions = [
        ActivitySessionRecord(
            session_id="sess_count_completed",
            child_id="rep_child_a",
            assignment_id="asgn_counting",
            activity_id="math_counting",
            level="Level 1",
            status=ActivitySessionStatus.COMPLETED,
            started_at=ts_day1,
            created_at=ts_day1,
            updated_at=ts_day1 + 60.0,
            last_activity_at=ts_day1 + 60.0,
            completed_at=ts_day1 + 60.0,
            duration_seconds=60.0,
            elapsed_seconds=180.0,
            steps_total=5,
            steps_completed=5,
            items_attempted=5,
            items_correct=4,
            items_incorrect=1,
            score=4.0,
            max_score=5.0,
            accuracy=0.80,
            completion_percentage=100.0,
            error_patterns=["off_by_one"],
            attempt_id="att_linked_count",
        ),
        ActivitySessionRecord(
            session_id="sess_trace_completed",
            child_id="rep_child_a",
            assignment_id="asgn_trace",
            activity_id="motor_trace",
            level="Level 1",
            status=ActivitySessionStatus.COMPLETED,
            started_at=ts_day3,
            created_at=ts_day3,
            updated_at=ts_day3 + 120.0,
            last_activity_at=ts_day3 + 120.0,
            completed_at=ts_day3 + 120.0,
            duration_seconds=120.0,
            elapsed_seconds=150.0,
            steps_total=3,
            steps_completed=3,
            items_attempted=3,
            items_correct=3,
            items_incorrect=0,
            accuracy=0.90,
            completion_percentage=100.0,
            attempt_id="att_linked_trace_latest",
        ),
        ActivitySessionRecord(
            session_id="sess_fish_abandoned",
            child_id="rep_child_a",
            activity_id="vm_fish_tap",
            level="Level 1",
            status=ActivitySessionStatus.ABANDONED,
            started_at=ts_day2,
            created_at=ts_day2,
            updated_at=ts_day2 + 25.0,
            last_activity_at=ts_day2 + 25.0,
            duration_seconds=25.0,
            elapsed_seconds=45.0,
            items_attempted=4,
            items_correct=2,
            items_incorrect=2,
        ),
        ActivitySessionRecord(
            session_id="sess_money_interrupted",
            child_id="rep_child_a",
            activity_id="math_money",
            level="Level 1",
            status=ActivitySessionStatus.INTERRUPTED,
            started_at=ts_day2 + 120.0,
            created_at=ts_day2 + 120.0,
            updated_at=ts_day2 + 135.0,
            last_activity_at=ts_day2 + 135.0,
            duration_seconds=15.0,
            elapsed_seconds=30.0,
            error_patterns=["coin_confusion"],
        ),
        ActivitySessionRecord(
            session_id="sess_phonics_in_progress",
            child_id="rep_child_a",
            activity_id="lit_phonics",
            level="Level 1",
            status=ActivitySessionStatus.IN_PROGRESS,
            started_at=ts_day3 + 600.0,
            created_at=ts_day3 + 600.0,
            updated_at=ts_day3 + 610.0,
            last_activity_at=ts_day3 + 610.0,
            duration_seconds=10.0,
            elapsed_seconds=20.0,
        ),
    ]
    for s in sessions:
        iso_db.activity_sessions[s.session_id] = s

    # Attempts for rep_child_a:
    # - att_linked_count (linked to sess_count_completed -> time_spent_seconds=60 NOT double-counted)
    # - att_linked_trace_latest (linked to sess_trace_completed -> time_spent_seconds=120 NOT double-counted)
    # - 6 historical unlinked motor_trace attempts (time_spent_seconds=30 each = 180s) -> verifies rehab metrics scan ALL records, not just recent[:5]!
    # - 1 unlinked vm_fish_tap attempt (time_spent_seconds=40s, accuracy=0.75)
    attempts = [
        AttemptRecord(
            attempt_id="att_linked_count",
            session_id="sess_count_completed",
            assignment_id="asgn_counting",
            child_id="rep_child_a",
            activity_id="math_counting",
            skill="MATH_COUNTING",
            level="Level 1",
            accuracy=0.80,
            time_spent_seconds=60.0,
            attempts_count=1,
            error_patterns=["off_by_one"],
            timestamp=ts_day1 + 60.0,
        ),
        AttemptRecord(
            attempt_id="att_linked_trace_latest",
            session_id="sess_trace_completed",
            assignment_id="asgn_trace",
            child_id="rep_child_a",
            activity_id="motor_trace",
            skill="MOTOR_TRACE",
            level="Level 1",
            accuracy=0.90,
            path_accuracy=0.88,
            deviation_score=6.5,
            time_spent_seconds=120.0,
            attempts_count=1,
            error_patterns=["corner_overshoot"],
            timestamp=ts_day3 + 120.0,
        ),
        AttemptRecord(
            attempt_id="att_unlinked_fish",
            child_id="rep_child_a",
            activity_id="vm_fish_tap",
            skill="VISUAL_MOTOR_TRACKING",
            level="Level 1",
            accuracy=0.75,
            time_spent_seconds=40.0,
            attempts_count=1,
            timestamp=ts_day2 + 50.0,
        ),
    ]
    for i in range(6):
        attempts.append(
            AttemptRecord(
                attempt_id=f"att_hist_trace_{i}",
                child_id="rep_child_a",
                activity_id="motor_trace",
                skill="MOTOR_TRACE",
                level="Level 1",
                accuracy=0.60,
                path_accuracy=0.60,
                deviation_score=14.0,
                time_spent_seconds=30.0,
                attempts_count=1,
                timestamp=ts_day1 - 3600.0 * (i + 1),
            )
        )
    iso_db.attempts.extend(attempts)

    iso_db.assessments.append(
        AssessmentRubricRecord(
            assessment_id="rubric_1",
            child_id="rep_child_a",
            evaluator_id="rep_therapist_a",
            evaluator_role=UserRole.THERAPIST,
            skill="MOTOR_TRACE",
            letter_formation_score=4,
            engagement_focus_score=5,
            behavioral_observations="Steady grasp observed during circle trace.",
            intervention_notes="Continue finger path prompts.",
            timestamp=ts_day3 + 300.0,
        )
    )
    iso_db.baseline_assessments.append(
        BaselineAssessmentRecord(
            assessment_id="base_1",
            child_id="rep_child_a",
            evaluator_id="rep_teacher_a",
            evaluator_role=UserRole.TEACHER,
            math_score=3,
            literacy_score=3,
            motor_score=2,
            visual_motor_score=3,
            strengths=["Counting"],
            difficulties=["Fine motor control"],
            recommendation_ids=["rec_1"],
            observations="Baseline completed.",
            timestamp=ts_day1 - 86400.0,
        )
    )
    iso_db.recommendations.append(
        AdaptiveRecommendation(
            recommendation_id="rec_1",
            child_id="rep_child_a",
            activity_id="math_counting",
            skill="MATH_COUNTING",
            current_level="Level 1",
            recommended_action=RecommendationAction.ADVANCE_LEVEL,
            target_level="Level 2",
            reason="Consistent completion at Level 1.",
            metrics_summary={"avg_accuracy": 0.8},
            created_at=ts_day3 + 400.0,
        )
    )

    iso_db._save_to_disk()
    monkeypatch.setattr(db_mod, "db", iso_db)
    monkeypatch.setattr(routes_mod, "db", iso_db)

    state = {"current_user": users["rep_teacher_a"]}

    def _override_user():
        return state["current_user"]

    app.dependency_overrides[routes_mod.get_current_user] = _override_user
    client = TestClient(app)

    try:
        yield {
            "client": client,
            "db": iso_db,
            "users": users,
            "state": state,
        }
    finally:
        app.dependency_overrides.pop(routes_mod.get_current_user, None)


class TestCentralizedReportingMetrics:
    """Validate authoritative report calculations and null/zero invariants."""

    def test_session_counts_completion_rate_and_no_duration_double_counting(self, report_env):
        resp = report_env["client"].get("/api/reports/child/rep_child_a")
        assert resp.status_code == 200
        data = resp.json()

        sess = data["session_summary"]
        assert sess["total_sessions"] == 5
        assert sess["completed_sessions"] == 2
        assert sess["abandoned_sessions"] == 1
        assert sess["interrupted_sessions"] == 1
        assert sess["active_sessions"] == 1
        assert sess["ended_sessions_count"] == 4
        # 2 completed / (2 completed + 1 abandoned + 1 interrupted) = 0.5
        assert sess["completion_rate"] == 0.5
        assert sess["completion_rate_percent"] == 50.0
        assert sess["total_active_duration_seconds"] == 230.0  # 60 + 120 + 25 + 15 + 10
        assert sess["total_elapsed_seconds"] == 425.0  # 180 + 150 + 45 + 30 + 20

        # Total practice = 230s sessions + unlinked attempts (40s fish + 6 * 30s trace = 220s) = 450s = 7.5 min
        # Linked attempts (60s + 120s) MUST NOT be double-counted!
        assert data["summary"]["total_practice_seconds"] == 450.0
        assert data["summary"]["total_minutes_practiced"] == 7.5
        assert data["attempt_summary"]["total_attempts"] == 9  # 1 count + 7 trace + 1 fish

        # Incomplete sessions never inflate completed attempt counts or accuracy
        expected_avg_acc = round((0.80 + 0.90 + 0.75 + 6 * 0.60) / 9, 4)
        assert data["attempt_summary"]["average_accuracy"] == expected_avg_acc
        assert data["summary"]["average_accuracy"] == expected_avg_acc

    def test_empty_learner_returns_none_not_zero_percent_and_zero_earned_milestones(self, report_env):
        report_env["state"]["current_user"] = report_env["users"]["rep_teacher_b"]
        resp = report_env["client"].get("/api/reports/child/rep_child_b")
        assert resp.status_code == 200
        data = resp.json()

        assert data["summary"]["total_sessions"] == 0
        assert data["summary"]["total_attempts"] == 0
        assert data["summary"]["average_accuracy"] is None
        assert data["summary"]["completion_rate"] is None
        assert data["session_summary"]["completion_rate"] is None
        assert data["session_summary"]["average_session_duration_seconds"] is None
        assert data["attempt_summary"]["average_accuracy"] is None
        assert data["skills_breakdown"] == {}
        assert data["activity_breakdown"] == []
        assert data["daily_practice"] == []
        assert data["milestones"]
        assert all(m["earned"] is False for m in data["milestones"])

    def test_date_range_and_activity_filters_and_invalid_date_422(self, report_env):
        # Filter to 2026-11-10 -> only sess_trace_completed + sess_phonics_in_progress + att_linked_trace_latest
        resp = report_env["client"].get(
            "/api/reports/child/rep_child_a",
            params={"date_from": "2026-11-10", "date_to": "2026-11-10"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["session_summary"]["total_sessions"] == 2
        assert data["session_summary"]["completed_sessions"] == 1
        assert data["session_summary"]["active_sessions"] == 1
        assert data["attempt_summary"]["total_attempts"] == 1
        assert data["attempt_summary"]["average_accuracy"] == 0.90

        # Activity filter for math_counting
        resp_act = report_env["client"].get(
            "/api/reports/child/rep_child_a",
            params={"activity_id": "math_counting"},
        )
        assert resp_act.status_code == 200
        act_data = resp_act.json()
        assert act_data["session_summary"]["total_sessions"] == 1
        assert act_data["attempt_summary"]["total_attempts"] == 1
        assert act_data["attempt_summary"]["average_accuracy"] == 0.80

        # Invalid date format & inverted range
        bad_fmt = report_env["client"].get(
            "/api/reports/child/rep_child_a",
            params={"date_from": "11/10/2026"},
        )
        assert bad_fmt.status_code == 422

        bad_range = report_env["client"].get(
            "/api/reports/child/rep_child_a",
            params={"date_from": "2026-11-15", "date_to": "2026-11-01"},
        )
        assert bad_range.status_code == 422

    def test_activity_sessions_endpoint_date_filter_and_pagination(self, report_env):
        resp = report_env["client"].get(
            "/api/activity-sessions/child/rep_child_a",
            params={"date_from": "2026-11-05", "date_to": "2026-11-05", "limit": 1, "offset": 0},
        )
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["total"] == 2
        assert payload["limit"] == 1
        assert len(payload["items"]) == 1

    def test_rehab_metrics_include_all_historical_tracing_and_visual_motor(self, report_env):
        report_env["state"]["current_user"] = report_env["users"]["rep_therapist_a"]
        resp = report_env["client"].get("/api/reports/child/rep_child_a")
        assert resp.status_code == 200
        data = resp.json()

        rehab = data["rehab_metrics"]
        assert rehab is not None
        # Must cover ALL 7 motor_trace attempts (1 recent + 6 historical), not just recent[:5]
        tracing = rehab["motor_tracing"]
        assert tracing["attempts_count"] == 7
        expected_avg_path = round((0.88 + 6 * 0.60) / 7, 4)
        assert tracing["average_path_accuracy"] == expected_avg_path

        vm = rehab["visual_motor"]
        assert vm["sessions_total"] == 1
        assert vm["completed_sessions"] == 0
        assert vm["attempts_count"] == 1
        assert vm["average_accuracy"] == 0.75

        assert any(
            g["goal_id"] == "goal_counting_1"
            and g["completed_sessions_count"] == 1
            and g["average_accuracy"] == 0.80
            for g in data["goal_progress"]
        )
        assert len(data["qualitative_assessments"]) == 1
        assert len(data["recommendations"]) == 1


class TestReportingRBACAndPrivacy:
    """Validate role isolation, child privacy filtering, and Admin overview privacy."""

    def test_child_report_privacy_and_ownership_enforcement(self, report_env):
        # Child A can read own report, with clinical/sensitive fields stripped
        report_env["state"]["current_user"] = report_env["users"]["rep_child_a"]
        own_resp = report_env["client"].get("/api/reports/child/rep_child_a")
        assert own_resp.status_code == 200
        own = own_resp.json()

        for forbidden_key in (
            "dob",
            "guardian_contact",
            "guardian_notification_email",
            "initial_observations",
            "support_context",
            "difficulties",
        ):
            assert forbidden_key not in own["child_info"]
        assert own["qualitative_assessments"] == []
        assert own["baseline_assessments"] == []
        assert own["recommendations"] == []
        assert own["rehab_metrics"] is None
        assert any(m["earned"] is True for m in own["milestones"])

        # Child A cannot read Child B report
        other_resp = report_env["client"].get("/api/reports/child/rep_child_b")
        assert other_resp.status_code == 403

    def test_parent_teacher_therapist_assignment_boundaries(self, report_env):
        # Linked parent succeeds
        report_env["state"]["current_user"] = report_env["users"]["rep_parent_a"]
        assert report_env["client"].get("/api/reports/child/rep_child_a").status_code == 200
        # Unrelated child blocked
        assert report_env["client"].get("/api/reports/child/rep_child_b").status_code == 403

        # Unassigned teacher blocked
        report_env["state"]["current_user"] = report_env["users"]["rep_teacher_b"]
        assert report_env["client"].get("/api/reports/child/rep_child_a").status_code == 403

        # Unassigned therapist blocked
        report_env["state"]["current_user"] = report_env["users"]["rep_therapist_b"]
        assert report_env["client"].get("/api/reports/child/rep_child_a").status_code == 403

    def test_admin_overview_endpoint_rbac_filters_and_privacy(self, report_env):
        # Non-admin roles strictly forbidden from platform overview
        for role_key in ("rep_teacher_a", "rep_therapist_a", "rep_parent_a", "rep_child_a"):
            report_env["state"]["current_user"] = report_env["users"][role_key]
            assert report_env["client"].get("/api/reports/admin/overview").status_code == 403

        # Admin authorized
        report_env["state"]["current_user"] = report_env["users"]["rep_admin"]
        resp = report_env["client"].get("/api/reports/admin/overview")
        assert resp.status_code == 200
        overview = resp.json()

        assert overview["learner_counts"]["total_registered_learners"] == 3
        assert overview["learner_counts"]["active_learners"] == 2
        assert overview["learner_counts"]["inactive_learners"] == 1
        assert overview["learner_counts"]["learners_with_recorded_activity"] == 1
        assert overview["session_summary"]["total_sessions"] == 5
        assert overview["attempt_summary"]["total_attempts"] == 9
        assert len(overview["recent_platform_activity"]) == 5

        # Status filter for ABANDONED
        ab_resp = report_env["client"].get(
            "/api/reports/admin/overview",
            params={"status": "ABANDONED"},
        )
        assert ab_resp.status_code == 200
        ab = ab_resp.json()
        assert ab["session_summary"]["total_sessions"] == 1
        assert ab["attempt_summary"]["total_attempts"] == 0

        # Privacy check: never expose diagnosis, DOB, guardian contact, or clinical notes
        raw_text = resp.text
        assert "Confidential clinical observation" not in raw_text
        assert "parent-secret@example.org" not in raw_text
        assert "2018-05-14" not in raw_text
        assert "support_context" not in raw_text


class TestReportingConcurrencyConsistency:
    """Verify report generation remains consistent during concurrent session writes."""

    def test_concurrent_child_report_reads_during_session_mutations(self, report_env):
        iso_db = report_env["db"]

        def _writer(idx: int):
            now = time.time()
            rec = ActivitySessionRecord(
                session_id=f"conc_sess_{idx}",
                child_id="rep_child_a",
                activity_id="math_counting",
                level="Level 1",
                status=ActivitySessionStatus.COMPLETED,
                started_at=now,
                created_at=now,
                updated_at=now + 5.0,
                last_activity_at=now + 5.0,
                completed_at=now + 5.0,
                duration_seconds=5.0,
                elapsed_seconds=5.0,
                accuracy=1.0,
                completion_percentage=100.0,
            )
            with iso_db._get_store_lock():
                iso_db.activity_sessions[rec.session_id] = rec
            return True

        def _reader(_idx: int):
            report = build_child_report(iso_db, child_id="rep_child_a", viewer_role=UserRole.TEACHER)
            assert report["session_summary"]["total_sessions"] >= 5
            admin_view = build_admin_overview_report(iso_db)
            assert admin_view["session_summary"]["total_sessions"] >= 5
            return report["session_summary"]["total_sessions"]

        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = []
            for i in range(6):
                futs.append(pool.submit(_writer, i))
                futs.append(pool.submit(_reader, i))
            results = [f.result() for f in futs]

        assert len(results) == 12
        final_report = build_child_report(iso_db, child_id="rep_child_a", viewer_role=UserRole.TEACHER)
        assert final_report["session_summary"]["total_sessions"] == 11
