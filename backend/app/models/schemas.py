from pydantic import BaseModel, Field, field_validator, model_validator
from typing import List, Optional, Dict, Any, Set, Union, Literal
from enum import Enum
from datetime import date as _date, datetime, timezone
import time
import re

class UserRole(str, Enum):
    CHILD = "child"
    TEACHER = "teacher"
    THERAPIST = "therapist"
    PARENT = "parent"
    ADMIN = "admin"

class DisabilityCategory(str, Enum):
    AUTISM = "Autism Spectrum Disorder"
    ADHD = "ADHD"
    DOWN_SYNDROME = "Down Syndrome"
    DYSLEXIA = "Dyslexia"
    DYSGRAPHIA = "Dysgraphia"
    DYSCALCULIA = "Dyscalculia"
    AMBLYOPIA = "Amblyopia / Visual-Motor"

class ActivityCategory(str, Enum):
    MATHEMATICS = "mathematics"
    LITERACY = "literacy"
    MOTOR_CONTROL = "motor_control"
    VISUAL_MOTOR = "visual_motor"
    MEMORY = "memory"
    PUZZLES = "puzzles"

class RecommendationAction(str, Enum):
    ADVANCE_LEVEL = "ADVANCE_LEVEL"
    MAINTAIN_LEVEL = "MAINTAIN_LEVEL"
    BRANCH_SUBLEVEL_EASIER = "BRANCH_SUBLEVEL_EASIER"

class RecommendationStatus(str, Enum):
    PENDING = "PENDING_REVIEW"
    APPROVED = "APPROVED"
    MODIFIED = "MODIFIED"
    REJECTED = "REJECTED"

# User models
class User(BaseModel):
    user_id: str
    full_name: str
    email: str
    role: UserRole
    created_at: float = Field(default_factory=time.time)


class UserDirectoryEntry(BaseModel):
    """Minimal user directory record for admin assignment & roster resolution (excludes emails)."""
    user_id: str
    full_name: str
    role: UserRole

# Authentication models
class LoginRequest(BaseModel):
    username_or_id: str
    password: str

class AuthToken(BaseModel):
    token: str
    token_type: str = "Bearer"
    expires_in: int = 86400

class LoginResponse(BaseModel):
    token: str
    user: User
    role: UserRole
    message: str = "Login successful"

# Child Profile
class ChildGoal(BaseModel):
    goal_id: str
    title: str
    category: ActivityCategory
    target_date: str
    status: str = "IN_PROGRESS" # IN_PROGRESS, ACHIEVED, ON_HOLD

class ChildProvisioningState(str, Enum):
    NOT_PROVISIONED = "NOT_PROVISIONED"
    PROVISIONING = "PROVISIONING"
    FIREBASE_USER_CREATED = "FIREBASE_USER_CREATED"
    CLAIMS_SYNCED = "CLAIMS_SYNCED"
    FIRESTORE_SYNCED = "FIRESTORE_SYNCED"
    UID_MAPPING_PENDING = "UID_MAPPING_PENDING"
    PENDING_ACTIVATION = "PENDING_ACTIVATION"
    ACTIVE = "ACTIVE"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    SUSPENDED = "SUSPENDED"


class ChildProfile(BaseModel):
    child_id: str
    name: str
    age: int
    dob: Optional[str] = None
    support_context: List[DisabilityCategory] = []
    strengths: List[str] = []
    difficulties: List[str] = []
    teacher_id: Optional[str] = None
    therapist_id: Optional[str] = None
    parent_id: Optional[str] = None
    goals: List[ChildGoal] = []
    active_assignments: List[Dict[str, Any]] = []
    # Phase 2 lifecycle fields — backward-compatible optional fields with safe defaults
    is_active: bool = True
    guardian_contact: Optional[str] = None
    initial_observations: Optional[str] = None
    baseline_status: str = "PENDING"
    created_by: Optional[str] = None
    created_at: Optional[float] = None
    updated_by: Optional[str] = None
    updated_at: Optional[float] = None
    deactivated_by: Optional[str] = None
    deactivated_at: Optional[float] = None
    interests: List[str] = []
    # Phase 3 provisioning, auth suspension & assignment history fields (backward-compatible)
    auth_provisioning_state: ChildProvisioningState = ChildProvisioningState.NOT_PROVISIONED
    learner_login_email: Optional[str] = None
    guardian_notification_email: Optional[str] = None
    auth_suspended: bool = False
    auth_suspended_at: Optional[float] = None
    auth_suspended_by: Optional[str] = None
    auth_sync_pending_reason: Optional[str] = None
    assignment_history: List[Dict[str, Any]] = []


class ChildStaffProfile(BaseModel):
    """Role-minimized learner view for assigned Teachers and Therapists (excludes DOB, contacts, clinical intake, auth state)."""
    child_id: str
    name: str
    age: int
    support_context: List[DisabilityCategory] = []
    strengths: List[str] = []
    difficulties: List[str] = []
    interests: List[str] = []
    teacher_id: Optional[str] = None
    therapist_id: Optional[str] = None
    goals: List[ChildGoal] = []
    active_assignments: List[Dict[str, Any]] = []
    is_active: bool = True
    baseline_status: str = "PENDING"


class ChildParentProfile(BaseModel):
    """Role-minimized learner view for linked Parents (excludes DOB, phone/email contacts, clinical intake, support tags, auth state)."""
    child_id: str
    name: str
    age: int
    strengths: List[str] = []
    difficulties: List[str] = []
    interests: List[str] = []
    parent_id: Optional[str] = None
    goals: List[ChildGoal] = []
    active_assignments: List[Dict[str, Any]] = []
    is_active: bool = True
    baseline_status: str = "PENDING"


class ChildLearnerProfile(BaseModel):
    """Minimal learner view for authenticated Child (excludes DOB, age, contacts, clinical observations, disability tags, staff IDs)."""
    child_id: str
    name: str
    interests: List[str] = []
    goals: List[ChildGoal] = []
    active_assignments: List[Dict[str, Any]] = []
    is_active: bool = True


ChildProfileProjection = Union[
    ChildProfile,
    ChildStaffProfile,
    ChildParentProfile,
    ChildLearnerProfile,
]

# Activity Attempt
class AttemptSubmission(BaseModel):
    child_id: str = Field(..., min_length=1)
    activity_id: str
    skill: str
    level: str
    sub_level: Optional[str] = None
    accuracy: float = Field(..., ge=0.0, le=1.0)
    time_spent_seconds: float = Field(..., ge=0.0)
    attempts_count: int = Field(1, ge=1)
    error_patterns: List[str] = []
    path_points: Optional[List[Dict[str, float]]] = None # For OpenCV tracing
    notes: Optional[str] = None

    @field_validator("child_id")
    @classmethod
    def validate_child_id_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("child_id must not be empty or whitespace.")
        return cleaned

class AttemptRecord(AttemptSubmission):
    attempt_id: str
    timestamp: float = Field(default_factory=time.time)
    path_accuracy: Optional[float] = None
    deviation_score: Optional[float] = None
    session_id: Optional[str] = None
    assignment_id: Optional[str] = None

# Adaptive Recommendation
class AdaptiveRecommendation(BaseModel):
    recommendation_id: str
    child_id: str
    activity_id: str
    skill: str
    current_level: str
    current_sub_level: Optional[str] = None
    recommended_action: RecommendationAction
    target_level: str
    target_sub_level: Optional[str] = None
    reason: str
    metrics_summary: Dict[str, Any]
    status: RecommendationStatus = RecommendationStatus.PENDING
    reviewed_by: Optional[str] = None
    created_at: float = Field(default_factory=time.time)
    reviewed_at: Optional[float] = None

# Professional Assessment Rubric (Human-in-the-loop qualitative scoring)
class AssessmentRubricSubmission(BaseModel):
    child_id: str
    evaluator_id: str
    evaluator_role: UserRole
    attempt_id: Optional[str] = None
    skill: str
    # 1-5 Rubric criteria approved for professional evaluation
    letter_formation_score: Optional[int] = Field(None, ge=1, le=5)
    spacing_alignment_score: Optional[int] = Field(None, ge=1, le=5)
    readability_clarity_score: Optional[int] = Field(None, ge=1, le=5)
    engagement_focus_score: Optional[int] = Field(None, ge=1, le=5)
    behavioral_observations: str = ""
    intervention_notes: str = ""

class AssessmentRubricRecord(AssessmentRubricSubmission):
    assessment_id: str
    timestamp: float = Field(default_factory=time.time)

# Vision Request / Response
class VisionTraceRequest(BaseModel):
    template_type: str # 'circle', 'square', 'letter_A', 'line', 'triangle'
    stroke_points: List[Dict[str, float]] # [{'x': float, 'y': float}] in normalized (0..1) or pixel coords
    canvas_width: int = 500
    canvas_height: int = 500
    child_id: Optional[str] = None


class LogoutRequest(BaseModel):
    revoke_all_sessions: bool = False

class VisionTraceResponse(BaseModel):
    path_accuracy: float # 0.0 to 1.0
    mean_deviation_pixels: float
    tolerance_coverage: float # % within corridor
    smoothness_score: float
    feedback_message: str

# Child Creation Request — Phase 2: Admin-only, DOB required, no hardcoded defaults
class ChildCreateRequest(BaseModel):
    name: Optional[str] = None
    full_name: Optional[str] = None
    dob: str  # YYYY-MM-DD required — age is calculated server-side
    support_context: List[DisabilityCategory] = []
    teacher_id: Optional[str] = None
    therapist_id: Optional[str] = None
    parent_id: Optional[str] = None
    guardian_contact: Optional[str] = None
    interests: List[str] = []
    initial_observations: Optional[str] = None

    @field_validator("dob")
    @classmethod
    def validate_dob_format(cls, v: str) -> str:
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", v):
            raise ValueError("dob must be in YYYY-MM-DD format.")
        try:
            parsed = _date.fromisoformat(v)
        except ValueError:
            raise ValueError("dob is not a valid calendar date.")
        if parsed > _date.today():
            raise ValueError("dob must not be a future date.")
        return v

    @field_validator("teacher_id", "therapist_id", "parent_id", "guardian_contact", "initial_observations", mode="before")
    @classmethod
    def empty_str_to_none(cls, v: Optional[str]) -> Optional[str]:
        if isinstance(v, str):
            stripped = v.strip()
            return stripped if stripped else None
        return v

    @model_validator(mode="after")
    def require_at_least_one_name(self) -> "ChildCreateRequest":
        has_name = bool(self.name and self.name.strip())
        has_full_name = bool(self.full_name and self.full_name.strip())
        if not (has_name or has_full_name):
            raise ValueError("At least one of 'name' or 'full_name' is required.")
        return self


# Child Update Request — Admin-only profile editing
class ChildUpdateRequest(BaseModel):
    name: Optional[str] = None
    full_name: Optional[str] = None
    dob: Optional[str] = None
    support_context: Optional[List[DisabilityCategory]] = None
    guardian_contact: Optional[str] = None
    interests: Optional[List[str]] = None
    initial_observations: Optional[str] = None

    @field_validator("name", "full_name")
    @classmethod
    def validate_non_blank_name(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("Learner name must not be empty or whitespace.")
        return v.strip() if v is not None else None

    @field_validator("dob")
    @classmethod
    def validate_dob_format(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", v):
            raise ValueError("dob must be in YYYY-MM-DD format.")
        try:
            parsed = _date.fromisoformat(v)
        except ValueError:
            raise ValueError("dob is not a valid calendar date.")
        if parsed > _date.today():
            raise ValueError("dob must not be a future date.")
        return v


# Controlled Operational Audit Reason Codes — prevents free-text clinical/PII leaks
class OperationalAuditReason(str, Enum):
    LEARNER_ENROLLED = "LEARNER_ENROLLED"
    PROFILE_UPDATED = "PROFILE_UPDATED"
    STAFF_REASSIGNED = "STAFF_REASSIGNED"
    TERM_REALLOCATION = "TERM_REALLOCATION"
    CASELOAD_BALANCING = "CASELOAD_BALANCING"
    TEMPORARY_LEAVE = "TEMPORARY_LEAVE"
    PROGRAM_COMPLETED = "PROGRAM_COMPLETED"
    ADMINISTRATIVE_HOLD = "ADMINISTRATIVE_HOLD"
    LEARNER_RETURNED = "LEARNER_RETURNED"
    CORRECTION = "CORRECTION"
    # Phase 3 operational codes
    CHILD_AUTH_PROVISIONED = "CHILD_AUTH_PROVISIONED"
    CHILD_AUTH_RECONCILED = "CHILD_AUTH_RECONCILED"
    CHILD_AUTH_ACTIVATED = "CHILD_AUTH_ACTIVATED"
    CHILD_AUTH_SUSPENDED = "CHILD_AUTH_SUSPENDED"
    CHILD_AUTH_REACTIVATED = "CHILD_AUTH_REACTIVATED"
    CHILD_RECOVERY_REQUESTED = "CHILD_RECOVERY_REQUESTED"
    ASSIGNMENT_CREATED = "ASSIGNMENT_CREATED"
    ASSIGNMENT_UPDATED = "ASSIGNMENT_UPDATED"
    ASSIGNMENT_REMOVED = "ASSIGNMENT_REMOVED"
    GOAL_CREATED = "GOAL_CREATED"
    GOAL_UPDATED = "GOAL_UPDATED"


# Child Assignment Update Request — Admin-only staff/parent reassignment
class ChildAssignmentUpdateRequest(BaseModel):
    teacher_id: Optional[str] = None
    therapist_id: Optional[str] = None
    parent_id: Optional[str] = None
    reason: Optional[OperationalAuditReason] = None


# Child Status Update Request — Admin-only activation/deactivation
class ChildStatusUpdateRequest(BaseModel):
    is_active: bool
    reason: Optional[OperationalAuditReason] = None


# Audit Log Record — Privacy-safe operational event record
class AuditLogRecord(BaseModel):
    audit_id: str
    timestamp: float
    actor_user_id: str
    actor_role: str
    action: str         # e.g. LEARNER_CREATED, PROFILE_UPDATED, LEARNER_DEACTIVATED, LEARNER_REACTIVATED, ASSIGNMENTS_UPDATED
    target_type: str    # e.g. "ChildProfile"
    target_id: str      # the child_id
    changed_fields: List[str] = []          # field names only — never field values for sensitive fields
    assignment_changes: Optional[Dict[str, Any]] = None  # old/new IDs for teacher/therapist/parent/is_active
    reason: Optional[OperationalAuditReason] = None
    # NOTE: dob, guardian_contact, initial_observations, disability categories, and clinical text must NEVER appear in audit logs

# Baseline Assessment Models
class BaselineAssessmentSubmission(BaseModel):
    child_id: str
    evaluator_id: str
    evaluator_role: UserRole
    math_score: int = Field(..., ge=1, le=5)
    literacy_score: int = Field(..., ge=1, le=5)
    motor_score: int = Field(..., ge=1, le=5)
    visual_motor_score: int = Field(..., ge=1, le=5)
    observations: Optional[str] = ""
    notes: Optional[str] = ""

class BaselineAssessmentRecord(BaseModel):
    status: str = "success"
    assessment_id: str
    child_id: str
    evaluator_id: str
    evaluator_role: UserRole
    math_score: int
    literacy_score: int
    motor_score: int
    visual_motor_score: int
    strengths: List[str]
    difficulties: List[str]
    recommendation_ids: List[str]
    observations: str
    timestamp: float = Field(default_factory=time.time)

# Registration Models (Phase 1)

class RegistrationRequest(BaseModel):
    """
    Body submitted by the frontend when registering a new user.
    The Firebase ID token (in the Authorization header) proves identity.
    The backend verifies the token server-side before writing to Firestore.
    """
    full_name: str
    email: str
    requested_role: str  # 'teacher' | 'therapist' | 'parent'

class RegistrationResponse(BaseModel):
    status: str
    message: str
    uid: str


# Registration Approval Models (Phase 2)

class RegistrationRequestRecord(BaseModel):
    """
    Pending or processed registration profile displayed to administrators.
    """
    uid: str
    full_name: str
    email: str
    requested_role: str
    account_status: str
    created_at: Optional[float] = None
    created_at_iso: Optional[str] = None
    updated_at: Optional[float] = None
    approved_by: Optional[str] = None
    rejection_reason: Optional[str] = None

class RegistrationDecisionResponse(BaseModel):
    """
    Response returned to an administrator following an approval or rejection.
    """
    status: str
    message: str
    uid: str
    nirmaan_user_id: Optional[str] = None
    assigned_role: Optional[str] = None

class RegistrationRejectRequest(BaseModel):
    """
    Optional payload submitted when rejecting a registration.
    """
    reason: Optional[str] = ""


# ── Phase 3: Child Auth Provisioning & Operation Journal ──────────────────────

class ProvisioningOperationRecord(BaseModel):
    """Durable operation journal for crash-safe, idempotent child Firebase provisioning."""
    operation_id: str
    child_id: str
    learner_login_email: str
    firebase_uid: Optional[str] = None
    state: ChildProvisioningState
    last_completed_step: str
    idempotency_key: str
    actor_user_id: str
    attempt_count: int = 1
    last_error_code: Optional[str] = None
    sync_pending_reason: Optional[str] = None
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


class ChildProvisionAuthRequest(BaseModel):
    guardian_notification_email: Optional[str] = None
    idempotency_key: Optional[str] = None

    @field_validator("guardian_notification_email", "idempotency_key", mode="before")
    @classmethod
    def _clean_optional(cls, v):
        if v is None:
            return None
        if isinstance(v, str):
            stripped = v.strip()
            return stripped if stripped else None
        return v


class ChildAuthSuspensionRequest(BaseModel):
    suspended: bool
    reason: Optional[OperationalAuditReason] = None


class ChildProvisionAuthResponse(BaseModel):
    status: str
    operation_id: str
    child_id: str
    firebase_uid: Optional[str] = None
    learner_login_email: Optional[str] = None
    provisioning_state: ChildProvisioningState
    activation_delivery_status: str
    message: str


class ChildActivationResponse(BaseModel):
    status: str
    child_id: str
    firebase_uid: str
    provisioning_state: ChildProvisioningState
    activated_at: float


# ── Phase 3: Central Activity Assignments, History & Goals ────────────────────

class AssignmentCreateRequest(BaseModel):
    activity_id: str = Field(..., min_length=1)
    level: str = Field("Level 1")
    sub_level: Optional[str] = None
    goal_id: Optional[str] = None
    due_date: Optional[str] = None

    @field_validator("level")
    @classmethod
    def _validate_level(cls, v: str) -> str:
        clean = (v or "").strip()
        if clean not in {"Level 1", "Level 2", "Level 3"}:
            raise ValueError("level must be 'Level 1', 'Level 2', or 'Level 3'.")
        return clean

    @field_validator("sub_level", "goal_id", "due_date", mode="before")
    @classmethod
    def _normalize_optional(cls, v):
        if v is None:
            return None
        if isinstance(v, str):
            s = v.strip()
            return s if s else None
        return v

    @field_validator("due_date")
    @classmethod
    def _validate_due_date(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            raise ValueError("due_date must be YYYY-MM-DD.")
        _date.fromisoformat(v)
        return v


class AssignmentUpdateRequest(BaseModel):
    level: Optional[str] = None
    sub_level: Optional[str] = None
    goal_id: Optional[str] = None
    status: Optional[str] = None
    due_date: Optional[str] = None

    @field_validator("level")
    @classmethod
    def _validate_level(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        clean = v.strip()
        if clean not in {"Level 1", "Level 2", "Level 3"}:
            raise ValueError("level must be 'Level 1', 'Level 2', or 'Level 3'.")
        return clean

    @field_validator("status")
    @classmethod
    def _validate_status(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        clean = v.strip().upper()
        if clean not in {"ACTIVE", "PAUSED", "COMPLETED", "REMOVED"}:
            raise ValueError("status must be ACTIVE, PAUSED, COMPLETED, or REMOVED.")
        return clean

    @field_validator("sub_level", "goal_id", "due_date", mode="before")
    @classmethod
    def _normalize_optional(cls, v):
        if v is None:
            return None
        if isinstance(v, str):
            s = v.strip()
            return s if s else None
        return v

    @field_validator("due_date")
    @classmethod
    def _validate_due_date(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            raise ValueError("due_date must be YYYY-MM-DD.")
        _date.fromisoformat(v)
        return v


class ChildGoalCreateRequest(BaseModel):
    title: str = Field(..., min_length=2)
    category: ActivityCategory
    target_date: str

    @field_validator("title")
    @classmethod
    def _clean_title(cls, v: str) -> str:
        s = (v or "").strip()
        if len(s) < 2:
            raise ValueError("Goal title must be at least 2 characters.")
        return s

    @field_validator("target_date")
    @classmethod
    def _validate_target_date(cls, v: str) -> str:
        s = (v or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            raise ValueError("target_date must be YYYY-MM-DD.")
        _date.fromisoformat(s)
        return s


class ChildGoalUpdateRequest(BaseModel):
    title: Optional[str] = None
    category: Optional[ActivityCategory] = None
    target_date: Optional[str] = None
    status: Optional[str] = None

    @field_validator("status")
    @classmethod
    def _validate_goal_status(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        clean = v.strip().upper()
        if clean not in {"IN_PROGRESS", "ACHIEVED", "ON_HOLD"}:
            raise ValueError("status must be IN_PROGRESS, ACHIEVED, or ON_HOLD.")
        return clean

    @field_validator("target_date")
    @classmethod
    def _validate_target_date(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            raise ValueError("target_date must be YYYY-MM-DD.")
        _date.fromisoformat(s)
        return s


# ── Phase 4: Activity Session Models & Lifecycle ─────────────────────────────

def utc_now() -> float:
    """Return authoritative timezone-aware UTC timestamp as float seconds."""
    return datetime.now(timezone.utc).timestamp()


class ActivitySessionStatus(str, Enum):
    STARTED = "STARTED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    ABANDONED = "ABANDONED"
    INTERRUPTED = "INTERRUPTED"


ALLOWED_SESSION_TRANSITIONS: Dict[ActivitySessionStatus, Set[ActivitySessionStatus]] = {
    ActivitySessionStatus.STARTED: {
        ActivitySessionStatus.IN_PROGRESS,
        ActivitySessionStatus.COMPLETED,
        ActivitySessionStatus.ABANDONED,
        ActivitySessionStatus.INTERRUPTED,
    },
    ActivitySessionStatus.IN_PROGRESS: {
        ActivitySessionStatus.COMPLETED,
        ActivitySessionStatus.ABANDONED,
        ActivitySessionStatus.INTERRUPTED,
    },
    ActivitySessionStatus.INTERRUPTED: {
        ActivitySessionStatus.IN_PROGRESS,  # Safe resume
    },
    ActivitySessionStatus.COMPLETED: set(),  # Terminal
    ActivitySessionStatus.ABANDONED: set(),  # Terminal
}


class ActivitySessionRecord(BaseModel):
    session_id: str = Field(..., min_length=1)
    child_id: str = Field(..., min_length=1)
    assignment_id: Optional[str] = None
    activity_id: str = Field(..., min_length=1)
    level: str = "Level 1"
    sub_level: Optional[str] = None
    status: ActivitySessionStatus = ActivitySessionStatus.STARTED
    started_at: float = Field(default_factory=utc_now)
    last_activity_at: float = Field(default_factory=utc_now)
    last_heartbeat_at: Optional[float] = None
    completed_at: Optional[float] = None
    duration_seconds: float = Field(default=0.0, ge=0.0)
    elapsed_seconds: float = Field(default=0.0, ge=0.0)
    steps_total: int = Field(default=0, ge=0)
    steps_completed: int = Field(default=0, ge=0)
    completion_percentage: float = Field(default=0.0, ge=0.0, le=100.0)
    items_attempted: int = Field(default=0, ge=0)
    items_correct: int = Field(default=0, ge=0)
    items_incorrect: int = Field(default=0, ge=0)
    retry_count: int = Field(default=0, ge=0)
    score: Optional[float] = Field(default=None, ge=0.0)
    max_score: Optional[float] = Field(default=None, ge=0.0)
    accuracy: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    error_patterns: List[str] = Field(default_factory=list)
    interruption_reason: Optional[str] = None
    attempt_id: Optional[str] = None
    recommendation_id: Optional[str] = None
    activity_metrics: Dict[str, Any] = Field(default_factory=dict)
    created_at: float = Field(default_factory=utc_now)
    updated_at: float = Field(default_factory=utc_now)
    idempotency_key: Optional[str] = None
    processed_event_ids: List[str] = Field(default_factory=list)

    @field_validator("child_id", "activity_id", "session_id")
    @classmethod
    def _validate_non_blank_id(cls, v: str) -> str:
        s = (v or "").strip()
        if not s:
            raise ValueError("ID fields must not be empty or whitespace.")
        return s

    def can_transition_to(self, new_status: ActivitySessionStatus) -> bool:
        """Check if transitioning from current status to new_status is allowed."""
        if self.status == new_status:
            return True
        allowed = ALLOWED_SESSION_TRANSITIONS.get(self.status, set())
        return new_status in allowed

    @model_validator(mode="after")
    def _validate_session_consistency(self) -> "ActivitySessionRecord":
        # 1. Step counters consistency
        if self.steps_total > 0 and self.steps_completed > self.steps_total:
            raise ValueError(
                f"steps_completed ({self.steps_completed}) cannot exceed steps_total ({self.steps_total})."
            )

        # 2. Correct + incorrect item consistency
        if self.items_correct + self.items_incorrect > self.items_attempted:
            raise ValueError(
                f"Sum of items_correct ({self.items_correct}) and items_incorrect ({self.items_incorrect}) "
                f"cannot exceed items_attempted ({self.items_attempted})."
            )

        # 3. Score vs max_score consistency
        if self.score is not None and self.max_score is not None:
            if self.score > self.max_score:
                raise ValueError(
                    f"score ({self.score}) cannot exceed max_score ({self.max_score})."
                )

        # 4. Accuracy bounds
        if self.accuracy is not None:
            if not (0.0 <= self.accuracy <= 1.0):
                raise ValueError("accuracy must be between 0.0 and 1.0.")

        # 5. Completion percentage bounds
        if not (0.0 <= self.completion_percentage <= 100.0):
            raise ValueError("completion_percentage must be between 0.0 and 100.0.")

        # 6. Timestamp ordering (allowing small float representation tolerance)
        epsilon = 0.005
        if self.last_activity_at + epsilon < self.started_at:
            raise ValueError("last_activity_at cannot precede started_at.")
        if self.completed_at is not None and (self.completed_at + epsilon < self.started_at):
            raise ValueError("completed_at cannot precede started_at.")
        if self.last_heartbeat_at is not None and (self.last_heartbeat_at + epsilon < self.started_at):
            raise ValueError("last_heartbeat_at cannot precede started_at.")
        if self.updated_at + epsilon < self.created_at:
            raise ValueError("updated_at cannot precede created_at.")

        return self


class ActivitySessionStartRequest(BaseModel):
    child_id: str = Field(..., min_length=1)
    activity_id: str = Field(..., min_length=1)
    assignment_id: Optional[str] = None
    level: str = "Level 1"
    sub_level: Optional[str] = None
    idempotency_key: Optional[str] = None
    steps_total: int = Field(default=0, ge=0)
    max_score: Optional[float] = Field(default=None, ge=0.0)

    @field_validator("child_id", "activity_id")
    @classmethod
    def _validate_non_blank_id(cls, v: str) -> str:
        s = (v or "").strip()
        if not s:
            raise ValueError("Identifier must not be empty or whitespace.")
        return s


class ActivitySessionProgressRequest(BaseModel):
    steps_completed: Optional[int] = Field(default=None, ge=0)
    steps_total: Optional[int] = Field(default=None, ge=0)
    items_attempted: Optional[int] = Field(default=None, ge=0)
    items_correct: Optional[int] = Field(default=None, ge=0)
    items_incorrect: Optional[int] = Field(default=None, ge=0)
    score: Optional[float] = Field(default=None, ge=0.0)
    max_score: Optional[float] = Field(default=None, ge=0.0)
    accuracy: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    completion_percentage: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    error_patterns: Optional[List[str]] = None
    activity_metrics: Optional[Dict[str, Any]] = None
    retry_count: Optional[int] = Field(default=None, ge=0)
    active_duration_increment: Optional[float] = Field(default=None, ge=0.0)
    is_heartbeat: bool = False
    event_id: Optional[str] = None


class ActivitySessionStatusUpdateRequest(BaseModel):
    status: ActivitySessionStatus
    reason: Optional[str] = None
    interruption_reason: Optional[str] = None
    duration_seconds: Optional[float] = Field(default=None, ge=0.0)
    attempt_id: Optional[str] = None


class ActivitySessionApiStartRequest(BaseModel):
    """REST payload for starting a child activity session; child identity comes from auth."""
    activity_id: str = Field(..., min_length=1)
    assignment_id: Optional[str] = None
    level: Optional[str] = None
    sub_level: Optional[str] = None
    idempotency_key: Optional[str] = None
    steps_total: int = Field(default=0, ge=0)
    max_score: Optional[float] = Field(default=None, ge=0.0)
    # Optional field captured strictly to detect and reject cross-child spoofing attempts.
    child_id: Optional[str] = None

    @field_validator("activity_id")
    @classmethod
    def _validate_api_activity_id(cls, v: str) -> str:
        s = (v or "").strip()
        if not s:
            raise ValueError("activity_id must not be empty or whitespace.")
        return s

    @field_validator("assignment_id")
    @classmethod
    def _validate_api_assignment_id(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        if not s:
            raise ValueError("assignment_id must not be empty or whitespace when provided.")
        return s


class ActivitySessionHeartbeatRequest(BaseModel):
    event_id: Optional[str] = None


class ActivitySessionCompleteRequest(BaseModel):
    score: Optional[float] = Field(default=None, ge=0.0)
    max_score: Optional[float] = Field(default=None, ge=0.0)
    attempts_count: Optional[int] = Field(default=None, ge=1)
    items_attempted: Optional[int] = Field(default=None, ge=0)
    items_correct: Optional[int] = Field(default=None, ge=0)
    items_incorrect: Optional[int] = Field(default=None, ge=0)
    accuracy: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    completion_percentage: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    steps_completed: Optional[int] = Field(default=None, ge=0)
    steps_total: Optional[int] = Field(default=None, ge=0)
    error_patterns: Optional[List[str]] = None
    activity_metrics: Optional[Dict[str, Any]] = None
    path_points: Optional[List[Dict[str, float]]] = None
    notes: Optional[str] = None


class ActivitySessionEndRequest(BaseModel):
    outcome: Literal[ActivitySessionStatus.ABANDONED, ActivitySessionStatus.INTERRUPTED]
    reason: Optional[str] = None


class ActivityContentResponse(BaseModel):
    activity_id: str
    level: str
    sub_level: Optional[str] = None
    content: Dict[str, Any]
    source: str = "CATALOG_STATIC"
    content_version: str = "1.0.0"

