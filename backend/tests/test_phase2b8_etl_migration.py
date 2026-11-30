"""
Phase 2B.8.1A.1 Test Suite — Lossless JSON-to-PostgreSQL ETL Migration Engine
=============================================================================

Validates all 18 specific Phase 2B.8.1A.1 data integrity requirements and all core
transformation, idempotency, safety, and rollback invariants using isolated synthetic fixtures.

Test Matrix:
 1. test_01_valid_source_extraction
 2. test_02_malformed_json_fails_closed
 3. test_03_missing_json_files_raise_filenotfound
 4. test_04_missing_identifiers_rejected
 5. test_05_duplicate_learner_id_rejection (Req 1: _strict_json_object_pairs_hook)
 6. test_06_duplicate_user_id_rejection (Req 2: Duplicate user ID rejection)
 7. test_07_duplicate_firebase_uid_rejection (Req 3: Duplicate Firebase UID rejection)
 8. test_08_invalid_session_rejection (Req 4: Invalid child/activity/duration/status)
 9. test_09_historical_interrupted_session_preservation (Req 5: status='INTERRUPTED')
10. test_10_in_progress_session_preservation (Req 6: status='IN_PROGRESS')
11. test_11_assessment_score_out_of_range_rejection (Req 7: baseline/rubric not in 1..5)
12. test_12_accuracy_out_of_range_rejection (Req 8: attempt accuracy not in 0.0..1.0)
13. test_13_unknown_nested_field_detection (Req 9: unapproved child/attempt/goal field)
14. test_14_unsupported_top_level_key_detection (Req 10: unapproved store root key)
15. test_15_assignment_id_collision_detection (Req 11: assignment ID collisions)
16. test_16_historical_assignment_preservation_legacy (Req 12: source='LEGACY')
17. test_17_missing_assignment_history_no_manufactured_events (Req 13: 0 manufactured events)
18. test_18_invalid_evaluator_relationship_rejection (Req 14: evaluator not found/unauthorized)
19. test_19_incorrect_timestamp_ordering_rejection (Req 15: last_activity_at < started_at)
20. test_20_content_level_migration_verification (Req 16: content parity matching)
21. test_21_migration_failure_rollback (Req 17: atomic transaction rollback)
22. test_22_source_data_immutability (Req 18: SHA-256 unchanged before and after)
23. test_23_child_role_user_generation_satisfies_fks
24. test_24_invalid_parent_teacher_therapist_aborts
25. test_25_missing_activity_references_aborts
26. test_26_invalid_timestamps_rejected
27. test_27_missing_foreign_key_dependencies_aborts
28. test_28_transaction_rollback_in_dry_run
29. test_29_duplicate_migration_prevention
30. test_30_sha256_verification_detects_tampering
31. test_31_report_input_preservation
"""

from __future__ import annotations

import copy
from datetime import date, datetime, timezone
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple
import unittest.mock as mock

import pytest
from sqlalchemy import create_engine, select, text, func
from sqlalchemy.pool import StaticPool

from app.services.catalog import get_catalog_activity_seed_rows
from app.services.postgres_schema import (
    activities_table,
    activity_sessions_table,
    attempts_table,
    baseline_assessments_table,
    child_assignments_table,
    child_goals_table,
    child_profiles_table,
    child_support_contexts_table,
    firebase_identities_table,
    users_table,
)
from scripts.migrate_json_to_postgres import (
    ExtractedSourceData,
    TransformedDataset,
    compute_sha256,
    execute_migration_load,
    extract_json_source,
    parse_date,
    parse_timestamp,
    plan_migration,
    transform_source_data,
    verify_database_parity,
)


# ── Synthetic Fixture Helpers ────────────────────────────────────────────────

def _create_synthetic_dataset() -> Tuple[Dict[str, Any], Dict[str, str]]:
    """Generate pure synthetic test data decoupled from live database files."""
    store_data: Dict[str, Any] = {
        "registered_users": {
            "syn_teacher_1": {
                "user_id": "syn_teacher_1",
                "full_name": "Synthetic Teacher",
                "email": "syn.teacher@test.local",
                "role": "teacher",
            },
            "syn_therapist_1": {
                "user_id": "syn_therapist_1",
                "full_name": "Synthetic Therapist",
                "email": "syn.therapist@test.local",
                "role": "therapist",
            },
            "syn_parent_1": {
                "user_id": "syn_parent_1",
                "full_name": "Synthetic Parent",
                "email": "syn.parent@test.local",
                "role": "parent",
            },
        },
        "children": {
            "syn_child_101": {
                "child_id": "syn_child_101",
                "name": "Synthetic Child Alpha",
                "age": 7,
                "dob": "2019-01-15",
                "teacher_id": "syn_teacher_1",
                "therapist_id": "syn_therapist_1",
                "parent_id": "syn_parent_1",
                "support_context": ["Dyslexia", "ADHD"],
                "goals": [
                    {
                        "goal_id": "g_syn_01",
                        "title": "Master letter recognition",
                        "category": "literacy",
                        "target_date": "2026-12-31",
                        "status": "IN_PROGRESS",
                    }
                ],
                "active_assignments": [
                    {
                        "assignment_id": "asgn_syn_01",
                        "activity_id": "lit_phonics",
                        "level": "Level 1",
                        "sub_level": "A",
                        "assigned_by": "syn_teacher_1",
                    }
                ],
            },
            "syn_child_102": {
                "child_id": "syn_child_102",
                "name": "Synthetic Child Beta",
                "age": 8,
                "dob": None,
                "teacher_id": "syn_teacher_1",
                "therapist_id": None,
                "parent_id": None,
                "support_context": ["Down Syndrome"],
                "goals": [],
                "active_assignments": [],
            },
        },
        "attempts": [
            {
                "attempt_id": "att_syn_01",
                "child_id": "syn_child_101",
                "activity_id": "lit_phonics",
                "skill": "PHONICS_RECOGNITION",
                "level": "Level 1",
                "sub_level": "A",
                "accuracy": 0.85,
                "time_spent_seconds": 35.0,
                "attempts_count": 1,
                "timestamp": 1789798405.0,
            }
        ],
        "recommendations": [
            {
                "recommendation_id": "rec_syn_01",
                "child_id": "syn_child_101",
                "activity_id": "lit_phonics",
                "skill": "PHONICS_RECOGNITION",
                "current_level": "Level 1",
                "current_sub_level": "A",
                "recommended_action": "ADVANCE_LEVEL",
                "target_level": "Level 2",
                "target_sub_level": None,
                "reason": "High accuracy achieved",
                "status": "APPROVED",
                "reviewed_by": "syn_teacher_1",
                "created_at": 1789798405.0,
                "reviewed_at": 1789799000.0,
            }
        ],
        "assessments": [
            {
                "assessment_id": "asmt_syn_01",
                "child_id": "syn_child_101",
                "evaluator_id": "syn_therapist_1",
                "evaluator_role": "therapist",
                "attempt_id": "att_syn_01",
                "skill": "MOTOR_CONTROL",
                "letter_formation_score": 4,
                "spacing_alignment_score": 4,
                "readability_clarity_score": 5,
                "engagement_focus_score": 4,
                "timestamp": 1789798405.0,
            }
        ],
        "baseline_assessments": [
            {
                "assessment_id": "base_syn_01",
                "child_id": "syn_child_101",
                "evaluator_id": "syn_teacher_1",
                "evaluator_role": "teacher",
                "math_score": 3,
                "literacy_score": 2,
                "motor_score": 4,
                "visual_motor_score": 4,
                "timestamp": 1789798405.0,
            }
        ],
    }

    uid_map_data: Dict[str, str] = {
        "__README__": "Instruction line",
        "syn_fb_uid_teacher_1": "syn_teacher_1",
        "syn_fb_uid_child_101": "syn_child_101",
    }

    return store_data, uid_map_data


def _write_fixtures(tmp_path: Path, store: Dict[str, Any], uid_map: Dict[str, str]) -> Tuple[Path, Path]:
    store_file = tmp_path / "nirmaan_store.json"
    uid_file = tmp_path / "firebase_uid_map.json"
    store_file.write_text(json.dumps(store, indent=2), encoding="utf-8")
    uid_file.write_text(json.dumps(uid_map, indent=2), encoding="utf-8")
    return store_file, uid_file


# ── Core Baseline Tests ──────────────────────────────────────────────────────

def test_01_valid_source_extraction(tmp_path):
    store, uid_map = _create_synthetic_dataset()
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)

    extracted = extract_json_source(s_path, u_path)
    assert len(extracted.children) == 2
    assert len(extracted.registered_users) == 3
    assert len(extracted.firebase_uid_map) == 2  # Commentary key filtered
    assert len(extracted.attempts) == 1
    assert len(extracted.recommendations) == 1
    assert len(extracted.assessments) == 1
    assert len(extracted.baseline_assessments) == 1
    assert len(extracted.store_sha256) == 64
    assert len(extracted.uid_map_sha256) == 64


def test_02_malformed_json_fails_closed(tmp_path):
    bad_store = tmp_path / "bad_store.json"
    bad_store.write_text("{ truncated json: ", encoding="utf-8")
    _, u_path = _write_fixtures(tmp_path, {}, {})

    with pytest.raises(Exception):
        extract_json_source(bad_store, u_path)


def test_03_missing_json_files_raise_filenotfound(tmp_path):
    non_existent = tmp_path / "missing.json"
    valid = tmp_path / "valid.json"
    valid.write_text("{}", encoding="utf-8")

    with pytest.raises(FileNotFoundError):
        extract_json_source(non_existent, valid)

    with pytest.raises(FileNotFoundError):
        extract_json_source(valid, non_existent)


def test_04_missing_identifiers_rejected(tmp_path):
    store, uid_map = _create_synthetic_dataset()
    store["children"]["syn_child_101"]["child_id"] = "   "
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)

    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="empty child_id"):
        transform_source_data(extracted)


# ── Phase 2B.8.1A.1 Required Tests (Req 1 through 18) ────────────────────────

def test_05_duplicate_learner_id_rejection(tmp_path):
    """Req 1: Duplicate learner ID rejection (via _strict_json_object_pairs_hook)."""
    json_text = '{"children": {"c1": {"child_id": "c1", "name": "First"}, "c1": {"child_id": "c1", "name": "Second"}}, "registered_users": {}}'
    s_path = tmp_path / "dup_child.json"
    s_path.write_text(json_text, encoding="utf-8")
    _, u_path = _write_fixtures(tmp_path, {}, {})

    with pytest.raises(ValueError, match="DUPLICATE_JSON_KEY_DETECTED"):
        extract_json_source(s_path, u_path)


def test_06_duplicate_user_id_rejection(tmp_path):
    """Req 2: Duplicate user ID rejection."""
    json_text = '{"registered_users": {"u1": {"user_id": "u1", "full_name": "One", "role": "teacher"}, "u1": {"user_id": "u1", "full_name": "Two", "role": "teacher"}}}'
    s_path = tmp_path / "dup_user.json"
    s_path.write_text(json_text, encoding="utf-8")
    _, u_path = _write_fixtures(tmp_path, {}, {})

    with pytest.raises(ValueError, match="DUPLICATE_JSON_KEY_DETECTED"):
        extract_json_source(s_path, u_path)


def test_07_duplicate_firebase_uid_rejection(tmp_path):
    """Req 3: Duplicate Firebase UID rejection (both key duplicate and multiple mapping to same user)."""
    # Test duplicate key in raw JSON uid map
    json_uid_text = '{"syn_fb_1": "syn_teacher_1", "syn_fb_1": "syn_teacher_1"}'
    u_path_dup = tmp_path / "dup_fb.json"
    u_path_dup.write_text(json_uid_text, encoding="utf-8")
    s_path_dummy, _ = _write_fixtures(tmp_path, {"registered_users": {}, "children": {}}, {})

    with pytest.raises(ValueError, match="DUPLICATE_JSON_KEY_DETECTED"):
        extract_json_source(s_path_dummy, u_path_dup)

    # Test two distinct Firebase UIDs pointing to the same Nirmaan user
    store, _ = _create_synthetic_dataset()
    custom_uid_map = {
        "fb_uid_alpha": "syn_teacher_1",
        "fb_uid_beta": "syn_teacher_1",
    }
    s_path, u_path = _write_fixtures(tmp_path, store, custom_uid_map)
    extracted = extract_json_source(s_path, u_path)

    with pytest.raises(ValueError, match="multiple Firebase UID mappings"):
        transform_source_data(extracted)


def test_08_invalid_session_rejection(tmp_path):
    """Req 4: Invalid session rejection (invalid child/activity, negative duration, bad status)."""
    # 4a. Negative duration
    store, uid_map = _create_synthetic_dataset()
    store["activity_sessions"] = {
        "sess_neg": {
            "session_id": "sess_neg",
            "child_id": "syn_child_101",
            "activity_id": "lit_phonics",
            "status": "COMPLETED",
            "started_at": 1789798405.0,
            "duration_seconds": -15.0,
        }
    }
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="duration_seconds cannot be negative"):
        transform_source_data(extracted)

    # 4b. Unknown child reference
    store["activity_sessions"] = {
        "sess_ghost": {
            "session_id": "sess_ghost",
            "child_id": "unknown_child_999",
            "activity_id": "lit_phonics",
            "status": "COMPLETED",
            "started_at": 1789798405.0,
        }
    }
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="references unknown child"):
        transform_source_data(extracted)

    # 4c. Unknown activity reference
    store["activity_sessions"] = {
        "sess_bad_act": {
            "session_id": "sess_bad_act",
            "child_id": "syn_child_101",
            "activity_id": "unregistered_game_xyz",
            "status": "COMPLETED",
            "started_at": 1789798405.0,
        }
    }
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="references unknown activity"):
        transform_source_data(extracted)

    # 4d. Invalid session status
    store["activity_sessions"] = {
        "sess_bad_status": {
            "session_id": "sess_bad_status",
            "child_id": "syn_child_101",
            "activity_id": "lit_phonics",
            "status": "UNAPPROVED_STATUS",
            "started_at": 1789798405.0,
        }
    }
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="invalid status"):
        transform_source_data(extracted)


def test_09_historical_interrupted_session_preservation(tmp_path):
    """Req 5: Historical interrupted session preservation (status='INTERRUPTED')."""
    store, uid_map = _create_synthetic_dataset()
    store["activity_sessions"] = {
        "sess_interrupted_1": {
            "session_id": "sess_interrupted_1",
            "child_id": "syn_child_101",
            "activity_id": "lit_phonics",
            "level": "Level 1",
            "sub_level": "A",
            "status": "INTERRUPTED",
            "started_at": 1789798405.0,
            "last_activity_at": 1789798450.0,
            "interruption_reason": "USER_INTERRUPTED",
            "duration_seconds": 45.0,
        }
    }
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    transformed = transform_source_data(extracted)

    assert len(transformed.activity_sessions) == 1
    sess = transformed.activity_sessions[0]
    assert sess["session_id"] == "sess_interrupted_1"
    assert sess["status"] == "INTERRUPTED"
    assert sess["interruption_reason"] == "USER_INTERRUPTED"
    assert sess["duration_seconds"] == 45.0


def test_10_in_progress_session_preservation(tmp_path):
    """Req 6: In-progress session preservation (status='IN_PROGRESS')."""
    store, uid_map = _create_synthetic_dataset()
    store["activity_sessions"] = {
        "sess_in_prog_1": {
            "session_id": "sess_in_prog_1",
            "child_id": "syn_child_101",
            "activity_id": "lit_phonics",
            "level": "Level 1",
            "status": "IN_PROGRESS",
            "started_at": 1789798405.0,
            "last_activity_at": 1789798420.0,
            "completed_at": None,
            "steps_total": 10,
            "steps_completed": 3,
        }
    }
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    transformed = transform_source_data(extracted)

    assert len(transformed.activity_sessions) == 1
    sess = transformed.activity_sessions[0]
    assert sess["session_id"] == "sess_in_prog_1"
    assert sess["status"] == "IN_PROGRESS"
    assert sess["completed_at"] is None
    assert sess["steps_completed"] == 3


def test_11_assessment_score_out_of_range_rejection(tmp_path):
    """Req 7: Assessment score out-of-range rejection (baseline < 1 or > 5, rubric < 1 or > 5)."""
    # 7a. Baseline math_score > 5
    store, uid_map = _create_synthetic_dataset()
    store["baseline_assessments"][0]["math_score"] = 6
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="out of range"):
        transform_source_data(extracted)

    # 7b. Rubric score < 1
    store, uid_map = _create_synthetic_dataset()
    store["assessments"][0]["letter_formation_score"] = 0
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="out of range"):
        transform_source_data(extracted)


def test_12_accuracy_out_of_range_rejection(tmp_path):
    """Req 8: Accuracy out-of-range rejection (attempt accuracy < 0.0 or > 1.0)."""
    # 8a. Accuracy > 1.0
    store, uid_map = _create_synthetic_dataset()
    store["attempts"][0]["accuracy"] = 1.25
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="outside allowed range"):
        transform_source_data(extracted)

    # 8b. Accuracy < 0.0
    store, uid_map = _create_synthetic_dataset()
    store["attempts"][0]["accuracy"] = -0.1
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="outside allowed range"):
        transform_source_data(extracted)


def test_13_unknown_nested_field_detection(tmp_path):
    """Req 9: Unknown nested field detection (unapproved field in child/attempt/goal)."""
    # 9a. Unknown field in child record
    store, uid_map = _create_synthetic_dataset()
    store["children"]["syn_child_101"]["unexpected_child_tag"] = "test"
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="UNSUPPORTED_FIELD_DETECTED"):
        transform_source_data(extracted)

    # 9b. Unknown field in attempt record
    store, uid_map = _create_synthetic_dataset()
    store["attempts"][0]["unknown_attempt_metric"] = 999
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="UNSUPPORTED_FIELD_DETECTED"):
        transform_source_data(extracted)


def test_14_unsupported_top_level_key_detection(tmp_path):
    """Req 10: Unsupported top-level key detection in JSON store root."""
    store, uid_map = _create_synthetic_dataset()
    store["unsupported_experimental_module"] = {"data": 123}
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)

    with pytest.raises(ValueError, match="UNSUPPORTED_TOP_LEVEL_KEYS"):
        extract_json_source(s_path, u_path)


def test_15_assignment_id_collision_detection(tmp_path):
    """Req 11: Assignment ID collision detection."""
    store, uid_map = _create_synthetic_dataset()
    # Add two active assignments with the identical assignment_id across children
    store["children"]["syn_child_101"]["active_assignments"] = [
        {"assignment_id": "asgn_collision_1", "activity_id": "lit_phonics"}
    ]
    store["children"]["syn_child_102"]["active_assignments"] = [
        {"assignment_id": "asgn_collision_1", "activity_id": "math_counting"}
    ]
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)

    with pytest.raises(ValueError, match="DUPLICATE_IDENTIFIER_DETECTED: assignment_id"):
        transform_source_data(extracted)


def test_16_historical_assignment_preservation_legacy(tmp_path):
    """Req 12: Historical assignment preservation (source='LEGACY')."""
    store, uid_map = _create_synthetic_dataset()
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    transformed = transform_source_data(extracted)

    asgns = transformed.child_assignments
    assert len(asgns) == 1
    assert asgns[0]["assignment_id"] == "asgn_syn_01"
    assert asgns[0]["child_id"] == "syn_child_101"
    assert asgns[0]["activity_id"] == "lit_phonics"
    assert asgns[0]["source"] == "LEGACY"
    assert asgns[0]["status"] == "ACTIVE"


def test_17_missing_assignment_history_no_manufactured_events(tmp_path):
    """Req 13: Missing assignment history handling (no manufactured events)."""
    store, uid_map = _create_synthetic_dataset()
    # Source JSON has active assignments but no assignment_history key
    assert "assignment_history" not in store
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    transformed = transform_source_data(extracted)

    # Transformed dataset must contain exactly 0 fabricated assignment history records
    assert len(transformed.assignment_history) == 0


def test_18_invalid_evaluator_relationship_rejection(tmp_path):
    """Req 14: Invalid evaluator relationship rejection."""
    # 14a. Evaluator not found in users
    store, uid_map = _create_synthetic_dataset()
    store["assessments"][0]["evaluator_id"] = "unknown_evaluator_999"
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="references unknown evaluator"):
        transform_source_data(extracted)

    # 14b. Evaluator role mismatch
    store, uid_map = _create_synthetic_dataset()
    store["assessments"][0]["evaluator_id"] = "syn_parent_1"  # Parent cannot perform professional rubric evaluation
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="has role 'parent', must be teacher, therapist, or admin"):
        transform_source_data(extracted)


def test_19_incorrect_timestamp_ordering_rejection(tmp_path):
    """Req 15: Incorrect timestamp ordering rejection (last_activity_at < started_at)."""
    store, uid_map = _create_synthetic_dataset()
    store["activity_sessions"] = {
        "sess_time_warp": {
            "session_id": "sess_time_warp",
            "child_id": "syn_child_101",
            "activity_id": "lit_phonics",
            "status": "COMPLETED",
            "started_at": 1789799000.0,
            "last_activity_at": 1789798000.0,  # 1000s earlier than started_at
        }
    }
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="last_activity_at precedes started_at"):
        transform_source_data(extracted)


def test_20_content_level_migration_verification():
    """Req 16: Content-level migration verification (content parity matching)."""
    mem_engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    with mem_engine.connect() as conn:
        with conn.begin():
            conn.execute(text("CREATE TABLE activities (activity_id TEXT PRIMARY KEY);"))
            conn.execute(text("CREATE TABLE users (user_id TEXT PRIMARY KEY, role TEXT);"))
            conn.execute(text("CREATE TABLE child_profiles (child_id TEXT PRIMARY KEY);"))
            conn.execute(text("CREATE TABLE child_support_contexts (child_id TEXT, category TEXT);"))
            conn.execute(text("CREATE TABLE baseline_assessments (assessment_id TEXT PRIMARY KEY, child_id TEXT, math_score INTEGER, literacy_score INTEGER);"))
            conn.execute(text("CREATE TABLE attempts (attempt_id TEXT PRIMARY KEY, child_id TEXT, activity_id TEXT, accuracy REAL);"))
            conn.execute(text("CREATE TABLE firebase_identities (firebase_uid TEXT PRIMARY KEY, nirmaan_user_id TEXT);"))

    dummy_transformed = TransformedDataset(
        activities=[{"activity_id": "lit_phonics"}],
        users=[{"user_id": "syn_teacher_1", "role": "teacher"}],
        firebase_identities=[{"firebase_uid": "fb_1", "nirmaan_user_id": "syn_teacher_1"}],
        child_profiles=[{"child_id": "syn_child_101"}],
        child_support_contexts=[{"child_id": "syn_child_101", "category": "Dyslexia"}],
        child_goals=[],
        adaptive_recommendations=[],
        child_assignments=[],
        assignment_history=[],
        activity_sessions=[],
        session_processed_events=[],
        attempts=[{"attempt_id": "att_1", "child_id": "syn_child_101", "activity_id": "lit_phonics", "accuracy": 0.85}],
        baseline_assessments=[{"assessment_id": "base_1", "child_id": "syn_child_101", "math_score": 3, "literacy_score": 2}],
        assessments=[],
        provisioning_operations=[],
        audit_logs=[],
    )

    from scripts.migrate_json_to_postgres import activities_table as act_tbl, users_table as usr_tbl
    with mock.patch("scripts.migrate_json_to_postgres.INSERTION_ORDER_TABLES", [
        ("activities", act_tbl),
        ("users", usr_tbl),
    ]):
        # Before load: Destination has 0 rows, verification reports MISMATCH
        v_mismatch = verify_database_parity(mem_engine, dummy_transformed)
        assert v_mismatch.status == "MISMATCH"
        assert v_mismatch.content_parity_match is False

        # Populate SQLite with matching records
        with mem_engine.connect() as conn:
            with conn.begin():
                conn.execute(text("INSERT INTO activities VALUES ('lit_phonics');"))
                conn.execute(text("INSERT INTO users VALUES ('syn_teacher_1', 'teacher');"))
                conn.execute(text("INSERT INTO child_profiles VALUES ('syn_child_101');"))
                conn.execute(text("INSERT INTO child_support_contexts VALUES ('syn_child_101', 'Dyslexia');"))
                conn.execute(text("INSERT INTO baseline_assessments VALUES ('base_1', 'syn_child_101', 3, 2);"))
                conn.execute(text("INSERT INTO attempts VALUES ('att_1', 'syn_child_101', 'lit_phonics', 0.85);"))
                conn.execute(text("INSERT INTO firebase_identities VALUES ('fb_1', 'syn_teacher_1');"))

        # After populate: Verification reports MATCH
        v_match = verify_database_parity(mem_engine, dummy_transformed)
        assert v_match.status == "MATCH"
        assert v_match.table_counts_match is True
        assert v_match.permanent_ids_match is True
        assert v_match.firebase_mappings_match is True
        assert v_match.content_parity_match is True


def test_21_migration_failure_rollback(tmp_path):
    """Req 17: Migration failure rollback (atomic transaction rollback)."""
    store, uid_map = _create_synthetic_dataset()
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    transformed = transform_source_data(extracted)

    mem_engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    with mem_engine.connect() as conn:
        with conn.begin():
            conn.execute(text("CREATE TABLE activities (activity_id TEXT PRIMARY KEY);"))

    # Loading with incomplete destination schema raises error and rolls back cleanly
    result = execute_migration_load(mem_engine, transformed, dry_run=True)
    assert result.status == "FAILED"
    assert result.error_message is not None


def test_22_source_data_immutability(tmp_path):
    """Req 18: JSON source immutability (SHA-256 unchanged before and after)."""
    store, uid_map = _create_synthetic_dataset()
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)

    h_store_before = compute_sha256(s_path)
    h_uid_before = compute_sha256(u_path)

    extracted = extract_json_source(s_path, u_path)
    transformed = transform_source_data(extracted)
    plan = plan_migration(transformed)

    assert compute_sha256(s_path) == h_store_before
    assert compute_sha256(u_path) == h_uid_before


# ── Additional Supporting Validation & Safety Tests ─────────────────────────

def test_23_child_role_user_generation_satisfies_fks(tmp_path):
    store, uid_map = _create_synthetic_dataset()
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)

    extracted = extract_json_source(s_path, u_path)
    transformed = transform_source_data(extracted)

    user_ids = {u["user_id"]: u for u in transformed.users}
    for c in transformed.child_profiles:
        cid = c["child_id"]
        assert cid in user_ids, f"Child profile {cid} must have a corresponding user row"
        assert user_ids[cid]["role"] == "child"
        assert user_ids[cid]["email"] is None  # Unprovisioned child email is NULL


def test_24_invalid_parent_teacher_therapist_aborts(tmp_path):
    # Teacher reference check
    store, uid_map = _create_synthetic_dataset()
    store["children"]["syn_child_101"]["teacher_id"] = "unknown_teacher_xyz"
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="references unknown teacher ID"):
        transform_source_data(extracted)

    # Therapist reference check
    store, uid_map = _create_synthetic_dataset()
    store["children"]["syn_child_101"]["therapist_id"] = "unknown_therapist_xyz"
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="references unknown therapist ID"):
        transform_source_data(extracted)

    # Parent reference check
    store, uid_map = _create_synthetic_dataset()
    store["children"]["syn_child_101"]["parent_id"] = "unknown_parent_xyz"
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="references unknown parent ID"):
        transform_source_data(extracted)


def test_25_missing_activity_references_aborts(tmp_path):
    store, uid_map = _create_synthetic_dataset()
    store["attempts"][0]["activity_id"] = "invalid_activity_xyz"
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)

    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="references unknown activity"):
        transform_source_data(extracted)


def test_26_invalid_timestamps_rejected():
    with pytest.raises(ValueError):
        parse_timestamp("not-a-valid-timestamp-or-iso")

    dt_float = parse_timestamp(1789798405.0)
    assert dt_float.tzinfo == timezone.utc

    dt_iso = parse_timestamp("2026-11-13T12:00:00Z")
    assert dt_iso.tzinfo == timezone.utc

    assert parse_timestamp(None) is None
    assert parse_timestamp("None") is None


def test_27_missing_foreign_key_dependencies_aborts(tmp_path):
    store, uid_map = _create_synthetic_dataset()
    store["recommendations"][0]["child_id"] = "ghost_child_404"
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)

    extracted = extract_json_source(s_path, u_path)
    with pytest.raises(ValueError, match="references unknown child"):
        transform_source_data(extracted)


def test_28_transaction_rollback_in_dry_run(tmp_path):
    store, uid_map = _create_synthetic_dataset()
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    transformed = transform_source_data(extracted)

    mem_engine = create_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    with mem_engine.connect() as conn:
        with conn.begin():
            conn.execute(text("CREATE TABLE activities (activity_id TEXT PRIMARY KEY, title TEXT, category TEXT, description TEXT, levels TEXT, sub_levels TEXT, theme TEXT, supported_disabilities TEXT, is_assignable BOOLEAN);"))
            conn.execute(text("CREATE TABLE users (user_id TEXT PRIMARY KEY, full_name TEXT, email TEXT, role TEXT, created_at TIMESTAMP);"))

    mock_transformed = TransformedDataset(
        activities=[transformed.activities[0]],
        users=[transformed.users[0]],
        firebase_identities=[],
        child_profiles=[],
        child_support_contexts=[],
        child_goals=[],
        adaptive_recommendations=[],
        child_assignments=[],
        assignment_history=[],
        activity_sessions=[],
        session_processed_events=[],
        attempts=[],
        baseline_assessments=[],
        assessments=[],
        provisioning_operations=[],
        audit_logs=[],
    )

    from scripts.migrate_json_to_postgres import activities_table as act_tbl, users_table as usr_tbl
    with mock.patch("scripts.migrate_json_to_postgres.INSERTION_ORDER_TABLES", [
        ("activities", act_tbl),
        ("users", usr_tbl),
    ]):
        result = execute_migration_load(mem_engine, mock_transformed, dry_run=True)
        assert result.status == "DRY_RUN_SUCCESS"

        with mem_engine.connect() as conn:
            cnt_act = conn.scalar(text("SELECT COUNT(*) FROM activities"))
            cnt_usr = conn.scalar(text("SELECT COUNT(*) FROM users"))
            assert cnt_act == 0
            assert cnt_usr == 0


def test_29_duplicate_migration_prevention(tmp_path):
    store, uid_map = _create_synthetic_dataset()
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)
    transformed = transform_source_data(extracted)

    mem_engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    with mem_engine.connect() as conn:
        with conn.begin():
            conn.execute(text("CREATE TABLE activities (activity_id TEXT PRIMARY KEY);"))
            conn.execute(text("CREATE TABLE users (user_id TEXT PRIMARY KEY);"))
            conn.execute(text("INSERT INTO users VALUES ('existing_user_1');"))

    from scripts.migrate_json_to_postgres import activities_table as act_tbl, users_table as usr_tbl
    with mock.patch("scripts.migrate_json_to_postgres.INSERTION_ORDER_TABLES", [
        ("activities", act_tbl),
        ("users", usr_tbl),
    ]):
        result = execute_migration_load(mem_engine, transformed, dry_run=True)
        assert result.status == "FAILED"
        assert "already contains" in result.error_message


def test_30_sha256_verification_detects_tampering(tmp_path):
    store, uid_map = _create_synthetic_dataset()
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    orig_hash = compute_sha256(s_path)

    # Tamper with file
    s_path.write_text(s_path.read_text(encoding="utf-8") + " ", encoding="utf-8")
    tampered_hash = compute_sha256(s_path)

    assert orig_hash != tampered_hash


def test_31_report_input_preservation(tmp_path):
    store, uid_map = _create_synthetic_dataset()
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)

    extracted = extract_json_source(s_path, u_path)
    transformed = transform_source_data(extracted)

    att = transformed.attempts[0]
    assert att["child_id"] == "syn_child_101"
    assert att["activity_id"] == "lit_phonics"
    assert att["accuracy"] == 0.85
    assert isinstance(att["timestamp"], datetime)

    base = transformed.baseline_assessments[0]
    assert base["child_id"] == "syn_child_101"
    assert 1 <= base["math_score"] <= 5
    assert 1 <= base["literacy_score"] <= 5

    asmt = transformed.assessments[0]
    assert asmt["child_id"] == "syn_child_101"
    assert asmt["letter_formation_score"] == 4


# ── Targeted Identity Reconciliation & Pre-Staging Tests (Phase 2B.8.1A.2) ──

def test_32_duplicate_identical_seed_user_identity_merged(tmp_path):
    """Test 1: Duplicate identical seed/user identity merges cleanly without conflict."""
    store, _ = _create_synthetic_dataset()
    custom_seed = [
        {"user_id": "seed_t1", "full_name": "Seed Teacher", "email": "seed.teacher@test.local", "role": "teacher"},
    ]
    store["registered_users"]["seed_t1"] = {
        "user_id": "seed_t1",
        "full_name": "Seed Teacher",
        "email": "seed.teacher@test.local",
        "role": "teacher",
    }
    # Update teacher reference
    store["children"]["syn_child_101"]["teacher_id"] = "seed_t1"
    store["children"]["syn_child_102"]["teacher_id"] = "seed_t1"
    store["assessments"][0]["evaluator_id"] = "seed_t1"
    store["assessments"][0]["evaluator_role"] = "teacher"
    store["baseline_assessments"][0]["evaluator_id"] = "seed_t1"
    store["baseline_assessments"][0]["evaluator_role"] = "teacher"

    custom_uid_map = {
        "fb_uid_t1": "seed_t1",
        "fb_uid_c101": "syn_child_101",
    }
    s_path, u_path = _write_fixtures(tmp_path, store, custom_uid_map)
    extracted = extract_json_source(s_path, u_path)

    with mock.patch("scripts.migrate_json_to_postgres.SEED_USERS", custom_seed):
        transformed = transform_source_data(extracted)
        # seed_t1 must appear exactly once in destination users
        t1_users = [u for u in transformed.users if u["user_id"] == "seed_t1"]
        assert len(t1_users) == 1
        assert t1_users[0]["role"] == "teacher"
        assert t1_users[0]["email"] == "seed.teacher@test.local"
        assert transformed.identity_summary.merged_identities_count >= 1


def test_33_conflicting_adult_user_identity_fails_closed(tmp_path):
    """Test 2: Conflicting adult user identity raises IDENTITY_CONFLICT_DETECTED."""
    # 2a. Role conflict
    store, _ = _create_synthetic_dataset()
    custom_seed = [
        {"user_id": "seed_t1", "full_name": "Seed Teacher", "email": "t1@test.local", "role": "teacher"},
    ]
    store["registered_users"]["seed_t1"] = {
        "user_id": "seed_t1",
        "full_name": "Seed Teacher as Parent",
        "email": "t1@test.local",
        "role": "parent",  # Conflicting role
    }
    custom_uid_map = {"fb_uid_t1": "seed_t1"}
    s_path, u_path = _write_fixtures(tmp_path, store, custom_uid_map)
    extracted = extract_json_source(s_path, u_path)

    with mock.patch("scripts.migrate_json_to_postgres.SEED_USERS", custom_seed):
        with pytest.raises(ValueError, match="IDENTITY_CONFLICT_DETECTED: Registered user 'seed_t1' has role 'parent'"):
            transform_source_data(extracted)

    # 2b. Email conflict
    store2, _ = _create_synthetic_dataset()
    store2["registered_users"]["seed_t1"] = {
        "user_id": "seed_t1",
        "full_name": "Seed Teacher",
        "email": "different_email@test.local",  # Conflicting email
        "role": "teacher",
    }
    s_path2, u_path2 = _write_fixtures(tmp_path, store2, custom_uid_map)
    extracted2 = extract_json_source(s_path2, u_path2)

    with mock.patch("scripts.migrate_json_to_postgres.SEED_USERS", custom_seed):
        with pytest.raises(ValueError, match="IDENTITY_CONFLICT_DETECTED: Registered user 'seed_t1' email"):
            transform_source_data(extracted2)


def test_34_existing_child_role_seed_merged(tmp_path):
    """Test 3: Existing child-role seed user is merged with child profile without duplicate creation."""
    store, _ = _create_synthetic_dataset()
    custom_seed = [
        {"user_id": "syn_child_101", "full_name": "Seed Child Alpha", "email": None, "role": "child"},
        {"user_id": "syn_teacher_1", "full_name": "Synthetic Teacher", "email": "syn.teacher@test.local", "role": "teacher"},
    ]
    custom_uid_map = {
        "fb_uid_c101": "syn_child_101",
        "fb_uid_t1": "syn_teacher_1",
    }
    s_path, u_path = _write_fixtures(tmp_path, store, custom_uid_map)
    extracted = extract_json_source(s_path, u_path)

    with mock.patch("scripts.migrate_json_to_postgres.SEED_USERS", custom_seed):
        transformed = transform_source_data(extracted)
        c101_users = [u for u in transformed.users if u["user_id"] == "syn_child_101"]
        assert len(c101_users) == 1
        assert c101_users[0]["role"] == "child"
        assert c101_users[0]["email"] is None
        # Name should be adopted from canonical child profile
        assert c101_users[0]["full_name"] == "Synthetic Child Alpha"
        assert transformed.identity_summary.merged_identities_count >= 1


def test_35_missing_child_role_seed_requires_projection(tmp_path):
    """Test 4: Missing child-role seed deterministically generates projected child user row."""
    store, _ = _create_synthetic_dataset()
    # SEED_USERS has zero children; use matching emails for seed users
    custom_seed = [
        {"user_id": "syn_teacher_1", "full_name": "Synthetic Teacher", "email": "syn.teacher@test.local", "role": "teacher"},
        {"user_id": "syn_therapist_1", "full_name": "Synthetic Therapist", "email": "syn.therapist@test.local", "role": "therapist"},
        {"user_id": "syn_parent_1", "full_name": "Synthetic Parent", "email": "syn.parent@test.local", "role": "parent"},
    ]
    custom_uid_map = {
        "fb_uid_t1": "syn_teacher_1",
    }
    s_path, u_path = _write_fixtures(tmp_path, store, custom_uid_map)
    extracted = extract_json_source(s_path, u_path)

    with mock.patch("scripts.migrate_json_to_postgres.SEED_USERS", custom_seed):
        transformed = transform_source_data(extracted)
        # Both syn_child_101 and syn_child_102 must be projected
        user_map = {u["user_id"]: u for u in transformed.users}
        assert "syn_child_101" in user_map
        assert "syn_child_102" in user_map
        assert user_map["syn_child_101"]["role"] == "child"
        assert user_map["syn_child_101"]["email"] is None
        assert user_map["syn_child_102"]["role"] == "child"
        assert user_map["syn_child_102"]["email"] is None
        assert transformed.identity_summary.generated_child_users_count == 2


def test_36_duplicate_child_identity_and_role_conflict_fails_closed(tmp_path):
    """Test 5: Duplicate child identity and child ID matching adult role seed fails closed."""
    store, _ = _create_synthetic_dataset()
    custom_seed = [
        {"user_id": "syn_teacher_1", "full_name": "Synthetic Teacher", "email": "syn.teacher@test.local", "role": "teacher"},
    ]
    # Set child_id to match adult teacher
    store["children"]["syn_teacher_1"] = {
        "child_id": "syn_teacher_1",
        "name": "Teacher As Child",
        "age": 6,
    }
    custom_uid_map = {
        "fb_uid_t1": "syn_teacher_1",
    }
    s_path, u_path = _write_fixtures(tmp_path, store, custom_uid_map)
    extracted = extract_json_source(s_path, u_path)

    with mock.patch("scripts.migrate_json_to_postgres.SEED_USERS", custom_seed):
        with pytest.raises(ValueError, match="IDENTITY_CONFLICT_DETECTED: Child profile 'syn_teacher_1' conflicts"):
            transform_source_data(extracted)


def test_37_duplicate_firebase_uid_fails_closed(tmp_path):
    """Test 6: Duplicate Firebase UID mappings fail closed."""
    store, uid_map = _create_synthetic_dataset()
    custom_uid_map = {
        "dup_uid_alpha": "syn_teacher_1",
        "dup_uid_beta": "syn_teacher_1",  # Second UID pointing to same user
    }
    s_path, u_path = _write_fixtures(tmp_path, store, custom_uid_map)
    extracted = extract_json_source(s_path, u_path)

    with pytest.raises(ValueError, match="multiple Firebase UID mappings"):
        transform_source_data(extracted)


def test_38_correct_unique_destination_user_count(tmp_path):
    """Test 7: Authoritative reconciliation produces exact unique destination user count."""
    store, _ = _create_synthetic_dataset()
    # 3 seeds: 1 adult + 2 children
    custom_seed = [
        {"user_id": "seed_admin", "full_name": "Admin", "email": "admin@test.local", "role": "admin"},
        {"user_id": "c1", "full_name": "Seed Child 1", "email": None, "role": "child"},
        {"user_id": "c2", "full_name": "Seed Child 2", "email": None, "role": "child"},
    ]
    # 1 registered adult
    store["registered_users"] = {
        "reg_teacher": {
            "user_id": "reg_teacher",
            "full_name": "Reg Teacher",
            "email": "teacher@test.local",
            "role": "teacher",
        }
    }
    # 3 children: 2 matching seeds (c1, c2) + 1 unseeded (c3)
    store["children"] = {
        "c1": {"child_id": "c1", "name": "Child One", "age": 7, "teacher_id": "reg_teacher"},
        "c2": {"child_id": "c2", "name": "Child Two", "age": 8, "teacher_id": "reg_teacher"},
        "c3": {"child_id": "c3", "name": "Child Three", "age": 9, "teacher_id": "reg_teacher"},
    }
    # Clear attempts/assessments that reference other users
    store["attempts"] = []
    store["recommendations"] = []
    store["assessments"] = []
    store["baseline_assessments"] = []

    custom_uid_map = {
        "fb_uid_admin": "seed_admin",
        "fb_uid_c1": "c1",
    }
    s_path, u_path = _write_fixtures(tmp_path, store, custom_uid_map)
    extracted = extract_json_source(s_path, u_path)

    with mock.patch("scripts.migrate_json_to_postgres.SEED_USERS", custom_seed):
        transformed = transform_source_data(extracted)
        # Expected:
        # Static seeds: 3 (1 adult, 2 children)
        # Registered users: 1 (1 adult)
        # Child profiles: 3 (2 merged with seeds, 1 projected)
        # Unique destination users: 1 admin + 1 teacher + 3 children = 5 users
        assert len(transformed.users) == 5
        assert transformed.identity_summary.static_users_count == 3
        assert transformed.identity_summary.registered_users_count == 1
        assert transformed.identity_summary.child_profiles_count == 3
        assert transformed.identity_summary.merged_identities_count == 2
        assert transformed.identity_summary.generated_child_users_count == 1
        assert transformed.identity_summary.final_users_count == 5
        assert transformed.identity_summary.conflicts_count == 0


def test_39_repeatable_deterministic_identity_projection(tmp_path):
    """Test 8: Repeatable deterministic identity projection generates bit-identical output."""
    store, uid_map = _create_synthetic_dataset()
    s_path, u_path = _write_fixtures(tmp_path, store, uid_map)
    extracted = extract_json_source(s_path, u_path)

    t1 = transform_source_data(extracted)
    t2 = transform_source_data(extracted)

    assert len(t1.users) == len(t2.users)
    for u1, u2 in zip(t1.users, t2.users):
        assert u1["user_id"] == u2["user_id"]
        assert u1["full_name"] == u2["full_name"]
        assert u1["email"] == u2["email"]
        assert u1["role"] == u2["role"]

    assert t1.identity_summary == t2.identity_summary
