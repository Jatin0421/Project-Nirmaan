"""
Data persistence and in-memory repository for Project Nirmaan.
Maintains relational entities, content banks, attempts, recommendations, and assessments.
Preserves historical records longitudinally without destructive overwrites.

Authentication Note:
  - Password-based authentication has been removed. Firebase Authentication
    handles all credential verification.
  - firebase_uid_map maps Firebase UIDs to Nirmaan user_ids for profile lookup.
  - To register a Firebase user: add their uid → nirmaan_user_id mapping.
"""

import json
import logging
import os
import sys
import tempfile
import threading
import time
import uuid
from datetime import date as _date, datetime, timezone
from typing import Dict, List, Optional, Any, Union
from app.models.schemas import (
    User, UserRole, ChildProfile, ChildGoal, ActivityCategory,
    DisabilityCategory, AttemptRecord, AdaptiveRecommendation,
    RecommendationStatus, RecommendationAction, AssessmentRubricRecord,
    ChildCreateRequest, ChildUpdateRequest, ChildAssignmentUpdateRequest,
    AuditLogRecord, OperationalAuditReason,
    BaselineAssessmentSubmission, BaselineAssessmentRecord,
    ChildProvisioningState, ProvisioningOperationRecord,
    AssignmentCreateRequest, AssignmentUpdateRequest,
    ChildGoalCreateRequest, ChildGoalUpdateRequest,
    ActivitySessionRecord, ActivitySessionStatus,
    ActivitySessionProgressRequest,
    ActivitySessionCompleteRequest,
)

from app.services.catalog import (
    PHASE3_ASSIGNABLE_ACTIVITY_IDS,
    get_initial_activities,
    get_initial_content_banks,
)

logger = logging.getLogger("nirmaan.db")

_DEFAULT_DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
_DEFAULT_DATA_FILE_PATH = os.path.join(_DEFAULT_DATA_DIR, "nirmaan_store.json")
_DEFAULT_UID_MAP_FILE_PATH = os.path.join(_DEFAULT_DATA_DIR, "firebase_uid_map.json")

DATA_FILE_PATH = os.environ.get(
    "NIRMAAN_STORE_PATH",
    _DEFAULT_DATA_FILE_PATH,
)
UID_MAP_FILE_PATH = os.environ.get(
    "NIRMAAN_UID_MAP_PATH",
    _DEFAULT_UID_MAP_FILE_PATH,
)

_INITIAL_DATA_FILE_PATH = DATA_FILE_PATH
_INITIAL_UID_MAP_FILE_PATH = UID_MAP_FILE_PATH


class LiveDatabaseWriteBlockedError(RuntimeError):
    """Raised when an automated test run attempts to write to live repository data files."""


class ConcurrentDatabaseWriteError(RuntimeError):
    """Raised when a stale Database instance attempts to overwrite newer persisted state."""


class CorruptedStoreError(RuntimeError):
    """Raised when an existing JSON store file is unreadable or cannot be parsed safely."""


_LOCK_REGISTRY_GUARD = threading.Lock()
_PATH_LOCKS: Dict[str, threading.RLock] = {}
_ACTIVE_WRITE_EPOCHS: Dict[str, int] = {}


def _canonical_path(path: str) -> str:
    """Resolve symlinks, relative segments, and OS case rules into a canonical path."""
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def _get_lock_for_path(path: str) -> threading.RLock:
    """Return a process-wide reentrant lock keyed by canonical target path."""
    canonical = _canonical_path(path)
    with _LOCK_REGISTRY_GUARD:
        lock = _PATH_LOCKS.get(canonical)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[canonical] = lock
        return lock


_PROTECTED_LIVE_DATA_DIR = _canonical_path(_DEFAULT_DATA_DIR)
_PROTECTED_LIVE_PATHS = frozenset(
    {
        _canonical_path(_DEFAULT_DATA_FILE_PATH),
        _canonical_path(_DEFAULT_DATA_FILE_PATH + ".tmp"),
        _canonical_path(_DEFAULT_UID_MAP_FILE_PATH),
        _canonical_path(_DEFAULT_UID_MAP_FILE_PATH + ".tmp"),
    }
)


def _is_pytest_running() -> bool:
    """Detect active pytest execution reliably even if PYTEST_CURRENT_TEST is unset."""
    return (
        "pytest" in sys.modules
        or "_pytest" in sys.modules
        or bool(os.environ.get("PYTEST_CURRENT_TEST"))
    )


def _assert_safe_write_path(target_path: str, *, operation: str) -> None:
    """Block test writes whose canonical target touches protected live repository files."""
    if not _is_pytest_running():
        return
    canonical_target = _canonical_path(target_path)
    canonical_tmp = _canonical_path(target_path + ".tmp")
    for candidate in (canonical_target, canonical_tmp):
        is_protected_file = candidate in _PROTECTED_LIVE_PATHS
        is_inside_live_dir = (
            os.path.dirname(candidate) == _PROTECTED_LIVE_DATA_DIR
            or candidate == _PROTECTED_LIVE_DATA_DIR
        )
        if is_protected_file or is_inside_live_dir:
            raise LiveDatabaseWriteBlockedError(
                f"Blocked test {operation} to protected live repository path: {target_path}"
            )


class Database:
    def __init__(
        self,
        store_path: Optional[str] = None,
        uid_map_path: Optional[str] = None,
        *,
        _is_default_singleton: bool = False,
        defer_disk_io: Optional[bool] = None,
    ):
        self._is_default_global_singleton: bool = bool(_is_default_singleton)
        self._explicit_store_path: Optional[str] = store_path
        self._explicit_uid_map_path: Optional[str] = uid_map_path
        self._env_store_path_at_init: Optional[str] = os.environ.get("NIRMAAN_STORE_PATH")
        self._env_uid_map_path_at_init: Optional[str] = os.environ.get("NIRMAAN_UID_MAP_PATH")
        self.data_file_path: str = self._resolve_data_file_path()
        self.uid_map_file_path: str = self._resolve_uid_map_path()

        self.users: Dict[str, User] = {}
        # firebase_uid_map: maps Firebase UID → Nirmaan user_id
        # Populated at user registration or by admin setup scripts.
        # Example: { "firebase_uid_abc123": "teacher_1" }
        self.firebase_uid_map: Dict[str, str] = {}
        self.child_profiles: Dict[str, ChildProfile] = {}
        self.activities: Dict[str, Dict[str, Any]] = {}
        self.content_banks: Dict[str, Dict[str, Any]] = {}
        self.attempts: List[AttemptRecord] = []
        self.recommendations: List[AdaptiveRecommendation] = []
        self.assessments: List[AssessmentRubricRecord] = []
        self.baseline_assessments: List[BaselineAssessmentRecord] = []
        self.registered_users: Dict[str, User] = {}
        self.audit_logs: List[AuditLogRecord] = []  # Phase 2: privacy-safe audit trail
        self.provisioning_ops: Dict[str, ProvisioningOperationRecord] = {}  # Phase 3 durable journal
        self.activity_sessions: Dict[str, ActivitySessionRecord] = {}  # Phase 4 activity session tracking
        self._known_store_epochs: Dict[str, int] = {}
        self._known_uid_epochs: Dict[str, int] = {}
        self._store_load_failed: bool = False
        self._uid_map_load_failed: bool = False
        self._session_lock = self._get_store_lock()

        configured_backend = (os.environ.get("NIRMAAN_DB_BACKEND", "json") or "json").strip().lower()
        if defer_disk_io is None:
            should_defer_disk_io = (
                self._is_default_global_singleton
                and configured_backend in ("postgresql", "postgres")
            )
        else:
            should_defer_disk_io = bool(defer_disk_io)
        self._disk_io_deferred: bool = should_defer_disk_io

        if should_defer_disk_io:
            # Skip disk reads and firebase_uid_map creation when PostgreSQL backend is active.
            self.activities = get_initial_activities()
            self.content_banks = get_initial_content_banks()
        else:
            self._seed_initial_data()
            self._load_from_disk()
            self._load_uid_map()

    def _get_store_lock(self) -> threading.RLock:
        """Return the reentrant lock protecting the resolved store JSON file."""
        return _get_lock_for_path(self._resolve_data_file_path())

    def _get_uid_map_lock(self) -> threading.RLock:
        """Return the reentrant lock protecting the resolved Firebase UID map JSON file."""
        return _get_lock_for_path(self._resolve_uid_map_path())

    def _resolve_data_file_path(self) -> str:
        """Resolve store JSON path: explicit arg > init env > monkeypatched constant > current env > default."""
        explicit = getattr(self, "_explicit_store_path", None)
        if explicit:
            return explicit
        env_at_init = getattr(self, "_env_store_path_at_init", None)
        if env_at_init:
            return env_at_init
        if DATA_FILE_PATH != _INITIAL_DATA_FILE_PATH:
            return DATA_FILE_PATH
        current_env = os.environ.get("NIRMAAN_STORE_PATH")
        if current_env:
            return current_env
        return DATA_FILE_PATH

    def _resolve_uid_map_path(self) -> str:
        """Resolve UID map JSON path: explicit arg > init env > monkeypatched constant > current env > default."""
        explicit = getattr(self, "_explicit_uid_map_path", None)
        if explicit:
            return explicit
        env_at_init = getattr(self, "_env_uid_map_path_at_init", None)
        if env_at_init:
            return env_at_init
        if UID_MAP_FILE_PATH != _INITIAL_UID_MAP_FILE_PATH:
            return UID_MAP_FILE_PATH
        current_env = os.environ.get("NIRMAAN_UID_MAP_PATH")
        if current_env:
            return current_env
        return UID_MAP_FILE_PATH

    def _seed_initial_data(self):
        # 1. Users
        self.users = {
            "child_1": User(user_id="child_1", full_name="Aarav Patel", email="aarav@nirmaan.local", role=UserRole.CHILD),
            "child_2": User(user_id="child_2", full_name="Ananya Rao", email="ananya@nirmaan.local", role=UserRole.CHILD),
            "child_3": User(user_id="child_3", full_name="Rohan Joshi", email="rohan@nirmaan.local", role=UserRole.CHILD),
            "teacher_1": User(user_id="teacher_1", full_name="Priya Sharma (Special Educator)", email="priya.teacher@nirmaan.local", role=UserRole.TEACHER),
            "therapist_1": User(user_id="therapist_1", full_name="Dr. Meera Nambiar (OT)", email="meera.therapist@nirmaan.local", role=UserRole.THERAPIST),
            "parent_1": User(user_id="parent_1", full_name="Rajesh Patel (Parent)", email="rajesh.parent@nirmaan.local", role=UserRole.PARENT),
            "admin_1": User(user_id="admin_1", full_name="Centre Administrator", email="admin@nirmaan.local", role=UserRole.ADMIN),
        }
        # NOTE: Passwords removed. Firebase Authentication handles credentials.
        # firebase_uid_map is loaded from firebase_uid_map.json (set by admin).

        # 2. Child Profiles
        self.child_profiles = {
            "child_1": ChildProfile(
                child_id="child_1",
                name="Aarav Patel",
                age=8,
                dob="2018-05-12",
                support_context=[DisabilityCategory.AUTISM, DisabilityCategory.DYSGRAPHIA],
                strengths=["Visual patterns", "Number recognition", "Memory"],
                difficulties=["Fine-motor finger coordination", "Pencil grasp/tracing", "Sensory overload"],
                teacher_id="teacher_1",
                therapist_id="therapist_1",
                parent_id="parent_1",
                goals=[
                    ChildGoal(goal_id="g1", title="Improve path accuracy on letter tracing to >70%", category=ActivityCategory.MOTOR_CONTROL, target_date="2026-11-30"),
                    ChildGoal(goal_id="g2", title="Master single-digit coin recognition and exact change", category=ActivityCategory.MATHEMATICS, target_date="2026-10-15")
                ],
                active_assignments=[
                    {"activity_id": "motor_trace", "level": "Level 1", "sub_level": None, "assigned_by": "therapist_1"},
                    {"activity_id": "math_money", "level": "Level 1", "sub_level": "A", "assigned_by": "teacher_1"},
                    {"activity_id": "lit_phonics", "level": "Level 1", "sub_level": None, "assigned_by": "teacher_1"},
                    {"activity_id": "vm_fish_tap", "level": "Level 1", "sub_level": None, "assigned_by": "therapist_1"}
                ]
            ),
            "child_2": ChildProfile(
                child_id="child_2",
                name="Ananya Rao",
                age=9,
                dob="2017-08-22",
                support_context=[DisabilityCategory.DYSCALCULIA, DisabilityCategory.ADHD],
                strengths=["Storytelling", "Drawing", "Verbal phonics"],
                difficulties=["Number ordering", "Mental addition", "Sustained attention"],
                teacher_id="teacher_1",
                therapist_id="therapist_1",
                parent_id="parent_1",
                goals=[
                    ChildGoal(goal_id="g3", title="Master counting groups of 10 objects", category=ActivityCategory.MATHEMATICS, target_date="2026-10-30")
                ],
                active_assignments=[
                    {"activity_id": "math_counting", "level": "Level 1", "sub_level": None, "assigned_by": "teacher_1"},
                    {"activity_id": "mem_cards", "level": "Level 1", "sub_level": None, "assigned_by": "teacher_1"}
                ]
            ),
            "child_3": ChildProfile(
                child_id="child_3",
                name="Rohan Joshi",
                age=7,
                dob="2019-02-14",
                support_context=[DisabilityCategory.AMBLYOPIA],
                strengths=["Enthusiastic", "Auditory rhythm", "Vocabulary"],
                difficulties=["Visual tracking of moving targets", "Eye-hand coordination"],
                teacher_id="teacher_1",
                therapist_id="therapist_1",
                parent_id="parent_1",
                goals=[
                    ChildGoal(goal_id="g4", title="Complete visual tracking exercises with 3 moving objects", category=ActivityCategory.VISUAL_MOTOR, target_date="2026-12-01")
                ],
                active_assignments=[
                    {"activity_id": "vm_fish_tap", "level": "Level 1", "sub_level": None, "assigned_by": "therapist_1"},
                    {"activity_id": "motor_trace", "level": "Level 1", "sub_level": None, "assigned_by": "therapist_1"}
                ]
            )
        }

        # 3. Activities Registry & 4. Rich Content Banks (canonical static catalog)
        self.activities = get_initial_activities()
        self.content_banks = get_initial_content_banks()

        # 5. Seed Attempts History
        # We seed a few realistic attempts so dashboards and adaptive evaluation show longitudinal data
        self.attempts = [
            AttemptRecord(
                attempt_id="att_101",
                child_id="child_1",
                activity_id="motor_trace",
                skill="MOTOR_LINE_TRACE",
                level="Level 1",
                accuracy=0.65,
                time_spent_seconds=42.0,
                path_accuracy=0.65,
                deviation_score=18.4,
                timestamp=time.time() - 86400 * 2
            ),
            AttemptRecord(
                attempt_id="att_102",
                child_id="child_1",
                activity_id="motor_trace",
                skill="MOTOR_LINE_TRACE",
                level="Level 1",
                accuracy=0.55,
                time_spent_seconds=48.0,
                path_accuracy=0.55,
                deviation_score=24.1,
                timestamp=time.time() - 86400
            ),
            AttemptRecord(
                attempt_id="att_103",
                child_id="child_1",
                activity_id="math_money",
                skill="MATH_CHANGE_CALC",
                level="Level 1",
                accuracy=0.85,
                time_spent_seconds=30.0,
                timestamp=time.time() - 3600 * 5
            )
        ]

        # 6. Seed Initial Recommendation (Pending Educator Review)
        self.recommendations = [
            AdaptiveRecommendation(
                recommendation_id="rec_init_01",
                child_id="child_1",
                activity_id="motor_trace",
                skill="MOTOR_LINE_TRACE",
                current_level="Level 1",
                current_sub_level=None,
                recommended_action=RecommendationAction.BRANCH_SUBLEVEL_EASIER,
                target_level="Level 1",
                target_sub_level="A",
                reason="Accuracy over the last 2 consecutive attempts averaged 60% with finger jitter. Recommending supportive sub-level A with wider guidance borders.",
                metrics_summary={"window_size": 2, "average_accuracy": 0.60, "latest_time_seconds": 48.0},
                status=RecommendationStatus.PENDING,
                created_at=time.time() - 3600
            )
        ]

        # 7. Seed Initial Assessment Rubric
        self.assessments = [
            AssessmentRubricRecord(
                assessment_id="asmt_01",
                child_id="child_1",
                evaluator_id="therapist_1",
                evaluator_role=UserRole.THERAPIST,
                attempt_id="att_102",
                skill="MOTOR_LINE_TRACE",
                letter_formation_score=3,
                spacing_alignment_score=3,
                readability_clarity_score=3,
                engagement_focus_score=4,
                behavioral_observations="Aarav maintained steady concentration for 12 minutes. Finger touch drifted on acute turns. Good willingness to retry.",
                intervention_notes="Continue supportive line tracing before progressing to multi-stroke letters.",
                timestamp=time.time() - 80000
            )
        ]

    def _atomic_write_json(
        self,
        *,
        target_path: str,
        payload: Any,
        operation: str,
        error_label: str,
        known_epochs: Dict[str, int],
    ) -> None:
        """Persist JSON atomically using a unique same-dir temp file, fsync, and os.replace."""
        canonical_target = _canonical_path(target_path)
        _assert_safe_write_path(target_path, operation=operation)
        lock = _get_lock_for_path(target_path)
        tmp_path: Optional[str] = None
        try:
            with lock:
                with _LOCK_REGISTRY_GUARD:
                    active_epoch = _ACTIVE_WRITE_EPOCHS.get(canonical_target, 0)
                known_epoch = known_epochs.get(canonical_target)
                if known_epoch is None:
                    if active_epoch > 0 and os.path.exists(target_path):
                        raise ConcurrentDatabaseWriteError(
                            f"Concurrent modification detected for '{target_path}'; reload before writing."
                        )
                elif known_epoch != active_epoch:
                    raise ConcurrentDatabaseWriteError(
                        f"Concurrent modification detected for '{target_path}' "
                        f"(instance epoch {known_epoch} != active epoch {active_epoch}); reload before writing."
                    )

                target_dir = os.path.dirname(target_path)
                if target_dir:
                    os.makedirs(target_dir, exist_ok=True)
                write_dir = target_dir if target_dir else "."
                base_name = os.path.basename(target_path) or "nirmaan_data.json"

                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    dir=write_dir,
                    prefix=f".{base_name}.",
                    suffix=f".{os.getpid()}.{threading.get_ident()}.tmp",
                    delete=False,
                ) as tmp_file:
                    tmp_path = tmp_file.name
                    _assert_safe_write_path(tmp_path, operation=operation)
                    json.dump(payload, tmp_file, indent=2)
                    tmp_file.flush()
                    os.fsync(tmp_file.fileno())

                os.replace(tmp_path, target_path)
                tmp_path = None

                with _LOCK_REGISTRY_GUARD:
                    new_epoch = _ACTIVE_WRITE_EPOCHS.get(canonical_target, 0) + 1
                    _ACTIVE_WRITE_EPOCHS[canonical_target] = new_epoch
                    known_epochs[canonical_target] = new_epoch
        except LiveDatabaseWriteBlockedError:
            raise
        except Exception as e:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            logger.warning("%s error_type=%s", error_label, type(e).__name__)
            raise

    def _save_to_disk(self):
        with self._get_store_lock():
            target_path = self._resolve_data_file_path()
            self.data_file_path = target_path
            if getattr(self, "_store_load_failed", False):
                raise CorruptedStoreError(
                    f"Refusing to overwrite store file '{target_path}' after a failed load."
                )
            data = {
                "attempts": [a.model_dump() for a in self.attempts],
                "recommendations": [r.model_dump() for r in self.recommendations],
                "assessments": [s.model_dump() for s in self.assessments],
                "baseline_assessments": [b.model_dump() for b in self.baseline_assessments],
                "children": {cid: c.model_dump() for cid, c in self.child_profiles.items()},
                "registered_users": {uid: u.model_dump() for uid, u in self.registered_users.items()},
                "audit_logs": [al.model_dump() for al in self.audit_logs],  # Phase 2
                "provisioning_ops": {oid: op.model_dump() for oid, op in self.provisioning_ops.items()},  # Phase 3
                "activity_sessions": {sid: s.model_dump() for sid, s in self.activity_sessions.items()},  # Phase 4
            }
            self._atomic_write_json(
                target_path=target_path,
                payload=data,
                operation="_save_to_disk",
                error_label="Failed to save to disk",
                known_epochs=self._known_store_epochs,
            )

    @staticmethod
    def _normalize_audit_reason(
        reason: Optional[Union[OperationalAuditReason, str]],
        default: OperationalAuditReason,
    ) -> OperationalAuditReason:
        """Validate and normalize an operational audit reason code."""
        if reason is None:
            return default
        if isinstance(reason, OperationalAuditReason):
            return reason
        if isinstance(reason, str):
            normalized = reason.strip()
            if not normalized:
                return default
            try:
                return OperationalAuditReason(normalized)
            except ValueError as exc:
                allowed = ", ".join(r.value for r in OperationalAuditReason)
                raise ValueError(
                    f"Invalid audit reason '{reason}'. Allowed operational codes: {allowed}."
                ) from exc
        raise ValueError("Invalid audit reason type.")

    def _commit_child_mutation(
        self,
        child_id: str,
        candidate_child: ChildProfile,
        audit_record: AuditLogRecord,
        candidate_user: Optional[User] = None,
    ) -> ChildProfile:
        """Publish a learner profile mutation and roll back in-memory state if disk save fails."""
        with self._get_store_lock():
            had_child = child_id in self.child_profiles
            prev_child = self.child_profiles[child_id].model_copy(deep=True) if had_child else None
            had_user = child_id in self.users
            prev_user = self.users[child_id].model_copy(deep=True) if had_user else None
            prev_audit_len = len(self.audit_logs)

            self.child_profiles[child_id] = candidate_child
            if candidate_user is not None:
                self.users[child_id] = candidate_user
            self._append_audit_log(audit_record)

            try:
                self._save_to_disk()
            except Exception:
                if had_child and prev_child is not None:
                    self.child_profiles[child_id] = prev_child
                else:
                    self.child_profiles.pop(child_id, None)

                if candidate_user is not None:
                    if had_user and prev_user is not None:
                        self.users[child_id] = prev_user
                    else:
                        self.users.pop(child_id, None)

                del self.audit_logs[prev_audit_len:]
                raise

            return candidate_child

    def _load_from_disk(self):
        with self._get_store_lock():
            target_path = self._resolve_data_file_path()
            self.data_file_path = target_path
            canonical_target = _canonical_path(target_path)
            if os.path.exists(target_path):
                try:
                    with open(target_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if not isinstance(data, dict):
                            raise ValueError("Store JSON root must be a JSON object.")
                        if "attempts" in data:
                            self.attempts = [AttemptRecord(**a) for a in data["attempts"]]
                        if "recommendations" in data:
                            self.recommendations = [AdaptiveRecommendation(**r) for r in data["recommendations"]]
                        if "assessments" in data:
                            self.assessments = [AssessmentRubricRecord(**s) for s in data["assessments"]]
                        if "baseline_assessments" in data:
                            self.baseline_assessments = [BaselineAssessmentRecord(**b) for b in data["baseline_assessments"]]
                        if "children" in data:
                            for cid, c_data in data["children"].items():
                                self.child_profiles[cid] = ChildProfile(**c_data)
                                if cid not in self.users:
                                    self.users[cid] = User(
                                        user_id=cid,
                                        full_name=c_data["name"],
                                        email=f"{c_data['name'].lower().replace(' ', '.')}@nirmaan.local",
                                        role=UserRole.CHILD
                                    )
                        if "registered_users" in data:
                            for uid, u_dict in data["registered_users"].items():
                                user_obj = User(**u_dict)
                                self.registered_users[uid] = user_obj
                                self.users[uid] = user_obj
                        if "audit_logs" in data:  # Phase 2: load audit logs if present (backward-compat)
                            self.audit_logs = [AuditLogRecord(**al) for al in data["audit_logs"]]
                        if "provisioning_ops" in data:  # Phase 3 durable operation journal (backward-compat)
                            self.provisioning_ops = {
                                oid: ProvisioningOperationRecord(**op)
                                for oid, op in data["provisioning_ops"].items()
                            }
                        if "activity_sessions" in data:  # Phase 4: load activity sessions if present (backward-compat)
                            raw_sessions = data["activity_sessions"]
                            if isinstance(raw_sessions, dict):
                                self.activity_sessions = {
                                    sid: ActivitySessionRecord(**s) for sid, s in raw_sessions.items()
                                }
                            elif isinstance(raw_sessions, list):
                                self.activity_sessions = {
                                    s["session_id"]: ActivitySessionRecord(**s) for s in raw_sessions
                                }
                except Exception as e:
                    self._store_load_failed = True
                    logger.error(
                        "Failed to load store from disk path=%s error_type=%s",
                        os.path.basename(target_path),
                        type(e).__name__,
                    )
                    raise CorruptedStoreError(
                        f"Refusing to start with unreadable or corrupted store file '{target_path}' "
                        f"({type(e).__name__}). Inspect the file or restore from a verified backup."
                    ) from e
            self._store_load_failed = False
            with _LOCK_REGISTRY_GUARD:
                self._known_store_epochs[canonical_target] = _ACTIVE_WRITE_EPOCHS.get(canonical_target, 0)

    def _load_uid_map(self):
        """Load Firebase UID mappings, creating the file if missing."""
        with self._get_uid_map_lock():
            uid_map_path = self._resolve_uid_map_path()
            self.uid_map_file_path = uid_map_path
            canonical_target = _canonical_path(uid_map_path)

            if not os.path.exists(uid_map_path):
                self.firebase_uid_map = {}
                with _LOCK_REGISTRY_GUARD:
                    self._known_uid_epochs[canonical_target] = _ACTIVE_WRITE_EPOCHS.get(canonical_target, 0)
                self.save_uid_map()
                logger.info("Created empty Firebase UID map")
                return

            try:
                with open(uid_map_path, "r", encoding="utf-8") as f:
                    data = json.load(f)

                if not isinstance(data, dict):
                    raise ValueError(
                        "Firebase UID map must contain a JSON object."
                    )

                seen_targets: Dict[str, str] = {}
                for raw_uid, raw_target in data.items():
                    if raw_uid == "__EXAMPLE__" and isinstance(raw_target, dict):
                        continue
                    if (
                        not isinstance(raw_uid, str)
                        or not isinstance(raw_target, str)
                        or not raw_uid.strip()
                        or not raw_target.strip()
                    ):
                        raise ValueError("Firebase UID map contains a malformed mapping entry.")
                    clean_target = raw_target.strip()
                    clean_uid = raw_uid.strip()
                    if clean_target in seen_targets and seen_targets[clean_target] != clean_uid:
                        raise ValueError("Conflicting Firebase UID mappings detected in UID map.")
                    seen_targets[clean_target] = clean_uid

                self.firebase_uid_map = data
                self._uid_map_load_failed = False
                with _LOCK_REGISTRY_GUARD:
                    self._known_uid_epochs[canonical_target] = _ACTIVE_WRITE_EPOCHS.get(canonical_target, 0)
                logger.info(
                    "Loaded Firebase UID mappings count=%d",
                    len(self.firebase_uid_map),
                )

            except Exception as e:
                self._uid_map_load_failed = True
                logger.warning("Failed to load Firebase UID map error_type=%s", type(e).__name__)
                raise

    def save_uid_map(self):
        """Persist the Firebase UID map to disk safely via unique temporary file replacement."""
        with self._get_uid_map_lock():
            uid_map_path = self._resolve_uid_map_path()
            self.uid_map_file_path = uid_map_path
            if getattr(self, "_uid_map_load_failed", False):
                raise ValueError(
                    "Refusing to overwrite Firebase UID map after a failed load."
                )
            self._atomic_write_json(
                target_path=uid_map_path,
                payload=self.firebase_uid_map,
                operation="save_uid_map",
                error_label="Failed to save Firebase UID map",
                known_epochs=self._known_uid_epochs,
            )

    def get_firebase_uid_for_child(self, child_id: str) -> Optional[str]:
        """Reverse lookup of bound Firebase UID for a NIRMAAN child_id."""
        with self._get_uid_map_lock():
            for uid, mapped_id in self.firebase_uid_map.items():
                if isinstance(mapped_id, str) and mapped_id == child_id:
                    return uid
            return None

    def _bind_uid_one_to_one(
        self, firebase_uid: str, target_id: str, *, target_label: str
    ) -> None:
        """Enforce strict bidirectional 1:1 Firebase UID <-> user_id mapping with rollback."""
        if not isinstance(firebase_uid, str) or not isinstance(target_id, str):
            raise ValueError("Both firebase_uid and user_id must be strings.")
        clean_uid = firebase_uid.strip()
        clean_target = target_id.strip()
        if not clean_uid or not clean_target or clean_uid == "__EXAMPLE__":
            raise ValueError("Both firebase_uid and user_id are required.")

        with self._get_uid_map_lock():
            existing_target = self.firebase_uid_map.get(clean_uid)
            if isinstance(existing_target, str) and existing_target != clean_target:
                raise ValueError(
                    "CONFLICT:Firebase UID is already mapped to another user."
                )
            existing_uid_for_target = self.get_firebase_uid_for_child(clean_target)
            if existing_uid_for_target and existing_uid_for_target != clean_uid:
                raise ValueError(
                    f"CONFLICT:{target_label} is already mapped to another Firebase UID."
                )
            if existing_target == clean_target:
                return  # Idempotent no-op

            prev_exists = clean_uid in self.firebase_uid_map
            prev_val = self.firebase_uid_map.get(clean_uid)
            self.firebase_uid_map[clean_uid] = clean_target
            try:
                self.save_uid_map()
            except Exception:
                if prev_exists:
                    self.firebase_uid_map[clean_uid] = prev_val  # type: ignore[assignment]
                else:
                    self.firebase_uid_map.pop(clean_uid, None)
                raise

    def bind_child_firebase_uid(self, firebase_uid: str, child_id: str) -> None:
        """
        Bind a Firebase UID to a permanent NIRMAAN child_id 1:1 with rollback on disk failure.
        Rejects duplicate UID or duplicate child_id mappings with CONFLICT:.
        """
        self._bind_uid_one_to_one(firebase_uid, child_id, target_label="Learner")

    def create_registered_user(self, user: User) -> User:
        """
        Add and persist a newly approved user safely to disk.
        Persists the user record to nirmaan_store.json BEFORE any UID mapping is saved.
        """
        with self._get_store_lock():
            had_reg = user.user_id in self.registered_users
            prev_reg = self.registered_users[user.user_id].model_copy(deep=True) if had_reg else None
            had_user = user.user_id in self.users
            prev_user = self.users[user.user_id].model_copy(deep=True) if had_user else None

            self.registered_users[user.user_id] = user
            self.users[user.user_id] = user
            try:
                self._save_to_disk()
            except Exception:
                if had_reg and prev_reg is not None:
                    self.registered_users[user.user_id] = prev_reg
                else:
                    self.registered_users.pop(user.user_id, None)
                if had_user and prev_user is not None:
                    self.users[user.user_id] = prev_user
                else:
                    self.users.pop(user.user_id, None)
                raise
            return user

    def register_firebase_uid(self, firebase_uid: str, nirmaan_user_id: str):
        """Map a Firebase UID to a Nirmaan user_id 1:1 and persist safely with rollback on failure."""
        self._bind_uid_one_to_one(firebase_uid, nirmaan_user_id, target_label="User")

    # NOTE: authenticate_user / validate_token / invalidate_token REMOVED.
    # Firebase Authentication now handles all credential verification.
    # The backend only verifies Firebase ID tokens via Firebase Admin SDK.
    # See app/api/routes.py get_current_user() for the new auth flow.

    # ─── Phase 2 helpers ──────────────────────────────────────────────────────

    def _calculate_age_from_dob(self, dob_str: str) -> int:
        """Calculate age in years from a YYYY-MM-DD string using server-side date logic."""
        today = _date.today()
        dob = _date.fromisoformat(dob_str)
        age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
        return max(age, 0)

    def _normalize_name(self, name: str) -> str:
        """Normalize learner name for duplicate detection."""
        return " ".join(name.casefold().split())

    def _validate_role_for_field(self, field_name: str, user_id: str, expected_role: UserRole) -> None:
        """
        Raise ValueError if the given user_id does not resolve to expected_role.
        Checks both db.users and db.registered_users.
        """
        user = self.users.get(user_id) or self.registered_users.get(user_id)
        if user is None:
            raise ValueError(f"User '{user_id}' assigned to '{field_name}' was not found.")
        if user.role != expected_role:
            raise ValueError(
                f"User '{user_id}' assigned to '{field_name}' has role '{user.role.value}' "
                f"but expected '{expected_role.value}'."
            )

    def _append_audit_log(self, audit_record: AuditLogRecord) -> None:
        """Append a privacy-safe audit log record (does not call _save_to_disk itself)."""
        self.audit_logs.append(audit_record)

    def _generate_unique_child_id(self) -> str:
        """Generate a collision-checked UUID-based permanent NIRMAAN child_id."""
        for _ in range(10):
            candidate_id = f"child_{uuid.uuid4().hex}"
            if (
                candidate_id not in self.child_profiles
                and candidate_id not in self.users
                and candidate_id not in self.registered_users
            ):
                return candidate_id
        raise RuntimeError("Could not generate a unique child_id after 10 attempts.")

    # ─── Learner CRUD ─────────────────────────────────────────────────────────

    def create_child_profile(self, data: ChildCreateRequest, actor: Optional[User] = None) -> ChildProfile:
        """
        Create a new learner profile.
        - Derives canonical name from full_name or name.
        - Calculates age server-side from dob.
        - Prevents duplicate (normalized_name, dob) pairs.
        - Validates role for each non-None staff/parent assignment.
        - Generates collision-free child_id.
        - Appends privacy-safe audit log entry.
        - Single _save_to_disk() call.
        """
        with self._get_store_lock():
            # Resolve canonical name
            canonical_name = (getattr(data, "full_name", None) or getattr(data, "name", None) or "").strip()
            if not canonical_name:
                raise ValueError("Learner name must not be empty.")

            # Duplicate check: (normalized_name, dob) must be unique
            normalized = self._normalize_name(canonical_name)
            for existing_id, existing in self.child_profiles.items():
                if self._normalize_name(existing.name) == normalized and existing.dob == data.dob:
                    raise ValueError(f"DUPLICATE_LEARNER:{existing_id}")

            # Role validation for staff/parent assignments
            if data.teacher_id:
                self._validate_role_for_field("teacher_id", data.teacher_id, UserRole.TEACHER)
            if data.therapist_id:
                self._validate_role_for_field("therapist_id", data.therapist_id, UserRole.THERAPIST)
            if data.parent_id:
                self._validate_role_for_field("parent_id", data.parent_id, UserRole.PARENT)

            # Generate collision-free UUID-based child_id
            child_id = self._generate_unique_child_id()

            # Calculate age server-side
            age = self._calculate_age_from_dob(data.dob)
            now = time.time()

            profile = ChildProfile(
                child_id=child_id,
                name=canonical_name,
                age=age,
                dob=data.dob,
                support_context=data.support_context,
                strengths=[],
                difficulties=[],
                teacher_id=data.teacher_id,
                therapist_id=data.therapist_id,
                parent_id=data.parent_id,
                guardian_contact=data.guardian_contact,
                interests=data.interests or [],
                initial_observations=data.initial_observations,
                baseline_status="PENDING",
                is_active=True,
                created_by=actor.user_id if actor else None,
                created_at=now,
                goals=[
                    ChildGoal(
                        goal_id=f"g_{uuid.uuid4().hex[:4]}",
                        title="Complete baseline assessment & initial supportive practice",
                        category=ActivityCategory.MATHEMATICS,
                        target_date="2026-12-31"
                    )
                ],
                active_assignments=[]
            )
            candidate_user = User(
                user_id=child_id,
                full_name=canonical_name,
                email=f"{canonical_name.lower().replace(' ', '.')}@nirmaan.local",
                role=UserRole.CHILD
            )

            # Audit log — NEVER include dob, guardian_contact, initial_observations values
            audit_record = AuditLogRecord(
                audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                timestamp=now,
                actor_user_id=actor.user_id if actor else "system",
                actor_role=actor.role.value if actor else "system",
                action="LEARNER_CREATED",
                target_type="ChildProfile",
                target_id=child_id,
                changed_fields=["name", "dob", "support_context", "teacher_id", "therapist_id", "parent_id", "is_active"],
                assignment_changes={
                    "teacher_id": {"old": None, "new": data.teacher_id},
                    "therapist_id": {"old": None, "new": data.therapist_id},
                    "parent_id": {"old": None, "new": data.parent_id},
                },
                reason=OperationalAuditReason.LEARNER_ENROLLED
            )

            # NOTE: No password stored — child account must be created in Firebase Auth
            # by an admin before they can sign in. See backend/.env.example for setup.
            return self._commit_child_mutation(
                child_id,
                profile,
                audit_record,
                candidate_user=candidate_user,
            )

    def update_child_profile(self, child_id: str, request: ChildUpdateRequest, actor: User) -> ChildProfile:
        """
        Admin-only: edit learner profile fields.
        Recalculates age if dob is updated. child_id is never changed.
        Historical attempts/assessments/recommendations are preserved.
        """
        with self._get_store_lock():
            existing_child = self.child_profiles.get(child_id)
            if not existing_child:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")

            child = existing_child.model_copy(deep=True)
            candidate_user = self.users[child_id].model_copy(deep=True) if child_id in self.users else None
            changed_fields: List[str] = []
            now = time.time()

            # Resolve new canonical name if provided
            new_name = None
            if request.full_name is not None:
                new_name = request.full_name.strip()
            elif request.name is not None:
                new_name = request.name.strip()

            if new_name and new_name != child.name:
                # Duplicate check with new name + existing or new dob
                effective_dob = request.dob or child.dob
                normalized_new = self._normalize_name(new_name)
                for eid, ep in self.child_profiles.items():
                    if eid == child_id:
                        continue
                    if self._normalize_name(ep.name) == normalized_new and ep.dob == effective_dob:
                        raise ValueError(f"DUPLICATE_LEARNER:{eid}")
                child.name = new_name
                if candidate_user is not None:
                    candidate_user.full_name = new_name
                changed_fields.append("name")

            if request.dob is not None and request.dob != child.dob:
                # Duplicate check with new dob + current (or just-updated) name
                effective_name = child.name
                normalized_eff = self._normalize_name(effective_name)
                for eid, ep in self.child_profiles.items():
                    if eid == child_id:
                        continue
                    if self._normalize_name(ep.name) == normalized_eff and ep.dob == request.dob:
                        raise ValueError(f"DUPLICATE_LEARNER:{eid}")
                child.dob = request.dob
                child.age = self._calculate_age_from_dob(request.dob)
                changed_fields.append("dob")

            if request.support_context is not None and request.support_context != child.support_context:
                child.support_context = request.support_context
                changed_fields.append("support_context")

            if request.guardian_contact is not None and request.guardian_contact != child.guardian_contact:
                child.guardian_contact = request.guardian_contact
                changed_fields.append("guardian_contact")

            if request.interests is not None and request.interests != child.interests:
                child.interests = request.interests
                changed_fields.append("interests")

            if request.initial_observations is not None and request.initial_observations != child.initial_observations:
                child.initial_observations = request.initial_observations
                changed_fields.append("initial_observations")

            if changed_fields:
                child.updated_by = actor.user_id
                child.updated_at = now

                audit_record = AuditLogRecord(
                    audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                    timestamp=now,
                    actor_user_id=actor.user_id,
                    actor_role=actor.role.value,
                    action="PROFILE_UPDATED",
                    target_type="ChildProfile",
                    target_id=child_id,
                    # NOTE: 'dob', 'guardian_contact', 'initial_observations' field names listed — not values
                    changed_fields=changed_fields,
                    reason=OperationalAuditReason.PROFILE_UPDATED
                )
                return self._commit_child_mutation(
                    child_id,
                    child,
                    audit_record,
                    candidate_user=candidate_user,
                )

            return existing_child

    def update_child_assignments(
        self,
        child_id: str,
        request: ChildAssignmentUpdateRequest,
        actor: User
    ) -> ChildProfile:
        """
        Admin-only: reassign teacher, therapist, or parent.
        Validates role for each non-None assignment.
        Records old → new mapping in audit log.
        """
        with self._get_store_lock():
            existing_child = self.child_profiles.get(child_id)
            if not existing_child:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")

            normalized_reason = self._normalize_audit_reason(
                request.reason,
                OperationalAuditReason.STAFF_REASSIGNED,
            )
            child = existing_child.model_copy(deep=True)
            assignment_changes: Dict[str, Any] = {}
            changed_fields: List[str] = []
            now = time.time()

            if request.teacher_id is not None and request.teacher_id != child.teacher_id:
                self._validate_role_for_field("teacher_id", request.teacher_id, UserRole.TEACHER)
                assignment_changes["teacher_id"] = {"old": child.teacher_id, "new": request.teacher_id}
                child.teacher_id = request.teacher_id
                changed_fields.append("teacher_id")

            if request.therapist_id is not None and request.therapist_id != child.therapist_id:
                self._validate_role_for_field("therapist_id", request.therapist_id, UserRole.THERAPIST)
                assignment_changes["therapist_id"] = {"old": child.therapist_id, "new": request.therapist_id}
                child.therapist_id = request.therapist_id
                changed_fields.append("therapist_id")

            if request.parent_id is not None and request.parent_id != child.parent_id:
                self._validate_role_for_field("parent_id", request.parent_id, UserRole.PARENT)
                assignment_changes["parent_id"] = {"old": child.parent_id, "new": request.parent_id}
                child.parent_id = request.parent_id
                changed_fields.append("parent_id")

            if changed_fields:
                child.updated_by = actor.user_id
                child.updated_at = now

                audit_record = AuditLogRecord(
                    audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                    timestamp=now,
                    actor_user_id=actor.user_id,
                    actor_role=actor.role.value,
                    action="ASSIGNMENTS_UPDATED",
                    target_type="ChildProfile",
                    target_id=child_id,
                    changed_fields=changed_fields,
                    assignment_changes=assignment_changes,
                    reason=normalized_reason
                )
                return self._commit_child_mutation(child_id, child, audit_record)

            return existing_child

    def set_child_active_status(
        self,
        child_id: str,
        is_active: bool,
        reason: Optional[Union[OperationalAuditReason, str]],
        actor: User
    ) -> ChildProfile:
        """
        Admin-only: activate or deactivate a learner.
        Deactivated learners are blocked from all protected endpoints.
        Historical records are preserved; child_id is never changed.
        """
        with self._get_store_lock():
            existing_child = self.child_profiles.get(child_id)
            if not existing_child:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")

            default_reason = (
                OperationalAuditReason.LEARNER_RETURNED
                if is_active
                else OperationalAuditReason.ADMINISTRATIVE_HOLD
            )
            normalized_reason = self._normalize_audit_reason(reason, default_reason)

            if existing_child.is_active == is_active:
                return existing_child  # No change needed

            child = existing_child.model_copy(deep=True)
            old_status = child.is_active
            now = time.time()
            child.is_active = is_active

            if not is_active:
                child.deactivated_by = actor.user_id
                child.deactivated_at = now
            else:
                # Reactivating: clear deactivation metadata
                child.deactivated_by = None
                child.deactivated_at = None

            child.updated_by = actor.user_id
            child.updated_at = now

            action = "LEARNER_REACTIVATED" if is_active else "LEARNER_DEACTIVATED"
            audit_record = AuditLogRecord(
                audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                timestamp=now,
                actor_user_id=actor.user_id,
                actor_role=actor.role.value,
                action=action,
                target_type="ChildProfile",
                target_id=child_id,
                changed_fields=["is_active"],
                assignment_changes={"is_active": {"old": old_status, "new": is_active}},
                reason=normalized_reason
            )
            return self._commit_child_mutation(child_id, child, audit_record)

    def get_audit_logs(
        self,
        target_id: Optional[str] = None,
        action: Optional[str] = None
    ) -> List[AuditLogRecord]:
        """Return filtered audit logs (Admin-only). No sensitive data is stored in audit logs."""
        results = self.audit_logs
        if target_id:
            results = [al for al in results if al.target_id == target_id]
        if action:
            results = [al for al in results if al.action == action]
        return sorted(results, key=lambda al: al.timestamp, reverse=True)

    def _upsert_recommendation_in_memory(self, rec: AdaptiveRecommendation) -> None:
        """Insert or replace an existing PENDING recommendation for the same child and skill."""
        for i, existing in enumerate(self.recommendations):
            if existing.child_id == rec.child_id and existing.skill == rec.skill and existing.status == RecommendationStatus.PENDING:
                self.recommendations[i] = rec
                return
        self.recommendations.append(rec)

    def save_baseline_assessment(self, sub: BaselineAssessmentSubmission) -> BaselineAssessmentRecord:
        with self._get_store_lock():
            existing_child = self.child_profiles.get(sub.child_id)
            if not existing_child:
                raise ValueError(f"Child profile {sub.child_id} not found")

            prev_child = existing_child.model_copy(deep=True)
            candidate_child = existing_child.model_copy(deep=True)
            prev_recs = [r.model_copy(deep=True) for r in self.recommendations]
            prev_baseline_len = len(self.baseline_assessments)

            strengths = []
            difficulties = []

            # Domain analysis
            if sub.math_score >= 4:
                strengths.append("Strong Number Sense & Counting")
            elif sub.math_score <= 2:
                difficulties.append("Difficulty with Counting & Numerical Concepts")

            if sub.literacy_score >= 4:
                strengths.append("Strong Phonological Awareness & Sound Association")
            elif sub.literacy_score <= 2:
                difficulties.append("Phonemic Awareness & Letter Recognition Support Needed")

            if sub.motor_score >= 4:
                strengths.append("Steady Fine-Motor Grasp & Line Coordination")
            elif sub.motor_score <= 2:
                difficulties.append("Fine-Motor Tracing Jitter & Coordination Support Needed")

            if sub.visual_motor_score >= 4:
                strengths.append("Accurate Visual Target Tracking")
            elif sub.visual_motor_score <= 2:
                difficulties.append("Visual Tracking & Moving Target Support Needed")

            # Update child profile with identified strengths and difficulties
            candidate_child.strengths = strengths
            candidate_child.difficulties = difficulties

            # Generate targeted initial recommendations based on identified difficulties
            pending_recs: List[AdaptiveRecommendation] = []
            rec_ids = []

            # 1. Math Recommendation
            if sub.math_score <= 2:
                rec = AdaptiveRecommendation(
                    recommendation_id=f"rec_asmt_{uuid.uuid4().hex[:6]}",
                    child_id=candidate_child.child_id,
                    activity_id="math_counting",
                    skill="MATH_COUNTING",
                    current_level="Level 1",
                    current_sub_level=None,
                    recommended_action=RecommendationAction.BRANCH_SUBLEVEL_EASIER,
                    target_level="Level 1",
                    target_sub_level="A",
                    reason=f"Baseline assessment indicates difficulty with one-to-one counting (Score {sub.math_score}/5). Recommending Level 1 Sub-level A with visual counter scaffolding and animal theme.",
                    metrics_summary={"baseline_score": sub.math_score, "domain": "mathematics"},
                    status=RecommendationStatus.PENDING
                )
                pending_recs.append(rec)
                rec_ids.append(rec.recommendation_id)

            # 2. Fine-Motor Recommendation
            if sub.motor_score <= 2:
                rec = AdaptiveRecommendation(
                    recommendation_id=f"rec_asmt_{uuid.uuid4().hex[:6]}",
                    child_id=candidate_child.child_id,
                    activity_id="motor_trace",
                    skill="MOTOR_LINE_TRACE",
                    current_level="Level 1",
                    current_sub_level=None,
                    recommended_action=RecommendationAction.BRANCH_SUBLEVEL_EASIER,
                    target_level="Level 1",
                    target_sub_level="A",
                    reason=f"Baseline assessment indicates fine-motor line deviation (Score {sub.motor_score}/5). Recommending supportive shape tracing with wider borders.",
                    metrics_summary={"baseline_score": sub.motor_score, "domain": "motor_control"},
                    status=RecommendationStatus.PENDING
                )
                pending_recs.append(rec)
                rec_ids.append(rec.recommendation_id)

            # 3. Literacy Recommendation
            if sub.literacy_score <= 2:
                rec = AdaptiveRecommendation(
                    recommendation_id=f"rec_asmt_{uuid.uuid4().hex[:6]}",
                    child_id=candidate_child.child_id,
                    activity_id="lit_phonics",
                    skill="LIT_PHONICS_SOUNDS",
                    current_level="Level 1",
                    current_sub_level=None,
                    recommended_action=RecommendationAction.MAINTAIN_LEVEL,
                    target_level="Level 1",
                    target_sub_level=None,
                    reason=f"Baseline assessment indicates letter-sound association support needed (Score {sub.literacy_score}/5). Recommending foundational Phonics Explorer.",
                    metrics_summary={"baseline_score": sub.literacy_score, "domain": "literacy"},
                    status=RecommendationStatus.PENDING
                )
                pending_recs.append(rec)
                rec_ids.append(rec.recommendation_id)

            # 4. Visual-Motor Recommendation
            if sub.visual_motor_score <= 2:
                rec = AdaptiveRecommendation(
                    recommendation_id=f"rec_asmt_{uuid.uuid4().hex[:6]}",
                    child_id=candidate_child.child_id,
                    activity_id="vm_fish_tap",
                    skill="VISUAL_MOTOR_TRACKING",
                    current_level="Level 1",
                    current_sub_level=None,
                    recommended_action=RecommendationAction.BRANCH_SUBLEVEL_EASIER,
                    target_level="Level 1",
                    target_sub_level="A",
                    reason=f"Baseline assessment indicates visual tracking support needed (Score {sub.visual_motor_score}/5). Recommending Fish Tapping with larger targets and reduced speed.",
                    metrics_summary={"baseline_score": sub.visual_motor_score, "domain": "visual_motor"},
                    status=RecommendationStatus.PENDING
                )
                pending_recs.append(rec)
                rec_ids.append(rec.recommendation_id)

            # Fallback if no specific difficulties
            if not rec_ids:
                rec = AdaptiveRecommendation(
                    recommendation_id=f"rec_asmt_{uuid.uuid4().hex[:6]}",
                    child_id=candidate_child.child_id,
                    activity_id="math_money",
                    skill="MATH_CHANGE_CALC",
                    current_level="Level 1",
                    current_sub_level=None,
                    recommended_action=RecommendationAction.MAINTAIN_LEVEL,
                    target_level="Level 1",
                    target_sub_level=None,
                    reason="Baseline assessment demonstrates balanced foundational abilities across all domains. Recommending practical mathematics store activity.",
                    metrics_summary={"math": sub.math_score, "literacy": sub.literacy_score},
                    status=RecommendationStatus.PENDING
                )
                pending_recs.append(rec)
                rec_ids.append(rec.recommendation_id)

            asmt_record = BaselineAssessmentRecord(
                assessment_id=f"base_asmt_{uuid.uuid4().hex[:6]}",
                child_id=candidate_child.child_id,
                evaluator_id=sub.evaluator_id,
                evaluator_role=sub.evaluator_role,
                math_score=sub.math_score,
                literacy_score=sub.literacy_score,
                motor_score=sub.motor_score,
                visual_motor_score=sub.visual_motor_score,
                strengths=strengths,
                difficulties=difficulties,
                recommendation_ids=rec_ids,
                observations=sub.observations or "",
                timestamp=time.time()
            )

            self.child_profiles[candidate_child.child_id] = candidate_child
            for rec in pending_recs:
                self._upsert_recommendation_in_memory(rec)
            self.baseline_assessments.append(asmt_record)

            try:
                self._save_to_disk()
            except Exception:
                self.child_profiles[candidate_child.child_id] = prev_child
                self.recommendations = prev_recs
                del self.baseline_assessments[prev_baseline_len:]
                raise
            return asmt_record

    def add_attempt(self, attempt: AttemptRecord):
        with self._get_store_lock():
            self.attempts.append(attempt)
            try:
                self._save_to_disk()
            except Exception:
                self.attempts.pop()
                raise

    def add_recommendation(self, rec: AdaptiveRecommendation):
        with self._get_store_lock():
            prev_recs = [r.model_copy(deep=True) for r in self.recommendations]
            self._upsert_recommendation_in_memory(rec)
            try:
                self._save_to_disk()
            except Exception:
                self.recommendations = prev_recs
                raise

    def get_assignable_activities(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        """Return only the 6 implemented and tested frontend games permitted for Phase 3 assignment."""
        items = [
            act for aid, act in self.activities.items()
            if aid in PHASE3_ASSIGNABLE_ACTIVITY_IDS
        ]
        if category:
            items = [a for a in items if a["category"] == category]
        return items

    def upsert_provisioning_operation(
        self,
        op: ProvisioningOperationRecord,
        child_updates: Optional[Dict[str, Any]] = None,
        audit_record: Optional[AuditLogRecord] = None,
    ) -> ProvisioningOperationRecord:
        """
        Persist durable provisioning operation state + optional ChildProfile fields
        + optional privacy-safe audit log with full in-memory rollback on disk failure.
        """
        with self._get_store_lock():
            had_op = op.operation_id in self.provisioning_ops
            prev_op = self.provisioning_ops[op.operation_id].model_copy(deep=True) if had_op else None
            had_child = op.child_id in self.child_profiles
            prev_child = self.child_profiles[op.child_id].model_copy(deep=True) if had_child else None
            prev_audit_len = len(self.audit_logs)

            self.provisioning_ops[op.operation_id] = op
            if child_updates and had_child and prev_child is not None:
                candidate = prev_child.model_copy(deep=True)
                for key, value in child_updates.items():
                    setattr(candidate, key, value)
                self.child_profiles[op.child_id] = candidate
            if audit_record is not None:
                self._append_audit_log(audit_record)

            try:
                self._save_to_disk()
            except Exception:
                if had_op and prev_op is not None:
                    self.provisioning_ops[op.operation_id] = prev_op
                else:
                    self.provisioning_ops.pop(op.operation_id, None)
                if had_child and prev_child is not None:
                    self.child_profiles[op.child_id] = prev_child
                del self.audit_logs[prev_audit_len:]
                raise
            return op

    def get_latest_provisioning_op(self, child_id: str) -> Optional[ProvisioningOperationRecord]:
        """Return the latest durable provisioning journal record for child_id, if any."""
        with self._get_store_lock():
            matching = [op for op in self.provisioning_ops.values() if op.child_id == child_id]
            if not matching:
                return None
            return max(matching, key=lambda o: (o.updated_at, o.created_at))

    def set_child_auth_suspended(
        self,
        child_id: str,
        suspended: bool,
        reason: Optional[Union[OperationalAuditReason, str]],
        actor: User,
        sync_pending_reason: Optional[str] = None,
    ) -> ChildProfile:
        """
        Suspend or resume Firebase child login status distinctly from educational profile is_active.
        """
        with self._get_store_lock():
            existing_child = self.child_profiles.get(child_id)
            if not existing_child:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")

            default_reason = (
                OperationalAuditReason.CHILD_AUTH_SUSPENDED
                if suspended
                else OperationalAuditReason.CHILD_AUTH_REACTIVATED
            )
            normalized_reason = self._normalize_audit_reason(reason, default_reason)
            candidate = existing_child.model_copy(deep=True)
            now = time.time()
            old_suspended = candidate.auth_suspended

            candidate.auth_suspended = suspended
            candidate.auth_sync_pending_reason = sync_pending_reason
            if suspended:
                candidate.auth_suspended_by = actor.user_id
                candidate.auth_suspended_at = now
                candidate.auth_provisioning_state = ChildProvisioningState.SUSPENDED
            else:
                candidate.auth_suspended_by = None
                candidate.auth_suspended_at = None
                if candidate.auth_provisioning_state == ChildProvisioningState.SUSPENDED:
                    candidate.auth_provisioning_state = (
                        ChildProvisioningState.ACTIVE
                        if self.get_firebase_uid_for_child(child_id)
                        else ChildProvisioningState.NOT_PROVISIONED
                    )
            candidate.updated_by = actor.user_id
            candidate.updated_at = now

            action = "CHILD_AUTH_SUSPENDED" if suspended else "CHILD_AUTH_REACTIVATED"
            audit_record = AuditLogRecord(
                audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                timestamp=now,
                actor_user_id=actor.user_id,
                actor_role=actor.role.value,
                action=action,
                target_type="ChildProfile",
                target_id=child_id,
                changed_fields=["auth_suspended", "auth_provisioning_state"],
                assignment_changes={"auth_suspended": {"old": old_suspended, "new": suspended}},
                reason=normalized_reason,
            )
            return self._commit_child_mutation(child_id, candidate, audit_record)

    def _validate_assignable_activity(
        self,
        activity_id: str,
        level: str,
        sub_level: Optional[str],
    ) -> None:
        """Enforce the 6 implemented games catalog and valid level/sub-level constraints."""
        if activity_id not in PHASE3_ASSIGNABLE_ACTIVITY_IDS or activity_id not in self.activities:
            allowed = ", ".join(sorted(PHASE3_ASSIGNABLE_ACTIVITY_IDS))
            raise ValueError(
                f"Activity '{activity_id}' is not enabled for Phase 3 assignment. "
                f"Permitted games: {allowed}."
            )
        meta = self.activities[activity_id]
        if level not in meta.get("levels", []):
            raise ValueError(
                f"Invalid level '{level}' for '{activity_id}'. Allowed: {meta.get('levels', [])}."
            )
        if sub_level is not None and sub_level not in meta.get("sub_levels", []):
            raise ValueError(
                f"Invalid sub_level '{sub_level}' for '{activity_id}'. Allowed: {meta.get('sub_levels', [])}."
            )

    @staticmethod
    def _ensure_assignment_dict(asgn: Any) -> Dict[str, Any]:
        d = dict(asgn) if isinstance(asgn, dict) else asgn.model_dump()
        if not d.get("assignment_id"):
            d["assignment_id"] = f"asgn_{d.get('activity_id', 'act')}"
        if not d.get("status"):
            d["status"] = "ACTIVE"
        return d

    @staticmethod
    def _require_active_learner(child: ChildProfile, action_label: str) -> None:
        if not child.is_active:
            raise ValueError(
                f"INACTIVE_LEARNER:Learner '{child.child_id}' is deactivated. "
                f"An administrator must reactivate this learner before {action_label}."
            )

    def _apply_assignment_to_candidate(
        self,
        candidate: ChildProfile,
        *,
        activity_id: str,
        level: str,
        sub_level: Optional[str],
        actor_id: str,
        actor_role: str,
        goal_id: Optional[str] = None,
        due_date: Optional[str] = None,
        due_date_specified: bool = False,
        source: str = "MANUAL",
        source_recommendation_id: Optional[str] = None,
        status: str = "ACTIVE",
    ) -> Dict[str, Any]:
        """Update or insert an assignment on candidate ChildProfile and append assignment_history."""
        self._require_active_learner(candidate, "applying activity assignments")
        now = time.time()
        normalized_list: List[Dict[str, Any]] = [
            self._ensure_assignment_dict(a) for a in candidate.active_assignments
        ]

        # Idempotency guard for repeated recommendation approvals
        if source_recommendation_id and any(
            h.get("source_recommendation_id") == source_recommendation_id
            for h in candidate.assignment_history
        ):
            existing = next(
                (a for a in normalized_list if a.get("activity_id") == activity_id),
                None,
            )
            if existing is not None:
                candidate.active_assignments = normalized_list
                return existing

        target = None
        for idx, item in enumerate(normalized_list):
            if item.get("activity_id") == activity_id:
                target = item
                prev_level = item.get("level")
                prev_sub = item.get("sub_level")
                prev_status = item.get("status", "ACTIVE")
                updated = {
                    **item,
                    "level": level,
                    "sub_level": sub_level,
                    "goal_id": goal_id if goal_id is not None else item.get("goal_id"),
                    "due_date": due_date if due_date_specified else item.get("due_date"),
                    "assigned_by": actor_id,
                    "assigned_by_role": actor_role,
                    "status": status,
                    "source": source,
                    "source_recommendation_id": source_recommendation_id or item.get("source_recommendation_id"),
                    "updated_at": now,
                }
                normalized_list[idx] = updated
                target = updated
                candidate.assignment_history.append({
                    "history_id": f"ah_{uuid.uuid4().hex[:8]}",
                    "assignment_id": updated["assignment_id"],
                    "child_id": candidate.child_id,
                    "activity_id": activity_id,
                    "event_type": "RECOMMENDATION_SYNCED" if source_recommendation_id else "UPDATED",
                    "previous_level": prev_level,
                    "previous_sub_level": prev_sub,
                    "previous_status": prev_status,
                    "new_level": level,
                    "new_sub_level": sub_level,
                    "new_status": status,
                    "source_recommendation_id": source_recommendation_id,
                    "actor_user_id": actor_id,
                    "actor_role": actor_role,
                    "timestamp": now,
                })
                break

        if target is None:
            asgn_id = f"asgn_{uuid.uuid4().hex[:8]}"
            target = {
                "assignment_id": asgn_id,
                "activity_id": activity_id,
                "level": level,
                "sub_level": sub_level,
                "goal_id": goal_id,
                "due_date": due_date,
                "assigned_by": actor_id,
                "assigned_by_role": actor_role,
                "status": status,
                "source": source,
                "source_recommendation_id": source_recommendation_id,
                "created_at": now,
                "updated_at": now,
            }
            normalized_list.append(target)
            candidate.assignment_history.append({
                "history_id": f"ah_{uuid.uuid4().hex[:8]}",
                "assignment_id": asgn_id,
                "child_id": candidate.child_id,
                "activity_id": activity_id,
                "event_type": "RECOMMENDATION_SYNCED" if source_recommendation_id else "CREATED",
                "previous_level": None,
                "previous_sub_level": None,
                "previous_status": None,
                "new_level": level,
                "new_sub_level": sub_level,
                "new_status": status,
                "source_recommendation_id": source_recommendation_id,
                "actor_user_id": actor_id,
                "actor_role": actor_role,
                "timestamp": now,
            })

        candidate.active_assignments = normalized_list
        candidate.updated_by = actor_id
        candidate.updated_at = now
        return target

    def assign_child_activity(
        self,
        child_id: str,
        request: AssignmentCreateRequest,
        actor: User,
    ) -> Dict[str, Any]:
        """Assign or update an implemented game on a learner profile with history & audit log."""
        with self._get_store_lock():
            existing_child = self.child_profiles.get(child_id)
            if not existing_child:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")
            self._require_active_learner(existing_child, "assigning activities")

            self._validate_assignable_activity(request.activity_id, request.level, request.sub_level)
            if request.goal_id and not any(g.goal_id == request.goal_id for g in existing_child.goals):
                raise ValueError(f"Goal '{request.goal_id}' was not found on learner '{child_id}'.")

            candidate = existing_child.model_copy(deep=True)
            was_existing = any(
                (a.get("activity_id") if isinstance(a, dict) else getattr(a, "activity_id", None)) == request.activity_id
                for a in candidate.active_assignments
            )
            assigned = self._apply_assignment_to_candidate(
                candidate,
                activity_id=request.activity_id,
                level=request.level,
                sub_level=request.sub_level,
                goal_id=request.goal_id,
                due_date=request.due_date,
                due_date_specified=True,
                actor_id=actor.user_id,
                actor_role=actor.role.value,
                source="MANUAL",
                status="ACTIVE",
            )
            audit_record = AuditLogRecord(
                audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                timestamp=time.time(),
                actor_user_id=actor.user_id,
                actor_role=actor.role.value,
                action="ASSIGNMENT_UPDATED" if was_existing else "ASSIGNMENT_CREATED",
                target_type="ChildProfile",
                target_id=child_id,
                changed_fields=["active_assignments"],
                assignment_changes={
                    request.activity_id: {
                        "old": None,
                        "new": f"{request.level}{(' / ' + request.sub_level) if request.sub_level else ''}",
                    }
                },
                reason=(
                    OperationalAuditReason.ASSIGNMENT_UPDATED
                    if was_existing
                    else OperationalAuditReason.ASSIGNMENT_CREATED
                ),
            )
            self._commit_child_mutation(child_id, candidate, audit_record)
            return assigned

    def update_child_activity_assignment(
        self,
        child_id: str,
        assignment_id: str,
        request: AssignmentUpdateRequest,
        actor: User,
    ) -> Dict[str, Any]:
        """Update level, sub-level, goal, or status of an existing assignment."""
        with self._get_store_lock():
            existing_child = self.child_profiles.get(child_id)
            if not existing_child:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")
            self._require_active_learner(existing_child, "updating assignments")

            candidate = existing_child.model_copy(deep=True)
            normalized = [self._ensure_assignment_dict(a) for a in candidate.active_assignments]
            match = next(
                (a for a in normalized if a.get("assignment_id") == assignment_id or a.get("activity_id") == assignment_id),
                None,
            )
            if not match:
                raise ValueError(f"NOT_FOUND:Assignment '{assignment_id}' not found on learner '{child_id}'.")

            new_level = request.level or match.get("level", "Level 1")
            new_sub = request.sub_level if request.sub_level is not None else match.get("sub_level")
            new_status = request.status or match.get("status", "ACTIVE")
            self._validate_assignable_activity(match["activity_id"], new_level, new_sub)
            if request.goal_id and not any(g.goal_id == request.goal_id for g in candidate.goals):
                raise ValueError(f"Goal '{request.goal_id}' was not found on learner '{child_id}'.")

            fields_set = getattr(request, "model_fields_set", None)
            if fields_set is None:
                fields_set = getattr(request, "__fields_set__", set())
            due_date_specified = "due_date" in fields_set
            updated = self._apply_assignment_to_candidate(
                candidate,
                activity_id=match["activity_id"],
                level=new_level,
                sub_level=new_sub,
                goal_id=request.goal_id if request.goal_id is not None else match.get("goal_id"),
                due_date=request.due_date if due_date_specified else match.get("due_date"),
                due_date_specified=due_date_specified,
                actor_id=actor.user_id,
                actor_role=actor.role.value,
                status=new_status,
            )
            audit_record = AuditLogRecord(
                audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                timestamp=time.time(),
                actor_user_id=actor.user_id,
                actor_role=actor.role.value,
                action="ASSIGNMENT_UPDATED",
                target_type="ChildProfile",
                target_id=child_id,
                changed_fields=["active_assignments"],
                reason=OperationalAuditReason.ASSIGNMENT_UPDATED,
            )
            self._commit_child_mutation(child_id, candidate, audit_record)
            return updated

    def remove_child_activity_assignment(
        self,
        child_id: str,
        assignment_id: str,
        actor: User,
    ) -> ChildProfile:
        """Archive/remove an activity assignment while preserving assignment_history and past attempts."""
        with self._get_store_lock():
            existing_child = self.child_profiles.get(child_id)
            if not existing_child:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")
            self._require_active_learner(existing_child, "removing assignments")

            candidate = existing_child.model_copy(deep=True)
            normalized = [self._ensure_assignment_dict(a) for a in candidate.active_assignments]
            target = next(
                (a for a in normalized if a.get("assignment_id") == assignment_id or a.get("activity_id") == assignment_id),
                None,
            )
            if not target:
                raise ValueError(f"NOT_FOUND:Assignment '{assignment_id}' not found on learner '{child_id}'.")

            now = time.time()
            candidate.active_assignments = [
                a for a in normalized if a.get("assignment_id") != target.get("assignment_id")
            ]
            candidate.assignment_history.append({
                "history_id": f"ah_{uuid.uuid4().hex[:8]}",
                "assignment_id": target["assignment_id"],
                "child_id": child_id,
                "activity_id": target["activity_id"],
                "event_type": "REMOVED",
                "previous_level": target.get("level"),
                "previous_sub_level": target.get("sub_level"),
                "previous_status": target.get("status", "ACTIVE"),
                "new_level": None,
                "new_sub_level": None,
                "new_status": "REMOVED",
                "source_recommendation_id": None,
                "actor_user_id": actor.user_id,
                "actor_role": actor.role.value,
                "timestamp": now,
            })
            candidate.updated_by = actor.user_id
            candidate.updated_at = now

            audit_record = AuditLogRecord(
                audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                timestamp=now,
                actor_user_id=actor.user_id,
                actor_role=actor.role.value,
                action="ASSIGNMENT_REMOVED",
                target_type="ChildProfile",
                target_id=child_id,
                changed_fields=["active_assignments"],
                reason=OperationalAuditReason.ASSIGNMENT_REMOVED,
            )
            return self._commit_child_mutation(child_id, candidate, audit_record)

    def add_child_goal(
        self,
        child_id: str,
        request: ChildGoalCreateRequest,
        actor: User,
    ) -> ChildGoal:
        """Add an educational/rehabilitation goal to a learner profile."""
        with self._get_store_lock():
            existing_child = self.child_profiles.get(child_id)
            if not existing_child:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")
            self._require_active_learner(existing_child, "creating goals")
            candidate = existing_child.model_copy(deep=True)
            goal = ChildGoal(
                goal_id=f"g_{uuid.uuid4().hex[:6]}",
                title=request.title,
                category=request.category,
                target_date=request.target_date,
                status="IN_PROGRESS",
            )
            candidate.goals.append(goal)
            candidate.updated_by = actor.user_id
            candidate.updated_at = time.time()
            audit_record = AuditLogRecord(
                audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                timestamp=candidate.updated_at,
                actor_user_id=actor.user_id,
                actor_role=actor.role.value,
                action="GOAL_CREATED",
                target_type="ChildProfile",
                target_id=child_id,
                changed_fields=["goals"],
                reason=OperationalAuditReason.GOAL_CREATED,
            )
            self._commit_child_mutation(child_id, candidate, audit_record)
            return goal

    def update_child_goal(
        self,
        child_id: str,
        goal_id: str,
        request: ChildGoalUpdateRequest,
        actor: User,
    ) -> ChildGoal:
        """Update goal status, title, category, or target date."""
        with self._get_store_lock():
            existing_child = self.child_profiles.get(child_id)
            if not existing_child:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")
            self._require_active_learner(existing_child, "modifying goals")
            candidate = existing_child.model_copy(deep=True)
            target_goal = next((g for g in candidate.goals if g.goal_id == goal_id), None)
            if not target_goal:
                raise ValueError(f"NOT_FOUND:Goal '{goal_id}' not found on learner '{child_id}'.")

            if request.title is not None:
                target_goal.title = request.title.strip()
            if request.category is not None:
                target_goal.category = request.category
            if request.target_date is not None:
                target_goal.target_date = request.target_date
            if request.status is not None:
                target_goal.status = request.status

            candidate.updated_by = actor.user_id
            candidate.updated_at = time.time()
            audit_record = AuditLogRecord(
                audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                timestamp=candidate.updated_at,
                actor_user_id=actor.user_id,
                actor_role=actor.role.value,
                action="GOAL_UPDATED",
                target_type="ChildProfile",
                target_id=child_id,
                changed_fields=["goals"],
                reason=OperationalAuditReason.GOAL_UPDATED,
            )
            self._commit_child_mutation(child_id, candidate, audit_record)
            return target_goal

    def update_recommendation_status(
        self,
        rec_id: str,
        status: RecommendationStatus,
        reviewer_id: str,
        new_target_level: Optional[str] = None,
    ):
        """
        Idempotently update recommendation status and synchronize assigned activity level
        while preserving previous state in assignment_history and rolling back on disk failure.
        """
        with self._get_store_lock():
            idx = next(
                (i for i, r in enumerate(self.recommendations) if r.recommendation_id == rec_id),
                None,
            )
            if idx is None:
                return None

            prev_rec = self.recommendations[idx].model_copy(deep=True)
            # Idempotent guard: repeated approval/modify with identical outcome creates no duplicate sync
            if prev_rec.status == status and (not new_target_level or prev_rec.target_level == new_target_level):
                return prev_rec

            candidate_rec = prev_rec.model_copy(deep=True)
            candidate_rec.status = status
            candidate_rec.reviewed_by = reviewer_id
            candidate_rec.reviewed_at = time.time()
            if new_target_level:
                candidate_rec.target_level = new_target_level

            child_id = candidate_rec.child_id
            prev_child = self.child_profiles[child_id].model_copy(deep=True) if child_id in self.child_profiles else None

            if status in (RecommendationStatus.APPROVED, RecommendationStatus.MODIFIED) and prev_child is not None:
                self._require_active_learner(prev_child, "approving or syncing adaptive recommendations")

            if (
                status in (RecommendationStatus.APPROVED, RecommendationStatus.MODIFIED)
                and prev_child is not None
                and candidate_rec.activity_id in PHASE3_ASSIGNABLE_ACTIVITY_IDS
            ):
                reviewer_user = self.users.get(reviewer_id)
                reviewer_role = reviewer_user.role.value if reviewer_user else "teacher"
                candidate_child = prev_child.model_copy(deep=True)
                self._apply_assignment_to_candidate(
                    candidate_child,
                    activity_id=candidate_rec.activity_id,
                    level=candidate_rec.target_level,
                    sub_level=candidate_rec.target_sub_level,
                    actor_id=reviewer_id,
                    actor_role=reviewer_role,
                    source="ADAPTIVE_APPROVED",
                    source_recommendation_id=rec_id,
                    status="ACTIVE",
                )
                self.child_profiles[child_id] = candidate_child

            self.recommendations[idx] = candidate_rec
            try:
                self._save_to_disk()
            except Exception:
                self.recommendations[idx] = prev_rec
                if prev_child is not None:
                    self.child_profiles[child_id] = prev_child
                raise

            return candidate_rec

    def add_assessment(self, rubric: AssessmentRubricRecord):
        with self._get_store_lock():
            self.assessments.append(rubric)
            try:
                self._save_to_disk()
            except Exception:
                self.assessments.pop()
                raise

    # ─── Phase 4 Activity Session Methods ────────────────────────────────────

    def _get_session_lock(self) -> threading.RLock:
        """Share the store lock so session writes and all other JSON mutations stay strictly ordered."""
        return self._get_store_lock()

    def _commit_session_mutation(
        self,
        session_id: str,
        candidate_session: ActivitySessionRecord,
    ) -> ActivitySessionRecord:
        """
        Publish an activity session mutation and roll back in-memory state if disk save fails.
        """
        with self._get_store_lock():
            had_session = session_id in self.activity_sessions
            prev_session = self.activity_sessions[session_id].model_copy(deep=True) if had_session else None

            self.activity_sessions[session_id] = candidate_session
            try:
                self._save_to_disk()
            except Exception:
                if had_session and prev_session is not None:
                    self.activity_sessions[session_id] = prev_session
                else:
                    self.activity_sessions.pop(session_id, None)
                raise
            return candidate_session

    def create_activity_session(self, session: ActivitySessionRecord) -> ActivitySessionRecord:
        """
        Persist a new ActivitySessionRecord safely with atomic idempotency & rollback on failure.
        Rejects duplicate session_id or mismatched idempotency_key reuse.
        """
        with self._get_store_lock():
            if session.idempotency_key:
                for existing in self.activity_sessions.values():
                    if existing.idempotency_key == session.idempotency_key:
                        if (
                            existing.child_id == session.child_id
                            and existing.activity_id == session.activity_id
                            and (existing.assignment_id or None) == (session.assignment_id or None)
                        ):
                            return existing
                        raise ValueError(
                            f"CONFLICT: Idempotency key '{session.idempotency_key}' was reused for a different session."
                        )
            if session.session_id in self.activity_sessions:
                raise ValueError(f"CONFLICT: Session '{session.session_id}' already exists.")
            return self._commit_session_mutation(session.session_id, session)

    def get_activity_session(self, session_id: str) -> Optional[ActivitySessionRecord]:
        """Retrieve an activity session by session_id."""
        with self._get_store_lock():
            return self.activity_sessions.get(session_id)

    def get_child_activity_sessions(self, child_id: str) -> List[ActivitySessionRecord]:
        """Retrieve all activity sessions for a specific child, sorted chronologically."""
        with self._get_store_lock():
            matching = [s for s in self.activity_sessions.values() if s.child_id == child_id]
            return sorted(matching, key=lambda s: s.started_at)

    def update_activity_session_progress(
        self,
        session_id: str,
        progress: ActivitySessionProgressRequest,
    ) -> ActivitySessionRecord:
        """
        Update progress checkpoints for an active session with rollback on failure.
        Rejects progress on terminal sessions (COMPLETED, ABANDONED).
        Handles event deduplication via progress.event_id.
        """
        with self._get_store_lock():
            existing = self.activity_sessions.get(session_id)
            if not existing:
                raise ValueError(f"NOT_FOUND: Session '{session_id}' not found.")

            if existing.status in (ActivitySessionStatus.COMPLETED, ActivitySessionStatus.ABANDONED):
                raise ValueError(f"Cannot update progress on a terminal session ({existing.status.value}).")

            # Deduplication if event_id already processed
            if progress.event_id and progress.event_id in existing.processed_event_ids:
                return existing

            candidate = existing.model_copy(deep=True)
            now = datetime.now(timezone.utc).timestamp()
            candidate.last_activity_at = now
            candidate.updated_at = now

            if progress.is_heartbeat:
                candidate.last_heartbeat_at = now

            # Transition STARTED -> IN_PROGRESS on first progress update if still STARTED
            if candidate.status == ActivitySessionStatus.STARTED:
                candidate.status = ActivitySessionStatus.IN_PROGRESS

            # Resume INTERRUPTED -> IN_PROGRESS on progress if resumed
            if candidate.status == ActivitySessionStatus.INTERRUPTED:
                candidate.status = ActivitySessionStatus.IN_PROGRESS
                candidate.interruption_reason = None

            if progress.steps_completed is not None:
                candidate.steps_completed = progress.steps_completed
            if progress.steps_total is not None and progress.steps_total >= 0:
                candidate.steps_total = progress.steps_total

            if candidate.steps_total > 0:
                candidate.completion_percentage = round(
                    min(100.0, (candidate.steps_completed / candidate.steps_total) * 100.0), 2
                )

            if progress.items_attempted is not None:
                candidate.items_attempted = progress.items_attempted
            if progress.items_correct is not None:
                candidate.items_correct = progress.items_correct
            if progress.items_incorrect is not None:
                candidate.items_incorrect = progress.items_incorrect
            if progress.retry_count is not None:
                candidate.retry_count = progress.retry_count
            if progress.score is not None:
                candidate.score = progress.score
            if progress.max_score is not None:
                candidate.max_score = progress.max_score
            if progress.completion_percentage is not None and candidate.steps_total == 0:
                candidate.completion_percentage = round(progress.completion_percentage, 2)
            if progress.accuracy is not None:
                candidate.accuracy = progress.accuracy
            elif candidate.items_attempted > 0:
                candidate.accuracy = round(candidate.items_correct / candidate.items_attempted, 2)

            if progress.error_patterns:
                for ep in progress.error_patterns:
                    if ep not in candidate.error_patterns:
                        candidate.error_patterns.append(ep)

            if progress.activity_metrics:
                merged_metrics = dict(candidate.activity_metrics or {})
                merged_metrics.update(progress.activity_metrics)
                candidate.activity_metrics = merged_metrics

            candidate.elapsed_seconds = max(0.0, round(now - candidate.started_at, 2))
            max_active_increment = 30.0
            if progress.active_duration_increment is not None and progress.active_duration_increment > 0:
                bounded_inc = min(progress.active_duration_increment, max_active_increment)
                candidate.duration_seconds = round(candidate.duration_seconds + bounded_inc, 2)
            elif progress.is_heartbeat:
                delta_since_last = max(0.0, now - existing.last_activity_at)
                bounded_inc = min(delta_since_last, max_active_increment)
                candidate.duration_seconds = round(candidate.duration_seconds + bounded_inc, 2)

            if progress.event_id:
                candidate.processed_event_ids.append(progress.event_id)

            validated = ActivitySessionRecord.model_validate(candidate.model_dump())
            return self._commit_session_mutation(session_id, validated)

    def update_activity_session_status(
        self,
        session_id: str,
        new_status: ActivitySessionStatus,
        interruption_reason: Optional[str] = None,
        duration_seconds: Optional[float] = None,
        attempt_id: Optional[str] = None,
    ) -> ActivitySessionRecord:
        """
        Transition session status with validation and rollback on disk failure.
        """
        with self._get_store_lock():
            existing = self.activity_sessions.get(session_id)
            if not existing:
                raise ValueError(f"NOT_FOUND: Session '{session_id}' not found.")

            if existing.status == new_status:
                return existing

            if not existing.can_transition_to(new_status):
                raise ValueError(
                    f"INVALID_TRANSITION: Cannot transition session from "
                    f"'{existing.status.value}' to '{new_status.value}'."
                )

            candidate = existing.model_copy(deep=True)
            now = datetime.now(timezone.utc).timestamp()
            candidate.status = new_status
            candidate.last_activity_at = now
            candidate.updated_at = now
            candidate.elapsed_seconds = max(0.0, round(now - candidate.started_at, 2))

            if duration_seconds is not None and duration_seconds >= 0:
                candidate.duration_seconds = round(duration_seconds, 2)

            if new_status == ActivitySessionStatus.COMPLETED:
                candidate.completed_at = now
                if candidate.steps_total > 0:
                    candidate.steps_completed = candidate.steps_total
                    candidate.completion_percentage = 100.0
                if attempt_id:
                    candidate.attempt_id = attempt_id
            elif new_status == ActivitySessionStatus.INTERRUPTED:
                candidate.interruption_reason = interruption_reason or "CLIENT_INTERRUPTED"
            elif new_status == ActivitySessionStatus.ABANDONED:
                candidate.interruption_reason = interruption_reason or "USER_ABANDONED"
            elif new_status == ActivitySessionStatus.IN_PROGRESS and existing.status == ActivitySessionStatus.INTERRUPTED:
                candidate.interruption_reason = None

            validated = ActivitySessionRecord.model_validate(candidate.model_dump())
            return self._commit_session_mutation(session_id, validated)

    def complete_activity_session_atomic(
        self,
        *,
        session_id: str,
        complete_req: ActivitySessionCompleteRequest,
        skill: str,
        adaptive_evaluator: Any,
        vision_analyzer: Any = None,
    ) -> Dict[str, Any]:
        """
        Atomically finalize a session as COMPLETED, create exactly one linked AttemptRecord,
        run adaptive evaluation at most once, and roll back all changes if evaluation or disk save fails.

        Repeated/concurrent completion requests on an already-COMPLETED session return the existing
        persisted result idempotently without generating duplicate attempts or recommendations.
        """
        with self._get_session_lock():
            existing = self.activity_sessions.get(session_id)
            if not existing:
                raise ValueError(f"NOT_FOUND: Session '{session_id}' not found.")

            child = self.child_profiles.get(existing.child_id)
            if not child:
                raise ValueError(f"NOT_FOUND: Learner profile '{existing.child_id}' not found.")
            self._require_active_learner(child, "completing an activity session")

            # Idempotent replay if already completed
            if existing.status == ActivitySessionStatus.COMPLETED:
                existing_attempt = (
                    next((a for a in self.attempts if a.attempt_id == existing.attempt_id), None)
                    if existing.attempt_id
                    else None
                )
                existing_rec = (
                    next((r for r in self.recommendations if r.recommendation_id == existing.recommendation_id), None)
                    if existing.recommendation_id
                    else None
                )
                return {
                    "already_completed": True,
                    "session": existing,
                    "attempt": existing_attempt,
                    "recommendation": existing_rec,
                }

            if existing.status == ActivitySessionStatus.ABANDONED:
                raise ValueError("TERMINAL_SESSION: Cannot complete an abandoned session.")
            if not existing.can_transition_to(ActivitySessionStatus.COMPLETED):
                raise ValueError(
                    f"INVALID_TRANSITION: Cannot transition session from "
                    f"'{existing.status.value}' to 'COMPLETED'."
                )
            if existing.attempt_id:
                raise ValueError(
                    f"CONFLICT: Session '{session_id}' is already linked to attempt '{existing.attempt_id}'."
                )

            now = datetime.now(timezone.utc).timestamp()
            elapsed_seconds = max(0.0, round(now - existing.started_at, 2))
            max_tail_increment = 30.0
            tail_delta = min(max(0.0, now - existing.last_activity_at), max_tail_increment)
            active_duration = round(existing.duration_seconds + tail_delta, 2)

            candidate = existing.model_copy(deep=True)
            candidate.status = ActivitySessionStatus.COMPLETED
            candidate.completed_at = now
            candidate.last_activity_at = now
            candidate.updated_at = now
            candidate.elapsed_seconds = elapsed_seconds
            candidate.duration_seconds = active_duration

            if complete_req.steps_total is not None:
                candidate.steps_total = complete_req.steps_total
            if complete_req.steps_completed is not None:
                candidate.steps_completed = complete_req.steps_completed
            if candidate.steps_total > 0:
                candidate.steps_completed = candidate.steps_total
            candidate.completion_percentage = 100.0

            if complete_req.items_attempted is not None:
                candidate.items_attempted = complete_req.items_attempted
            if complete_req.items_correct is not None:
                candidate.items_correct = complete_req.items_correct
            if complete_req.items_incorrect is not None:
                candidate.items_incorrect = complete_req.items_incorrect
            if complete_req.score is not None:
                candidate.score = complete_req.score
            if complete_req.max_score is not None:
                candidate.max_score = complete_req.max_score

            if complete_req.error_patterns:
                for ep in complete_req.error_patterns:
                    if ep not in candidate.error_patterns:
                        candidate.error_patterns.append(ep)
            if complete_req.activity_metrics:
                merged_metrics = dict(candidate.activity_metrics or {})
                merged_metrics.update(complete_req.activity_metrics)
                candidate.activity_metrics = merged_metrics

            path_acc = None
            dev_score = None
            base_accuracy = complete_req.accuracy
            if base_accuracy is None and candidate.items_attempted > 0:
                base_accuracy = round(min(1.0, max(0.0, candidate.items_correct / candidate.items_attempted)), 2)
            elif (
                base_accuracy is None
                and candidate.max_score is not None
                and candidate.max_score > 0
                and candidate.score is not None
            ):
                base_accuracy = round(min(1.0, max(0.0, candidate.score / candidate.max_score)), 2)
            elif base_accuracy is None:
                base_accuracy = existing.accuracy

            if complete_req.path_points and len(complete_req.path_points) >= 3 and vision_analyzer is not None:
                template = complete_req.notes or "circle"
                vision_result = vision_analyzer.analyze_stroke(
                    template_type=template,
                    stroke_points=complete_req.path_points,
                )
                path_acc = vision_result["path_accuracy"]
                dev_score = vision_result["mean_deviation_pixels"]
                prior = base_accuracy if base_accuracy is not None else float(path_acc)
                base_accuracy = round(float(path_acc * 0.7 + prior * 0.3), 2)

            if base_accuracy is None:
                raise ValueError(
                    "MISSING_METRICS: Final accuracy or item/score metrics are required to complete a session."
                )

            candidate.accuracy = base_accuracy

            used_attempt_ids = {a.attempt_id for a in self.attempts}
            used_attempt_ids.update(
                s.attempt_id for s in self.activity_sessions.values() if s.attempt_id
            )
            attempt_id = f"att_{uuid.uuid4().hex[:12]}"
            while attempt_id in used_attempt_ids:
                attempt_id = f"att_{uuid.uuid4().hex[:12]}"
            candidate.attempt_id = attempt_id

            attempt_record = AttemptRecord(
                attempt_id=attempt_id,
                child_id=existing.child_id,
                activity_id=existing.activity_id,
                skill=skill,
                level=existing.level,
                sub_level=existing.sub_level,
                accuracy=base_accuracy,
                time_spent_seconds=candidate.duration_seconds,
                attempts_count=complete_req.attempts_count or max(1, candidate.retry_count + 1),
                error_patterns=list(candidate.error_patterns),
                path_points=complete_req.path_points,
                notes=complete_req.notes,
                path_accuracy=path_acc,
                deviation_score=dev_score,
                timestamp=now,
                session_id=session_id,
                assignment_id=existing.assignment_id,
            )

            # Validate candidate record constraints (counters, score <= max_score, etc.) before evaluating
            validated_session = ActivitySessionRecord.model_validate(candidate.model_dump())

            # Snapshot before any in-memory mutation
            prev_session = existing.model_copy(deep=True)
            prev_attempts = list(self.attempts)
            prev_recs = [r.model_copy(deep=True) for r in self.recommendations]

            rec = None
            if adaptive_evaluator is not None:
                rec = adaptive_evaluator(
                    child_id=existing.child_id,
                    activity_id=existing.activity_id,
                    skill=skill,
                    current_level=existing.level,
                    current_sub_level=existing.sub_level,
                    attempts_history=self.attempts + [attempt_record],
                )
                if rec is not None:
                    validated_session.recommendation_id = rec.recommendation_id

            try:
                self.attempts.append(attempt_record)
                if rec is not None:
                    self._upsert_recommendation_in_memory(rec)
                self.activity_sessions[session_id] = validated_session
                self._save_to_disk()
            except Exception:
                self.activity_sessions[session_id] = prev_session
                self.attempts = prev_attempts
                self.recommendations = prev_recs
                raise

            return {
                "already_completed": False,
                "session": validated_session,
                "attempt": attempt_record,
                "recommendation": rec,
            }

db = Database(_is_default_singleton=True)
