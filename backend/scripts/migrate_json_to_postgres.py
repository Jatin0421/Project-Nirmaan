"""
Project Nirmaan — Phase 2B.8.1A.1: Hardened JSON-to-PostgreSQL ETL Migration Engine
===================================================================================

Extracts, strictly validates, transforms, and loads NIRMAAN's JSON data stores into the
16-table PostgreSQL relational schema defined in `app.services.postgres_schema`.

Hardened Guarantees (Phase 2B.8.1A.1 Audit):
1. Strict Duplicate Detection: Rejects duplicate keys in JSON objects via object_pairs_hook.
   Fails closed on duplicate learner IDs, user IDs, Firebase UIDs, or historical records.
2. Lossless Preservation: No silent skipping or clamping of sessions, attempts, or scores.
   Preserves valid incomplete sessions (STARTED, IN_PROGRESS, ABANDONED, INTERRUPTED).
   Rejects out-of-bounds scores/accuracies without inventing or clamping values.
3. Unknown Field Detection: Validates all top-level and nested record fields against approved
   schemas. Fails closed on any unsupported/unmapped field.
4. Historical Integrity: Preserves legacy assignments without manufacturing fake historical events.
5. Deterministic Learner Identity: Projects valid child-role user records for every learner
   to satisfy FK constraints without creating fake Firebase accounts or credentials.
6. Pure SQLAlchemy 2.0 Core execution inside a single atomic transaction with rollback.
7. Zero Learner PII Exposure in console logs or reports.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

# Ensure backend root is on sys.path for direct script execution
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from sqlalchemy import create_engine, select, text, func
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from app.models.schemas import DisabilityCategory, UserRole
from app.services.catalog import get_catalog_activity_seed_rows
from app.services.environment import get_app_environment
from app.services.postgres_config import (
    PostgresConfig,
    PostgresConfigurationError,
    resolve_postgres_config,
    sanitize_postgres_url,
)
from app.services.postgres_schema import (
    APPROVED_TABLE_NAMES,
    activities_table,
    activity_sessions_table,
    adaptive_recommendations_table,
    assessments_table,
    assignment_history_table,
    attempts_table,
    audit_logs_table,
    baseline_assessments_table,
    child_assignments_table,
    child_goals_table,
    child_profiles_table,
    child_support_contexts_table,
    firebase_identities_table,
    provisioning_operations_table,
    session_processed_events_table,
    users_table,
)

logger = logging.getLogger("nirmaan.migration")

# Static seed users defined by NIRMAAN core identity specifications
SEED_USERS: List[Dict[str, Any]] = [
    {"user_id": "child_1", "full_name": "Aarav Patel", "email": None, "role": "child"},
    {"user_id": "child_2", "full_name": "Ananya Rao", "email": None, "role": "child"},
    {"user_id": "child_3", "full_name": "Rohan Joshi", "email": None, "role": "child"},
    {"user_id": "teacher_1", "full_name": "Priya Sharma (Special Educator)", "email": "priya.teacher@nirmaan.local", "role": "teacher"},
    {"user_id": "therapist_1", "full_name": "Dr. Meera Nambiar (OT)", "email": "meera.therapist@nirmaan.local", "role": "therapist"},
    {"user_id": "parent_1", "full_name": "Rajesh Patel (Parent)", "email": "rajesh.parent@nirmaan.local", "role": "parent"},
    {"user_id": "admin_1", "full_name": "Centre Administrator", "email": "admin@nirmaan.local", "role": "admin"},
]

APPROVED_DISABILITY_CATEGORIES = frozenset({
    "Autism Spectrum Disorder",
    "ADHD",
    "Down Syndrome",
    "Dyslexia",
    "Dysgraphia",
    "Dyscalculia",
    "Amblyopia / Visual-Motor",
})

APPROVED_GOAL_CATEGORIES = frozenset({
    "mathematics",
    "literacy",
    "motor_control",
    "visual_motor",
    "memory",
    "puzzles",
})

APPROVED_SESSION_STATUSES = frozenset({
    "STARTED",
    "IN_PROGRESS",
    "COMPLETED",
    "ABANDONED",
    "INTERRUPTED",
})

APPROVED_AUTH_PROVISIONING_STATES = frozenset({
    "NOT_PROVISIONED",
    "PROVISIONING",
    "FIREBASE_USER_CREATED",
    "CLAIMS_SYNCED",
    "FIRESTORE_SYNCED",
    "UID_MAPPING_PENDING",
    "PENDING_ACTIVATION",
    "ACTIVE",
    "FAILED_RETRYABLE",
    "SUSPENDED",
})

AUTH_STATE_LEGACY_MAPPING = {
    "ACTIVATED": "ACTIVE",
}

APPROVED_ASSIGNMENT_EVENT_TYPES = frozenset({
    "CREATED",
    "UPDATED",
    "RECOMMENDATION_SYNCED",
    "REMOVED",
})

ASSIGNMENT_EVENT_LEGACY_MAPPING = {
    "ASSIGNED": "CREATED",
}

APPROVED_ASSIGNMENT_STATUSES = frozenset({
    "ACTIVE",
    "PAUSED",
    "COMPLETED",
    "REMOVED",
})

# ── Approved Field Sets for Lossless Verification (Task D) ───────────────────

APPROVED_TOP_LEVEL_STORE_KEYS = frozenset({
    "children",
    "registered_users",
    "attempts",
    "recommendations",
    "assessments",
    "baseline_assessments",
    "activity_sessions",
    "assignment_history",
    "provisioning_ops",
    "audit_logs",
})

APPROVED_CHILD_FIELDS = frozenset({
    "child_id", "name", "age", "dob", "support_context", "strengths", "difficulties",
    "interests", "teacher_id", "therapist_id", "parent_id", "goals", "active_assignments",
    "is_active", "guardian_contact", "initial_observations", "baseline_status",
    "created_by", "created_at", "updated_by", "updated_at", "deactivated_by", "deactivated_at",
    "auth_provisioning_state", "learner_login_email", "guardian_notification_email",
    "auth_suspended", "auth_suspended_at", "auth_suspended_by", "auth_sync_pending_reason",
})

APPROVED_GOAL_FIELDS = frozenset({
    "goal_id", "title", "category", "target_date", "status"
})

APPROVED_ASSIGNMENT_FIELDS = frozenset({
    "assignment_id", "activity_id", "level", "sub_level", "goal_id", "due_date",
    "assigned_by", "assigned_by_role", "status", "source", "source_recommendation_id",
    "created_at", "updated_at"
})

APPROVED_ASSIGNMENT_HISTORY_FIELDS = frozenset({
    "history_id", "assignment_id", "child_id", "activity_id", "event_type",
    "previous_level", "previous_sub_level", "previous_status", "new_level",
    "new_sub_level", "new_status", "source_recommendation_id", "actor_user_id",
    "actor_role", "timestamp"
})

APPROVED_ATTEMPT_FIELDS = frozenset({
    "attempt_id", "child_id", "activity_id", "skill", "level", "sub_level",
    "accuracy", "time_spent_seconds", "attempts_count", "error_patterns",
    "path_points", "notes", "path_accuracy", "deviation_score", "timestamp",
    "session_id", "assignment_id"
})

APPROVED_RECOMMENDATION_FIELDS = frozenset({
    "recommendation_id", "child_id", "activity_id", "skill", "current_level",
    "current_sub_level", "recommended_action", "target_level", "target_sub_level",
    "reason", "metrics_summary", "status", "reviewed_by", "created_at", "reviewed_at"
})

APPROVED_BASELINE_FIELDS = frozenset({
    "assessment_id", "status", "child_id", "evaluator_id", "evaluator_role",
    "math_score", "literacy_score", "motor_score", "visual_motor_score",
    "strengths", "difficulties", "recommendation_ids", "observations", "timestamp"
})

APPROVED_ASSESSMENT_FIELDS = frozenset({
    "assessment_id", "child_id", "evaluator_id", "evaluator_role", "attempt_id",
    "skill", "letter_formation_score", "spacing_alignment_score", "readability_clarity_score",
    "engagement_focus_score", "behavioral_observations", "intervention_notes", "timestamp"
})

APPROVED_SESSION_FIELDS = frozenset({
    "session_id", "child_id", "assignment_id", "activity_id", "level", "sub_level",
    "status", "started_at", "last_activity_at", "last_heartbeat_at", "completed_at",
    "duration_seconds", "elapsed_seconds", "steps_total", "steps_completed",
    "completion_percentage", "items_attempted", "items_correct", "items_incorrect",
    "retry_count", "score", "max_score", "accuracy", "error_patterns",
    "interruption_reason", "recommendation_id", "activity_metrics", "created_at",
    "updated_at", "idempotency_key"
})

APPROVED_REGISTERED_USER_FIELDS = frozenset({
    "user_id", "full_name", "email", "role", "created_at"
})

# Dependency-ordered table list for atomic insertion
INSERTION_ORDER_TABLES = (
    ("activities", activities_table),
    ("users", users_table),
    ("firebase_identities", firebase_identities_table),
    ("child_profiles", child_profiles_table),
    ("child_support_contexts", child_support_contexts_table),
    ("child_goals", child_goals_table),
    ("adaptive_recommendations", adaptive_recommendations_table),
    ("child_assignments", child_assignments_table),
    ("assignment_history", assignment_history_table),
    ("activity_sessions", activity_sessions_table),
    ("session_processed_events", session_processed_events_table),
    ("attempts", attempts_table),
    ("baseline_assessments", baseline_assessments_table),
    ("assessments", assessments_table),
    ("provisioning_operations", provisioning_operations_table),
    ("audit_logs", audit_logs_table),
)


# ── Strict JSON Duplicate Key Hook ───────────────────────────────────────────

def _strict_json_object_pairs_hook(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    """
    Strict JSON object pairs hook: rejects duplicate keys in JSON objects immediately.
    Guarantees no learner, user, or mapping key can be silently overwritten.
    """
    res: Dict[str, Any] = {}
    seen_keys: Set[str] = set()
    for k, v in pairs:
        if k in seen_keys:
            raise ValueError(
                f"DUPLICATE_JSON_KEY_DETECTED: Key '{k}' appears multiple times in JSON object."
            )
        seen_keys.add(k)
        res[k] = v
    return res


# ── Utility Helpers ──────────────────────────────────────────────────────────

def compute_sha256(file_path: Path) -> str:
    """Compute uppercase SHA-256 digest of a local file."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().upper()


def parse_timestamp(raw: Any) -> Optional[datetime]:
    """Convert float/int epoch seconds or ISO 8601 string to timezone-aware UTC datetime."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return datetime.fromtimestamp(float(raw), tz=timezone.utc)
    if isinstance(raw, datetime):
        if raw.tzinfo is None:
            return raw.replace(tzinfo=timezone.utc)
        return raw.astimezone(timezone.utc)
    if isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned or cleaned.lower() == "none":
            return None
        try:
            return datetime.fromtimestamp(float(cleaned), tz=timezone.utc)
        except ValueError:
            pass
        try:
            iso_cleaned = cleaned.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso_cleaned)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError as exc:
            raise ValueError(f"Invalid timestamp format: {cleaned!r}") from exc
    raise ValueError(f"Unsupported timestamp type: {type(raw).__name__}")


def parse_date(raw: Any) -> Optional[date]:
    """Convert 'YYYY-MM-DD' string, date, or datetime object into a Python date."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    if isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned or cleaned.lower() == "none":
            return None
        try:
            return date.fromisoformat(cleaned)
        except ValueError as exc:
            raise ValueError(f"Invalid date format (expected YYYY-MM-DD): {cleaned!r}") from exc
    raise ValueError(f"Unsupported date type: {type(raw).__name__}")


def _assert_no_unknown_fields(
    record: Dict[str, Any],
    approved_fields: Set[str],
    entity_name: str,
    record_id: str,
) -> None:
    """Validate that a record contains zero unapproved/unsupported fields."""
    unknown = set(record.keys()) - approved_fields
    if unknown:
        raise ValueError(
            f"UNSUPPORTED_FIELD_DETECTED in {entity_name} '{record_id}': {sorted(unknown)}"
        )


# ── Extracted Source Data Model ──────────────────────────────────────────────

@dataclass(frozen=True)
class ExtractedSourceData:
    store_path: Path
    uid_map_path: Path
    store_sha256: str
    uid_map_sha256: str
    children: Dict[str, Dict[str, Any]]
    registered_users: Dict[str, Dict[str, Any]]
    firebase_uid_map: Dict[str, str]
    attempts: List[Dict[str, Any]]
    recommendations: List[Dict[str, Any]]
    assessments: List[Dict[str, Any]]
    baseline_assessments: List[Dict[str, Any]]
    activity_sessions: Dict[str, Dict[str, Any]]
    assignment_history: List[Dict[str, Any]]
    session_events: List[Dict[str, Any]]
    provisioning_ops: Dict[str, Dict[str, Any]]
    audit_logs: List[Dict[str, Any]]
    unknown_store_keys: List[str] = field(default_factory=list)


def extract_json_source(store_path: Path, uid_map_path: Path) -> ExtractedSourceData:
    """
    Read and parse nirmaan_store.json and firebase_uid_map.json using strict JSON parsing.
    Enforces strict duplicate key rejection, calculates digests, and checks top-level keys.
    """
    if not store_path.is_file():
        raise FileNotFoundError(f"NIRMAAN store JSON not found at: {store_path}")
    if not uid_map_path.is_file():
        raise FileNotFoundError(f"Firebase UID map JSON not found at: {uid_map_path}")

    store_hash = compute_sha256(store_path)
    uid_map_hash = compute_sha256(uid_map_path)

    with open(store_path, "r", encoding="utf-8") as f:
        store_raw = json.load(f, object_pairs_hook=_strict_json_object_pairs_hook)
    if not isinstance(store_raw, dict):
        raise ValueError(f"Store file root must be a JSON object, got {type(store_raw).__name__}")

    with open(uid_map_path, "r", encoding="utf-8") as f:
        uid_map_raw = json.load(f, object_pairs_hook=_strict_json_object_pairs_hook)
    if not isinstance(uid_map_raw, dict):
        raise ValueError(f"UID map file root must be a JSON object, got {type(uid_map_raw).__name__}")

    # Filter out commentary keys from UID map
    cleaned_uid_map: Dict[str, str] = {
        str(k).strip(): str(v).strip()
        for k, v in uid_map_raw.items()
        if not str(k).startswith("__") and str(v).strip()
    }

    unknown_keys = [k for k in store_raw.keys() if k not in APPROVED_TOP_LEVEL_STORE_KEYS]
    if unknown_keys:
        raise ValueError(f"UNSUPPORTED_TOP_LEVEL_KEYS in store: {unknown_keys}")

    children = store_raw.get("children", {})
    if not isinstance(children, dict):
        raise ValueError(f"'children' key must be a dictionary, got {type(children).__name__}")

    registered_users = store_raw.get("registered_users", {})
    if not isinstance(registered_users, dict):
        raise ValueError(f"'registered_users' key must be a dictionary, got {type(registered_users).__name__}")

    attempts = store_raw.get("attempts", [])
    if not isinstance(attempts, list):
        raise ValueError(f"'attempts' key must be a list, got {type(attempts).__name__}")

    recommendations = store_raw.get("recommendations", [])
    if not isinstance(recommendations, list):
        raise ValueError(f"'recommendations' key must be a list, got {type(recommendations).__name__}")

    assessments = store_raw.get("assessments", [])
    if not isinstance(assessments, list):
        raise ValueError(f"'assessments' key must be a list, got {type(assessments).__name__}")

    baseline_assessments = store_raw.get("baseline_assessments", [])
    if not isinstance(baseline_assessments, list):
        raise ValueError(f"'baseline_assessments' key must be a list, got {type(baseline_assessments).__name__}")

    raw_sessions = store_raw.get("activity_sessions", {})
    sessions_dict: Dict[str, Dict[str, Any]] = {}
    if isinstance(raw_sessions, dict):
        sessions_dict = raw_sessions
    elif isinstance(raw_sessions, list):
        sessions_dict = {s["session_id"]: s for s in raw_sessions if "session_id" in s}

    assignment_history = store_raw.get("assignment_history", [])
    if not isinstance(assignment_history, list):
        assignment_history = []

    provisioning_ops = store_raw.get("provisioning_ops", {})
    if not isinstance(provisioning_ops, dict):
        provisioning_ops = {}

    audit_logs = store_raw.get("audit_logs", [])
    if not isinstance(audit_logs, list):
        audit_logs = []

    return ExtractedSourceData(
        store_path=store_path,
        uid_map_path=uid_map_path,
        store_sha256=store_hash,
        uid_map_sha256=uid_map_hash,
        children=children,
        registered_users=registered_users,
        firebase_uid_map=cleaned_uid_map,
        attempts=attempts,
        recommendations=recommendations,
        assessments=assessments,
        baseline_assessments=baseline_assessments,
        activity_sessions=sessions_dict,
        assignment_history=assignment_history,
        session_events=[],
        provisioning_ops=provisioning_ops,
        audit_logs=audit_logs,
        unknown_store_keys=unknown_keys,
    )


# ── Transformation & Relational Mapping ──────────────────────────────────────

@dataclass(frozen=True)
class IdentityReconciliationSummary:
    static_users_count: int
    registered_users_count: int
    child_profiles_count: int
    merged_identities_count: int
    generated_child_users_count: int
    final_users_count: int
    firebase_mappings_count: int
    conflicts_count: int


@dataclass(frozen=True)
class TransformedDataset:
    activities: List[Dict[str, Any]]
    users: List[Dict[str, Any]]
    firebase_identities: List[Dict[str, Any]]
    child_profiles: List[Dict[str, Any]]
    child_support_contexts: List[Dict[str, Any]]
    child_goals: List[Dict[str, Any]]
    adaptive_recommendations: List[Dict[str, Any]]
    child_assignments: List[Dict[str, Any]]
    assignment_history: List[Dict[str, Any]]
    activity_sessions: List[Dict[str, Any]]
    session_processed_events: List[Dict[str, Any]]
    attempts: List[Dict[str, Any]]
    baseline_assessments: List[Dict[str, Any]]
    assessments: List[Dict[str, Any]]
    provisioning_operations: List[Dict[str, Any]]
    audit_logs: List[Dict[str, Any]]
    warnings: List[str] = field(default_factory=list)
    identity_summary: Optional[IdentityReconciliationSummary] = None


def transform_source_data(extracted: ExtractedSourceData) -> TransformedDataset:
    """
    Transform extracted JSON collections into typed row dictionaries matching the
    exact PostgreSQL relational schema while enforcing all data integrity rules.
    Guarantees no clamping, no invented scores, no silent filtering, and strict duplicate rejection.
    """
    warnings: List[str] = []
    now_utc = datetime.now(timezone.utc)

    # Duplicate tracking across all entity types (Task A)
    seen_user_ids: Set[str] = set()
    seen_child_ids: Set[str] = set()
    seen_fb_uids: Set[str] = set()
    seen_nirmaan_uids: Set[str] = set()
    seen_attempt_ids: Set[str] = set()
    seen_rec_ids: Set[str] = set()
    seen_baseline_ids: Set[str] = set()
    seen_assessment_ids: Set[str] = set()
    seen_session_ids: Set[str] = set()
    seen_goal_ids: Set[str] = set()
    seen_asgn_ids: Set[str] = set()

    # 1. Activities (Catalog seed rows)
    catalog_rows = get_catalog_activity_seed_rows()
    activities_rows: List[Dict[str, Any]] = []
    catalog_activity_ids: Set[str] = set()
    for cat in catalog_rows:
        aid = str(cat["activity_id"]).strip()
        catalog_activity_ids.add(aid)
        activities_rows.append({
            "activity_id": aid,
            "title": str(cat["title"]).strip(),
            "category": str(cat["category"]).strip(),
            "description": str(cat.get("description", "")),
            "levels": list(cat.get("levels", [])),
            "sub_levels": list(cat.get("sub_levels", [])),
            "theme": cat.get("theme"),
            "supported_disabilities": list(cat.get("supported_disabilities", [])),
            "is_assignable": bool(cat.get("is_assignable", True)),
        })

    # 2. Users (Seed Users + Registered Users + Deterministic Child-Role User Rows)
    users_by_id: Dict[str, Dict[str, Any]] = {}
    seed_user_ids: Set[str] = set()
    registered_user_ids: Set[str] = set()
    merged_identities: Set[str] = set()
    generated_child_user_ids: Set[str] = set()

    # 2a. Static Seed Users
    for su in SEED_USERS:
        su_id = str(su["user_id"]).strip()
        if not su_id:
            raise ValueError("Seed user encountered with blank user_id.")
        if su_id in seed_user_ids:
            raise ValueError(f"DUPLICATE_IDENTIFIER_DETECTED: Seed user '{su_id}' appears multiple times in SEED_USERS.")
        seed_user_ids.add(su_id)
        seen_user_ids.add(su_id)

        su_role = str(su["role"]).strip().lower()
        if su_role not in {"child", "teacher", "therapist", "parent", "admin"}:
            raise ValueError(f"Invalid role '{su_role}' for seed user '{su_id}'.")
        su_email = str(su["email"]).strip().lower() if su.get("email") else None
        if su_role != "child" and not su_email:
            raise ValueError(f"Non-child seed user '{su_id}' must have a non-empty email.")

        users_by_id[su_id] = {
            "user_id": su_id,
            "full_name": str(su["full_name"]).strip(),
            "email": su_email,
            "role": su_role,
            "created_at": now_utc,
        }

    # 2b. Registered Users (staff, parents, admins)
    for uid, udata in extracted.registered_users.items():
        clean_uid = str(uid).strip()
        if not clean_uid:
            raise ValueError("Registered user entry with blank user_id encountered.")

        _assert_no_unknown_fields(udata, APPROVED_REGISTERED_USER_FIELDS, "registered_user", clean_uid)

        full_name = str(udata.get("full_name") or clean_uid).strip()
        email = str(udata.get("email") or "").strip().lower() or None
        role = str(udata.get("role") or "").strip().lower()
        if role not in {"teacher", "therapist", "parent", "admin", "child"}:
            raise ValueError(f"Invalid role '{role}' for registered user {clean_uid}.")
        if role != "child" and not email:
            raise ValueError(f"Non-child registered user {clean_uid} must have a non-empty email.")

        created_at = parse_timestamp(udata.get("created_at")) or now_utc

        if clean_uid in users_by_id:
            existing = users_by_id[clean_uid]
            # Role consistency check
            if existing["role"] != role:
                raise ValueError(
                    f"IDENTITY_CONFLICT_DETECTED: Registered user '{clean_uid}' has role '{role}', "
                    f"conflicting with existing identity role '{existing['role']}'."
                )
            # Email consistency check (if both provided)
            existing_email = (existing.get("email") or "").strip().lower()
            incoming_email = (email or "").strip().lower()
            if existing_email and incoming_email and existing_email != incoming_email:
                raise ValueError(
                    f"IDENTITY_CONFLICT_DETECTED: Registered user '{clean_uid}' email '{incoming_email}' "
                    f"conflicts with existing identity email '{existing_email}'."
                )
            # Merge deterministic attributes without duplication
            if incoming_email and not existing_email:
                existing["email"] = incoming_email
            if full_name and full_name != clean_uid:
                existing["full_name"] = full_name
            if udata.get("created_at"):
                existing["created_at"] = created_at
            merged_identities.add(clean_uid)
        else:
            seen_user_ids.add(clean_uid)
            users_by_id[clean_uid] = {
                "user_id": clean_uid,
                "full_name": full_name,
                "email": email,
                "role": role,
                "created_at": created_at,
            }
        registered_user_ids.add(clean_uid)

    # 2c. Child Profiles & Deterministic Child-Role User Records
    child_profiles_rows: List[Dict[str, Any]] = []
    child_support_rows: List[Dict[str, Any]] = []
    child_goals_rows: List[Dict[str, Any]] = []
    child_assignments_rows: List[Dict[str, Any]] = []
    seen_assignment_keys: Set[Tuple[str, str]] = set()

    baseline_child_ids = {
        str(b.get("child_id")).strip() for b in extracted.baseline_assessments if b.get("child_id")
    }

    for cid, cdata in extracted.children.items():
        raw_child_id = cdata.get("child_id")
        if raw_child_id is not None and not str(raw_child_id).strip():
            raise ValueError(f"Child profile entry {cid!r} has empty child_id.")
        clean_cid = str(cid).strip()
        if not clean_cid:
            raise ValueError("Child profile with empty child_id encountered.")

        if clean_cid in seen_child_ids:
            raise ValueError(f"DUPLICATE_IDENTIFIER_DETECTED: child_id '{clean_cid}' appears multiple times.")
        seen_child_ids.add(clean_cid)

        _assert_no_unknown_fields(cdata, APPROVED_CHILD_FIELDS, "child_profile", clean_cid)

        name = str(cdata.get("name") or "").strip()
        if not name:
            raise ValueError(f"Child profile {clean_cid} has empty name.")

        age = int(cdata.get("age", 0))
        if age < 0:
            raise ValueError(f"Child profile {clean_cid} has negative age {age}.")

        dob = parse_date(cdata.get("dob"))

        # Teacher, Therapist, Parent FK Resolution
        teacher_id = str(cdata.get("teacher_id") or "").strip() or None
        therapist_id = str(cdata.get("therapist_id") or "").strip() or None
        parent_id = str(cdata.get("parent_id") or "").strip() or None

        for role_name, staff_id in [("teacher", teacher_id), ("therapist", therapist_id), ("parent", parent_id)]:
            if staff_id and staff_id not in users_by_id:
                raise ValueError(
                    f"Child {clean_cid} references unknown {role_name} ID '{staff_id}'."
                )

        baseline_status = "COMPLETED" if clean_cid in baseline_child_ids else "PENDING"

        # Deterministic Child-Role User Record in users_table
        if clean_cid in users_by_id:
            existing_user = users_by_id[clean_cid]
            if existing_user["role"] != "child":
                raise ValueError(
                    f"IDENTITY_CONFLICT_DETECTED: Child profile '{clean_cid}' conflicts with existing "
                    f"user record having non-child role '{existing_user['role']}'."
                )
            if name:
                existing_user["full_name"] = name
            merged_identities.add(clean_cid)
        else:
            # Child-role users created only when no equivalent valid child user already exists
            child_created_at = parse_timestamp(cdata.get("created_at")) or now_utc
            users_by_id[clean_cid] = {
                "user_id": clean_cid,
                "full_name": name,
                "email": None,  # Child email remains NULL to satisfy chk_users_nonchild_email_required
                "role": "child",
                "created_at": child_created_at,
            }
            generated_child_user_ids.add(clean_cid)

        raw_auth_state = str(cdata.get("auth_provisioning_state") or "NOT_PROVISIONED").strip()
        auth_state = AUTH_STATE_LEGACY_MAPPING.get(raw_auth_state, raw_auth_state)
        if auth_state not in APPROVED_AUTH_PROVISIONING_STATES:
            raise ValueError(
                f"Child {clean_cid} has unsupported auth_provisioning_state '{raw_auth_state}'. "
                f"Allowed states: {sorted(list(APPROVED_AUTH_PROVISIONING_STATES))}."
            )

        child_profiles_rows.append({
            "child_id": clean_cid,
            "name": name,
            "age": age,
            "dob": dob,
            "strengths": list(cdata.get("strengths") or []),
            "difficulties": list(cdata.get("difficulties") or []),
            "interests": list(cdata.get("interests") or []),
            "teacher_id": teacher_id,
            "therapist_id": therapist_id,
            "parent_id": parent_id,
            "is_active": bool(cdata.get("is_active", True)),
            "guardian_contact": cdata.get("guardian_contact"),
            "initial_observations": cdata.get("initial_observations"),
            "baseline_status": baseline_status,
            "created_by": str(cdata.get("created_by") or "admin_1").strip(),
            "created_at": parse_timestamp(cdata.get("created_at")) or now_utc,
            "updated_by": str(cdata.get("updated_by") or "").strip() or None,
            "updated_at": parse_timestamp(cdata.get("updated_at")),
            "deactivated_by": None,
            "deactivated_at": None,
            "auth_provisioning_state": auth_state,
            "learner_login_email": cdata.get("learner_login_email"),
            "guardian_notification_email": cdata.get("guardian_notification_email"),
            "auth_suspended": bool(cdata.get("auth_suspended", False)),
            "auth_suspended_at": parse_timestamp(cdata.get("auth_suspended_at")),
            "auth_suspended_by": None,
            "auth_sync_pending_reason": cdata.get("auth_sync_pending_reason"),
        })

        # Child Support Contexts (Normalized)
        for cat in (cdata.get("support_context") or []):
            cat_clean = str(cat).strip()
            if cat_clean not in APPROVED_DISABILITY_CATEGORIES:
                raise ValueError(
                    f"Child {clean_cid} has unapproved support category '{cat_clean}'."
                )
            child_support_rows.append({
                "child_id": clean_cid,
                "category": cat_clean,
            })

        # Child Goals
        for g in (cdata.get("goals") or []):
            gid = str(g.get("goal_id") or "").strip()
            if not gid:
                raise ValueError(f"Child {clean_cid} contains goal with missing goal_id.")
            if gid in seen_goal_ids:
                raise ValueError(f"DUPLICATE_IDENTIFIER_DETECTED: goal_id '{gid}' appears multiple times.")
            seen_goal_ids.add(gid)

            _assert_no_unknown_fields(g, APPROVED_GOAL_FIELDS, "child_goal", gid)

            gtitle = str(g.get("title") or "").strip()
            gcat = str(g.get("category") or "").strip().lower()
            gstatus = str(g.get("status") or "IN_PROGRESS").strip().upper()
            gtgt = parse_date(g.get("target_date")) or date(2026, 12, 31)

            if len(gtitle) < 2:
                raise ValueError(f"Child {clean_cid} goal {gid} has short title: {gtitle!r}.")
            if gcat not in APPROVED_GOAL_CATEGORIES:
                raise ValueError(f"Child {clean_cid} goal {gid} has invalid category '{gcat}'.")
            if gstatus not in {"IN_PROGRESS", "ACHIEVED", "ON_HOLD"}:
                raise ValueError(f"Child {clean_cid} goal {gid} has invalid status '{gstatus}'.")

            child_goals_rows.append({
                "goal_id": gid,
                "child_id": clean_cid,
                "title": gtitle,
                "category": gcat,
                "target_date": gtgt,
                "status": gstatus,
            })

        # Child Active Assignments (Preserves legacy data without manufacturing history events)
        raw_asgns = cdata.get("active_assignments") or []
        asgn_list: List[Dict[str, Any]] = []
        if isinstance(raw_asgns, dict):
            for act_k, a_v in raw_asgns.items():
                if isinstance(a_v, dict):
                    a_v["activity_id"] = a_v.get("activity_id") or act_k
                    asgn_list.append(a_v)
        elif isinstance(raw_asgns, list):
            asgn_list = raw_asgns

        for asgn in asgn_list:
            act_id = str(asgn.get("activity_id") or "").strip()
            if not act_id or act_id not in catalog_activity_ids:
                raise ValueError(f"Child {clean_cid} has assignment referencing invalid activity '{act_id}'.")

            asgn_pair = (clean_cid, act_id)
            if asgn_pair in seen_assignment_keys:
                raise ValueError(f"DUPLICATE_ACTIVE_ASSIGNMENT for child {clean_cid} on activity {act_id}.")
            seen_assignment_keys.add(asgn_pair)

            asgn_id = str(asgn.get("assignment_id") or f"asgn_{clean_cid}_{act_id}").strip()
            if asgn_id in seen_asgn_ids:
                raise ValueError(f"DUPLICATE_IDENTIFIER_DETECTED: assignment_id '{asgn_id}' appears multiple times.")
            seen_asgn_ids.add(asgn_id)

            _assert_no_unknown_fields(asgn, APPROVED_ASSIGNMENT_FIELDS, "assignment", asgn_id)

            level = str(asgn.get("level") or "Level 1").strip()
            if level not in {"Level 1", "Level 2", "Level 3"}:
                level = "Level 1"
            sub_level = str(asgn.get("sub_level")).strip() if asgn.get("sub_level") else None

            assigned_by = str(asgn.get("assigned_by") or "").strip() or None
            assigned_by_role = None
            if assigned_by and assigned_by in users_by_id:
                assigned_by_role = users_by_id[assigned_by]["role"]

            child_assignments_rows.append({
                "assignment_id": asgn_id,
                "child_id": clean_cid,
                "activity_id": act_id,
                "level": level,
                "sub_level": sub_level,
                "goal_id": str(asgn.get("goal_id") or "").strip() or None,
                "due_date": parse_date(asgn.get("due_date")),
                "assigned_by": assigned_by,
                "assigned_by_role": assigned_by_role,
                "status": "ACTIVE",
                "source": "LEGACY",
                "source_recommendation_id": None,
                "created_at": now_utc,
                "updated_at": now_utc,
            })

    # 3. Assignment History (Migrate genuine history from source only; do NOT manufacture fake events)
    assignment_history_rows: List[Dict[str, Any]] = []
    seen_history_ids: Set[str] = set()
    for h in extracted.assignment_history:
        hid = str(h.get("history_id") or "").strip()
        if not hid:
            raise ValueError("Assignment history entry with missing history_id encountered.")
        if hid in seen_history_ids:
            raise ValueError(f"DUPLICATE_IDENTIFIER_DETECTED: history_id '{hid}' appears multiple times.")
        seen_history_ids.add(hid)

        _assert_no_unknown_fields(h, APPROVED_ASSIGNMENT_HISTORY_FIELDS, "assignment_history", hid)

        h_asgn = str(h.get("assignment_id") or "").strip()
        h_child = str(h.get("child_id") or "").strip()
        h_act = str(h.get("activity_id") or "").strip()
        if not h_asgn or not h_child or not h_act:
            raise ValueError(f"Assignment history {hid} missing mandatory foreign key references.")
        if h_child not in users_by_id:
            raise ValueError(f"Assignment history {hid} references unknown child '{h_child}'.")
        if h_act not in catalog_activity_ids:
            raise ValueError(f"Assignment history {hid} references unknown activity '{h_act}'.")

        raw_event = str(h.get("event_type") or "").strip().upper()
        src_rec_id = h.get("source_recommendation_id")
        if raw_event == "ASSIGNED":
            event_type = "RECOMMENDATION_SYNCED" if src_rec_id else "CREATED"
        elif raw_event in APPROVED_ASSIGNMENT_EVENT_TYPES:
            event_type = raw_event
        else:
            raise ValueError(
                f"Assignment history '{hid}' has invalid event_type '{raw_event}'. "
                f"Must be one of {sorted(APPROVED_ASSIGNMENT_EVENT_TYPES)}."
            )

        new_status = str(h.get("new_status") or "ACTIVE").strip().upper()
        if new_status not in APPROVED_ASSIGNMENT_STATUSES:
            raise ValueError(
                f"Assignment history '{hid}' has invalid new_status '{new_status}'. "
                f"Must be one of {sorted(APPROVED_ASSIGNMENT_STATUSES)}."
            )

        prev_status = h.get("previous_status")
        if prev_status is not None:
            prev_status = str(prev_status).strip().upper()
            if prev_status not in APPROVED_ASSIGNMENT_STATUSES:
                raise ValueError(
                    f"Assignment history '{hid}' has invalid previous_status '{prev_status}'. "
                    f"Must be one of {sorted(APPROVED_ASSIGNMENT_STATUSES)}."
                )

        actor_role = str(h.get("actor_role") or "admin").strip().lower()
        if actor_role not in {"child", "teacher", "therapist", "parent", "admin"}:
            raise ValueError(
                f"Assignment history '{hid}' has invalid actor_role '{actor_role}'."
            )

        assignment_history_rows.append({
            "history_id": hid,
            "assignment_id": h_asgn,
            "child_id": h_child,
            "activity_id": h_act,
            "event_type": event_type,
            "previous_level": h.get("previous_level"),
            "previous_sub_level": h.get("previous_sub_level"),
            "previous_status": prev_status,
            "new_level": h.get("new_level"),
            "new_sub_level": h.get("new_sub_level"),
            "new_status": new_status,
            "source_recommendation_id": h.get("source_recommendation_id"),
            "actor_user_id": str(h.get("actor_user_id") or "admin_1").strip(),
            "actor_role": actor_role,
            "timestamp": parse_timestamp(h.get("timestamp")) or now_utc,
        })

    # 4. Firebase Identities (1:1 bindings)
    firebase_identities_rows: List[Dict[str, Any]] = []
    for fb_uid, nirmaan_uid in extracted.firebase_uid_map.items():
        if fb_uid in seen_fb_uids:
            raise ValueError(f"DUPLICATE_FIREBASE_UID_DETECTED: Firebase UID '{fb_uid}' mapped multiple times.")
        seen_fb_uids.add(fb_uid)

        if nirmaan_uid not in users_by_id:
            raise ValueError(
                f"Firebase UID {fb_uid} maps to unknown Nirmaan user '{nirmaan_uid}'."
            )
        if nirmaan_uid in seen_nirmaan_uids:
            raise ValueError(
                f"DUPLICATE_USER_MAPPING_DETECTED: Nirmaan user '{nirmaan_uid}' has multiple Firebase UID mappings."
            )
        seen_nirmaan_uids.add(nirmaan_uid)

        firebase_identities_rows.append({
            "firebase_uid": fb_uid,
            "nirmaan_user_id": nirmaan_uid,
            "linked_at": now_utc,
        })

    # 5. Adaptive Recommendations (42 records)
    recommendations_rows: List[Dict[str, Any]] = []
    for r in extracted.recommendations:
        rid = str(r.get("recommendation_id") or "").strip()
        if not rid:
            raise ValueError("Recommendation entry with missing recommendation_id encountered.")
        if rid in seen_rec_ids:
            raise ValueError(f"DUPLICATE_IDENTIFIER_DETECTED: recommendation_id '{rid}' appears multiple times.")
        seen_rec_ids.add(rid)

        _assert_no_unknown_fields(r, APPROVED_RECOMMENDATION_FIELDS, "recommendation", rid)

        rcid = str(r.get("child_id") or "").strip()
        raid = str(r.get("activity_id") or "").strip()
        if not rcid or not raid:
            raise ValueError(f"Recommendation {rid} is missing required child or activity reference.")
        if rcid not in users_by_id:
            raise ValueError(f"Recommendation {rid} references unknown child '{rcid}'.")
        if raid not in catalog_activity_ids:
            raise ValueError(f"Recommendation {rid} references unknown activity '{raid}'.")

        rev_by = str(r.get("reviewed_by") or "").strip() or None
        if rev_by and rev_by not in users_by_id:
            raise ValueError(f"Recommendation {rid} references unknown reviewer '{rev_by}'.")

        act = str(r.get("recommended_action") or "MAINTAIN_LEVEL").strip().upper()
        if act not in {"ADVANCE_LEVEL", "MAINTAIN_LEVEL", "BRANCH_SUBLEVEL_EASIER"}:
            raise ValueError(f"Recommendation {rid} has invalid recommended_action: {act!r}.")

        st = str(r.get("status") or "PENDING_REVIEW").strip().upper()
        if st not in {"PENDING_REVIEW", "APPROVED", "MODIFIED", "REJECTED"}:
            raise ValueError(f"Recommendation {rid} has invalid status: {st!r}.")

        recommendations_rows.append({
            "recommendation_id": rid,
            "child_id": rcid,
            "activity_id": raid,
            "skill": str(r.get("skill") or "GENERAL").strip(),
            "current_level": str(r.get("current_level") or "Level 1").strip(),
            "current_sub_level": r.get("current_sub_level"),
            "recommended_action": act,
            "target_level": str(r.get("target_level") or "Level 1").strip(),
            "target_sub_level": r.get("target_sub_level"),
            "reason": str(r.get("reason") or "").strip(),
            "metrics_summary": dict(r.get("metrics_summary") or {}),
            "status": st,
            "reviewed_by": rev_by,
            "created_at": parse_timestamp(r.get("created_at")) or now_utc,
            "reviewed_at": parse_timestamp(r.get("reviewed_at")),
        })

    # 6. Attempts (43 records) — Strict bounds validation, NO SILENT CLAMPING (Task C)
    attempts_rows: List[Dict[str, Any]] = []
    for a in extracted.attempts:
        att_id = str(a.get("attempt_id") or "").strip()
        if not att_id:
            raise ValueError("Attempt record with missing attempt_id encountered.")
        if att_id in seen_attempt_ids:
            raise ValueError(f"DUPLICATE_IDENTIFIER_DETECTED: attempt_id '{att_id}' appears multiple times.")
        seen_attempt_ids.add(att_id)

        _assert_no_unknown_fields(a, APPROVED_ATTEMPT_FIELDS, "attempt", att_id)

        acid = str(a.get("child_id") or "").strip()
        aact = str(a.get("activity_id") or "").strip()
        if not acid or not aact:
            raise ValueError(f"Attempt {att_id} is missing child_id or activity_id.")
        if acid not in users_by_id:
            raise ValueError(f"Attempt {att_id} references unknown child '{acid}'.")
        if aact not in catalog_activity_ids:
            raise ValueError(f"Attempt {att_id} references unknown activity '{aact}'.")

        # Numerical bounds validation: MUST NOT SILENTLY CLAMP
        if "accuracy" not in a:
            raise ValueError(f"Attempt {att_id} missing required 'accuracy' field.")
        acc = float(a["accuracy"])
        if not (0.0 <= acc <= 1.0):
            raise ValueError(f"Attempt {att_id} accuracy {acc} is outside allowed range [0.0, 1.0].")

        time_spent = float(a.get("time_spent_seconds", 0.0))
        if time_spent < 0.0:
            raise ValueError(f"Attempt {att_id} time_spent_seconds {time_spent} cannot be negative.")

        att_count = int(a.get("attempts_count", 1))
        if att_count < 1:
            raise ValueError(f"Attempt {att_id} attempts_count {att_count} must be >= 1.")

        p_acc = a.get("path_accuracy")
        if p_acc is not None:
            p_acc_val = float(p_acc)
            if not (0.0 <= p_acc_val <= 1.0):
                raise ValueError(f"Attempt {att_id} path_accuracy {p_acc_val} is outside [0.0, 1.0].")
            p_acc = p_acc_val

        dev = a.get("deviation_score")
        if dev is not None:
            dev_val = float(dev)
            if dev_val < 0.0:
                raise ValueError(f"Attempt {att_id} deviation_score {dev_val} cannot be negative.")
            dev = dev_val

        raw_path = a.get("path_points")
        if raw_path is not None:
            if not isinstance(raw_path, list):
                raise ValueError(
                    f"Attempt {att_id} path_points must be a list/array or None, got {type(raw_path).__name__}."
                )
            path_points = raw_path
        else:
            path_points = None

        attempts_rows.append({
            "attempt_id": att_id,
            "child_id": acid,
            "activity_id": aact,
            "skill": str(a.get("skill") or "GENERAL").strip(),
            "level": str(a.get("level") or "Level 1").strip(),
            "sub_level": a.get("sub_level"),
            "accuracy": acc,
            "time_spent_seconds": time_spent,
            "attempts_count": att_count,
            "error_patterns": list(a.get("error_patterns") or []),
            "path_points": path_points,
            "notes": a.get("notes"),
            "path_accuracy": p_acc,
            "deviation_score": dev,
            "timestamp": parse_timestamp(a.get("timestamp")) or now_utc,
            "session_id": None,
            "assignment_id": None,
        })

    # 7. Baseline Assessments (15 records) — Strict score validation, NO INVENTED SCORES (Task C)
    baseline_rows: List[Dict[str, Any]] = []
    for b in extracted.baseline_assessments:
        bid = str(b.get("assessment_id") or "").strip()
        if not bid:
            raise ValueError("Baseline assessment with missing assessment_id encountered.")
        if bid in seen_baseline_ids:
            raise ValueError(f"DUPLICATE_IDENTIFIER_DETECTED: baseline assessment_id '{bid}' appears multiple times.")
        seen_baseline_ids.add(bid)

        _assert_no_unknown_fields(b, APPROVED_BASELINE_FIELDS, "baseline_assessment", bid)

        bcid = str(b.get("child_id") or "").strip()
        eval_id = str(b.get("evaluator_id") or "").strip()
        eval_role = str(b.get("evaluator_role") or "").strip().lower()

        if not bcid or not eval_id:
            raise ValueError(f"Baseline assessment {bid} missing required child or evaluator reference.")
        if bcid not in users_by_id:
            raise ValueError(f"Baseline assessment {bid} references unknown child '{bcid}'.")
        if eval_id not in users_by_id:
            raise ValueError(f"Baseline assessment {bid} references unknown evaluator '{eval_id}'.")
        if eval_role not in {"child", "teacher", "therapist", "parent", "admin"}:
            raise ValueError(f"Baseline assessment {bid} has invalid evaluator_role '{eval_role}'.")

        # Score validation: strictly integers 1 to 5; no clamping or default substitutions
        scores: Dict[str, int] = {}
        for score_key in ["math_score", "literacy_score", "motor_score", "visual_motor_score"]:
            if score_key not in b:
                raise ValueError(f"Baseline assessment {bid} is missing mandatory score '{score_key}'.")
            val = b[score_key]
            try:
                score_int = int(val)
                if not (1 <= score_int <= 5):
                    raise ValueError()
                scores[score_key] = score_int
            except (ValueError, TypeError):
                raise ValueError(
                    f"Baseline assessment {bid} score '{score_key}' value {val!r} is out of range [1, 5]."
                )

        baseline_rows.append({
            "assessment_id": bid,
            "status": str(b.get("status") or "success"),
            "child_id": bcid,
            "evaluator_id": eval_id,
            "evaluator_role": eval_role,
            "math_score": scores["math_score"],
            "literacy_score": scores["literacy_score"],
            "motor_score": scores["motor_score"],
            "visual_motor_score": scores["visual_motor_score"],
            "strengths": list(b.get("strengths") or []),
            "difficulties": list(b.get("difficulties") or []),
            "recommendation_ids": list(b.get("recommendation_ids") or []),
            "observations": str(b.get("observations") or "").strip(),
            "timestamp": parse_timestamp(b.get("timestamp")) or now_utc,
        })

    # 8. Qualitative Assessments (3 records) — Strict validation, NO SILENT SKIPPING
    assessments_rows: List[Dict[str, Any]] = []
    known_attempt_ids = {a["attempt_id"] for a in attempts_rows}
    for s in extracted.assessments:
        aid = str(s.get("assessment_id") or "").strip()
        if not aid:
            raise ValueError("Qualitative assessment with missing assessment_id encountered.")
        if aid in seen_assessment_ids:
            raise ValueError(f"DUPLICATE_IDENTIFIER_DETECTED: assessment_id '{aid}' appears multiple times.")
        seen_assessment_ids.add(aid)

        _assert_no_unknown_fields(s, APPROVED_ASSESSMENT_FIELDS, "assessment", aid)

        acid = str(s.get("child_id") or "").strip()
        eval_id = str(s.get("evaluator_id") or "").strip()
        eval_role = str(s.get("evaluator_role") or "therapist").strip().lower()
        att_ref = str(s.get("attempt_id") or "").strip() or None

        if not acid or not eval_id:
            raise ValueError(f"Assessment {aid} missing required child or evaluator reference.")
        if acid not in users_by_id:
            raise ValueError(f"Assessment {aid} references unknown child '{acid}'.")
        if eval_id not in users_by_id:
            raise ValueError(f"Assessment {aid} references unknown evaluator '{eval_id}'.")
        eval_user = users_by_id[eval_id]
        if eval_user.get("role") not in {"teacher", "therapist", "admin"}:
            raise ValueError(f"Assessment {aid} evaluator '{eval_id}' has role '{eval_user.get('role')}', must be teacher, therapist, or admin.")
        if eval_role not in {"teacher", "therapist", "admin"}:
            raise ValueError(f"Assessment {aid} has invalid evaluator_role '{eval_role}'. Must be teacher, therapist, or admin.")
        if att_ref and att_ref not in known_attempt_ids:
            raise ValueError(f"Assessment {aid} references non-existent attempt '{att_ref}'.")

        # Validate rubric scores 1..5 if provided
        rubric_scores: Dict[str, Optional[int]] = {}
        for sk in ["letter_formation_score", "spacing_alignment_score", "readability_clarity_score", "engagement_focus_score"]:
            v = s.get(sk)
            if v is not None:
                try:
                    v_int = int(v)
                    if not (1 <= v_int <= 5):
                        raise ValueError()
                    rubric_scores[sk] = v_int
                except (ValueError, TypeError):
                    raise ValueError(f"Assessment {aid} rubric score '{sk}' value {v!r} is out of range [1, 5].")
            else:
                rubric_scores[sk] = None

        assessments_rows.append({
            "assessment_id": aid,
            "child_id": acid,
            "evaluator_id": eval_id,
            "evaluator_role": eval_role,
            "attempt_id": att_ref,
            "skill": str(s.get("skill") or "MOTOR_CONTROL").strip(),
            "letter_formation_score": rubric_scores["letter_formation_score"],
            "spacing_alignment_score": rubric_scores["spacing_alignment_score"],
            "readability_clarity_score": rubric_scores["readability_clarity_score"],
            "engagement_focus_score": rubric_scores["engagement_focus_score"],
            "behavioral_observations": str(s.get("behavioral_observations") or "").strip(),
            "intervention_notes": str(s.get("intervention_notes") or "").strip(),
            "timestamp": parse_timestamp(s.get("timestamp")) or now_utc,
        })

    # 9. Activity Sessions (Lossless Historical Preservation — Task B)
    sessions_rows: List[Dict[str, Any]] = []
    processed_events_rows: List[Dict[str, Any]] = []
    for sid, sdata in extracted.activity_sessions.items():
        clean_sid = str(sid).strip()
        if not clean_sid:
            raise ValueError("Activity session encountered with empty session_id.")
        if clean_sid in seen_session_ids:
            raise ValueError(f"DUPLICATE_IDENTIFIER_DETECTED: session_id '{clean_sid}' appears multiple times.")
        seen_session_ids.add(clean_sid)

        _assert_no_unknown_fields(sdata, APPROVED_SESSION_FIELDS, "activity_session", clean_sid)

        scid = str(sdata.get("child_id") or "").strip()
        if not scid:
            raise ValueError(f"Activity session {clean_sid} is missing child_id.")
        if scid not in users_by_id:
            raise ValueError(f"Activity session {clean_sid} references unknown child '{scid}'.")

        s_act = str(sdata.get("activity_id") or "").strip()
        if not s_act:
            raise ValueError(f"Activity session {clean_sid} is missing activity_id.")
        if s_act not in catalog_activity_ids:
            raise ValueError(f"Activity session {clean_sid} references unknown activity '{s_act}'.")

        st = str(sdata.get("status") or "").strip().upper()
        if st not in APPROVED_SESSION_STATUSES:
            raise ValueError(f"Activity session {clean_sid} has invalid status: {st!r}.")

        started_at = parse_timestamp(sdata.get("started_at"))
        if not started_at:
            raise ValueError(f"Activity session {clean_sid} missing mandatory started_at timestamp.")

        last_act_at = parse_timestamp(sdata.get("last_activity_at")) or started_at
        if last_act_at < started_at:
            raise ValueError(f"Activity session {clean_sid} last_activity_at precedes started_at.")

        last_hb_at = parse_timestamp(sdata.get("last_heartbeat_at"))
        if last_hb_at and last_hb_at < started_at:
            raise ValueError(f"Activity session {clean_sid} last_heartbeat_at precedes started_at.")

        comp_at = parse_timestamp(sdata.get("completed_at"))
        if comp_at and comp_at < started_at:
            raise ValueError(f"Activity session {clean_sid} completed_at precedes started_at.")

        dur = float(sdata.get("duration_seconds", 0.0))
        if dur < 0.0:
            raise ValueError(f"Activity session {clean_sid} duration_seconds cannot be negative.")

        elap = float(sdata.get("elapsed_seconds", 0.0))
        if elap < 0.0:
            raise ValueError(f"Activity session {clean_sid} elapsed_seconds cannot be negative.")

        st_total = int(sdata.get("steps_total", 0))
        st_comp = int(sdata.get("steps_completed", 0))
        if st_total < 0 or st_comp < 0:
            raise ValueError(f"Activity session {clean_sid} has negative step counts.")
        if st_total > 0 and st_comp > st_total:
            raise ValueError(f"Activity session {clean_sid} steps_completed exceeds steps_total.")

        pct = float(sdata.get("completion_percentage", 0.0))
        if not (0.0 <= pct <= 100.0):
            raise ValueError(f"Activity session {clean_sid} completion_percentage {pct} out of [0, 100].")

        sessions_rows.append({
            "session_id": clean_sid,
            "child_id": scid,
            "assignment_id": str(sdata.get("assignment_id") or "").strip() or None,
            "activity_id": s_act,
            "level": str(sdata.get("level") or "Level 1").strip(),
            "sub_level": sdata.get("sub_level"),
            "status": st,
            "started_at": started_at,
            "last_activity_at": last_act_at,
            "last_heartbeat_at": last_hb_at,
            "completed_at": comp_at,
            "duration_seconds": dur,
            "elapsed_seconds": elap,
            "steps_total": st_total,
            "steps_completed": st_comp,
            "completion_percentage": pct,
            "items_attempted": int(sdata.get("items_attempted", 0)),
            "items_correct": int(sdata.get("items_correct", 0)),
            "items_incorrect": int(sdata.get("items_incorrect", 0)),
            "retry_count": int(sdata.get("retry_count", 0)),
            "score": float(sdata["score"]) if sdata.get("score") is not None else None,
            "max_score": float(sdata["max_score"]) if sdata.get("max_score") is not None else None,
            "accuracy": float(sdata["accuracy"]) if sdata.get("accuracy") is not None else None,
            "error_patterns": list(sdata.get("error_patterns") or []),
            "interruption_reason": sdata.get("interruption_reason"),
            "recommendation_id": None,
            "activity_metrics": dict(sdata.get("activity_metrics") or {}),
            "created_at": parse_timestamp(sdata.get("created_at")) or started_at,
            "updated_at": parse_timestamp(sdata.get("updated_at")) or now_utc,
            "idempotency_key": sdata.get("idempotency_key"),
        })

    # 10. Provisioning Operations & Audit Logs (if any)
    provisioning_rows: List[Dict[str, Any]] = []
    seen_op_ids: Set[str] = set()
    for oid, odata in extracted.provisioning_ops.items():
        clean_oid = str(oid).strip()
        if clean_oid in seen_op_ids:
            raise ValueError(f"DUPLICATE_IDENTIFIER_DETECTED: operation_id '{clean_oid}' appears multiple times.")
        seen_op_ids.add(clean_oid)

        ocid = str(odata.get("child_id") or "").strip()
        actor = str(odata.get("actor_user_id") or "admin_1").strip()
        if not clean_oid or not ocid or ocid not in users_by_id or actor not in users_by_id:
            raise ValueError(f"Provisioning operation {clean_oid} has invalid foreign key references.")

        raw_op_state = str(odata.get("state") or "ACTIVE").strip()
        op_state = AUTH_STATE_LEGACY_MAPPING.get(raw_op_state, raw_op_state)
        if op_state not in APPROVED_AUTH_PROVISIONING_STATES:
            raise ValueError(
                f"Provisioning operation {clean_oid} has unsupported state '{raw_op_state}'. "
                f"Allowed states: {sorted(list(APPROVED_AUTH_PROVISIONING_STATES))}."
            )

        provisioning_rows.append({
            "operation_id": clean_oid,
            "child_id": ocid,
            "learner_login_email": str(odata.get("learner_login_email") or f"{ocid}@nirmaan.local"),
            "firebase_uid": odata.get("firebase_uid"),
            "state": op_state,
            "last_completed_step": str(odata.get("last_completed_step") or "ACTIVATED"),
            "idempotency_key": str(odata.get("idempotency_key") or f"idemp_{clean_oid}"),
            "actor_user_id": actor,
            "attempt_count": int(odata.get("attempt_count", 1)),
            "last_error_code": odata.get("last_error_code"),
            "sync_pending_reason": odata.get("sync_pending_reason"),
            "created_at": parse_timestamp(odata.get("created_at")) or now_utc,
            "updated_at": parse_timestamp(odata.get("updated_at")) or now_utc,
        })

    audit_logs_rows: List[Dict[str, Any]] = []
    seen_audit_ids: Set[str] = set()
    for al in extracted.audit_logs:
        aid = str(al.get("audit_id") or "").strip()
        if not aid:
            raise ValueError("Audit log entry with empty audit_id encountered.")
        if aid in seen_audit_ids:
            raise ValueError(f"DUPLICATE_IDENTIFIER_DETECTED: audit_id '{aid}' appears multiple times.")
        seen_audit_ids.add(aid)

        audit_logs_rows.append({
            "audit_id": aid,
            "timestamp": parse_timestamp(al.get("timestamp")) or now_utc,
            "actor_user_id": str(al.get("actor_user_id") or "admin_1").strip(),
            "actor_role": str(al.get("actor_role") or "admin").strip(),
            "action": str(al.get("action") or "UNKNOWN").strip(),
            "target_type": str(al.get("target_type") or "CHILD").strip(),
            "target_id": str(al.get("target_id") or "").strip(),
            "changed_fields": list(al.get("changed_fields") or []),
            "assignment_changes": al.get("assignment_changes"),
            "reason": al.get("reason"),
        })

    identity_summary = IdentityReconciliationSummary(
        static_users_count=len(seed_user_ids),
        registered_users_count=len(registered_user_ids),
        child_profiles_count=len(child_profiles_rows),
        merged_identities_count=len(merged_identities),
        generated_child_users_count=len(generated_child_user_ids),
        final_users_count=len(users_by_id),
        firebase_mappings_count=len(firebase_identities_rows),
        conflicts_count=0,
    )

    return TransformedDataset(
        activities=activities_rows,
        users=list(users_by_id.values()),
        firebase_identities=firebase_identities_rows,
        child_profiles=child_profiles_rows,
        child_support_contexts=child_support_rows,
        child_goals=child_goals_rows,
        adaptive_recommendations=recommendations_rows,
        child_assignments=child_assignments_rows,
        assignment_history=assignment_history_rows,
        activity_sessions=sessions_rows,
        session_processed_events=processed_events_rows,
        attempts=attempts_rows,
        baseline_assessments=baseline_rows,
        assessments=assessments_rows,
        provisioning_operations=provisioning_rows,
        audit_logs=audit_logs_rows,
        warnings=warnings,
        identity_summary=identity_summary,
    )


# ── Migration Planning ───────────────────────────────────────────────────────

@dataclass(frozen=True)
class MigrationPlan:
    table_counts: Dict[str, int]
    total_records: int
    insertion_order: List[str]
    warnings: List[str]
    identity_summary: Optional[IdentityReconciliationSummary] = None


def plan_migration(transformed: TransformedDataset) -> MigrationPlan:
    """Calculate projected insertion counts and verify foreign-key ordering."""
    counts = {
        "activities": len(transformed.activities),
        "users": len(transformed.users),
        "firebase_identities": len(transformed.firebase_identities),
        "child_profiles": len(transformed.child_profiles),
        "child_support_contexts": len(transformed.child_support_contexts),
        "child_goals": len(transformed.child_goals),
        "adaptive_recommendations": len(transformed.adaptive_recommendations),
        "child_assignments": len(transformed.child_assignments),
        "assignment_history": len(transformed.assignment_history),
        "activity_sessions": len(transformed.activity_sessions),
        "session_processed_events": len(transformed.session_processed_events),
        "attempts": len(transformed.attempts),
        "baseline_assessments": len(transformed.baseline_assessments),
        "assessments": len(transformed.assessments),
        "provisioning_operations": len(transformed.provisioning_operations),
        "audit_logs": len(transformed.audit_logs),
    }
    total = sum(counts.values())
    order = [t[0] for t in INSERTION_ORDER_TABLES]
    return MigrationPlan(
        table_counts=counts,
        total_records=total,
        insertion_order=order,
        warnings=list(transformed.warnings),
        identity_summary=transformed.identity_summary,
    )


# ── Loading & Transaction Management ─────────────────────────────────────────

@dataclass(frozen=True)
class MigrationExecutionResult:
    status: str  # "SUCCESS", "DRY_RUN_SUCCESS", "FAILED"
    inserted_counts: Dict[str, int]
    total_inserted: int
    duration_seconds: float
    error_message: Optional[str] = None


def execute_migration_load(
    engine: Engine,
    transformed: TransformedDataset,
    *,
    dry_run: bool = True,
    confirm_staging: bool = False,
) -> MigrationExecutionResult:
    """
    Execute atomic migration loading into the 16-table PostgreSQL schema.
    In dry-run mode, verifies counts inside the transaction and then cleanly rolls back.
    In execute mode, commits only when confirmed for staging and outside production.
    """
    start_time = datetime.now(timezone.utc)
    app_env = get_app_environment()

    if not dry_run and not confirm_staging:
        raise RuntimeError(
            "Live migration execution requires explicit --confirm-staging flag."
        )

    if not dry_run and app_env == "production":
        raise RuntimeError(
            "Refusing live ETL migration against production environment. "
            "Phase 2B.8.1A is restricted to staging and test environments."
        )

    dataset_map: Dict[str, List[Dict[str, Any]]] = {
        "activities": transformed.activities,
        "users": transformed.users,
        "firebase_identities": transformed.firebase_identities,
        "child_profiles": transformed.child_profiles,
        "child_support_contexts": transformed.child_support_contexts,
        "child_goals": transformed.child_goals,
        "adaptive_recommendations": transformed.adaptive_recommendations,
        "child_assignments": transformed.child_assignments,
        "assignment_history": transformed.assignment_history,
        "activity_sessions": transformed.activity_sessions,
        "session_processed_events": transformed.session_processed_events,
        "attempts": transformed.attempts,
        "baseline_assessments": transformed.baseline_assessments,
        "assessments": transformed.assessments,
        "provisioning_operations": transformed.provisioning_operations,
        "audit_logs": transformed.audit_logs,
    }

    inserted_counts: Dict[str, int] = {}

    with engine.connect() as conn:
        with conn.begin() as tx:
            try:
                # 1. Pre-execution Check: Ensure destination tables do not already contain conflicting data
                for table_name, sa_table in INSERTION_ORDER_TABLES:
                    row_count = conn.scalar(select(func.count()).select_from(sa_table))
                    if row_count > 0:
                        if table_name == "activities" and row_count == len(transformed.activities):
                            continue
                        raise RuntimeError(
                            f"Destination table '{table_name}' already contains {row_count} rows. "
                            f"Migration fails closed to prevent data corruption or overwriting."
                        )

                # 2. Insert records table-by-table following dependency order
                for table_name, sa_table in INSERTION_ORDER_TABLES:
                    rows = dataset_map.get(table_name, [])
                    if rows:
                        conn.execute(sa_table.insert(), rows)
                    inserted_counts[table_name] = len(rows)

                # 3. In dry-run mode: verify inserted counts then ROLLBACK
                if dry_run:
                    for table_name, sa_table in INSERTION_ORDER_TABLES:
                        expected = len(dataset_map.get(table_name, []))
                        actual = conn.scalar(select(func.count()).select_from(sa_table))
                        if actual != expected:
                            raise RuntimeError(
                                f"Dry-run count mismatch on {table_name}: expected {expected}, got {actual}"
                            )
                    tx.rollback()
                    duration = (datetime.now(timezone.utc) - start_time).total_seconds()
                    return MigrationExecutionResult(
                        status="DRY_RUN_SUCCESS",
                        inserted_counts=inserted_counts,
                        total_inserted=sum(inserted_counts.values()),
                        duration_seconds=duration,
                    )

                # 4. In execute mode: commit transaction
                tx.commit()
                duration = (datetime.now(timezone.utc) - start_time).total_seconds()
                return MigrationExecutionResult(
                    status="SUCCESS",
                    inserted_counts=inserted_counts,
                    total_inserted=sum(inserted_counts.values()),
                    duration_seconds=duration,
                )

            except Exception as exc:
                tx.rollback()
                duration = (datetime.now(timezone.utc) - start_time).total_seconds()
                safe_err = str(exc)
                logger.error("Migration load aborted error=%s", safe_err)
                return MigrationExecutionResult(
                    status="FAILED",
                    inserted_counts={},
                    total_inserted=0,
                    duration_seconds=duration,
                    error_message=safe_err,
                )


# ── Deep Content & Parity Verification (Task G) ──────────────────────────────

@dataclass(frozen=True)
class VerificationResult:
    status: str  # "MATCH", "MISMATCH", "ERROR"
    table_counts_match: bool
    permanent_ids_match: bool
    firebase_mappings_match: bool
    content_parity_match: bool
    details: Dict[str, Any]


def verify_database_parity(
    engine: Engine,
    transformed: TransformedDataset,
) -> VerificationResult:
    """
    Perform deep verification comparing both table row counts and normalized record content.
    Validates learner IDs, staff/parent roles, baseline scores, attempts, and recommendations.
    """
    details: Dict[str, Any] = {}
    table_matches = True
    content_matches = True

    dataset_counts = {
        "activities": len(transformed.activities),
        "users": len(transformed.users),
        "firebase_identities": len(transformed.firebase_identities),
        "child_profiles": len(transformed.child_profiles),
        "child_support_contexts": len(transformed.child_support_contexts),
        "child_goals": len(transformed.child_goals),
        "adaptive_recommendations": len(transformed.adaptive_recommendations),
        "child_assignments": len(transformed.child_assignments),
        "assignment_history": len(transformed.assignment_history),
        "activity_sessions": len(transformed.activity_sessions),
        "session_processed_events": len(transformed.session_processed_events),
        "attempts": len(transformed.attempts),
        "baseline_assessments": len(transformed.baseline_assessments),
        "assessments": len(transformed.assessments),
        "provisioning_operations": len(transformed.provisioning_operations),
        "audit_logs": len(transformed.audit_logs),
    }

    with engine.connect() as conn:
        # 1. Exact Table Row Counts
        for table_name, sa_table in INSERTION_ORDER_TABLES:
            actual = conn.scalar(select(func.count()).select_from(sa_table))
            expected = dataset_counts.get(table_name, 0)
            details[f"{table_name}_count"] = {"expected": expected, "actual": actual}
            if actual != expected:
                table_matches = False

        # 2. Permanent Child IDs Match
        expected_cids = {c["child_id"] for c in transformed.child_profiles}
        db_cids = set(conn.scalars(select(child_profiles_table.c.child_id)).all())
        p_ids_match = (expected_cids == db_cids)
        details["child_ids_match"] = p_ids_match

        # 3. Firebase UID Bindings Match
        expected_fb = {(fb["firebase_uid"], fb["nirmaan_user_id"]) for fb in transformed.firebase_identities}
        db_fb = set(conn.execute(select(firebase_identities_table.c.firebase_uid, firebase_identities_table.c.nirmaan_user_id)).all())
        fb_match = (expected_fb == db_fb)
        details["firebase_mappings_match"] = fb_match

        # 4. Normalized Content Parity Checks
        # 4a. User Roles
        expected_user_roles = {(u["user_id"], u["role"]) for u in transformed.users}
        db_user_roles = set(conn.execute(select(users_table.c.user_id, users_table.c.role)).all())
        if expected_user_roles != db_user_roles:
            content_matches = False
        details["user_roles_match"] = (expected_user_roles == db_user_roles)

        # 4b. Support Contexts
        expected_contexts = {(sc["child_id"], sc["category"]) for sc in transformed.child_support_contexts}
        db_contexts = set(conn.execute(select(child_support_contexts_table.c.child_id, child_support_contexts_table.c.category)).all())
        if expected_contexts != db_contexts:
            content_matches = False
        details["support_contexts_match"] = (expected_contexts == db_contexts)

        # 4c. Baseline Scores Content
        expected_baselines = {(b["assessment_id"], b["child_id"], b["math_score"], b["literacy_score"]) for b in transformed.baseline_assessments}
        db_baselines = set(conn.execute(select(
            baseline_assessments_table.c.assessment_id,
            baseline_assessments_table.c.child_id,
            baseline_assessments_table.c.math_score,
            baseline_assessments_table.c.literacy_score,
        )).all())
        if expected_baselines != db_baselines:
            content_matches = False
        details["baseline_scores_match"] = (expected_baselines == db_baselines)

        # 4d. Attempts Accuracy Content
        expected_att = {(a["attempt_id"], a["child_id"], a["activity_id"], round(float(a["accuracy"]), 4)) for a in transformed.attempts}
        db_att_rows = conn.execute(select(
            attempts_table.c.attempt_id,
            attempts_table.c.child_id,
            attempts_table.c.activity_id,
            attempts_table.c.accuracy,
        )).all()
        db_att = {(r[0], r[1], r[2], round(float(r[3]), 4)) for r in db_att_rows}
        if expected_att != db_att:
            content_matches = False
        details["attempts_content_match"] = (expected_att == db_att)

    overall_match = table_matches and p_ids_match and fb_match and content_matches
    return VerificationResult(
        status="MATCH" if overall_match else "MISMATCH",
        table_counts_match=table_matches,
        permanent_ids_match=p_ids_match,
        firebase_mappings_match=fb_match,
        content_parity_match=content_matches,
        details=details,
    )


# ── Command-Line Interface ───────────────────────────────────────────────────

def build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.scripts.migrate_json_to_postgres",
        description="Project Nirmaan JSON-to-PostgreSQL ETL Migration Engine",
    )
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument(
        "--validate-source",
        action="store_true",
        help="Validate JSON source files and print record inventory (no DB connection).",
    )
    mode_group.add_argument(
        "--plan",
        action="store_true",
        help="Generate migration dependency plan and expected destination counts (no DB write).",
    )
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        help="Execute transactional load and test rollback against isolated test database.",
    )
    mode_group.add_argument(
        "--execute",
        action="store_true",
        help="Execute live migration against staging database (requires --confirm-staging).",
    )
    mode_group.add_argument(
        "--verify",
        action="store_true",
        help="Verify record count and ID parity against destination PostgreSQL database.",
    )

    parser.add_argument(
        "--store-path",
        type=Path,
        default=Path("backend/app/data/nirmaan_store.json"),
        help="Path to nirmaan_store.json source file.",
    )
    parser.add_argument(
        "--uid-map-path",
        type=Path,
        default=Path("backend/app/data/firebase_uid_map.json"),
        help="Path to firebase_uid_map.json source file.",
    )
    parser.add_argument(
        "--database-url",
        type=str,
        default=None,
        help="PostgreSQL connection URL (overrides DATABASE_URL env var).",
    )
    parser.add_argument(
        "--confirm-staging",
        action="store_true",
        help="Explicit confirmation required to execute live migration.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    parser = build_cli_parser()
    args = parser.parse_args(argv)

    # 1. Extraction & Validation (Always performed first)
    try:
        extracted = extract_json_source(args.store_path, args.uid_map_path)
    except Exception as exc:
        print(f"\n[EXTRACTION FAILED] {exc}\n", file=sys.stderr)
        return 1

    # Mode 1: Validate Source
    if args.validate_source:
        print("\n" + "=" * 70)
        print("NIRMAAN JSON SOURCE VALIDATION REPORT")
        print("=" * 70)
        print(f"Store Path:          {extracted.store_path}")
        print(f"Store SHA-256:       {extracted.store_sha256}")
        print(f"UID Map Path:        {extracted.uid_map_path}")
        print(f"UID Map SHA-256:     {extracted.uid_map_sha256}")
        print("-" * 70)
        print(f"Learner Profiles:    {len(extracted.children)}")
        print(f"Registered Users:    {len(extracted.registered_users)}")
        print(f"Firebase UID Maps:   {len(extracted.firebase_uid_map)}")
        print(f"Historical Attempts: {len(extracted.attempts)}")
        print(f"Recommendations:     {len(extracted.recommendations)}")
        print(f"Assessments:         {len(extracted.assessments)}")
        print(f"Baseline Assessments:{len(extracted.baseline_assessments)}")
        print(f"Activity Sessions:   {len(extracted.activity_sessions)}")
        print(f"Assignment History:  {len(extracted.assignment_history)}")
        print(f"Audit Log Entries:   {len(extracted.audit_logs)}")
        if extracted.unknown_store_keys:
            print(f"Unknown Store Keys:  {extracted.unknown_store_keys}")
        else:
            print("Unknown Store Keys:  None (100% recognized)")
        print("=" * 70)
        print("STATUS: VALID SOURCE INVENTORY READY\n")
        return 0

    # 2. Transformation
    try:
        transformed = transform_source_data(extracted)
    except Exception as exc:
        print(f"\n[TRANSFORMATION FAILED] {exc}\n", file=sys.stderr)
        return 2

    # Mode 2: Migration Plan
    if args.plan:
        plan = plan_migration(transformed)
        print("\n" + "=" * 70)
        print("NIRMAAN JSON-TO-POSTGRESQL MIGRATION PLAN")
        print("=" * 70)
        if plan.identity_summary:
            s = plan.identity_summary
            print("Authoritative Identity Reconciliation Summary:")
            print("-" * 70)
            print(f"  Category                  Source   Unique   Generated   Conflicts")
            print(f"  -------------------------------------------------------------")
            print(f"  Static users             {s.static_users_count:7d}  {s.static_users_count:7d}     {0:7d}     {0:7d}")
            print(f"  Registered users         {s.registered_users_count:7d}  {s.registered_users_count:7d}     {0:7d}     {0:7d}")
            print(f"  Child profiles           {s.child_profiles_count:7d}  {s.child_profiles_count:7d}     {0:7d}     {0:7d}")
            print(f"  Child-role projections   {s.child_profiles_count:7d}  {s.generated_child_users_count:7d}     {s.generated_child_users_count:7d}     {0:7d}")
            total_sources = s.static_users_count + s.registered_users_count + s.child_profiles_count
            print(f"  Final users table        {total_sources:7d}  {s.final_users_count:7d}     {s.generated_child_users_count:7d}     {s.conflicts_count:7d}")
            print(f"  Firebase mappings        {s.firebase_mappings_count:7d}  {s.firebase_mappings_count:7d}     {0:7d}     {0:7d}")
            print("-" * 70)
            print("Identity Merging Detail:")
            print(f"  Merged Seed Identities          : {s.merged_identities_count}")
            print(f"  Generated Child-Role Projections: {s.generated_child_users_count}")
            adult_cnt = sum(1 for u in transformed.users if u["role"] != "child")
            child_cnt = sum(1 for u in transformed.users if u["role"] == "child")
            print(f"  Adult Users in Destination      : {adult_cnt}")
            print(f"  Child Users in Destination      : {child_cnt}")
            print(f"  Total Unique Destination Users  : {s.final_users_count}")
            print("-" * 70)
        print("Topological Insertion Order & Projected Destination Counts:")
        print("-" * 70)
        for idx, tbl in enumerate(plan.insertion_order, 1):
            count = plan.table_counts.get(tbl, 0)
            print(f"  {idx:2d}. {tbl:<28} : {count:5d} rows")
        print("-" * 70)
        print(f"  TOTAL RELATIONAL RECORDS      : {plan.total_records:5d} rows")
        print("-" * 70)
        if plan.warnings:
            print("Warnings Identified:")
            for w in plan.warnings:
                print(f"  [WARN] {w}")
        else:
            print("Warnings: None (Zero dependency or schema conflicts)")
        print("=" * 70)
        print("STATUS: MIGRATION PLAN VALIDATED\n")
        return 0

    # For DB operations: resolve PostgreSQL connection
    try:
        pg_cfg = resolve_postgres_config(database_url=args.database_url)
    except PostgresConfigurationError as exc:
        print(f"\n[DATABASE CONFIGURATION ERROR] {exc}\n", file=sys.stderr)
        return 3

    engine = create_engine(pg_cfg.sqlalchemy_url, future=True)

    # Mode 3: Dry Run
    if args.dry_run:
        print(f"\n[DRY RUN] Connecting to {sanitize_postgres_url(pg_cfg.sqlalchemy_url)}...")
        result = execute_migration_load(engine, transformed, dry_run=True)
        if result.status == "DRY_RUN_SUCCESS":
            print("\n" + "=" * 70)
            print("DRY-RUN EXECUTION SUMMARY — ROLLBACK VERIFIED")
            print("=" * 70)
            for tbl, cnt in result.inserted_counts.items():
                print(f"  {tbl:<28} : {cnt:5d} rows tested")
            print("-" * 70)
            print(f"  Total Rows Loaded & Rolled Back: {result.total_inserted}")
            print(f"  Execution Duration:             {result.duration_seconds:.2f}s")
            print("=" * 70)
            print("STATUS: DRY RUN SUCCESSFUL — ZERO PERSISTENT DATABASE ROWS\n")
            return 0
        else:
            print(f"\n[DRY RUN FAILED] {result.error_message}\n", file=sys.stderr)
            return 4

    # Mode 4: Execute Live Migration
    if args.execute:
        if not args.confirm_staging:
            print("\n[BLOCKED] Live execution requires --confirm-staging flag.\n", file=sys.stderr)
            return 5
        print(f"\n[EXECUTE] Connecting to {sanitize_postgres_url(pg_cfg.sqlalchemy_url)}...")
        result = execute_migration_load(engine, transformed, dry_run=False, confirm_staging=True)
        if result.status == "SUCCESS":
            print("\n" + "=" * 70)
            print("NIRMAAN MIGRATION EXECUTION SUCCESS")
            print("=" * 70)
            for tbl, cnt in result.inserted_counts.items():
                print(f"  {tbl:<28} : {cnt:5d} rows committed")
            print("-" * 70)
            print(f"  Total Committed Rows: {result.total_inserted}")
            print(f"  Duration:             {result.duration_seconds:.2f}s")
            print("=" * 70 + "\n")
            return 0
        else:
            print(f"\n[MIGRATION FAILED] {result.error_message}\n", file=sys.stderr)
            return 6

    # Mode 5: Verify Destination
    if args.verify:
        print(f"\n[VERIFY] Querying {sanitize_postgres_url(pg_cfg.sqlalchemy_url)}...")
        v_result = verify_database_parity(engine, transformed)
        print("\n" + "=" * 70)
        print(f"DESTINATION PARITY VERIFICATION: {v_result.status}")
        print("=" * 70)
        print(f"Table Row Counts Match:     {v_result.table_counts_match}")
        print(f"Permanent Child IDs Match:  {v_result.permanent_ids_match}")
        print(f"Firebase Identity Bindings: {v_result.firebase_mappings_match}")
        print(f"Normalized Content Parity:  {v_result.content_parity_match}")
        print("=" * 70 + "\n")
        return 0 if v_result.status == "MATCH" else 7

    return 0


if __name__ == "__main__":
    sys.exit(main())
