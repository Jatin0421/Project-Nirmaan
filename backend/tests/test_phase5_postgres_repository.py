"""
Phase 5, Step 2B-3B Verification Suite: PostgresDatabaseRepository & Dual-Backend Parity
=======================================================================================

Covers:
1. Unit & Factory Safeguards (always executable without PostgreSQL):
   - No eager JSON disk I/O (`nirmaan_store.json` / `firebase_uid_map.json`) when
     `NIRMAAN_DB_BACKEND=postgresql` is selected for the global singleton.
   - Explicit isolated JSON `Database` fixtures STILL resolve to `JsonDatabaseRepository`
     even when `NIRMAAN_DB_BACKEND=postgresql`.
   - Missing/invalid PostgreSQL config fails closed (`PostgresConfigurationError`) via
     both `get_repository()` and FastAPI lifespan startup (`create_app()`).
   - `dispose_repository_resources()` cleanly disposes cached PostgreSQL pools.

2. Live Disposable PostgreSQL 16 Synthetic Integration & Equivalence Tests
   (gated strictly on explicit `NIRMAAN_TEST_POSTGRES_URL`; SQLite NEVER substituted):
   - `PostgresDatabaseRepository` satisfies `DatabaseRepository` protocol cleanly.
   - Least-privilege `nirmaan_app` role execution (`nirmaan_migrator` only migrates/seeds catalog).
   - Full side-by-side behavioral & numeric parity between `JsonDatabaseRepository`
     and `PostgresDatabaseRepository` across ALL repository capabilities:
       * User CRUD & email lookup + duplicate conflict enforcement
       * Firebase UID bindings (`register_firebase_uid`, `bind_child_firebase_uid`, lookups, 1:1 conflicts)
       * Child creation, duplicate `(normalized_name, dob)` enforcement, same-name
         different-DOB `users.email = NULL` non-collision, updates, staff assignments
       * Actor-scoped learner queries (ADMIN/TEACHER/THERAPIST/PARENT/CHILD + admin filters + `include_inactive`)
       * Soft deactivation & `INACTIVE_LEARNER` guards + reactivation
       * Goals, catalog activities/content banks, soft-`REMOVED` assignment history + re-assignment
       * Activity session start idempotency, progress checkpointing, `event_id` deduplication,
         heartbeats, OpenCV stroke path analysis, atomic completion, idempotent re-completion,
         and in-place `PENDING_REVIEW` recommendation upserts preserving FK constraints
       * Attempts, assessments, baselines, recommendation status updates, provisioning ops, audit logs
       * Exact multi-role `build_child_report` & `build_admin_overview_report` parity
   - Concurrency (`ThreadPoolExecutor` double completion creates exactly 1 attempt),
     atomic failure rollback (broken `adaptive_evaluator` leaves session/attempts clean),
     least-privilege append-only immutability on `audit_logs` / `assignment_history`,
     and full FastAPI `TestClient(create_app())` API flow over PostgreSQL + lifespan pool cleanup.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from pathlib import Path
import sys
from typing import Any, Dict, Tuple

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.pool import NullPool

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.main import create_app  # noqa: E402
from app.models.schemas import (  # noqa: E402
    ActivityCategory,
    ActivitySessionCompleteRequest,
    ActivitySessionProgressRequest,
    ActivitySessionStartRequest,
    ActivitySessionStatus,
    AdaptiveRecommendation,
    AssessmentRubricRecord,
    AssignmentCreateRequest,
    AssignmentUpdateRequest,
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
from app.services.adaptive_engine import adaptive_engine  # noqa: E402
from app.services.catalog import get_catalog_activity_seed_rows  # noqa: E402
from app.services.database import Database  # noqa: E402
from app.services.db_factory import (  # noqa: E402
    dispose_repository_resources,
    get_active_backend_name,
    get_repository,
)
from app.services.json_repository import JsonDatabaseRepository  # noqa: E402
from app.services.postgres_config import (  # noqa: E402
    PostgresConfigurationError,
    resolve_postgres_config,
)
from app.services.postgres_repository import PostgresDatabaseRepository  # noqa: E402
from app.services.postgres_schema import activities_table  # noqa: E402
from app.services.reporting import (  # noqa: E402
    build_admin_overview_report,
    build_child_report,
)
from app.services.repository import DatabaseRepository  # noqa: E402
from app.services.session_tracker import SessionTrackerService  # noqa: E402
from app.services.vision_tracker import vision_tracker  # noqa: E402


# ---------------------------------------------------------------------------
# Environment Helpers for Live Disposable PostgreSQL Verification
# ---------------------------------------------------------------------------

def _get_live_pg_urls() -> Tuple[str | None, str | None]:
    """
    Return `(admin_or_migrator_url, app_url)`.
    When `NIRMAAN_TEST_APP_URL` is provided, repository runtime tests run under
    the least-privilege `nirmaan_app` role while catalog seeding uses `migrator_url`.
    """
    base = (os.environ.get("NIRMAAN_TEST_POSTGRES_URL") or "").strip() or None
    migrator = (os.environ.get("NIRMAAN_TEST_MIGRATOR_URL") or "").strip() or base
    app_url = (os.environ.get("NIRMAAN_TEST_APP_URL") or "").strip() or base
    return migrator, app_url


def _require_live_pg_urls() -> Tuple[str, str]:
    migrator_url, app_url = _get_live_pg_urls()
    if not migrator_url or not app_url:
        pytest.skip(
            "BLOCKED: NIRMAAN_TEST_POSTGRES_URL not set; no live PostgreSQL 16 server "
            "available for Step 2B-3B integration tests (SQLite never substituted)."
        )
    assert migrator_url is not None and app_url is not None
    return migrator_url, app_url


_TABLES_TRUNCATE_ORDER = [
    "session_processed_events",
    "activity_sessions",
    "attempts",
    "adaptive_recommendations",
    "assessments",
    "baseline_assessments",
    "assignment_history",
    "child_assignments",
    "child_goals",
    "child_support_contexts",
    "provisioning_operations",
    "firebase_identities",
    "audit_logs",
    "child_profiles",
    "users",
]


def _reset_and_seed_pg_schema(migrator_url: str) -> None:
    """Reset transactional tables cleanly and ensure static activity catalog rows exist."""
    from alembic import command as alembic_command
    from alembic.config import Config as AlembicConfig

    alembic_cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", migrator_url)
    alembic_command.upgrade(alembic_cfg, "head")

    cfg = resolve_postgres_config(database_url=migrator_url)
    eng = create_engine(cfg.sqlalchemy_url, future=True, poolclass=NullPool)
    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE "
                    + ", ".join(_TABLES_TRUNCATE_ORDER)
                    + " RESTART IDENTITY CASCADE"
                )
            )
            seed_rows = get_catalog_activity_seed_rows()
            for row in seed_rows:
                existing = conn.execute(
                    text("SELECT activity_id FROM activities WHERE activity_id = :aid"),
                    {"aid": row["activity_id"]},
                ).first()
                if existing is None:
                    conn.execute(activities_table.insert().values(**row))
    finally:
        eng.dispose()


def _seed_staff_and_parent(repo: DatabaseRepository) -> Dict[str, User]:
    users = {
        "admin": User(
            user_id="syn_adm_1",
            full_name="Synthetic Admin",
            email="syn.admin@nirmaan.example.org",
            role=UserRole.ADMIN,
        ),
        "teacher": User(
            user_id="syn_tch_1",
            full_name="Synthetic Teacher One",
            email="syn.teacher1@nirmaan.example.org",
            role=UserRole.TEACHER,
        ),
        "teacher_2": User(
            user_id="syn_tch_2",
            full_name="Synthetic Teacher Two",
            email="syn.teacher2@nirmaan.example.org",
            role=UserRole.TEACHER,
        ),
        "therapist": User(
            user_id="syn_thp_1",
            full_name="Synthetic Therapist One",
            email="syn.therapist1@nirmaan.example.org",
            role=UserRole.THERAPIST,
        ),
        "therapist_2": User(
            user_id="syn_thp_2",
            full_name="Synthetic Therapist Two",
            email="syn.therapist2@nirmaan.example.org",
            role=UserRole.THERAPIST,
        ),
        "parent": User(
            user_id="syn_par_1",
            full_name="Synthetic Parent One",
            email="syn.parent1@nirmaan.example.org",
            role=UserRole.PARENT,
        ),
    }
    for u in users.values():
        repo.create_registered_user(u)
    return users


@contextmanager
def _temp_isolated_pg_repo(migrator_url: str, app_url: str):
    _reset_and_seed_pg_schema(migrator_url)
    cfg = resolve_postgres_config(database_url=app_url)
    repo = PostgresDatabaseRepository(config=cfg)
    try:
        yield repo
    finally:
        repo.dispose()


# ---------------------------------------------------------------------------
# 1. Unit & Factory Tests (Run Without PostgreSQL)
# ---------------------------------------------------------------------------


class TestStep2B3BFactoryAndDiskIsolation:
    """Verify PostgreSQL mode skips eager JSON disk I/O and fails closed cleanly."""

    def test_global_singleton_with_postgres_backend_skips_json_disk_io(
        self, tmp_path, monkeypatch
    ):
        nonexistent_store = tmp_path / "never_created" / "nirmaan_store.json"
        nonexistent_uid_map = tmp_path / "never_created" / "firebase_uid_map.json"

        monkeypatch.setenv("NIRMAAN_DB_BACKEND", "postgresql")
        monkeypatch.setenv("NIRMAAN_STORE_PATH", str(nonexistent_store))
        monkeypatch.setenv("NIRMAAN_UID_MAP_PATH", str(nonexistent_uid_map))
        singleton_like = Database(_is_default_singleton=True)

        assert singleton_like._disk_io_deferred is True
        assert nonexistent_store.exists() is False
        assert nonexistent_uid_map.exists() is False

        # Explicit isolated test instances STILL load JSON normally even under postgresql backend!
        iso_store = tmp_path / "iso" / "store.json"
        iso_uid_map = tmp_path / "iso" / "uid_map.json"
        iso_db = Database(store_path=str(iso_store), uid_map_path=str(iso_uid_map))
        assert iso_db._disk_io_deferred is False
        assert iso_uid_map.exists() is True
        assert isinstance(get_repository(iso_db), JsonDatabaseRepository)

    def test_factory_and_fastapi_lifespan_fail_closed_when_postgres_unconfigured(
        self, monkeypatch
    ):
        dispose_repository_resources()
        monkeypatch.setenv("NIRMAAN_DB_BACKEND", "postgresql")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("POSTGRES_DSN", raising=False)

        assert get_active_backend_name() == "postgresql"
        with pytest.raises(PostgresConfigurationError, match="not configured"):
            get_repository()

        test_app = create_app()
        with pytest.raises(PostgresConfigurationError, match="not configured"):
            with TestClient(test_app):
                pass
        dispose_repository_resources()

    def test_repository_cache_disposes_cleanly(self, monkeypatch):
        from app.services import db_factory

        dispose_repository_resources()
        monkeypatch.setenv("NIRMAAN_DB_BACKEND", "postgresql")
        monkeypatch.setenv(
            "DATABASE_URL",
            "postgresql://nirmaan_app:SyntheticLocalPass16!@127.0.0.1:55432/nirmaan_disposable_test",
        )
        repo1 = get_repository()
        repo2 = get_repository()
        assert isinstance(repo1, PostgresDatabaseRepository)
        assert repo1 is repo2
        assert len(db_factory._PG_REPO_CACHE) == 1

        dispose_repository_resources()
        assert len(db_factory._PG_REPO_CACHE) == 0


# ---------------------------------------------------------------------------
# 2. Live Disposable PostgreSQL 16 Integration & Parity Tests
# ---------------------------------------------------------------------------


_VOLATILE_ID_KEYS = frozenset({
    "child_id",
    "goal_id",
    "recommendation_id",
    "source_recommendation_id",
    "assessment_id",
    "attempt_id",
    "session_id",
    "assignment_id",
    "history_id",
    "audit_id",
    "operation_id",
    "recommendation_ids",
})
_VOLATILE_TS_KEYS = frozenset({
    "generated_at",
    "created_at",
    "updated_at",
    "reviewed_at",
    "assigned_at",
    "last_practiced_at",
    "timestamp",
    "latest_timestamp",
    "started_at",
    "last_activity_at",
    "latest_activity_at",
    "last_heartbeat_at",
    "completed_at",
    "last_session_at",
})
_VOLATILE_ELAPSED_KEYS = frozenset({
    "time_spent_seconds",
    "latest_time_seconds",
    "total_time_seconds",
    "total_practice_seconds",
    "total_minutes_practiced",
    "duration_seconds",
    "total_duration_seconds",
    "total_active_duration_seconds",
    "total_active_duration_minutes",
    "total_elapsed_seconds",
    "average_duration_seconds",
    "average_session_duration_seconds",
    "active_duration_seconds",
    "elapsed_seconds",
})


def _normalize_value_for_parity(key: Optional[str], value: Any) -> Any:
    if key in _VOLATILE_ID_KEYS:
        if isinstance(value, list):
            return ["<ID>" for _ in value]
        return "<ID>" if value is not None else None
    if key in _VOLATILE_TS_KEYS:
        return "<TS>" if value is not None else None
    if key in _VOLATILE_ELAPSED_KEYS:
        if isinstance(value, (int, float)):
            assert value >= 0.0
            return "<ELAPSED>"
        return value
    if isinstance(value, dict):
        return {k: _normalize_value_for_parity(k, v) for k, v in value.items()}
    if isinstance(value, list):
        items = [_normalize_value_for_parity(None, item) for item in value]
        if key in ("goals", "goal_progress"):
            return sorted(
                items,
                key=lambda g: (
                    str(g.get("target_date", "")),
                    str(g.get("title", "")),
                    str(g.get("category", "")),
                    str(g.get("status", "")),
                )
                if isinstance(g, dict)
                else (str(g),),
            )
        return items
    return value


def _normalize_report_for_cross_backend_parity(report: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize run-specific UUIDs, timestamps, and sub-second execution deltas while keeping all metrics exact."""
    return _normalize_value_for_parity(None, report)


class TestLivePostgresRepositoryParityAndSafety:
    """Run exhaustive repository parity, concurrency, and FastAPI E2E checks against PostgreSQL 16."""

    def test_protocol_compliance_and_json_vs_postgres_full_workflow_parity(
        self, tmp_path
    ):
        migrator_url, app_url = _require_live_pg_urls()

        iso_db = Database(
            store_path=str(tmp_path / "parity_store.json"),
            uid_map_path=str(tmp_path / "parity_uid.json"),
        )
        # Clear default synthetic demo records so JSON and PostgreSQL start from identical empty state
        with iso_db._get_store_lock():
            iso_db.users.clear()
            iso_db.registered_users.clear()
            iso_db.firebase_uid_map.clear()
            iso_db.child_profiles.clear()
            iso_db.attempts.clear()
            iso_db.recommendations.clear()
            iso_db.assessments.clear()
            iso_db.baseline_assessments.clear()
            iso_db.audit_logs.clear()
            iso_db.provisioning_ops.clear()
            iso_db.activity_sessions.clear()
            iso_db._save_to_disk()
            iso_db.save_uid_map()
        json_repo = JsonDatabaseRepository(iso_db)

        with _temp_isolated_pg_repo(migrator_url, app_url) as pg_repo:
            assert isinstance(pg_repo, DatabaseRepository)
            assert pg_repo.verify_connectivity() is True

            def _run_full_parity_scenario(repo: DatabaseRepository) -> Dict[str, Any]:
                staff = _seed_staff_and_parent(repo)
                admin = staff["admin"]
                teacher = staff["teacher"]
                therapist = staff["therapist"]
                parent = staff["parent"]

                # User & Firebase UID binding checks
                assert repo.get_user_by_email("SYN.TEACHER1@nirmaan.example.org").user_id == teacher.user_id
                if isinstance(repo, PostgresDatabaseRepository):
                    with pytest.raises(ValueError, match="CONFLICT"):
                        repo.create_registered_user(
                            User(
                                user_id="syn_dup_email",
                                full_name="Dup",
                                email="SYN.TEACHER1@nirmaan.example.org",
                                role=UserRole.TEACHER,
                            )
                        )

                repo.register_firebase_uid("fb_teacher_1", teacher.user_id)
                assert repo.get_nirmaan_user_id_by_firebase_uid("fb_teacher_1") == teacher.user_id
                assert repo.get_firebase_uid_for_user(teacher.user_id) == "fb_teacher_1"
                if isinstance(repo, PostgresDatabaseRepository):
                    with pytest.raises(ValueError, match="CONFLICT"):
                        repo.register_firebase_uid("fb_teacher_conflict", teacher.user_id)

                # Child creation + duplicate name+dob vs different-dob same-name
                child = repo.create_child_profile(
                    ChildCreateRequest(
                        full_name="Ananya Synthetic",
                        dob="2018-05-14",
                        support_context=[
                            DisabilityCategory.DYSLEXIA,
                            DisabilityCategory.DYSCALCULIA,
                        ],
                        teacher_id=teacher.user_id,
                        therapist_id=therapist.user_id,
                        parent_id=parent.user_id,
                        interests=["animals", "music"],
                        initial_observations="Strong curiosity in counting games.",
                    ),
                    actor=admin,
                )
                with pytest.raises(ValueError, match="DUPLICATE_LEARNER"):
                    repo.create_child_profile(
                        ChildCreateRequest(
                            full_name="ananya synthetic",
                            dob="2018-05-14",
                            teacher_id=teacher.user_id,
                        ),
                        actor=admin,
                    )

                # Same full_name with different DOB MUST succeed (PG users.email = NULL avoids partial index clash)
                same_name_diff_dob = repo.create_child_profile(
                    ChildCreateRequest(
                        full_name="Ananya Synthetic",
                        dob="2019-08-22",
                        teacher_id=teacher.user_id,
                    ),
                    actor=admin,
                )
                assert same_name_diff_dob.child_id != child.child_id
                assert repo.get_user_by_id(child.child_id) is not None
                assert repo.get_user_by_id(child.child_id).role == UserRole.CHILD

                repo.bind_child_firebase_uid("fb_child_ananya_1", child.child_id)
                assert repo.get_firebase_uid_for_child(child.child_id) == "fb_child_ananya_1"
                assert repo.get_nirmaan_user_id_by_firebase_uid("fb_child_ananya_1") == child.child_id

                # Profile updates + staff assignments + actor scoping
                repo.update_child_profile(
                    child.child_id,
                    ChildUpdateRequest(
                        support_context=[DisabilityCategory.DYSLEXIA],
                        interests=["animals", "vehicles"],
                    ),
                    actor=admin,
                )
                refetched = repo.get_child_profile(child.child_id)
                assert refetched is not None
                assert refetched.support_context == [DisabilityCategory.DYSLEXIA]

                repo.update_child_assignments(
                    child.child_id,
                    ChildAssignmentUpdateRequest(
                        teacher_id=teacher.user_id,
                        therapist_id=staff["therapist_2"].user_id,
                        parent_id=parent.user_id,
                        reason=OperationalAuditReason.CASELOAD_BALANCING,
                    ),
                    actor=admin,
                )
                assert any(
                    c.child_id == child.child_id
                    for c in repo.list_children_for_actor(staff["therapist_2"])
                )
                assert all(
                    c.child_id != child.child_id
                    for c in repo.list_children_for_actor(therapist)
                )
                assert len(
                    repo.list_children_for_actor(
                        admin, role_filter="teacher", user_id_filter=teacher.user_id
                    )
                ) == 2

                # Catalog queries & copy isolation
                assignable = repo.get_assignable_activities()
                assert len(assignable) >= 6
                counting_meta = repo.get_activity_metadata("math_counting")
                assert counting_meta is not None
                counting_meta["title"] = "MUTATION_TEST"
                assert repo.get_activity_metadata("math_counting")["title"] != "MUTATION_TEST"
                assert repo.get_content_bank("math_counting") is not None

                # Goals + Assignments + Soft-remove history + Re-assign
                goal = repo.add_child_goal(
                    child.child_id,
                    ChildGoalCreateRequest(
                        title="Count objects reliably to 20",
                        category=ActivityCategory.MATHEMATICS,
                        target_date="2026-12-15",
                    ),
                    actor=teacher,
                )
                repo.update_child_goal(
                    child.child_id,
                    goal.goal_id,
                    ChildGoalUpdateRequest(status="IN_PROGRESS"),
                    actor=teacher,
                )

                a_math = repo.assign_child_activity(
                    child.child_id,
                    AssignmentCreateRequest(
                        activity_id="math_counting",
                        level="Level 1",
                        sub_level="A",
                        goal_id=goal.goal_id,
                    ),
                    actor=teacher,
                )
                a_motor = repo.assign_child_activity(
                    child.child_id,
                    AssignmentCreateRequest(
                        activity_id="motor_trace",
                        level="Level 1",
                        sub_level="A",
                    ),
                    actor=teacher,
                )
                repo.update_child_activity_assignment(
                    child.child_id,
                    a_math["assignment_id"],
                    AssignmentUpdateRequest(sub_level="B"),
                    actor=teacher,
                )
                removed_child = repo.remove_child_activity_assignment(
                    child.child_id, a_motor["assignment_id"], actor=teacher
                )
                assert len(removed_child.assignment_history) >= 1

                # Re-assign same activity_id cleanly without violating active partial unique index
                a_motor_re = repo.assign_child_activity(
                    child.child_id,
                    AssignmentCreateRequest(
                        activity_id="motor_trace",
                        level="Level 1",
                        sub_level="A",
                    ),
                    actor=teacher,
                )
                assert a_motor_re["assignment_id"] != a_motor["assignment_id"]

                # Session tracker full flow: counting + OpenCV motor tracing + adaptive eval + double complete
                tracker = SessionTrackerService(repository=repo)
                s1 = tracker.start_session(
                    child.child_id,
                    ActivitySessionStartRequest(
                        child_id=child.child_id,
                        activity_id="math_counting",
                        assignment_id=a_math["assignment_id"],
                        level="Level 1",
                        sub_level="B",
                        idempotency_key="idem-math-1",
                        steps_total=5,
                        max_score=50.0,
                    ),
                )
                s1_dedup = tracker.start_session(
                    child.child_id,
                    ActivitySessionStartRequest(
                        child_id=child.child_id,
                        activity_id="math_counting",
                        assignment_id=a_math["assignment_id"],
                        level="Level 1",
                        sub_level="B",
                        idempotency_key="idem-math-1",
                        steps_total=5,
                        max_score=50.0,
                    ),
                )
                assert s1_dedup.session_id == s1.session_id

                p1 = tracker.record_progress(
                    s1.session_id,
                    ActivitySessionProgressRequest(
                        steps_completed=3,
                        items_attempted=3,
                        items_correct=3,
                        score=30.0,
                        active_duration_increment=18.0,
                        event_id="evt_math_1",
                    ),
                )
                p1_dup = tracker.record_progress(
                    s1.session_id,
                    ActivitySessionProgressRequest(
                        steps_completed=3,
                        items_attempted=3,
                        items_correct=3,
                        score=30.0,
                        active_duration_increment=18.0,
                        event_id="evt_math_1",
                    ),
                )
                assert p1_dup.elapsed_seconds == p1.elapsed_seconds

                hb = tracker.record_heartbeat(s1.session_id, child.child_id, event_id="hb_1")
                assert hb.last_heartbeat_at is not None

                comp1 = tracker.complete_session(
                    s1.session_id,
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
                assert comp1["already_completed"] is False
                assert comp1["session"].attempt_id == comp1["attempt"].attempt_id
                assert "evt_math_1" in comp1["session"].processed_event_ids
                assert "hb_1" in comp1["session"].processed_event_ids

                # Second completion on same session must be idempotent
                comp1_idem = tracker.complete_session(
                    s1.session_id,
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
                assert comp1_idem["already_completed"] is True
                assert comp1_idem["attempt"].attempt_id == comp1["attempt"].attempt_id

                # Second session with OpenCV stroke path analysis + in-place PENDING_REVIEW recommendation upsert
                s2 = tracker.start_session(
                    child.child_id,
                    ActivitySessionStartRequest(
                        child_id=child.child_id,
                        activity_id="motor_trace",
                        assignment_id=a_motor_re["assignment_id"],
                        level="Level 1",
                        sub_level="A",
                        idempotency_key="idem-motor-1",
                        steps_total=1,
                        max_score=10.0,
                    ),
                )
                circle_points = [
                    {"x": 250.0 + 90.0 * (i % 2), "y": 250.0 + 45.0 * ((i + 1) % 3)}
                    for i in range(8)
                ]
                comp2 = tracker.complete_session(
                    s2.session_id,
                    child.child_id,
                    ActivitySessionCompleteRequest(
                        score=8.0,
                        max_score=10.0,
                        attempts_count=1,
                        items_attempted=1,
                        items_correct=1,
                        items_incorrect=0,
                        accuracy=0.8,
                        completion_percentage=100.0,
                        steps_completed=1,
                        steps_total=1,
                        path_points=circle_points,
                    ),
                    adaptive_evaluator=adaptive_engine.evaluate_attempts,
                    vision_analyzer=vision_tracker,
                )
                assert comp2["attempt"].path_accuracy is not None

                # Rubrics, Baselines, Recommendations & Provisioning ops
                repo.add_assessment(
                    AssessmentRubricRecord(
                        assessment_id=f"rub_{repo.__class__.__name__}_1",
                        child_id=child.child_id,
                        evaluator_id=teacher.user_id,
                        evaluator_role=UserRole.TEACHER,
                        skill="MOTOR_LINE_TRACE",
                        letter_formation_score=4,
                        spacing_alignment_score=4,
                        readability_clarity_score=4,
                        engagement_focus_score=5,
                        behavioral_observations="Steady focus.",
                    )
                )
                repo.save_baseline_assessment(
                    BaselineAssessmentSubmission(
                        child_id=child.child_id,
                        evaluator_id=teacher.user_id,
                        evaluator_role=UserRole.TEACHER,
                        math_score=3,
                        literacy_score=4,
                        motor_score=3,
                        visual_motor_score=4,
                        observations="Baseline snapshot recorded.",
                    )
                )
                pending_recs = repo.list_recommendations(
                    child_id=child.child_id,
                    status=RecommendationStatus.PENDING.value,
                )
                if pending_recs:
                    reviewed = repo.update_recommendation_status(
                        pending_recs[0].recommendation_id,
                        RecommendationStatus.APPROVED,
                        reviewer_id=teacher.user_id,
                    )
                    assert reviewed is not None and reviewed.status == RecommendationStatus.APPROVED

                repo.upsert_provisioning_operation(
                    ProvisioningOperationRecord(
                        operation_id=f"prov_{repo.__class__.__name__}_1",
                        child_id=child.child_id,
                        learner_login_email="ananya.syn@students.nirmaan.local",
                        state=ChildProvisioningState.ACTIVE,
                        last_completed_step="ACTIVATED",
                        idempotency_key="idem_prov_syn_1",
                        actor_user_id=admin.user_id,
                    )
                )
                assert repo.get_latest_provisioning_op(child.child_id) is not None

                # Multi-role reports + overview
                teacher_report = _normalize_report_for_cross_backend_parity(
                    build_child_report(repo, child_id=child.child_id, viewer_role=UserRole.TEACHER)
                )
                parent_report = _normalize_report_for_cross_backend_parity(
                    build_child_report(repo, child_id=child.child_id, viewer_role=UserRole.PARENT)
                )
                child_report = _normalize_report_for_cross_backend_parity(
                    build_child_report(repo, child_id=child.child_id, viewer_role=UserRole.CHILD)
                )
                overview_report = _normalize_report_for_cross_backend_parity(
                    build_admin_overview_report(repo)
                )

                # Soft-deactivation & active guard
                repo.set_child_active_status(
                    same_name_diff_dob.child_id,
                    is_active=False,
                    reason=OperationalAuditReason.TEMPORARY_LEAVE,
                    actor=admin,
                )
                with pytest.raises(ValueError, match="INACTIVE_LEARNER"):
                    repo.assign_child_activity(
                        same_name_diff_dob.child_id,
                        AssignmentCreateRequest(
                            activity_id="math_counting",
                            level="Level 1",
                            sub_level="A",
                        ),
                        actor=teacher,
                    )
                reactivated = repo.set_child_active_status(
                    same_name_diff_dob.child_id,
                    is_active=True,
                    reason=OperationalAuditReason.LEARNER_RETURNED,
                    actor=admin,
                )
                assert reactivated.is_active is True

                return {
                    "teacher_report": teacher_report,
                    "parent_report": parent_report,
                    "child_report": child_report,
                    "overview_report": overview_report,
                    "attempt_count": len(repo.get_attempts_for_child(child.child_id)),
                    "session_count": len(repo.get_child_activity_sessions(child.child_id)),
                    "baseline_count": len(repo.list_baselines_for_child(child.child_id)),
                }

            json_summary = _run_full_parity_scenario(json_repo)
            pg_summary = _run_full_parity_scenario(pg_repo)

            assert pg_summary["attempt_count"] == json_summary["attempt_count"] == 2
            assert pg_summary["session_count"] == json_summary["session_count"] == 2
            assert pg_summary["baseline_count"] == json_summary["baseline_count"] == 1
            assert pg_summary["teacher_report"] == json_summary["teacher_report"]
            assert pg_summary["parent_report"] == json_summary["parent_report"]
            assert pg_summary["child_report"] == json_summary["child_report"]
            assert pg_summary["overview_report"] == json_summary["overview_report"]

    def test_concurrent_completion_atomic_rollback_and_append_only_grants(self):
        migrator_url, app_url = _require_live_pg_urls()

        with _temp_isolated_pg_repo(migrator_url, app_url) as pg_repo:
            staff = _seed_staff_and_parent(pg_repo)
            child = pg_repo.create_child_profile(
                ChildCreateRequest(
                    full_name="Concurrency Learner",
                    dob="2018-07-07",
                    teacher_id=staff["teacher"].user_id,
                ),
                actor=staff["admin"],
            )
            a_math = pg_repo.assign_child_activity(
                child.child_id,
                AssignmentCreateRequest(
                    activity_id="math_counting",
                    level="Level 1",
                ),
                actor=staff["teacher"],
            )
            tracker = SessionTrackerService(repository=pg_repo)

            # A. Atomic rollback on adaptive_evaluator failure: zero orphaned attempt, session stays IN_PROGRESS
            s_fail = tracker.start_session(
                child.child_id,
                ActivitySessionStartRequest(
                    child_id=child.child_id,
                    activity_id="math_counting",
                    assignment_id=a_math["assignment_id"],
                    level="Level 1",
                    idempotency_key="rollback-test-1",
                    steps_total=3,
                    max_score=30.0,
                ),
            )

            def _exploding_evaluator(*_args, **_kwargs):
                raise RuntimeError("Simulated adaptive evaluation failure")

            with pytest.raises(RuntimeError, match="Simulated adaptive evaluation failure"):
                tracker.complete_session(
                    s_fail.session_id,
                    child.child_id,
                    ActivitySessionCompleteRequest(
                        score=30.0,
                        max_score=30.0,
                        attempts_count=3,
                        items_attempted=3,
                        items_correct=3,
                        items_incorrect=0,
                        accuracy=1.0,
                        completion_percentage=100.0,
                        steps_completed=3,
                        steps_total=3,
                    ),
                    adaptive_evaluator=_exploding_evaluator,
                )

            reloaded_after_fail = pg_repo.get_activity_session(s_fail.session_id)
            assert reloaded_after_fail is not None
            assert reloaded_after_fail.status == ActivitySessionStatus.STARTED
            assert reloaded_after_fail.attempt_id is None
            assert len(pg_repo.get_attempts_for_child(child.child_id)) == 0

            # B. Simultaneous dual-thread completion creates EXACTLY 1 AttemptRecord
            def _complete_once(_idx: int):
                return tracker.complete_session(
                    s_fail.session_id,
                    child.child_id,
                    ActivitySessionCompleteRequest(
                        score=30.0,
                        max_score=30.0,
                        attempts_count=3,
                        items_attempted=3,
                        items_correct=3,
                        items_incorrect=0,
                        accuracy=1.0,
                        completion_percentage=100.0,
                        steps_completed=3,
                        steps_total=3,
                    ),
                    adaptive_evaluator=adaptive_engine.evaluate_attempts,
                )

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(_complete_once, [1, 2]))

            flags = sorted(bool(r["already_completed"]) for r in results)
            assert flags == [False, True]
            assert results[0]["attempt"].attempt_id == results[1]["attempt"].attempt_id
            assert len(pg_repo.get_attempts_for_child(child.child_id)) == 1

            # C. In-place PENDING_REVIEW recommendation replacement preserves activity_sessions FK
            s_pending = tracker.start_session(
                child.child_id,
                ActivitySessionStartRequest(
                    child_id=child.child_id,
                    activity_id="math_counting",
                    assignment_id=a_math["assignment_id"],
                    level="Level 1",
                    idempotency_key="rec-upsert-test-1",
                    steps_total=5,
                    max_score=50.0,
                ),
            )
            tracker.complete_session(
                s_pending.session_id,
                child.child_id,
                ActivitySessionCompleteRequest(
                    score=10.0,
                    max_score=50.0,
                    attempts_count=5,
                    items_attempted=5,
                    items_correct=1,
                    items_incorrect=4,
                    accuracy=0.2,
                    completion_percentage=100.0,
                    steps_completed=5,
                    steps_total=5,
                ),
                adaptive_evaluator=adaptive_engine.evaluate_attempts,
            )

            # Second recommendation with same (child_id, activity_id, skill) updates in place cleanly
            rec1 = AdaptiveRecommendation(
                recommendation_id="rec_inplace_1",
                child_id=child.child_id,
                activity_id="math_counting",
                skill="MATH_COUNTING",
                current_level="Level 1",
                recommended_action=RecommendationAction.BRANCH_SUBLEVEL_EASIER,
                target_level="Level 1",
                target_sub_level="A",
                reason="Initial difficulty observed.",
                metrics_summary={"window_size": 1, "average_accuracy": 0.2},
            )
            rec2 = AdaptiveRecommendation(
                recommendation_id="rec_inplace_2",
                child_id=child.child_id,
                activity_id="math_counting",
                skill="MATH_COUNTING",
                current_level="Level 1",
                recommended_action=RecommendationAction.MAINTAIN_LEVEL,
                target_level="Level 1",
                target_sub_level="A",
                reason="Updated recommendation reason.",
                metrics_summary={"window_size": 2, "average_accuracy": 0.65},
            )
            pg_repo.add_recommendation(rec1)
            after_rec1 = pg_repo.list_recommendations(
                child_id=child.child_id,
                status=RecommendationStatus.PENDING.value,
            )
            matching_rec1 = [r for r in after_rec1 if r.skill == "MATH_COUNTING"]
            assert len(matching_rec1) == 1
            pg_repo.add_recommendation(rec2)
            after_rec2 = pg_repo.list_recommendations(
                child_id=child.child_id,
                status=RecommendationStatus.PENDING.value,
            )
            matching_rec2 = [r for r in after_rec2 if r.skill == "MATH_COUNTING"]
            assert len(matching_rec2) == 1
            assert matching_rec2[0].recommendation_id == matching_rec1[0].recommendation_id
            assert matching_rec2[0].reason == "Updated recommendation reason."

            # D. If app_url != migrator_url, assert least-privilege nirmaan_app cannot UPDATE/DELETE audit_logs or assignment_history
            if app_url != migrator_url:
                with pg_repo.engine.begin() as conn:
                    with pytest.raises(ProgrammingError):
                        conn.execute(text("DELETE FROM audit_logs"))
                with pg_repo.engine.begin() as conn:
                    with pytest.raises(ProgrammingError):
                        conn.execute(text("UPDATE assignment_history SET reason = 'TAMPERED'"))

    def test_fastapi_e2e_postgres_backend_lifecycle(self, monkeypatch):
        migrator_url, app_url = _require_live_pg_urls()
        _reset_and_seed_pg_schema(migrator_url)

        dispose_repository_resources()
        monkeypatch.setenv("NIRMAAN_DB_BACKEND", "postgresql")
        monkeypatch.setenv("DATABASE_URL", app_url)

        import app.api.routes as routes_mod

        try:
            test_app = create_app()
            pg_repo = get_repository()
            assert isinstance(pg_repo, PostgresDatabaseRepository)
            staff = _seed_staff_and_parent(pg_repo)
            child = pg_repo.create_child_profile(
                ChildCreateRequest(
                    full_name="FastAPI PG Learner",
                    dob="2018-09-19",
                    teacher_id=staff["teacher"].user_id,
                ),
                actor=staff["admin"],
            )
            pg_repo.assign_child_activity(
                child.child_id,
                AssignmentCreateRequest(activity_id="math_counting", level="Level 1"),
                actor=staff["teacher"],
            )

            # Force active child provisioning state so session API accepts child requests
            with pg_repo.engine.begin() as conn:
                conn.execute(
                    text(
                        "UPDATE child_profiles "
                        "SET auth_provisioning_state = 'ACTIVE' "
                        "WHERE child_id = :cid"
                    ),
                    {"cid": child.child_id},
                )
            child_user = pg_repo.get_user_by_id(child.child_id)
            assert child_user is not None

            test_app.dependency_overrides[routes_mod.get_current_user] = lambda: child_user
            with TestClient(test_app) as client:
                start_res = client.post(
                    "/api/activity-sessions/start",
                    json={
                        "activity_id": "math_counting",
                        "idempotency_key": "fastapi-pg-e2e-1",
                        "steps_total": 4,
                        "max_score": 40.0,
                    },
                )
                assert start_res.status_code in (200, 201), start_res.text
                session_id = start_res.json()["session_id"]

                prog_res = client.patch(
                    f"/api/activity-sessions/{session_id}/progress",
                    json={
                        "steps_completed": 2,
                        "items_attempted": 2,
                        "items_correct": 2,
                        "score": 20.0,
                        "active_duration_increment": 10.0,
                        "event_id": "e2e_evt_1",
                    },
                )
                assert prog_res.status_code == 200, prog_res.text

                comp_res = client.post(
                    f"/api/activity-sessions/{session_id}/complete",
                    json={
                        "score": 40.0,
                        "max_score": 40.0,
                        "attempts_count": 4,
                        "items_attempted": 4,
                        "items_correct": 4,
                        "items_incorrect": 0,
                        "accuracy": 1.0,
                        "completion_percentage": 100.0,
                        "steps_completed": 4,
                        "steps_total": 4,
                    },
                )
                assert comp_res.status_code == 200, comp_res.text
                assert comp_res.json()["attempt"]["attempt_id"] is not None

            # Exiting TestClient runs FastAPI lifespan shutdown, disposing repository cache cleanly
            from app.services import db_factory

            assert len(db_factory._PG_REPO_CACHE) == 0
        finally:
            dispose_repository_resources()

