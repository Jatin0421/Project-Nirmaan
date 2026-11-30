"""
Deterministic Synthetic ETL Fixture Generator — Project Nirmaan (Phase 2B.8.1B.2)
==================================================================================

Generates a 100% deterministic, synthetic dataset decoupled from live learner data.
Contains ZERO real learner PII, ZERO real names, ZERO real emails, and ZERO real Firebase UIDs.
Generates:
1. backend/tests/fixtures/synthetic_etl/synthetic_store.json
2. backend/tests/fixtures/synthetic_etl/synthetic_uid_map.json
3. backend/tests/fixtures/synthetic_etl/expected_manifest.json

Covers all 16 application tables defined in app.services.postgres_schema.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

_BACKEND_DIR = Path(__file__).resolve().parents[1]
FIXTURE_DIR = _BACKEND_DIR / "tests" / "fixtures" / "synthetic_etl"


def compute_sha256(content_bytes: bytes) -> str:
    """Compute hex SHA-256 digest."""
    return hashlib.sha256(content_bytes).hexdigest()


def generate_synthetic_data() -> Tuple[Dict[str, Any], Dict[str, str], Dict[str, Any]]:
    """Build the complete synthetic dataset and expected validation manifest."""
    
    # 1. Registered users (fictional staff, guardians, admin)
    registered_users: Dict[str, Dict[str, Any]] = {
        "syn_admin_01": {
            "user_id": "syn_admin_01",
            "full_name": "Synthetic Administrator Alpha",
            "email": "syn.admin.alpha@example.invalid",
            "role": "admin",
            "created_at": 1770000000.0,
        },
        "syn_teacher_01": {
            "user_id": "syn_teacher_01",
            "full_name": "Synthetic Educator Beta",
            "email": "syn.educator.beta@example.invalid",
            "role": "teacher",
            "created_at": 1770000100.0,
        },
        "syn_therapist_01": {
            "user_id": "syn_therapist_01",
            "full_name": "Synthetic Therapist Gamma",
            "email": "syn.therapist.gamma@example.invalid",
            "role": "therapist",
            "created_at": 1770000200.0,
        },
        "syn_parent_01": {
            "user_id": "syn_parent_01",
            "full_name": "Synthetic Guardian Delta",
            "email": "syn.guardian.delta@example.invalid",
            "role": "parent",
            "created_at": 1770000300.0,
        },
    }

    # 2. Synthetic Children (Fictional test profiles with zero PII)
    children: Dict[str, Dict[str, Any]] = {
        "syn_child_01": {
            "child_id": "syn_child_01",
            "name": "Synthetic Learner Alpha",
            "age": 7,
            "dob": "2019-04-12",
            "support_context": ["Dyslexia", "ADHD"],
            "strengths": ["Strong visual memory", "Enthusiastic participant"],
            "difficulties": ["Phonetic decoding", "Sustained attention"],
            "interests": ["Animals", "Drawing"],
            "teacher_id": "syn_teacher_01",
            "therapist_id": "syn_therapist_01",
            "parent_id": "syn_parent_01",
            "is_active": True,
            "guardian_contact": "syn.guardian.delta@example.invalid",
            "initial_observations": "Responds well to positive reinforcement and visual cues.",
            "baseline_status": "COMPLETED",
            "created_by": "syn_admin_01",
            "created_at": 1770001000.0,
            "updated_by": "syn_teacher_01",
            "updated_at": 1770001500.0,
            "auth_provisioning_state": "ACTIVE",
            "learner_login_email": "syn.child.01@example.invalid",
            "guardian_notification_email": "syn.guardian.delta@example.invalid",
            "auth_suspended": False,
            "goals": [
                {
                    "goal_id": "g_syn_01",
                    "title": "Master Basic Letter Recognition",
                    "category": "literacy",
                    "target_date": "2026-12-31",
                    "status": "IN_PROGRESS",
                },
                {
                    "goal_id": "g_syn_02",
                    "title": "Complete 5 Tracing Patterns Independently",
                    "category": "motor_control",
                    "target_date": "2026-11-30",
                    "status": "IN_PROGRESS",
                },
            ],
            "active_assignments": [
                {
                    "assignment_id": "asgn_syn_01",
                    "activity_id": "lit_phonics",
                    "level": "Level 1",
                    "sub_level": "A",
                    "goal_id": "g_syn_01",
                    "due_date": "2026-12-15",
                    "assigned_by": "syn_teacher_01",
                    "assigned_by_role": "teacher",
                    "status": "ACTIVE",
                    "source": "LEGACY",
                    "created_at": 1770002000.0,
                    "updated_at": 1770002000.0,
                },
                {
                    "assignment_id": "asgn_syn_02",
                    "activity_id": "motor_trace",
                    "level": "Level 1",
                    "sub_level": "A",
                    "goal_id": "g_syn_02",
                    "due_date": "2026-11-30",
                    "assigned_by": "syn_therapist_01",
                    "assigned_by_role": "therapist",
                    "status": "ACTIVE",
                    "source": "LEGACY",
                    "created_at": 1770002100.0,
                    "updated_at": 1770002100.0,
                },
            ],
        },
        "syn_child_02": {
            "child_id": "syn_child_02",
            "name": "Synthetic Learner Beta",
            "age": 8,
            "dob": "2018-09-18",
            "support_context": ["Down Syndrome"],
            "strengths": ["Musical rhythm", "Friendly social demeanor"],
            "difficulties": ["Fine-motor precision", "Number concepts"],
            "interests": ["Music", "Vehicles"],
            "teacher_id": "syn_teacher_01",
            "therapist_id": "syn_therapist_01",
            "parent_id": "syn_parent_01",
            "is_active": True,
            "guardian_contact": "syn.guardian.delta@example.invalid",
            "initial_observations": "Learns effectively through structured repetition and auditory cues.",
            "baseline_status": "COMPLETED",
            "created_by": "syn_admin_01",
            "created_at": 1770001100.0,
            "updated_by": "syn_teacher_01",
            "updated_at": 1770001600.0,
            "auth_provisioning_state": "ACTIVE",
            "learner_login_email": "syn.child.02@example.invalid",
            "guardian_notification_email": "syn.guardian.delta@example.invalid",
            "auth_suspended": False,
            "goals": [
                {
                    "goal_id": "g_syn_03",
                    "title": "Recognize Numbers 1 Through 10",
                    "category": "mathematics",
                    "target_date": "2026-12-31",
                    "status": "IN_PROGRESS",
                },
            ],
            "active_assignments": [
                {
                    "assignment_id": "asgn_syn_03",
                    "activity_id": "math_counting",
                    "level": "Level 1",
                    "sub_level": "A",
                    "goal_id": "g_syn_03",
                    "due_date": "2026-12-20",
                    "assigned_by": "syn_teacher_01",
                    "assigned_by_role": "teacher",
                    "status": "ACTIVE",
                    "source": "LEGACY",
                    "created_at": 1770002200.0,
                    "updated_at": 1770002200.0,
                },
            ],
        },
        "syn_child_03": {
            "child_id": "syn_child_03",
            "name": "Synthetic Learner Gamma",
            "age": 6,
            "dob": "2020-02-01",
            "support_context": ["Autism Spectrum Disorder", "Amblyopia / Visual-Motor"],
            "strengths": ["Pattern recognition", "Independent focus"],
            "difficulties": ["Visual tracking speed", "Verbal communication"],
            "interests": ["Aquatic animals", "Puzzles"],
            "teacher_id": "syn_teacher_01",
            "therapist_id": None,
            "parent_id": None,
            "is_active": True,
            "guardian_contact": None,
            "initial_observations": "Responds well to calm, high-contrast visual tracking tasks.",
            "baseline_status": "PENDING",
            "created_by": "syn_admin_01",
            "created_at": 1770001200.0,
            "updated_by": None,
            "updated_at": None,
            "auth_provisioning_state": "NOT_PROVISIONED",
            "learner_login_email": None,
            "guardian_notification_email": None,
            "auth_suspended": False,
            "goals": [
                {
                    "goal_id": "g_syn_04",
                    "title": "Track Moving Visual Targets for 60 Seconds",
                    "category": "visual_motor",
                    "target_date": "2026-12-31",
                    "status": "IN_PROGRESS",
                },
            ],
            "active_assignments": [
                {
                    "assignment_id": "asgn_syn_04",
                    "activity_id": "vm_fish_tap",
                    "level": "Level 1",
                    "sub_level": "A",
                    "goal_id": "g_syn_04",
                    "due_date": "2026-12-31",
                    "assigned_by": "syn_teacher_01",
                    "assigned_by_role": "teacher",
                    "status": "ACTIVE",
                    "source": "LEGACY",
                    "created_at": 1770002300.0,
                    "updated_at": 1770002300.0,
                },
            ],
        },
    }

    # 3. Assignment History (Auditable historical transitions)
    assignment_history: List[Dict[str, Any]] = [
        {
            "history_id": "hist_syn_01",
            "assignment_id": "asgn_syn_01",
            "child_id": "syn_child_01",
            "activity_id": "lit_phonics",
            "event_type": "CREATED",
            "previous_level": None,
            "previous_sub_level": None,
            "previous_status": None,
            "new_level": "Level 1",
            "new_sub_level": "A",
            "new_status": "ACTIVE",
            "source_recommendation_id": None,
            "actor_user_id": "syn_teacher_01",
            "actor_role": "teacher",
            "timestamp": 1770002000.0,
        },
        {
            "history_id": "hist_syn_02",
            "assignment_id": "asgn_syn_01",
            "child_id": "syn_child_01",
            "activity_id": "lit_phonics",
            "event_type": "RECOMMENDATION_SYNCED",
            "previous_level": "Level 1",
            "previous_sub_level": "A",
            "previous_status": "ACTIVE",
            "new_level": "Level 1",
            "new_sub_level": "B",
            "new_status": "ACTIVE",
            "source_recommendation_id": "rec_syn_01",
            "actor_user_id": "syn_teacher_01",
            "actor_role": "teacher",
            "timestamp": 1770003000.0,
        },
        {
            "history_id": "hist_syn_03",
            "assignment_id": "asgn_syn_03",
            "child_id": "syn_child_02",
            "activity_id": "math_counting",
            "event_type": "CREATED",
            "previous_level": None,
            "previous_sub_level": None,
            "previous_status": None,
            "new_level": "Level 1",
            "new_sub_level": "A",
            "new_status": "ACTIVE",
            "source_recommendation_id": None,
            "actor_user_id": "syn_teacher_01",
            "actor_role": "teacher",
            "timestamp": 1770002200.0,
        },
    ]

    # 4. Firebase UID Map (Purely synthetic bindings with commentary key)
    firebase_uid_map: Dict[str, str] = {
        "__README__": "Synthetic test mapping for Phase 2B.8.1B.2 verification only.",
        "syn_fb_uid_admin_01": "syn_admin_01",
        "syn_fb_uid_teacher_01": "syn_teacher_01",
        "syn_fb_uid_therapist_01": "syn_therapist_01",
        "syn_fb_uid_parent_01": "syn_parent_01",
        "syn_fb_uid_child_01": "syn_child_01",
        "syn_fb_uid_child_02": "syn_child_02",
    }

    # 5. Adaptive Recommendations (Transparent rule-based recommendations)
    recommendations: List[Dict[str, Any]] = [
        {
            "recommendation_id": "rec_syn_01",
            "child_id": "syn_child_01",
            "activity_id": "lit_phonics",
            "skill": "PHONICS_RECOGNITION",
            "current_level": "Level 1",
            "current_sub_level": "A",
            "recommended_action": "ADVANCE_LEVEL",
            "target_level": "Level 1",
            "target_sub_level": "B",
            "reason": "Accuracy exceeded 85% threshold across 3 consecutive practice sessions.",
            "metrics_summary": {"recent_accuracy": 0.90, "sessions_count": 3},
            "status": "APPROVED",
            "reviewed_by": "syn_teacher_01",
            "created_at": 1770002800.0,
            "reviewed_at": 1770002950.0,
        },
        {
            "recommendation_id": "rec_syn_02",
            "child_id": "syn_child_02",
            "activity_id": "math_counting",
            "skill": "NUMBER_RECOGNITION",
            "current_level": "Level 1",
            "current_sub_level": "A",
            "recommended_action": "MAINTAIN_LEVEL",
            "target_level": "Level 1",
            "target_sub_level": "A",
            "reason": "Stable performance; reinforce number matching up to 5.",
            "metrics_summary": {"recent_accuracy": 0.75, "sessions_count": 2},
            "status": "PENDING_REVIEW",
            "reviewed_by": None,
            "created_at": 1770002850.0,
            "reviewed_at": None,
        },
        {
            "recommendation_id": "rec_syn_03",
            "child_id": "syn_child_03",
            "activity_id": "vm_fish_tap",
            "skill": "VISUAL_TRACKING",
            "current_level": "Level 1",
            "current_sub_level": "A",
            "recommended_action": "BRANCH_SUBLEVEL_EASIER",
            "target_level": "Level 1",
            "target_sub_level": "A",
            "reason": "Target speed reduced to provide supportive visual tracking practice.",
            "metrics_summary": {"recent_accuracy": 0.60, "time_spent_seconds": 65.0},
            "status": "MODIFIED",
            "reviewed_by": "syn_teacher_01",
            "created_at": 1770002900.0,
            "reviewed_at": 1770003100.0,
        },
    ]

    # 6. Attempts (Objective performance measurements)
    attempts: List[Dict[str, Any]] = [
        {
            "attempt_id": "att_syn_01",
            "child_id": "syn_child_01",
            "activity_id": "lit_phonics",
            "skill": "PHONICS_RECOGNITION",
            "level": "Level 1",
            "sub_level": "A",
            "accuracy": 0.90,
            "time_spent_seconds": 45.0,
            "attempts_count": 1,
            "error_patterns": ["b_d_confusion"],
            "notes": "Quick recognition of initial vowels.",
            "timestamp": 1770002500.0,
        },
        {
            "attempt_id": "att_syn_02",
            "child_id": "syn_child_01",
            "activity_id": "motor_trace",
            "skill": "SHAPE_TRACING",
            "level": "Level 1",
            "sub_level": "A",
            "accuracy": 0.85,
            "time_spent_seconds": 60.0,
            "attempts_count": 2,
            "error_patterns": [],
            "path_points": [[10, 15], [20, 25], [30, 35]],
            "notes": "Smooth stroke continuation on curves.",
            "path_accuracy": 0.88,
            "deviation_score": 1.25,
            "timestamp": 1770002600.0,
        },
        {
            "attempt_id": "att_syn_03",
            "child_id": "syn_child_02",
            "activity_id": "math_counting",
            "skill": "NUMBER_RECOGNITION",
            "level": "Level 1",
            "sub_level": "A",
            "accuracy": 0.75,
            "time_spent_seconds": 55.0,
            "attempts_count": 2,
            "error_patterns": ["count_skip_4"],
            "notes": "Completed count from 1 to 5 with audio prompts.",
            "timestamp": 1770002700.0,
        },
        {
            "attempt_id": "att_syn_04",
            "child_id": "syn_child_03",
            "activity_id": "vm_fish_tap",
            "skill": "VISUAL_TRACKING",
            "level": "Level 1",
            "sub_level": "A",
            "accuracy": 0.60,
            "time_spent_seconds": 65.0,
            "attempts_count": 1,
            "error_patterns": ["target_overshoot"],
            "notes": "Supportive visual tracking exercise completed.",
            "timestamp": 1770002750.0,
        },
    ]

    # 7. Baseline Assessments (Standardized initial intake scores 1..5)
    baseline_assessments: List[Dict[str, Any]] = [
        {
            "assessment_id": "base_syn_01",
            "status": "success",
            "child_id": "syn_child_01",
            "evaluator_id": "syn_teacher_01",
            "evaluator_role": "teacher",
            "math_score": 4,
            "literacy_score": 3,
            "motor_score": 4,
            "visual_motor_score": 4,
            "strengths": ["Strong memory", "Focus on visual puzzles"],
            "difficulties": ["Letter-sound linkage"],
            "recommendation_ids": ["rec_syn_01"],
            "observations": "Initial baseline shows age-appropriate motor skills with emerging phonics.",
            "timestamp": 1770001800.0,
        },
        {
            "assessment_id": "base_syn_02",
            "status": "success",
            "child_id": "syn_child_02",
            "evaluator_id": "syn_teacher_01",
            "evaluator_role": "teacher",
            "math_score": 3,
            "literacy_score": 3,
            "motor_score": 3,
            "visual_motor_score": 3,
            "strengths": ["Enthusiastic engagement", "Auditory rhythm"],
            "difficulties": ["Fine-motor pinch"],
            "recommendation_ids": ["rec_syn_02"],
            "observations": "Comprehensive baseline established for special education tracking.",
            "timestamp": 1770001850.0,
        },
    ]

    # 8. Qualitative / Rubric Assessments (1..5 professional rubric by therapists/teachers)
    assessments: List[Dict[str, Any]] = [
        {
            "assessment_id": "asmt_syn_01",
            "child_id": "syn_child_01",
            "evaluator_id": "syn_therapist_01",
            "evaluator_role": "therapist",
            "attempt_id": "att_syn_02",
            "skill": "MOTOR_CONTROL",
            "letter_formation_score": 4,
            "spacing_alignment_score": 4,
            "readability_clarity_score": 5,
            "engagement_focus_score": 4,
            "behavioral_observations": "Good pencil grip posture and sustained attention throughout the activity.",
            "intervention_notes": "Recommend continuing horizontal and curved line tracing exercises.",
            "timestamp": 1770002650.0,
        },
        {
            "assessment_id": "asmt_syn_02",
            "child_id": "syn_child_02",
            "evaluator_id": "syn_teacher_01",
            "evaluator_role": "teacher",
            "attempt_id": "att_syn_03",
            "skill": "MATHEMATICS",
            "letter_formation_score": 3,
            "spacing_alignment_score": 3,
            "readability_clarity_score": 4,
            "engagement_focus_score": 4,
            "behavioral_observations": "Actively participates when visual feedback sounds are enabled.",
            "intervention_notes": "Reinforce 1-to-1 correspondence with tactile counting tokens.",
            "timestamp": 1770002750.0,
        },
    ]

    # 9. Activity Sessions (Lossless historical sessions: COMPLETED, IN_PROGRESS, INTERRUPTED, ABANDONED)
    activity_sessions: Dict[str, Dict[str, Any]] = {
        "sess_syn_01": {
            "session_id": "sess_syn_01",
            "child_id": "syn_child_01",
            "assignment_id": "asgn_syn_01",
            "activity_id": "lit_phonics",
            "level": "Level 1",
            "sub_level": "A",
            "status": "COMPLETED",
            "started_at": 1770002400.0,
            "last_activity_at": 1770002580.0,
            "last_heartbeat_at": 1770002575.0,
            "completed_at": 1770002580.0,
            "duration_seconds": 180.0,
            "elapsed_seconds": 180.0,
            "steps_total": 5,
            "steps_completed": 5,
            "completion_percentage": 100.0,
            "items_attempted": 5,
            "items_correct": 4,
            "items_incorrect": 1,
            "retry_count": 0,
            "score": 80.0,
            "max_score": 100.0,
            "accuracy": 0.80,
            "error_patterns": ["b_d_confusion"],
            "interruption_reason": None,
            "activity_metrics": {"avg_response_time": 3.6},
            "created_at": 1770002400.0,
            "updated_at": 1770002580.0,
            "idempotency_key": "idemp_sess_syn_01",
        },
        "sess_syn_02": {
            "session_id": "sess_syn_02",
            "child_id": "syn_child_02",
            "assignment_id": "asgn_syn_03",
            "activity_id": "math_counting",
            "level": "Level 1",
            "sub_level": "A",
            "status": "IN_PROGRESS",
            "started_at": 1770002600.0,
            "last_activity_at": 1770002690.0,
            "last_heartbeat_at": 1770002685.0,
            "completed_at": None,
            "duration_seconds": 90.0,
            "elapsed_seconds": 90.0,
            "steps_total": 5,
            "steps_completed": 3,
            "completion_percentage": 60.0,
            "items_attempted": 3,
            "items_correct": 2,
            "items_incorrect": 1,
            "retry_count": 1,
            "score": 50.0,
            "max_score": 100.0,
            "accuracy": 0.67,
            "error_patterns": [],
            "interruption_reason": None,
            "activity_metrics": {},
            "created_at": 1770002600.0,
            "updated_at": 1770002690.0,
            "idempotency_key": "idemp_sess_syn_02",
        },
        "sess_syn_03": {
            "session_id": "sess_syn_03",
            "child_id": "syn_child_03",
            "assignment_id": "asgn_syn_04",
            "activity_id": "vm_fish_tap",
            "level": "Level 1",
            "sub_level": "A",
            "status": "INTERRUPTED",
            "started_at": 1770002700.0,
            "last_activity_at": 1770002765.0,
            "last_heartbeat_at": 1770002760.0,
            "completed_at": None,
            "duration_seconds": 65.0,
            "elapsed_seconds": 65.0,
            "steps_total": 4,
            "steps_completed": 2,
            "completion_percentage": 50.0,
            "items_attempted": 2,
            "items_correct": 1,
            "items_incorrect": 1,
            "retry_count": 0,
            "score": 30.0,
            "max_score": 100.0,
            "accuracy": 0.50,
            "error_patterns": ["target_overshoot"],
            "interruption_reason": "Paused for routine sensory regulation break.",
            "activity_metrics": {},
            "created_at": 1770002700.0,
            "updated_at": 1770002765.0,
            "idempotency_key": "idemp_sess_syn_03",
        },
        "sess_syn_04": {
            "session_id": "sess_syn_04",
            "child_id": "syn_child_01",
            "assignment_id": None,
            "activity_id": "mem_cards",
            "level": "Level 1",
            "sub_level": "A",
            "status": "ABANDONED",
            "started_at": 1770002800.0,
            "last_activity_at": 1770002830.0,
            "last_heartbeat_at": 1770002825.0,
            "completed_at": None,
            "duration_seconds": 30.0,
            "elapsed_seconds": 30.0,
            "steps_total": 4,
            "steps_completed": 1,
            "completion_percentage": 25.0,
            "items_attempted": 1,
            "items_correct": 0,
            "items_incorrect": 1,
            "retry_count": 0,
            "score": 0.0,
            "max_score": 100.0,
            "accuracy": 0.0,
            "error_patterns": [],
            "interruption_reason": "Child navigated to different menu item.",
            "activity_metrics": {},
            "created_at": 1770002800.0,
            "updated_at": 1770002830.0,
            "idempotency_key": "idemp_sess_syn_04",
        },
    }

    # 10. Provisioning Operations (Synthetic learner account provisioning audit)
    provisioning_ops: Dict[str, Dict[str, Any]] = {
        "op_syn_01": {
            "operation_id": "op_syn_01",
            "child_id": "syn_child_01",
            "learner_login_email": "syn.child.01@example.invalid",
            "firebase_uid": "syn_fb_uid_child_01",
            "state": "ACTIVE",
            "last_completed_step": "ACTIVATED",
            "idempotency_key": "idemp_op_syn_01",
            "actor_user_id": "syn_admin_01",
            "attempt_count": 1,
            "last_error_code": None,
            "sync_pending_reason": None,
            "created_at": 1770001050.0,
            "updated_at": 1770001080.0,
        },
        "op_syn_02": {
            "operation_id": "op_syn_02",
            "child_id": "syn_child_02",
            "learner_login_email": "syn.child.02@example.invalid",
            "firebase_uid": "syn_fb_uid_child_02",
            "state": "ACTIVE",
            "last_completed_step": "ACTIVATED",
            "idempotency_key": "idemp_op_syn_02",
            "actor_user_id": "syn_admin_01",
            "attempt_count": 1,
            "last_error_code": None,
            "sync_pending_reason": None,
            "created_at": 1770001150.0,
            "updated_at": 1770001180.0,
        },
    }

    # 11. Audit Logs (Immutable audit ledger entries)
    audit_logs: List[Dict[str, Any]] = [
        {
            "audit_id": "log_syn_01",
            "timestamp": 1770001000.0,
            "actor_user_id": "syn_admin_01",
            "actor_role": "admin",
            "action": "LEARNER_ENROLLED",
            "target_type": "CHILD",
            "target_id": "syn_child_01",
            "changed_fields": ["child_id", "name", "support_context"],
            "assignment_changes": None,
            "reason": "Initial synthetic enrollment for ETL validation.",
        },
        {
            "audit_id": "log_syn_02",
            "timestamp": 1770002000.0,
            "actor_user_id": "syn_teacher_01",
            "actor_role": "teacher",
            "action": "ASSIGNMENT_CREATED",
            "target_type": "ASSIGNMENT",
            "target_id": "asgn_syn_01",
            "changed_fields": ["activity_id", "level", "sub_level"],
            "assignment_changes": {"activity_id": "lit_phonics", "level": "Level 1", "sub_level": "A"},
            "reason": "Assigned phonics foundational practice.",
        },
        {
            "audit_id": "log_syn_03",
            "timestamp": 1770002950.0,
            "actor_user_id": "syn_teacher_01",
            "actor_role": "teacher",
            "action": "RECOMMENDATION_APPROVED",
            "target_type": "RECOMMENDATION",
            "target_id": "rec_syn_01",
            "changed_fields": ["status", "reviewed_by", "reviewed_at"],
            "assignment_changes": None,
            "reason": "High accuracy demonstrated in phonics session.",
        },
    ]

    store_data: Dict[str, Any] = {
        "children": children,
        "registered_users": registered_users,
        "attempts": attempts,
        "recommendations": recommendations,
        "assessments": assessments,
        "baseline_assessments": baseline_assessments,
        "activity_sessions": activity_sessions,
        "assignment_history": assignment_history,
        "provisioning_ops": provisioning_ops,
        "audit_logs": audit_logs,
    }

    # Formulation of Expected Manifest
    expected_manifest: Dict[str, Any] = {
        "description": "Independent Expected Manifest for Phase 2B.8.1B.2 Synthetic ETL Verification",
        "dataset_version": "2B.8.1B.2",
        "source_counts": {
            "children": len(children),
            "registered_users": len(registered_users),
            "firebase_uid_mappings": len(firebase_uid_map) - 1,  # exclude __README__
            "attempts": len(attempts),
            "recommendations": len(recommendations),
            "assessments": len(assessments),
            "baseline_assessments": len(baseline_assessments),
            "activity_sessions": len(activity_sessions),
            "assignment_history": len(assignment_history),
            "provisioning_ops": len(provisioning_ops),
            "audit_logs": len(audit_logs),
        },
        "expected_database_row_counts": {
            "activities": 9,   # 9 core catalog activities
            "users": 14,       # 7 core seed users + 4 registered + 3 child projections
            "firebase_identities": 6,
            "child_profiles": 3,
            "child_support_contexts": 5,  # syn_child_01: 2, syn_child_02: 1, syn_child_03: 2
            "child_goals": 4,             # syn_child_01: 2, syn_child_02: 1, syn_child_03: 1
            "adaptive_recommendations": 3,
            "child_assignments": 4,       # syn_child_01: 2, syn_child_02: 1, syn_child_03: 1
            "assignment_history": 3,
            "activity_sessions": 4,
            "session_processed_events": 0,
            "attempts": 4,
            "baseline_assessments": 2,
            "assessments": 2,
            "provisioning_operations": 2,
            "audit_logs": 3,
        },
        "expected_total_application_rows": 68,  # Sum of all 16 application tables
        "session_status_breakdown": {
            "COMPLETED": 1,
            "IN_PROGRESS": 1,
            "INTERRUPTED": 1,
            "ABANDONED": 1,
        },
        "child_support_categories": {
            "Dyslexia": 1,
            "ADHD": 1,
            "Down Syndrome": 1,
            "Autism Spectrum Disorder": 1,
            "Amblyopia / Visual-Motor": 1,
        },
        "intentional_empty_tables": {
            "session_processed_events": "Intentionally 0 rows in synthetic baseline; event ledger records are dispatched during active session telemetry."
        },
        "entity_relationships": {
            "children": {
                "syn_child_01": {"teacher": "syn_teacher_01", "therapist": "syn_therapist_01", "parent": "syn_parent_01", "support": ["Dyslexia", "ADHD"]},
                "syn_child_02": {"teacher": "syn_teacher_01", "therapist": "syn_therapist_01", "parent": "syn_parent_01", "support": ["Down Syndrome"]},
                "syn_child_03": {"teacher": "syn_teacher_01", "therapist": None, "parent": None, "support": ["Autism Spectrum Disorder", "Amblyopia / Visual-Motor"]},
            },
            "registered_users": {
                "syn_admin_01": "admin",
                "syn_teacher_01": "teacher",
                "syn_therapist_01": "therapist",
                "syn_parent_01": "parent",
            },
            "catalog_activities": [
                "math_counting", "math_money", "math_clock",
                "lit_phonics", "lit_word_match",
                "motor_trace", "motor_draw",
                "vm_fish_tap", "mem_cards"
            ],
        },
        "canonical_entity_checksums": {
            "children_sha256": compute_sha256(json.dumps(children, sort_keys=True).encode("utf-8")),
            "registered_users_sha256": compute_sha256(json.dumps(registered_users, sort_keys=True).encode("utf-8")),
            "attempts_sha256": compute_sha256(json.dumps(attempts, sort_keys=True).encode("utf-8")),
            "recommendations_sha256": compute_sha256(json.dumps(recommendations, sort_keys=True).encode("utf-8")),
            "assessments_sha256": compute_sha256(json.dumps(assessments, sort_keys=True).encode("utf-8")),
            "baseline_assessments_sha256": compute_sha256(json.dumps(baseline_assessments, sort_keys=True).encode("utf-8")),
            "activity_sessions_sha256": compute_sha256(json.dumps(activity_sessions, sort_keys=True).encode("utf-8")),
            "assignment_history_sha256": compute_sha256(json.dumps(assignment_history, sort_keys=True).encode("utf-8")),
            "provisioning_ops_sha256": compute_sha256(json.dumps(provisioning_ops, sort_keys=True).encode("utf-8")),
            "audit_logs_sha256": compute_sha256(json.dumps(audit_logs, sort_keys=True).encode("utf-8")),
            "firebase_uid_map_sha256": compute_sha256(json.dumps(firebase_uid_map, sort_keys=True).encode("utf-8")),
        },
    }

    return store_data, firebase_uid_map, expected_manifest


def write_fixtures() -> Tuple[Path, Path, Path]:
    """Write synthetic fixtures and manifest to disk deterministically."""
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    store_data, uid_map, manifest = generate_synthetic_data()

    store_file = FIXTURE_DIR / "synthetic_store.json"
    uid_file = FIXTURE_DIR / "synthetic_uid_map.json"
    manifest_file = FIXTURE_DIR / "expected_manifest.json"

    store_bytes = json.dumps(store_data, indent=2, sort_keys=True).encode("utf-8")
    uid_bytes = json.dumps(uid_map, indent=2, sort_keys=True).encode("utf-8")

    manifest["source_hashes"] = {
        "synthetic_store_sha256": compute_sha256(store_bytes),
        "synthetic_uid_map_sha256": compute_sha256(uid_bytes),
    }

    manifest_bytes = json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8")

    store_file.write_bytes(store_bytes)
    uid_file.write_bytes(uid_bytes)
    manifest_file.write_bytes(manifest_bytes)

    print(f"[+] Wrote: {store_file} ({len(store_bytes)} bytes, SHA-256: {manifest['source_hashes']['synthetic_store_sha256'][:16]}...)")
    print(f"[+] Wrote: {uid_file} ({len(uid_bytes)} bytes, SHA-256: {manifest['source_hashes']['synthetic_uid_map_sha256'][:16]}...)")
    print(f"[+] Wrote: {manifest_file} ({len(manifest_bytes)} bytes)")

    return store_file, uid_file, manifest_file


if __name__ == "__main__":
    write_fixtures()
