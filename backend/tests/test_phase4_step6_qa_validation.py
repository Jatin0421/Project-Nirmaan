"""
Phase 4 Step 6: Synthetic Backup/Restore & Single-Process Performance/Concurrency QA
====================================================================================

Strict Isolation Guarantees:
- Operates exclusively on pytest `tmp_path` synthetic databases.
- Never reads or writes live repository `nirmaan_store.json` or `firebase_uid_map.json`.
- Verifies Backup & Restoration procedure end-to-end with SHA-256 checksums.
- Benchmarks single-process JSON persistence, paginated session lookup, concurrent
  progress/completion execution, and concurrent report generation at 500+ sessions
  and 500+ attempts across 20 synthetic learners.
"""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import shutil
import time
import uuid

from app.models.schemas import (
    ActivityCategory,
    ActivitySessionCompleteRequest,
    ActivitySessionProgressRequest,
    ActivitySessionStartRequest,
    ActivitySessionStatus,
    AssessmentRubricRecord,
    AssignmentCreateRequest,
    BaselineAssessmentSubmission,
    ChildCreateRequest,
    ChildGoalCreateRequest,
    DisabilityCategory,
    RecommendationStatus,
    User,
    UserRole,
)
from app.services.adaptive_engine import adaptive_engine
from app.services.database import Database
from app.services.reporting import build_admin_overview_report, build_child_report
from app.services.session_tracker import SessionTrackerService


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def test_backup_creation_corruption_recovery_and_full_integrity_verification(tmp_path):
    """
    Section 9 Verification:
    1. Populate a synthetic Database with linked roles, child profiles, assignments,
       goals, baseline & rubric assessments, completed session->attempt->recommendation
       chains, active/interrupted sessions, and Firebase UID mappings.
    2. Create verified backup copies with SHA-256 manifest.
    3. Simulate corruption/deletion of the working store & UID map.
    4. Restore from verified backup into a separate restoration target and validate
       100% checksum identity and relational/longitudinal referential integrity.
    """
    work_dir = tmp_path / "working"
    backup_dir = tmp_path / "backup"
    restore_dir = tmp_path / "restored"
    work_dir.mkdir()
    backup_dir.mkdir()
    restore_dir.mkdir()

    store_path = str(work_dir / "nirmaan_store.json")
    uid_map_path = str(work_dir / "firebase_uid_map.json")
    db = Database(store_path=store_path, uid_map_path=uid_map_path)

    admin = User(user_id="qa_admin", full_name="QA Admin", email="admin@qa.example", role=UserRole.ADMIN)
    teacher = User(user_id="qa_teacher", full_name="QA Teacher", email="teacher@qa.example", role=UserRole.TEACHER)
    therapist = User(user_id="qa_therapist", full_name="QA Therapist", email="therapist@qa.example", role=UserRole.THERAPIST)
    parent = User(user_id="qa_parent", full_name="QA Parent", email="parent@qa.example", role=UserRole.PARENT)
    for staff_user in (admin, teacher, therapist, parent):
        db.create_registered_user(staff_user)
        db.register_firebase_uid(f"fb_{staff_user.user_id}", staff_user.user_id)

    child = db.create_child_profile(
        ChildCreateRequest(
            full_name="Synthetic Learner Alpha",
            dob="2018-04-15",
            support_context=[DisabilityCategory.ADHD, DisabilityCategory.DYSCALCULIA],
            teacher_id=teacher.user_id,
            therapist_id=therapist.user_id,
            parent_id=parent.user_id,
            guardian_contact="+91-0000000001",
            interests=["animals"],
            initial_observations="Synthetic QA record only",
        ),
        actor=admin,
    )
    db.bind_child_firebase_uid("fb_child_alpha", child.child_id)

    goal = db.add_child_goal(
        child.child_id,
        ChildGoalCreateRequest(
            title="Consistent level 1 counting",
            category=ActivityCategory.MATHEMATICS,
            target_date="2026-12-31",
        ),
        actor=teacher,
    )
    assignment = db.assign_child_activity(
        child.child_id,
        AssignmentCreateRequest(
            activity_id="math_counting",
            level="Level 1",
            goal_id=goal.goal_id,
        ),
        actor=teacher,
    )
    baseline = db.save_baseline_assessment(
        BaselineAssessmentSubmission(
            child_id=child.child_id,
            evaluator_id=teacher.user_id,
            evaluator_role=UserRole.TEACHER,
            math_score=3,
            literacy_score=4,
            motor_score=3,
            visual_motor_score=4,
            observations="Synthetic QA baseline",
        )
    )

    tracker = SessionTrackerService(db)
    started = tracker.start_session(
        child_id=child.child_id,
        request=ActivitySessionStartRequest(
            child_id=child.child_id,
            activity_id="math_counting",
            assignment_id=assignment["assignment_id"],
            level="Level 1",
            steps_total=5,
            max_score=5.0,
            idempotency_key="qa-backup-completed-1",
        ),
    )
    tracker._db.update_activity_session_progress(
        started.session_id,
        ActivitySessionProgressRequest(
            steps_completed=5,
            items_attempted=5,
            items_correct=5,
            items_incorrect=0,
            score=5.0,
            accuracy=1.0,
            completion_percentage=100.0,
            active_duration_increment=42.0,
            event_id="evt-complete-prog",
        ),
    )
    completed_res = db.complete_activity_session_atomic(
        session_id=started.session_id,
        complete_req=ActivitySessionCompleteRequest(
            score=5.0,
            max_score=5.0,
            attempts_count=5,
            items_attempted=5,
            items_correct=5,
            items_incorrect=0,
            accuracy=1.0,
            completion_percentage=100.0,
            steps_completed=5,
            steps_total=5,
        ),
        skill="MATH_COUNTING",
        adaptive_evaluator=adaptive_engine.evaluate_attempts,
    )
    completed_session = completed_res["session"]
    linked_attempt = completed_res["attempt"]
    generated_rec = completed_res["recommendation"]
    assert linked_attempt is not None
    assert completed_session.attempt_id == linked_attempt.attempt_id
    assert linked_attempt.session_id == completed_session.session_id

    if generated_rec is not None:
        db.update_recommendation_status(
            generated_rec.recommendation_id,
            RecommendationStatus.APPROVED,
            reviewer_id=teacher.user_id,
        )

    db.add_assessment(
        AssessmentRubricRecord(
            assessment_id=f"rub_{uuid.uuid4().hex[:8]}",
            child_id=child.child_id,
            evaluator_id=therapist.user_id,
            evaluator_role=UserRole.THERAPIST,
            attempt_id=linked_attempt.attempt_id,
            skill="MATH_COUNTING",
            engagement_focus_score=5,
            behavioral_observations="Synthetic attentive session",
        )
    )

    interrupted = tracker.start_session(
        child_id=child.child_id,
        request=ActivitySessionStartRequest(
            child_id=child.child_id,
            activity_id="math_counting",
            assignment_id=assignment["assignment_id"],
            level="Level 1",
            steps_total=5,
            max_score=5.0,
            idempotency_key="qa-backup-interrupted-2",
        ),
    )
    db.update_activity_session_status(
        interrupted.session_id,
        ActivitySessionStatus.INTERRUPTED,
        interruption_reason="simulated browser close",
    )

    expected_counts = {
        "children": len(db.child_profiles),
        "attempts": len(db.attempts),
        "sessions": len(db.activity_sessions),
        "recommendations": len(db.recommendations),
        "assessments": len(db.assessments),
        "baseline_assessments": len(db.baseline_assessments),
        "audit_logs": len(db.audit_logs),
        "uid_map": len(db.firebase_uid_map),
    }

    # Step 2: Create backup + SHA-256 manifest
    backup_store = str(backup_dir / "nirmaan_store.backup.json")
    backup_uid_map = str(backup_dir / "firebase_uid_map.backup.json")
    shutil.copy2(store_path, backup_store)
    shutil.copy2(uid_map_path, backup_uid_map)
    store_sha = _sha256_file(backup_store)
    uid_sha = _sha256_file(backup_uid_map)

    assert store_sha == _sha256_file(store_path)
    assert uid_sha == _sha256_file(uid_map_path)

    # Step 3: Simulate file corruption / deletion on working path
    with open(store_path, "w", encoding="utf-8") as f:
        f.write("{CORRUPTED_TRUNCATED_JSON")
    os.remove(uid_map_path)
    assert not os.path.exists(uid_map_path)

    # Step 4: Restore from verified backup into clean isolated restoration target
    assert _sha256_file(backup_store) == store_sha
    assert _sha256_file(backup_uid_map) == uid_sha

    restored_store = str(restore_dir / "nirmaan_store.json")
    restored_uid_map = str(restore_dir / "firebase_uid_map.json")
    shutil.copy2(backup_store, restored_store)
    shutil.copy2(backup_uid_map, restored_uid_map)

    assert _sha256_file(restored_store) == store_sha
    assert _sha256_file(restored_uid_map) == uid_sha

    # Reload via fresh Database instance and verify zero data loss
    restored_db = Database(store_path=restored_store, uid_map_path=restored_uid_map)
    assert len(restored_db.child_profiles) == expected_counts["children"]
    assert len(restored_db.attempts) == expected_counts["attempts"]
    assert len(restored_db.activity_sessions) == expected_counts["sessions"]
    assert len(restored_db.recommendations) == expected_counts["recommendations"]
    assert len(restored_db.assessments) == expected_counts["assessments"]
    assert len(restored_db.baseline_assessments) == expected_counts["baseline_assessments"]
    assert len(restored_db.audit_logs) == expected_counts["audit_logs"]
    assert len(restored_db.firebase_uid_map) == expected_counts["uid_map"]

    restored_child = restored_db.child_profiles[child.child_id]
    assert restored_child.teacher_id == teacher.user_id
    assert restored_child.therapist_id == therapist.user_id
    assert restored_child.parent_id == parent.user_id
    assert any(g.goal_id == goal.goal_id for g in restored_child.goals)
    assert any(a["assignment_id"] == assignment["assignment_id"] for a in restored_child.active_assignments)
    assert len(restored_child.assignment_history) >= 1
    assert restored_db.get_firebase_uid_for_child(child.child_id) == "fb_child_alpha"
    assert any(b.assessment_id == baseline.assessment_id for b in restored_db.baseline_assessments)

    restored_sess = restored_db.activity_sessions[completed_session.session_id]
    assert restored_sess.status == ActivitySessionStatus.COMPLETED
    assert restored_sess.attempt_id == linked_attempt.attempt_id
    assert any(
        a.attempt_id == linked_attempt.attempt_id and a.session_id == completed_session.session_id
        for a in restored_db.attempts
    )
    assert restored_db.activity_sessions[interrupted.session_id].status == ActivitySessionStatus.INTERRUPTED

    report = build_child_report(restored_db, child_id=child.child_id, viewer_role=UserRole.TEACHER)
    assert report["summary"]["total_attempts"] == 1
    assert report["session_summary"]["completed_sessions"] == 1
    assert report["session_summary"]["interrupted_sessions"] == 1


def test_single_process_performance_and_concurrency_500_sessions_and_attempts(tmp_path):
    """
    Section 10 Benchmark (Synthetic, Single-Process):
    - Seeds 20 synthetic learners and 520 completed sessions + 520 linked attempts
      into an isolated JSON store.
    - Runs concurrent session starts/progress/completions + concurrent report builds
      under ThreadPoolExecutor in a single Python process.
    - Verifies zero lost writes, zero JSON corruption, intact session<->attempt links,
      and records factual latency telemetry.
    """
    store_path = str(tmp_path / "perf_store.json")
    uid_map_path = str(tmp_path / "perf_uid_map.json")
    db = Database(store_path=store_path, uid_map_path=uid_map_path)
    db.attempts.clear()
    db.activity_sessions.clear()
    db.recommendations.clear()

    admin = User(user_id="perf_admin", full_name="Perf Admin", email="perf@qa.example", role=UserRole.ADMIN)
    teacher = User(user_id="perf_teacher", full_name="Perf Teacher", email="perft@qa.example", role=UserRole.TEACHER)
    db.create_registered_user(admin)
    db.create_registered_user(teacher)

    children = []
    for i in range(20):
        c = db.create_child_profile(
            ChildCreateRequest(
                full_name=f"Synthetic Child {i:02d}",
                dob=f"2018-{(i % 9) + 1:02d}-10",
                support_context=[DisabilityCategory.ADHD],
                teacher_id=teacher.user_id,
            ),
            actor=admin,
        )
        db.assign_child_activity(
            c.child_id,
            AssignmentCreateRequest(activity_id="math_counting", level="Level 1"),
            actor=teacher,
        )
        children.append(c)

    tracker = SessionTrackerService(db)
    t_seed_start = time.perf_counter()

    # Pre-populate 500 sessions + 500 attempts using in-memory build followed by single atomic commit
    # (simulating an existing longitudinal centre database of 500 historical sessions & attempts),
    # then benchmark live incremental writes on top of that ~500-record dataset.
    now = time.time()
    from app.models.schemas import ActivitySessionRecord, AttemptRecord

    for idx in range(500):
        child = children[idx % len(children)]
        sid = f"sess_bulk_{idx:04d}"
        aid = f"att_bulk_{idx:04d}"
        started = now - (500 - idx) * 60
        sess = ActivitySessionRecord(
            session_id=sid,
            child_id=child.child_id,
            activity_id="math_counting",
            level="Level 1",
            status=ActivitySessionStatus.COMPLETED,
            started_at=started,
            last_activity_at=started + 45,
            completed_at=started + 45,
            duration_seconds=45.0,
            elapsed_seconds=45.0,
            steps_total=5,
            steps_completed=5,
            completion_percentage=100.0,
            items_attempted=5,
            items_correct=4 + (idx % 2),
            items_incorrect=1 - (idx % 2),
            score=4.0 + (idx % 2),
            max_score=5.0,
            accuracy=0.8 if idx % 2 == 0 else 1.0,
            attempt_id=aid,
            created_at=started,
            updated_at=started + 45,
        )
        att = AttemptRecord(
            attempt_id=aid,
            child_id=child.child_id,
            activity_id="math_counting",
            skill="MATH_COUNTING",
            level="Level 1",
            accuracy=sess.accuracy or 0.8,
            time_spent_seconds=45.0,
            attempts_count=5,
            timestamp=started + 45,
            session_id=sid,
        )
        db.activity_sessions[sid] = sess
        db.attempts.append(att)

    db._save_to_disk()
    seed_elapsed = time.perf_counter() - t_seed_start

    # Concurrent incremental session starts, progress writes, completions, and report reads (24 ops on top of 500)
    live_latencies = []

    def _run_child_session_cycle(worker_idx: int):
        child = children[worker_idx % len(children)]
        t0 = time.perf_counter()
        started = tracker.start_session(
            child_id=child.child_id,
            request=ActivitySessionStartRequest(
                child_id=child.child_id,
                activity_id="math_counting",
                level="Level 1",
                steps_total=5,
                max_score=5.0,
                idempotency_key=f"perf-conc-{worker_idx}",
            ),
        )
        tracker._db.update_activity_session_progress(
            started.session_id,
            ActivitySessionProgressRequest(
                steps_completed=3,
                items_attempted=3,
                items_correct=3,
                items_incorrect=0,
                score=3.0,
                accuracy=1.0,
                completion_percentage=60.0,
                active_duration_increment=18.0,
                event_id=f"perf-evt-{worker_idx}",
            ),
        )
        res = db.complete_activity_session_atomic(
            session_id=started.session_id,
            complete_req=ActivitySessionCompleteRequest(
                score=5.0,
                max_score=5.0,
                attempts_count=5,
                items_attempted=5,
                items_correct=5,
                items_incorrect=0,
                accuracy=1.0,
                completion_percentage=100.0,
                steps_completed=5,
                steps_total=5,
            ),
            skill="MATH_COUNTING",
            adaptive_evaluator=adaptive_engine.evaluate_attempts,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return res["session"].session_id, res["attempt"].attempt_id, elapsed_ms

    def _run_report_query(worker_idx: int):
        t0 = time.perf_counter()
        if worker_idx % 2 == 0:
            rep = build_child_report(db, child_id=children[worker_idx % len(children)].child_id, viewer_role=UserRole.TEACHER)
            assert rep["summary"]["total_attempts"] >= 25
        else:
            ov = build_admin_overview_report(db, recent_limit=30)
            assert ov["session_summary"]["total_sessions"] >= 500
        return (time.perf_counter() - t0) * 1000.0

    t_conc_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=8) as pool:
        session_futures = [pool.submit(_run_child_session_cycle, idx) for idx in range(24)]
        report_futures = [pool.submit(_run_report_query, idx) for idx in range(12)]
        session_results = [f.result() for f in session_futures]
        report_latencies = [f.result() for f in report_futures]
    conc_total_ms = (time.perf_counter() - t_conc_start) * 1000.0
    live_latencies = [r[2] for r in session_results]

    # Paginated session read benchmark on 524 total sessions
    t_page_start = time.perf_counter()
    page_sessions = list(reversed(tracker.get_child_sessions(children[0].child_id)))[:20]
    page_ms = (time.perf_counter() - t_page_start) * 1000.0
    assert len(page_sessions) == 20

    # Verify disk file parses cleanly & counts are exact (500 + 24 = 524)
    with open(store_path, "r", encoding="utf-8") as f:
        persisted = json.load(f)
    assert len(persisted["activity_sessions"]) == 524
    assert len(persisted["attempts"]) == 524

    reloaded = Database(store_path=store_path, uid_map_path=uid_map_path)
    assert len(reloaded.activity_sessions) == 524
    assert len(reloaded.attempts) == 524

    # Verify no orphaned session/attempt links across concurrent completes
    for sid, aid, _ in session_results:
        assert reloaded.activity_sessions[sid].attempt_id == aid
        assert any(a.attempt_id == aid and a.session_id == sid for a in reloaded.attempts)

    store_size_kb = os.path.getsize(store_path) / 1024.0
    live_latencies_sorted = sorted(live_latencies)
    p50_cycle_ms = live_latencies_sorted[len(live_latencies_sorted) // 2]
    max_cycle_ms = live_latencies_sorted[-1]
    max_rep_ms = max(report_latencies)

    print(
        f"\n[QA BENCHMARK] store_size={store_size_kb:.1f}KB, seed_500_s={seed_elapsed:.3f}s, "
        f"24_concurrent_cycles+12_reports_ms={conc_total_ms:.1f}ms, "
        f"cycle_p50_ms={p50_cycle_ms:.1f}ms, cycle_max_ms={max_cycle_ms:.1f}ms, "
        f"report_max_ms={max_rep_ms:.1f}ms, paginated_lookup_ms={page_ms:.2f}ms"
    )
