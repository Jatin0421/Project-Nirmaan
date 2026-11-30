"""
Phase 4.5 — JSON Database Concurrency, Locking & Persistence Hardening Tests.

Deterministic multi-threaded tests verifying:
1. Canonical-path reentrant locking across concurrent session progress, heartbeat,
   session completion, attempt submission, learner/assignment, and UID map operations.
2. Unique same-directory temp files (`tempfile.NamedTemporaryFile`), fsync, `os.replace`,
   and zero leftover `.tmp` files under concurrent or failing disk writes.
3. Fresh `Database` reload integrity after concurrent mixed writes.
4. Stale second-instance detection (`ConcurrentDatabaseWriteError`) preventing silent overwrites.
5. Atomic rollback on simulated disk failure across every major mutation method.
6. Live repository JSON path protection remains enforced even with unique temp filenames.
"""

import copy
import glob
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

import app.services.database as db_mod  # noqa: E402
from app.models.schemas import (  # noqa: E402
    ActivitySessionCompleteRequest,
    ActivitySessionProgressRequest,
    ActivitySessionRecord,
    ActivitySessionStartRequest,
    ActivitySessionStatus,
    AdaptiveRecommendation,
    AssessmentRubricRecord,
    AssignmentCreateRequest,
    AttemptRecord,
    BaselineAssessmentSubmission,
    ChildCreateRequest,
    RecommendationAction,
    User,
    UserRole,
)
from app.services.adaptive_engine import AdaptiveEngine  # noqa: E402
from app.services.database import (  # noqa: E402
    ConcurrentDatabaseWriteError,
    Database,
    LiveDatabaseWriteBlockedError,
)
from app.services.session_tracker import SessionTrackerService  # noqa: E402


def _make_isolated_db(tmp_path: Path, name: str = "concurrency") -> tuple[Database, str, str]:
    store_path = str(tmp_path / f"{name}_store.json")
    uid_path = str(tmp_path / f"{name}_uid_map.json")
    iso_db = Database(store_path=store_path, uid_map_path=uid_path)
    iso_db._save_to_disk()
    return iso_db, store_path, uid_path


def _seed_active_child(iso_db: Database, *, suffix: str = "1") -> tuple[Any, User]:
    admin = iso_db.users.get("admin_1") or User(
        user_id="admin_concurrency",
        full_name="Concurrency Admin",
        email="admin.concurrency@nirmaan.local",
        role=UserRole.ADMIN,
    )
    child = iso_db.create_child_profile(
        ChildCreateRequest(
            full_name=f"Concurrency Learner {suffix}",
            dob="2017-05-12",
            teacher_id="teacher_1",
            therapist_id="therapist_1",
            parent_id="parent_1",
        ),
        actor=admin,
    )
    return child, admin


def _create_started_session(
    iso_db: Database,
    child_id: str,
    *,
    session_id: str = "sess_conc_1",
    activity_id: str = "math_counting",
) -> ActivitySessionRecord:
    now = time.time()
    rec = ActivitySessionRecord(
        session_id=session_id,
        child_id=child_id,
        assignment_id=f"asgn_{activity_id}",
        activity_id=activity_id,
        level="Level 1",
        sub_level=None,
        status=ActivitySessionStatus.STARTED,
        started_at=now,
        last_activity_at=now,
        steps_total=10,
        steps_completed=0,
        created_at=now,
        updated_at=now,
    )
    return iso_db.create_activity_session(rec)


def test_concurrent_session_progress_distinct_events_preserved(tmp_path: Path):
    iso_db, store_path, uid_path = _make_isolated_db(tmp_path, "progress")
    child, _ = _seed_active_child(iso_db)
    sess = _create_started_session(iso_db, child.child_id, session_id="sess_prog_race")

    worker_count = 8
    barrier = threading.Barrier(worker_count, timeout=10)

    def _worker(idx: int) -> ActivitySessionRecord:
        barrier.wait()
        return iso_db.update_activity_session_progress(
            sess.session_id,
            ActivitySessionProgressRequest(
                event_id=f"evt_{idx}",
                active_duration_increment=1.0,
                activity_metrics={f"metric_{idx}": idx + 100},
                error_patterns=[f"err_{idx}"],
            ),
        )

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        results = list(pool.map(_worker, range(worker_count)))

    assert len(results) == worker_count
    final = iso_db.get_activity_session(sess.session_id)
    assert final is not None
    assert final.status == ActivitySessionStatus.IN_PROGRESS
    assert len(final.processed_event_ids) == worker_count
    assert set(final.processed_event_ids) == {f"evt_{i}" for i in range(worker_count)}
    for i in range(worker_count):
        assert final.activity_metrics[f"metric_{i}"] == i + 100
        assert f"err_{i}" in final.error_patterns
    assert final.duration_seconds == pytest.approx(float(worker_count), abs=0.01)

    reloaded = Database(store_path=store_path, uid_map_path=uid_path)
    persisted = reloaded.get_activity_session(sess.session_id)
    assert persisted is not None
    assert set(persisted.processed_event_ids) == set(final.processed_event_ids)
    assert persisted.activity_metrics == final.activity_metrics
    assert persisted.duration_seconds == final.duration_seconds


def test_concurrent_duplicate_event_id_deduplicated(tmp_path: Path):
    iso_db, store_path, uid_path = _make_isolated_db(tmp_path, "dup_event")
    child, _ = _seed_active_child(iso_db)
    sess = _create_started_session(iso_db, child.child_id, session_id="sess_dup_evt")

    worker_count = 6
    barrier = threading.Barrier(worker_count, timeout=10)

    def _worker(_idx: int) -> ActivitySessionRecord:
        barrier.wait()
        return iso_db.update_activity_session_progress(
            sess.session_id,
            ActivitySessionProgressRequest(
                event_id="evt_same_key",
                steps_completed=3,
                active_duration_increment=4.0,
            ),
        )

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        results = list(pool.map(_worker, range(worker_count)))

    assert len(results) == worker_count
    final = iso_db.get_activity_session(sess.session_id)
    assert final is not None
    assert final.processed_event_ids == ["evt_same_key"]
    assert final.duration_seconds == pytest.approx(4.0, abs=0.01)

    reloaded = Database(store_path=store_path, uid_map_path=uid_path)
    persisted = reloaded.get_activity_session(sess.session_id)
    assert persisted is not None
    assert persisted.processed_event_ids == ["evt_same_key"]


def test_concurrent_session_start_idempotency_key_returns_single_session(tmp_path: Path):
    iso_db, store_path, uid_path = _make_isolated_db(tmp_path, "idem_start")
    child, admin = _seed_active_child(iso_db)
    iso_db.assign_child_activity(
        child.child_id,
        AssignmentCreateRequest(activity_id="math_counting", level="Level 1"),
        actor=admin,
    )
    tracker = SessionTrackerService(iso_db)

    worker_count = 6
    barrier = threading.Barrier(worker_count, timeout=10)

    def _start(_idx: int) -> ActivitySessionRecord:
        barrier.wait()
        return tracker.start_session(
            child.child_id,
            ActivitySessionStartRequest(
                child_id=child.child_id,
                activity_id="math_counting",
                level="Level 1",
                steps_total=5,
                idempotency_key="start_idem_concurrent_001",
            ),
        )

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        results = list(pool.map(_start, range(worker_count)))

    session_ids = {r.session_id for r in results}
    assert len(session_ids) == 1
    assert len(iso_db.get_child_activity_sessions(child.child_id)) == 1

    reloaded = Database(store_path=store_path, uid_map_path=uid_path)
    assert len(reloaded.get_child_activity_sessions(child.child_id)) == 1


def test_concurrent_heartbeats_preserve_cumulative_duration_and_state(tmp_path: Path):
    iso_db, store_path, uid_path = _make_isolated_db(tmp_path, "heartbeat")
    child, _ = _seed_active_child(iso_db)
    sess = _create_started_session(iso_db, child.child_id, session_id="sess_hb_race")

    # Seed non-heartbeat progress metrics first
    iso_db.update_activity_session_progress(
        sess.session_id,
        ActivitySessionProgressRequest(
            event_id="evt_seed",
            steps_completed=4,
            steps_total=10,
            items_attempted=4,
            items_correct=3,
        ),
    )

    worker_count = 5
    barrier = threading.Barrier(worker_count, timeout=10)

    def _heartbeat(idx: int) -> ActivitySessionRecord:
        barrier.wait()
        return iso_db.update_activity_session_progress(
            sess.session_id,
            ActivitySessionProgressRequest(
                event_id=f"hb_{idx}",
                is_heartbeat=True,
                active_duration_increment=2.5,
            ),
        )

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        list(pool.map(_heartbeat, range(worker_count)))

    final = iso_db.get_activity_session(sess.session_id)
    assert final is not None
    assert final.steps_completed == 4
    assert final.items_correct == 3
    assert final.last_heartbeat_at is not None
    assert final.duration_seconds == pytest.approx(12.5, abs=0.01)

    reloaded = Database(store_path=store_path, uid_map_path=uid_path)
    persisted = reloaded.get_activity_session(sess.session_id)
    assert persisted is not None
    assert persisted.duration_seconds == pytest.approx(12.5, abs=0.01)
    assert persisted.steps_completed == 4


def test_concurrent_complete_activity_session_atomic_creates_single_attempt_and_rec(tmp_path: Path):
    iso_db, store_path, uid_path = _make_isolated_db(tmp_path, "complete_race")
    child, _ = _seed_active_child(iso_db)
    sess = _create_started_session(iso_db, child.child_id, session_id="sess_complete_race")

    worker_count = 6
    barrier = threading.Barrier(worker_count, timeout=10)
    eval_calls = 0
    eval_lock = threading.Lock()

    engine = AdaptiveEngine()

    def _counting_evaluator(**kwargs):
        nonlocal eval_calls
        with eval_lock:
            eval_calls += 1
        return engine.evaluate_attempts(**kwargs)

    def _complete(_idx: int) -> Dict[str, Any]:
        barrier.wait()
        return iso_db.complete_activity_session_atomic(
            session_id=sess.session_id,
            complete_req=ActivitySessionCompleteRequest(
                items_attempted=5,
                items_correct=4,
                items_incorrect=1,
                score=4,
                max_score=5,
                accuracy=0.8,
            ),
            skill="MATH_COUNTING",
            adaptive_evaluator=_counting_evaluator,
        )

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        results = list(pool.map(_complete, range(worker_count)))

    fresh_completions = [r for r in results if not r["already_completed"]]
    replays = [r for r in results if r["already_completed"]]
    assert len(fresh_completions) == 1
    assert len(replays) == worker_count - 1
    assert eval_calls == 1

    attempt_ids = {r["attempt"].attempt_id for r in results if r["attempt"] is not None}
    assert len(attempt_ids) == 1
    session_attempts = [a for a in iso_db.attempts if a.session_id == sess.session_id]
    assert len(session_attempts) == 1

    reloaded = Database(store_path=store_path, uid_map_path=uid_path)
    assert len([a for a in reloaded.attempts if a.session_id == sess.session_id]) == 1
    persisted_sess = reloaded.get_activity_session(sess.session_id)
    assert persisted_sess is not None
    assert persisted_sess.status == ActivitySessionStatus.COMPLETED
    assert persisted_sess.attempt_id == next(iter(attempt_ids))


def test_concurrent_mixed_mutations_and_attempts_zero_lost_updates(tmp_path: Path):
    iso_db, store_path, uid_path = _make_isolated_db(tmp_path, "mixed")
    child, admin = _seed_active_child(iso_db)
    sess = _create_started_session(iso_db, child.child_id, session_id="sess_mixed")
    base_attempt_count = len(iso_db.attempts)

    total_workers = 10
    barrier = threading.Barrier(total_workers, timeout=10)
    activities = ["math_counting", "math_money", "lit_phonics", "motor_trace"]

    def _mixed_worker(idx: int) -> None:
        barrier.wait()
        if idx < 4:
            iso_db.add_attempt(
                AttemptRecord(
                    attempt_id=f"att_conc_{idx}",
                    child_id=child.child_id,
                    activity_id="math_counting",
                    skill="MATH_COUNTING",
                    level="Level 1",
                    accuracy=0.85,
                    time_spent_seconds=12.0,
                    attempts_count=1,
                )
            )
        elif idx < 8:
            act_id = activities[idx - 4]
            iso_db.assign_child_activity(
                child.child_id,
                AssignmentCreateRequest(activity_id=act_id, level="Level 1"),
                actor=admin,
            )
        else:
            iso_db.update_activity_session_progress(
                sess.session_id,
                ActivitySessionProgressRequest(
                    event_id=f"mixed_evt_{idx}",
                    activity_metrics={f"k_{idx}": True},
                ),
            )

    with ThreadPoolExecutor(max_workers=total_workers) as pool:
        list(pool.map(_mixed_worker, range(total_workers)))

    assert len(iso_db.attempts) == base_attempt_count + 4
    updated_child = iso_db.child_profiles[child.child_id]
    assigned_ids = {a["activity_id"] for a in updated_child.active_assignments}
    assert assigned_ids == set(activities)

    reloaded = Database(store_path=store_path, uid_map_path=uid_path)
    assert len(reloaded.attempts) == base_attempt_count + 4
    reloaded_child = reloaded.child_profiles[child.child_id]
    assert {a["activity_id"] for a in reloaded_child.active_assignments} == set(activities)
    reloaded_sess = reloaded.get_activity_session(sess.session_id)
    assert reloaded_sess is not None
    assert {"mixed_evt_8", "mixed_evt_9"} <= set(reloaded_sess.processed_event_ids)


def test_concurrent_writes_use_unique_tmp_files_and_leave_none_behind(tmp_path: Path, monkeypatch):
    iso_db, store_path, _ = _make_isolated_db(tmp_path, "unique_tmp")
    child, _ = _seed_active_child(iso_db)

    observed_srcs: List[str] = []
    obs_lock = threading.Lock()
    real_replace = os.replace

    def _recording_replace(src, dst):
        assert os.path.exists(src)
        assert not str(src).endswith("store.json.tmp")
        with obs_lock:
            observed_srcs.append(str(src))
        return real_replace(src, dst)

    monkeypatch.setattr(db_mod.os, "replace", _recording_replace)

    workers = 6
    barrier = threading.Barrier(workers, timeout=10)

    def _save_worker(idx: int) -> None:
        barrier.wait()
        iso_db.add_attempt(
            AttemptRecord(
                attempt_id=f"att_tmp_{idx}",
                child_id=child.child_id,
                activity_id="math_counting",
                skill="MATH_COUNTING",
                level="Level 1",
                accuracy=0.9,
                time_spent_seconds=5.0,
            )
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(_save_worker, range(workers)))

    assert len(observed_srcs) == workers
    assert len(set(observed_srcs)) == workers  # Every write got its own unique temp path
    leftover_tmps = glob.glob(str(tmp_path / "*.tmp")) + glob.glob(str(tmp_path / ".*.tmp"))
    assert leftover_tmps == []
    with open(store_path, "r", encoding="utf-8") as f:
        parsed = json.load(f)
    assert {a["attempt_id"] for a in parsed["attempts"]} >= {f"att_tmp_{i}" for i in range(workers)}


def test_stale_second_instance_rejected_without_overwriting_newer_state(tmp_path: Path):
    db1, store_path, uid_path = _make_isolated_db(tmp_path, "stale_epoch")
    admin = db1.users["admin_1"]

    # Both db1 and db2 load at epoch N
    db2 = Database(store_path=store_path, uid_map_path=uid_path)

    created_by_db1 = db1.create_child_profile(
        ChildCreateRequest(full_name="Authoritative Instance Learner", dob="2018-02-14"),
        actor=admin,
    )
    disk_after_db1 = Path(store_path).read_text(encoding="utf-8")
    db2_profiles_before = copy.deepcopy(db2.child_profiles)

    with pytest.raises(ConcurrentDatabaseWriteError, match="Concurrent modification detected"):
        db2.create_child_profile(
            ChildCreateRequest(full_name="Stale Overwrite Attempt", dob="2018-09-09"),
            actor=admin,
        )

    # Stale instance rolled back memory AND never overwrote db1's disk state
    assert db2.child_profiles == db2_profiles_before
    assert Path(store_path).read_text(encoding="utf-8") == disk_after_db1

    # After explicit reload from disk, db2 refreshes its epoch and sees db1's learner
    db2._load_from_disk()
    assert created_by_db1.child_id in db2.child_profiles

    second = db2.create_child_profile(
        ChildCreateRequest(full_name="Synced Followup Learner", dob="2018-09-09"),
        actor=admin,
    )
    reloaded = Database(store_path=store_path, uid_map_path=uid_path)
    assert created_by_db1.child_id in reloaded.child_profiles
    assert second.child_id in reloaded.child_profiles


def test_rollback_on_disk_failure_across_all_mutation_methods(tmp_path: Path, monkeypatch):
    iso_db, store_path, uid_path = _make_isolated_db(tmp_path, "rollback_all")
    child, admin = _seed_active_child(iso_db)
    sess = _create_started_session(iso_db, child.child_id, session_id="sess_rb_1")

    store_before = Path(store_path).read_text(encoding="utf-8")
    uid_before = Path(uid_path).read_text(encoding="utf-8")

    attempts_before = copy.deepcopy(iso_db.attempts)
    recs_before = copy.deepcopy(iso_db.recommendations)
    assessments_before = copy.deepcopy(iso_db.assessments)
    baselines_before = copy.deepcopy(iso_db.baseline_assessments)
    reg_users_before = copy.deepcopy(iso_db.registered_users)
    users_before = copy.deepcopy(iso_db.users)
    children_before = copy.deepcopy(iso_db.child_profiles)
    sessions_before = copy.deepcopy(iso_db.activity_sessions)
    uid_map_before = copy.deepcopy(iso_db.firebase_uid_map)

    def _fail_replace(src, dst):
        assert os.path.exists(src)
        raise OSError("Injected atomic replace failure")

    monkeypatch.setattr(db_mod.os, "replace", _fail_replace)

    with pytest.raises(OSError, match="Injected atomic replace failure"):
        iso_db.add_attempt(
            AttemptRecord(
                attempt_id="att_rb_fail",
                child_id=child.child_id,
                activity_id="math_counting",
                skill="MATH_COUNTING",
                level="Level 1",
                accuracy=0.7,
                time_spent_seconds=10.0,
            )
        )
    assert iso_db.attempts == attempts_before

    with pytest.raises(OSError, match="Injected atomic replace failure"):
        iso_db.add_recommendation(
            AdaptiveRecommendation(
                recommendation_id="rec_rb_fail",
                child_id=child.child_id,
                activity_id="math_counting",
                skill="MATH_COUNTING",
                current_level="Level 1",
                recommended_action=RecommendationAction.MAINTAIN_LEVEL,
                target_level="Level 1",
                reason="Test rollback",
                metrics_summary={"accuracy": 0.7},
            )
        )
    assert iso_db.recommendations == recs_before

    with pytest.raises(OSError, match="Injected atomic replace failure"):
        iso_db.add_assessment(
            AssessmentRubricRecord(
                assessment_id="asmt_rb_fail",
                child_id=child.child_id,
                evaluator_id="teacher_1",
                evaluator_role=UserRole.TEACHER,
                skill="MOTOR_LINE_TRACE",
                letter_formation_score=3,
            )
        )
    assert iso_db.assessments == assessments_before

    with pytest.raises(OSError, match="Injected atomic replace failure"):
        iso_db.create_registered_user(
            User(
                user_id="teacher_rb_fail",
                full_name="Rollback Teacher",
                email="rb.teacher@nirmaan.local",
                role=UserRole.TEACHER,
            )
        )
    assert iso_db.registered_users == reg_users_before
    assert iso_db.users == users_before

    with pytest.raises(OSError, match="Injected atomic replace failure"):
        iso_db.register_firebase_uid("fb_uid_rb_fail", "teacher_1")
    assert iso_db.firebase_uid_map == uid_map_before

    with pytest.raises(OSError, match="Injected atomic replace failure"):
        iso_db.bind_child_firebase_uid("fb_child_rb_fail", child.child_id)
    assert iso_db.firebase_uid_map == uid_map_before

    with pytest.raises(OSError, match="Injected atomic replace failure"):
        iso_db.save_baseline_assessment(
            BaselineAssessmentSubmission(
                child_id=child.child_id,
                evaluator_id="teacher_1",
                evaluator_role=UserRole.TEACHER,
                math_score=2,
                literacy_score=2,
                motor_score=2,
                visual_motor_score=2,
                observations="Rollback test",
            )
        )
    assert iso_db.child_profiles == children_before
    assert iso_db.recommendations == recs_before
    assert iso_db.baseline_assessments == baselines_before

    with pytest.raises(OSError, match="Injected atomic replace failure"):
        iso_db.update_activity_session_progress(
            sess.session_id,
            ActivitySessionProgressRequest(event_id="evt_rb_fail", steps_completed=5),
        )
    assert iso_db.activity_sessions == sessions_before

    with pytest.raises(OSError, match="Injected atomic replace failure"):
        iso_db.complete_activity_session_atomic(
            session_id=sess.session_id,
            complete_req=ActivitySessionCompleteRequest(items_attempted=5, items_correct=5, accuracy=1.0),
            skill="MATH_COUNTING",
            adaptive_evaluator=AdaptiveEngine().evaluate_attempts,
        )
    assert iso_db.activity_sessions == sessions_before
    assert iso_db.attempts == attempts_before
    assert iso_db.recommendations == recs_before

    assert Path(store_path).read_text(encoding="utf-8") == store_before
    assert Path(uid_path).read_text(encoding="utf-8") == uid_before
    assert glob.glob(str(tmp_path / "*.tmp")) + glob.glob(str(tmp_path / ".*.tmp")) == []


def test_concurrent_uid_map_binding_and_registration_integrity(tmp_path: Path):
    iso_db, store_path, uid_path = _make_isolated_db(tmp_path, "uid_conc")
    children = [_seed_active_child(iso_db, suffix=str(i))[0] for i in range(6)]

    # 6 distinct bindings + 2 racing conflicting bindings for child 0
    total_workers = 8
    barrier = threading.Barrier(total_workers, timeout=10)

    def _uid_worker(idx: int) -> str:
        barrier.wait()
        try:
            if idx < 6:
                iso_db.bind_child_firebase_uid(f"fb_uid_{idx}", children[idx].child_id)
                return "ok"
            iso_db.bind_child_firebase_uid(f"fb_conflict_{idx}", children[0].child_id)
            return "ok"
        except ValueError as exc:
            if "CONFLICT:" in str(exc):
                return "conflict"
            raise

    with ThreadPoolExecutor(max_workers=total_workers) as pool:
        outcomes = list(pool.map(_uid_worker, range(total_workers)))

    # At most 1 binding for children[0], all 5 other children bound cleanly
    for i in range(1, 6):
        assert iso_db.get_firebase_uid_for_child(children[i].child_id) == f"fb_uid_{i}"
    bound_0 = iso_db.get_firebase_uid_for_child(children[0].child_id)
    assert bound_0 in {"fb_uid_0", "fb_conflict_6", "fb_conflict_7"}
    assert outcomes.count("conflict") == 2

    reloaded = Database(store_path=store_path, uid_map_path=uid_path)
    assert len(reloaded.firebase_uid_map) == 6
    assert reloaded.get_firebase_uid_for_child(children[0].child_id) == bound_0


def test_live_protected_path_blocks_writes_without_creating_unique_tmp(monkeypatch):
    live_data_dir = Path(db_mod._PROTECTED_LIVE_DATA_DIR)
    before_files = set(os.listdir(live_data_dir))
    db_live = Database()
    with pytest.raises(LiveDatabaseWriteBlockedError):
        db_live._save_to_disk()
    with pytest.raises(LiveDatabaseWriteBlockedError):
        db_live.save_uid_map()
    after_files = set(os.listdir(live_data_dir))
    assert before_files == after_files
