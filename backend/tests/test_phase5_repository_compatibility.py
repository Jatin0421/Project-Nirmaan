"""
Phase 5 Step 2B-1: Repository Abstraction & JSON Backend Compatibility Tests
===========================================================================

Verifies that:
1. JsonDatabaseRepository satisfies the DatabaseRepository Protocol and returns
   deep-copied isolated models/dicts so caller mutations cannot corrupt store state.
2. db_factory resolves "json" by default (and when NIRMAAN_DB_BACKEND="json")
   while rejecting unimplemented/unknown backends (e.g., "postgresql").
3. User CRUD, Firebase UID mappings, child CRUD/activation/actor scoping,
   assignments & history preservation, goals, activities/content banks,
   activity-session lifecycle (idempotency, event deduplication, atomic completion),
   attempts/assessments/baselines/recommendations, audit logs, and provisioning
   operations work identically through the repository abstraction.
4. build_child_report / build_admin_overview_report produce identical outputs when
   invoked with a Database vs DatabaseRepository instance.
5. Multiple Database + JsonDatabaseRepository instances are strictly isolated.
6. Application routes and refactored domain services contain zero direct raw
   collection/lock accesses outside database.py and json_repository.py.
"""

import ast
import pathlib
import time

import pytest

from app.models.schemas import (
    ActivityCategory,
    ActivitySessionCompleteRequest,
    ActivitySessionProgressRequest,
    ActivitySessionStartRequest,
    ActivitySessionStatus,
    AdaptiveRecommendation,
    AssessmentRubricRecord,
    AssignmentCreateRequest,
    AssignmentUpdateRequest,
    AttemptRecord,
    BaselineAssessmentSubmission,
    ChildAssignmentUpdateRequest,
    ChildCreateRequest,
    ChildGoalCreateRequest,
    ChildGoalUpdateRequest,
    ChildProvisioningState,
    ChildUpdateRequest,
    DisabilityCategory,
    OperationalAuditReason,
    ProvisioningOperationRecord,
    RecommendationAction,
    RecommendationStatus,
    User,
    UserRole,
)
from app.services.adaptive_engine import adaptive_engine
from app.services.database import Database
from app.services.db_factory import get_active_backend_name, get_repository
from app.services.json_repository import JsonDatabaseRepository
from app.services.reporting import build_admin_overview_report, build_child_report
from app.services.repository import DatabaseRepository
from app.services.session_tracker import SessionTrackerService


def _make_isolated_db(tmp_path, name: str = "primary") -> Database:
    store_path = str(tmp_path / f"{name}_store.json")
    uid_map_path = str(tmp_path / f"{name}_uid_map.json")
    return Database(store_path=store_path, uid_map_path=uid_map_path)


def _seed_staff_and_parent(iso_db: Database):
    admin = User(
        user_id="adm_test_1",
        full_name="Test Admin",
        email="admin.test@nirmaan.local",
        role=UserRole.ADMIN,
    )
    teacher = User(
        user_id="tch_test_1",
        full_name="Test Teacher",
        email="teacher.test@nirmaan.local",
        role=UserRole.TEACHER,
    )
    therapist = User(
        user_id="thp_test_1",
        full_name="Test Therapist",
        email="therapist.test@nirmaan.local",
        role=UserRole.THERAPIST,
    )
    therapist_alt = User(
        user_id="thp_test_2",
        full_name="Alt Therapist",
        email="therapist2.test@nirmaan.local",
        role=UserRole.THERAPIST,
    )
    parent = User(
        user_id="par_test_1",
        full_name="Test Parent",
        email="parent.test@nirmaan.local",
        role=UserRole.PARENT,
    )
    for u in (admin, teacher, therapist, therapist_alt, parent):
        iso_db.users[u.user_id] = u
    iso_db._save_to_disk()
    return admin, teacher, therapist, parent


def test_json_repository_satisfies_protocol(tmp_path):
    iso_db = _make_isolated_db(tmp_path)
    repo = JsonDatabaseRepository(iso_db)
    assert isinstance(repo, DatabaseRepository)


def test_db_factory_defaults_and_unsupported_backends(tmp_path, monkeypatch):
    iso_db = _make_isolated_db(tmp_path)
    monkeypatch.delenv("NIRMAAN_DB_BACKEND", raising=False)
    assert get_active_backend_name() == "json"

    repo = get_repository(iso_db)
    assert isinstance(repo, JsonDatabaseRepository)
    assert isinstance(repo, DatabaseRepository)
    assert isinstance(get_repository(), JsonDatabaseRepository)

    monkeypatch.setenv("NIRMAAN_DB_BACKEND", "json")
    assert get_active_backend_name() == "json"
    assert isinstance(get_repository(iso_db), JsonDatabaseRepository)
    assert isinstance(get_repository(), JsonDatabaseRepository)

    monkeypatch.setenv("NIRMAAN_DB_BACKEND", "postgresql")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_DSN", raising=False)
    assert get_active_backend_name() == "postgresql"
    from app.services.postgres_config import PostgresConfigurationError

    with pytest.raises(PostgresConfigurationError):
        get_repository()
    # Explicit isolated JSON Database fixtures still resolve to JsonDatabaseRepository.
    assert isinstance(get_repository(iso_db), JsonDatabaseRepository)

    monkeypatch.setenv("NIRMAAN_DB_BACKEND", "sqlite_unknown")
    with pytest.raises(ValueError):
        get_repository()
    assert isinstance(get_repository(iso_db), JsonDatabaseRepository)


def test_user_and_firebase_uid_operations(tmp_path):
    iso_db = _make_isolated_db(tmp_path)
    repo = JsonDatabaseRepository(iso_db)

    reg_user = User(
        user_id="usr_reg_100",
        full_name="New Educator",
        email="New.Educator@nirmaan.local",
        role=UserRole.TEACHER,
    )
    created = repo.create_registered_user(reg_user)
    assert created.user_id == "usr_reg_100"

    fetched = repo.get_user_by_id("usr_reg_100")
    assert fetched is not None
    assert fetched.email == "New.Educator@nirmaan.local"

    by_email = repo.get_user_by_email("new.educator@nirmaan.local")
    assert by_email is not None
    assert by_email.user_id == "usr_reg_100"

    all_ids = {u.user_id for u in repo.list_users()}
    assert "usr_reg_100" in all_ids

    repo.register_firebase_uid("fb_uid_teacher_100", "usr_reg_100")
    assert repo.get_nirmaan_user_id_by_firebase_uid("fb_uid_teacher_100") == "usr_reg_100"
    assert repo.get_firebase_uid_for_user("usr_reg_100") == "fb_uid_teacher_100"


def test_learner_crud_actor_scoping_and_deactivation(tmp_path):
    iso_db = _make_isolated_db(tmp_path)
    admin, teacher, therapist, parent = _seed_staff_and_parent(iso_db)
    repo = JsonDatabaseRepository(iso_db)

    created = repo.create_child_profile(
        ChildCreateRequest(
            full_name="Aarav Compatibility",
            dob="2018-04-12",
            support_context=[DisabilityCategory.DYSLEXIA],
            teacher_id=teacher.user_id,
            therapist_id=therapist.user_id,
            parent_id=parent.user_id,
            interests=["animals"],
            initial_observations="Baseline phonics focus",
        ),
        actor=admin,
    )
    assert created.name == "Aarav Compatibility"
    assert created.is_active is True

    # Firebase UID binding for child
    repo.bind_child_firebase_uid("fb_child_uid_1", created.child_id)
    assert repo.get_firebase_uid_for_child(created.child_id) == "fb_child_uid_1"
    assert repo.get_nirmaan_user_id_by_firebase_uid("fb_child_uid_1") == created.child_id

    # Update profile fields & staff assignments
    updated = repo.update_child_profile(
        created.child_id,
        ChildUpdateRequest(full_name="Aarav Updated", interests=["animals", "music"]),
        actor=admin,
    )
    assert updated.name == "Aarav Updated"
    assert "music" in updated.interests

    reassigned = repo.update_child_assignments(
        created.child_id,
        ChildAssignmentUpdateRequest(
            teacher_id=teacher.user_id,
            therapist_id="thp_test_2",
            parent_id=parent.user_id,
            reason=OperationalAuditReason.CASELOAD_BALANCING,
        ),
        actor=admin,
    )
    assert reassigned.therapist_id == "thp_test_2"

    # Actor scoping before deactivation
    teacher_visible = repo.list_children_for_actor(teacher)
    assert any(c.child_id == created.child_id for c in teacher_visible)
    parent_visible = repo.list_children_for_actor(parent)
    assert any(c.child_id == created.child_id for c in parent_visible)
    assert all(
        c.child_id != created.child_id for c in repo.list_children_for_actor(therapist)
    )

    # Admin filtering
    admin_filtered = repo.list_children_for_actor(
        admin, role_filter="teacher", user_id_filter=teacher.user_id
    )
    assert any(c.child_id == created.child_id for c in admin_filtered)

    # Deactivation hides from active queries but preserves record for include_inactive=True
    deactivated = repo.set_child_active_status(
        created.child_id,
        is_active=False,
        reason=OperationalAuditReason.TEMPORARY_LEAVE,
        actor=admin,
    )
    assert deactivated.is_active is False
    assert all(
        c.child_id != created.child_id
        for c in repo.list_child_profiles(include_inactive=False)
    )
    assert any(
        c.child_id == created.child_id
        for c in repo.list_child_profiles(include_inactive=True)
    )
    assert all(
        c.child_id != created.child_id
        for c in repo.list_children_for_actor(teacher, include_inactive=True)
    )
    assert any(
        c.child_id == created.child_id
        for c in repo.list_children_for_actor(admin, include_inactive=True)
    )


def test_assignments_history_goals_and_activities(tmp_path):
    iso_db = _make_isolated_db(tmp_path)
    admin, teacher, _, _ = _seed_staff_and_parent(iso_db)
    repo = JsonDatabaseRepository(iso_db)

    child = repo.create_child_profile(
        ChildCreateRequest(
            full_name="Meera Goals",
            dob="2017-09-21",
            teacher_id=teacher.user_id,
        ),
        actor=admin,
    )

    assignable = repo.get_assignable_activities()
    assert len(assignable) >= 6
    meta = repo.get_activity_metadata("math_counting")
    assert meta is not None and meta["activity_id"] == "math_counting"
    assert repo.get_content_bank("math_counting") is not None

    goal = repo.add_child_goal(
        child.child_id,
        ChildGoalCreateRequest(
            title="Count to 20",
            category=ActivityCategory.MATHEMATICS,
            target_date="2026-12-31",
        ),
        actor=teacher,
    )
    assert goal.title == "Count to 20"

    updated_goal = repo.update_child_goal(
        child.child_id,
        goal.goal_id,
        ChildGoalUpdateRequest(status="ACHIEVED"),
        actor=teacher,
    )
    assert updated_goal.status == "ACHIEVED"

    assignment = repo.assign_child_activity(
        child.child_id,
        AssignmentCreateRequest(
            activity_id="math_counting",
            level="Level 1",
            sub_level="B",
            goal_id=goal.goal_id,
        ),
        actor=teacher,
    )
    assignment_id = assignment["assignment_id"]
    listed = repo.list_child_assignments(child.child_id)
    assert any(a["assignment_id"] == assignment_id for a in listed)

    patched = repo.update_child_activity_assignment(
        child.child_id,
        assignment_id,
        AssignmentUpdateRequest(level="Level 2", sub_level="A"),
        actor=teacher,
    )
    assert patched["level"] == "Level 2"

    after_remove = repo.remove_child_activity_assignment(
        child.child_id, assignment_id, actor=teacher
    )
    assert all(
        (a["assignment_id"] if isinstance(a, dict) else a.assignment_id) != assignment_id
        for a in after_remove.active_assignments
    )
    # Assignment history preserves removed/deactivated assignment record
    assert any(
        h.get("assignment_id") == assignment_id
        for h in after_remove.assignment_history
    )


def test_session_lifecycle_via_repository_and_atomic_completion(tmp_path):
    iso_db = _make_isolated_db(tmp_path)
    admin, teacher, _, _ = _seed_staff_and_parent(iso_db)
    repo = JsonDatabaseRepository(iso_db)

    child = repo.create_child_profile(
        ChildCreateRequest(
            full_name="Kabir Sessions",
            dob="2018-01-15",
            teacher_id=teacher.user_id,
        ),
        actor=admin,
    )
    tracker = SessionTrackerService(repository=repo)

    started = tracker.start_session(
        child.child_id,
        ActivitySessionStartRequest(
            child_id=child.child_id,
            activity_id="math_counting",
            level="Level 1",
            sub_level="Sub-level 1A",
            idempotency_key="repo-start-1",
            steps_total=5,
            max_score=50.0,
        ),
    )
    deduped = tracker.start_session(
        child.child_id,
        ActivitySessionStartRequest(
            child_id=child.child_id,
            activity_id="math_counting",
            level="Level 1",
            sub_level="Sub-level 1A",
            idempotency_key="repo-start-1",
            steps_total=5,
            max_score=50.0,
        ),
    )
    assert deduped.session_id == started.session_id

    progressed = tracker.record_progress(
        started.session_id,
        ActivitySessionProgressRequest(
            steps_completed=2,
            items_attempted=2,
            items_correct=2,
            score=20.0,
            active_duration_increment=12.0,
            event_id="evt_1",
        ),
    )
    assert progressed.steps_completed == 2

    # Duplicate event_id should not double-count active_duration_increment
    progressed_dup = tracker.record_progress(
        started.session_id,
        ActivitySessionProgressRequest(
            steps_completed=2,
            items_attempted=2,
            items_correct=2,
            score=20.0,
            active_duration_increment=12.0,
            event_id="evt_1",
        ),
    )
    assert progressed_dup.elapsed_seconds == progressed.elapsed_seconds

    completed = tracker.complete_session(
        started.session_id,
        child.child_id,
        ActivitySessionCompleteRequest(
            score=50.0,
            max_score=50.0,
            attempts_count=5,
            items_attempted=5,
            items_correct=5,
            items_incorrect=0,
            accuracy=1.0,
            completion_percentage=100.0,
            steps_completed=5,
            steps_total=5,
        ),
        adaptive_evaluator=adaptive_engine.evaluate_attempts,
    )
    assert completed["session"].status == ActivitySessionStatus.COMPLETED
    assert completed["attempt"].attempt_id is not None

    persisted_session = repo.get_activity_session(started.session_id)
    assert persisted_session is not None
    assert persisted_session.status == ActivitySessionStatus.COMPLETED
    assert len(repo.get_attempts_for_child(child.child_id)) == 1


def test_attempts_assessments_baselines_recommendations_audit_and_parity(tmp_path):
    iso_db = _make_isolated_db(tmp_path)
    admin, teacher, _, _ = _seed_staff_and_parent(iso_db)
    repo = JsonDatabaseRepository(iso_db)

    child = repo.create_child_profile(
        ChildCreateRequest(
            full_name="Riya Parity",
            dob="2018-06-10",
            teacher_id=teacher.user_id,
        ),
        actor=admin,
    )

    repo.add_attempt(
        AttemptRecord(
            attempt_id="att_parity_1",
            child_id=child.child_id,
            activity_id="lit_phonics",
            skill="phonics",
            level="Level 1",
            sub_level="Sub-level 1A",
            accuracy=0.85,
            time_spent_seconds=35.0,
            timestamp=time.time(),
        )
    )
    repo.add_assessment(
        AssessmentRubricRecord(
            assessment_id="rub_parity_1",
            child_id=child.child_id,
            evaluator_id=teacher.user_id,
            evaluator_role=UserRole.TEACHER,
            skill="handwriting",
            letter_formation_score=4,
            spacing_alignment_score=4,
            readability_clarity_score=4,
            engagement_focus_score=5,
            behavioral_observations="Steady grip",
        )
    )
    baseline = repo.save_baseline_assessment(
        BaselineAssessmentSubmission(
            child_id=child.child_id,
            evaluator_id=teacher.user_id,
            evaluator_role=UserRole.TEACHER,
            math_score=3,
            literacy_score=4,
            motor_score=3,
            visual_motor_score=4,
            observations="Initial intake completed",
        )
    )
    assert baseline.assessment_id is not None
    assert len(repo.list_assessments_for_child(child.child_id)) == 1
    assert len(repo.list_baselines_for_child(child.child_id)) == 1

    rec = AdaptiveRecommendation(
        recommendation_id="rec_parity_1",
        child_id=child.child_id,
        activity_id="lit_phonics",
        skill="phonics",
        current_level="Level 1",
        current_sub_level="Sub-level 1A",
        recommended_action=RecommendationAction.ADVANCE_LEVEL,
        target_level="Level 2",
        target_sub_level="Sub-level 2A",
        reason="Strong recent accuracy",
        metrics_summary={"avg_accuracy": 85.0},
    )
    repo.add_recommendation(rec)
    assert repo.get_recommendation_by_id("rec_parity_1") is not None
    pending_recs = repo.list_recommendations(
        child_id=child.child_id,
        status=RecommendationStatus.PENDING.value,
    )
    assert any(r.recommendation_id == "rec_parity_1" for r in pending_recs)

    reviewed = repo.update_recommendation_status(
        "rec_parity_1", RecommendationStatus.APPROVED, reviewer_id=teacher.user_id
    )
    assert reviewed is not None and reviewed.status == RecommendationStatus.APPROVED

    # Provisioning ops, auth suspension, and audit logs
    repo.upsert_provisioning_operation(
        ProvisioningOperationRecord(
            operation_id="prov_op_1",
            child_id=child.child_id,
            learner_login_email="riya@students.nirmaan.local",
            state=ChildProvisioningState.PENDING_ACTIVATION,
            last_completed_step="EMAIL_SENT",
            idempotency_key="idem_prov_1",
            actor_user_id=admin.user_id,
        )
    )
    assert repo.get_latest_provisioning_op(child.child_id).operation_id == "prov_op_1"

    suspended = repo.set_child_auth_suspended(
        child.child_id,
        suspended=True,
        reason=OperationalAuditReason.CHILD_AUTH_SUSPENDED,
        actor=admin,
    )
    assert suspended.auth_suspended is True
    assert any(
        log.action == "CHILD_AUTH_SUSPENDED"
        for log in repo.get_audit_logs(target_id=child.child_id)
    )

    # Exact report parity between direct Database and DatabaseRepository
    direct_child_report = build_child_report(
        iso_db, child_id=child.child_id, viewer_role=UserRole.TEACHER
    )
    repo_child_report = build_child_report(
        repo, child_id=child.child_id, viewer_role=UserRole.TEACHER
    )
    direct_child_report.pop("generated_at", None)
    repo_child_report.pop("generated_at", None)
    assert repo_child_report == direct_child_report

    direct_overview = build_admin_overview_report(iso_db)
    repo_overview = build_admin_overview_report(repo)
    direct_overview.pop("generated_at", None)
    repo_overview.pop("generated_at", None)
    assert repo_overview == direct_overview


def test_multi_instance_isolation_and_deep_copy_protection(tmp_path):
    db_a = _make_isolated_db(tmp_path, name="center_a")
    db_b = _make_isolated_db(tmp_path, name="center_b")
    repo_a = JsonDatabaseRepository(db_a)
    repo_b = JsonDatabaseRepository(db_b)

    admin_a = User(
        user_id="adm_a",
        full_name="Admin A",
        email="admin.a@nirmaan.local",
        role=UserRole.ADMIN,
    )
    db_a.users[admin_a.user_id] = admin_a
    db_a._save_to_disk()

    child_a = repo_a.create_child_profile(
        ChildCreateRequest(full_name="Center A Learner", dob="2018-02-02"),
        actor=admin_a,
    )
    assert repo_b.get_child_profile(child_a.child_id) is None

    # Mutating returned copies must NOT alter internal store state
    fetched_child = repo_a.get_child_profile(child_a.child_id)
    assert fetched_child is not None
    fetched_child.name = "CORRUPTED_BY_CALLER"
    fetched_child.interests.append("tampered")

    meta = repo_a.get_activity_metadata("math_counting")
    assert meta is not None
    meta["title"] = "TAMPERED_TITLE"

    bank = repo_a.get_content_bank("math_counting")
    assert bank is not None
    bank["tampered_key"] = True

    fresh_child = repo_a.get_child_profile(child_a.child_id)
    assert fresh_child is not None
    assert fresh_child.name == "Center A Learner"
    assert "tampered" not in fresh_child.interests
    assert repo_a.get_activity_metadata("math_counting")["title"] != "TAMPERED_TITLE"
    assert "tampered_key" not in repo_a.get_content_bank("math_counting")


def test_refactored_modules_have_no_direct_collection_access():
    backend_app_dir = pathlib.Path(__file__).resolve().parents[1] / "app"
    forbidden_attrs = {
        "child_profiles",
        "users",
        "registered_users",
        "firebase_uid_map",
        "attempts",
        "recommendations",
        "assessments",
        "baseline_assessments",
        "activity_sessions",
        "activities",
        "content_banks",
        "_get_store_lock",
        "_ensure_assignment_dict",
        "provisioning_operations",
        "audit_logs",
    }
    violations = []
    for py_file in backend_app_dir.rglob("*.py"):
        if py_file.name in {"database.py", "json_repository.py"}:
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and node.attr in forbidden_attrs
                and isinstance(node.value, ast.Name)
                and node.value.id in {"db", "self", "db_instance"}
            ):
                violations.append(f"{py_file.name}:{node.lineno}:{node.value.id}.{node.attr}")
    assert violations == [], f"Found forbidden direct store accesses: {violations}"


def test_session_tracker_heartbeat_routes_through_injected_repository(tmp_path):
    iso_db = _make_isolated_db(tmp_path)
    admin, teacher, _, _ = _seed_staff_and_parent(iso_db)
    inner_repo = JsonDatabaseRepository(iso_db)
    child = inner_repo.create_child_profile(
        ChildCreateRequest(
            full_name="Heartbeat Spy Child",
            dob="2018-03-14",
            teacher_id=teacher.user_id,
        ),
        actor=admin,
    )

    progress_calls = []

    class _SpyRepo(JsonDatabaseRepository):
        def update_activity_session_progress(self, session_id, progress):
            progress_calls.append((session_id, progress.is_heartbeat, progress.event_id))
            return super().update_activity_session_progress(session_id, progress)

    spy_repo = _SpyRepo(iso_db)
    tracker = SessionTrackerService(repository=spy_repo)
    started = tracker.start_session(
        child.child_id,
        ActivitySessionStartRequest(
            child_id=child.child_id,
            activity_id="math_counting",
            level="Level 1",
            steps_total=5,
            max_score=5.0,
            idempotency_key="hb-spy-1",
        ),
    )

    updated = tracker.record_heartbeat(started.session_id, child.child_id, event_id="hb-evt-1")
    assert updated.last_heartbeat_at is not None
    assert progress_calls == [(started.session_id, True, "hb-evt-1")]
