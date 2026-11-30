"""
Repository abstraction contracts for Project Nirmaan persistence.

Defines the runtime-checkable DatabaseRepository Protocol and read-snapshot
bundles used by API routes and domain services so the active JSON storage
backend can be wrapped cleanly without exposing mutable internal collections
or store locks.
"""

from dataclasses import dataclass
from typing import (
    Any,
    Dict,
    List,
    Optional,
    Protocol,
    Sequence,
    Union,
    runtime_checkable,
)

from app.models.schemas import (
    ActivitySessionCompleteRequest,
    ActivitySessionProgressRequest,
    ActivitySessionRecord,
    ActivitySessionStatus,
    AdaptiveRecommendation,
    AssessmentRubricRecord,
    AssignmentCreateRequest,
    AssignmentUpdateRequest,
    AttemptRecord,
    AuditLogRecord,
    BaselineAssessmentRecord,
    BaselineAssessmentSubmission,
    ChildAssignmentUpdateRequest,
    ChildCreateRequest,
    ChildGoal,
    ChildGoalCreateRequest,
    ChildGoalUpdateRequest,
    ChildProfile,
    ChildUpdateRequest,
    OperationalAuditReason,
    ProvisioningOperationRecord,
    RecommendationStatus,
    User,
)


@dataclass
class ChildReportBundle:
    """Atomic, isolated data snapshot for a single learner's centralized report."""

    child: ChildProfile
    sessions: List[ActivitySessionRecord]
    attempts: List[AttemptRecord]
    assessments: List[AssessmentRubricRecord]
    recommendations: List[AdaptiveRecommendation]
    baselines: List[BaselineAssessmentRecord]


@dataclass
class AdminOverviewBundle:
    """Atomic, isolated snapshot for system-wide admin overview analytics."""

    children: Dict[str, ChildProfile]
    sessions: List[ActivitySessionRecord]
    attempts: List[AttemptRecord]


@runtime_checkable
class DatabaseRepository(Protocol):
    """Persistence boundary decoupling FastAPI routes/services from storage internals."""

    # ── Identity and Users ───────────────────────────────────────────────────
    def get_user_by_id(self, user_id: str) -> Optional[User]: ...
    def get_user_by_email(self, email: str) -> Optional[User]: ...
    def list_users(self) -> List[User]: ...
    def get_nirmaan_user_id_by_firebase_uid(self, firebase_uid: str) -> Optional[str]: ...
    def get_firebase_uid_for_child(self, child_id: str) -> Optional[str]: ...
    def get_firebase_uid_for_user(self, user_id: str) -> Optional[str]: ...
    def bind_child_firebase_uid(self, firebase_uid: str, child_id: str) -> None: ...
    def create_registered_user(self, user: User) -> User: ...
    def register_firebase_uid(self, firebase_uid: str, nirmaan_user_id: str) -> None: ...

    # ── Learner Profiles ─────────────────────────────────────────────────────
    def get_child_profile(self, child_id: str) -> Optional[ChildProfile]: ...
    def list_child_profiles(self, *, include_inactive: bool = True) -> List[ChildProfile]: ...
    def list_children_for_actor(
        self,
        actor: User,
        *,
        role_filter: Optional[str] = None,
        user_id_filter: Optional[str] = None,
        include_inactive: bool = False,
    ) -> List[ChildProfile]: ...
    def create_child_profile(
        self,
        data: ChildCreateRequest,
        actor: Optional[User] = None,
    ) -> ChildProfile: ...
    def update_child_profile(
        self,
        child_id: str,
        request: ChildUpdateRequest,
        actor: User,
    ) -> ChildProfile: ...
    def update_child_assignments(
        self,
        child_id: str,
        request: ChildAssignmentUpdateRequest,
        actor: User,
    ) -> ChildProfile: ...
    def set_child_active_status(
        self,
        child_id: str,
        is_active: bool,
        reason: Optional[Union[OperationalAuditReason, str]],
        actor: User,
    ) -> ChildProfile: ...

    # ── Goals, Activities, and Assignments ───────────────────────────────────
    def add_child_goal(
        self,
        child_id: str,
        request: ChildGoalCreateRequest,
        actor: User,
    ) -> ChildGoal: ...
    def update_child_goal(
        self,
        child_id: str,
        goal_id: str,
        request: ChildGoalUpdateRequest,
        actor: User,
    ) -> ChildGoal: ...
    def list_child_assignments(self, child_id: str) -> List[Dict[str, Any]]: ...
    def assign_child_activity(
        self,
        child_id: str,
        request: AssignmentCreateRequest,
        actor: User,
    ) -> Dict[str, Any]: ...
    def update_child_activity_assignment(
        self,
        child_id: str,
        assignment_id: str,
        request: AssignmentUpdateRequest,
        actor: User,
    ) -> Dict[str, Any]: ...
    def remove_child_activity_assignment(
        self,
        child_id: str,
        assignment_id: str,
        actor: User,
    ) -> ChildProfile: ...
    def list_activities(self, category: Optional[str] = None) -> List[Dict[str, Any]]: ...
    def get_activity_metadata(self, activity_id: str) -> Optional[Dict[str, Any]]: ...
    def get_assignable_activities(self, category: Optional[str] = None) -> List[Dict[str, Any]]: ...
    def get_content_bank(self, activity_id: str) -> Optional[Dict[str, Any]]: ...

    # ── Activity Sessions ────────────────────────────────────────────────────
    def create_activity_session(
        self,
        session: ActivitySessionRecord,
    ) -> ActivitySessionRecord: ...
    def get_activity_session(
        self,
        session_id: str,
    ) -> Optional[ActivitySessionRecord]: ...
    def get_activity_session_by_idempotency_key(
        self,
        idempotency_key: str,
    ) -> Optional[ActivitySessionRecord]: ...
    def get_child_activity_sessions(
        self,
        child_id: str,
    ) -> List[ActivitySessionRecord]: ...
    def update_activity_session_progress(
        self,
        session_id: str,
        progress: ActivitySessionProgressRequest,
    ) -> ActivitySessionRecord: ...
    def update_activity_session_status(
        self,
        session_id: str,
        new_status: ActivitySessionStatus,
        interruption_reason: Optional[str] = None,
        duration_seconds: Optional[float] = None,
        attempt_id: Optional[str] = None,
    ) -> ActivitySessionRecord: ...
    def complete_activity_session_atomic(
        self,
        *,
        session_id: str,
        complete_req: ActivitySessionCompleteRequest,
        skill: str,
        adaptive_evaluator: Any,
        vision_analyzer: Any = None,
    ) -> Dict[str, Any]: ...

    # ── Historical Records and Reporting Bundles ─────────────────────────────
    def add_attempt(self, attempt: AttemptRecord) -> None: ...
    def get_attempts_for_child(self, child_id: str) -> List[AttemptRecord]: ...
    def add_assessment(self, rubric: AssessmentRubricRecord) -> None: ...
    def list_assessments_for_child(self, child_id: str) -> List[AssessmentRubricRecord]: ...
    def save_baseline_assessment(
        self,
        sub: BaselineAssessmentSubmission,
    ) -> BaselineAssessmentRecord: ...
    def list_baselines_for_child(self, child_id: str) -> List[BaselineAssessmentRecord]: ...
    def add_recommendation(self, rec: AdaptiveRecommendation) -> None: ...
    def get_recommendation_by_id(
        self,
        recommendation_id: str,
    ) -> Optional[AdaptiveRecommendation]: ...
    def list_recommendations_for_child(
        self,
        child_id: str,
    ) -> List[AdaptiveRecommendation]: ...
    def list_recommendations(
        self,
        *,
        child_id: Optional[str] = None,
        child_ids: Optional[Sequence[str]] = None,
        status: Optional[str] = None,
    ) -> List[AdaptiveRecommendation]: ...
    def get_child_report_bundle(self, child_id: str) -> Optional[ChildReportBundle]: ...
    def get_admin_overview_bundle(self) -> AdminOverviewBundle: ...

    # ── Administration and Provisioning ──────────────────────────────────────
    def get_audit_logs(
        self,
        target_id: Optional[str] = None,
        action: Optional[str] = None,
    ) -> List[AuditLogRecord]: ...
    def upsert_provisioning_operation(
        self,
        op: ProvisioningOperationRecord,
        child_updates: Optional[Dict[str, Any]] = None,
        audit_record: Optional[AuditLogRecord] = None,
    ) -> ProvisioningOperationRecord: ...
    def get_latest_provisioning_op(
        self,
        child_id: str,
    ) -> Optional[ProvisioningOperationRecord]: ...
    def set_child_auth_suspended(
        self,
        child_id: str,
        suspended: bool,
        reason: Optional[Union[OperationalAuditReason, str]],
        actor: User,
        sync_pending_reason: Optional[str] = None,
    ) -> ChildProfile: ...
    def update_recommendation_status(
        self,
        rec_id: str,
        status: RecommendationStatus,
        reviewer_id: str,
        new_target_level: Optional[str] = None,
    ) -> Optional[AdaptiveRecommendation]: ...

