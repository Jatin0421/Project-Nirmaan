"""
JSON Repository Adapter for Project Nirmaan.

Wraps the existing thread-safe Database persistence engine without duplicating
storage, locking, or atomic-write logic. All read operations acquire the
backing store locks where needed and return deep-copied Pydantic models or
dictionaries so callers cannot mutate internal database state.
"""

import copy
from typing import Any, Dict, List, Optional, Sequence, Union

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
    UserRole,
)
from app.services.database import Database
from app.services.repository import AdminOverviewBundle, ChildReportBundle


class JsonDatabaseRepository:
    """Repository adapter backed directly by the hardened JSON Database instance."""

    def __init__(self, db_instance: Database):
        if db_instance is None:
            raise ValueError("db_instance is required for JsonDatabaseRepository.")
        self._db = db_instance

    def verify_connectivity(self) -> bool:
        """
        Verify JSON store instance is initialized and did not fail-closed on load.
        Returns False if the store or Firebase UID map failed to load, indicating
        the repository cannot safely serve requests.
        """
        if self._db is None:
            return False
        if getattr(self._db, "_store_load_failed", False):
            return False
        if getattr(self._db, "_uid_map_load_failed", False):
            return False
        return True

    @property
    def raw_database(self) -> Database:
        """Expose wrapped Database only for adapter diagnostics/factory wiring."""
        return self._db

    @staticmethod
    def _copy_model(model: Optional[Any]) -> Optional[Any]:
        return model.model_copy(deep=True) if model is not None else None

    @staticmethod
    def _filter_children_by_actor(
        children: Sequence[ChildProfile],
        actor: User,
        *,
        role_filter: Optional[str] = None,
        user_id_filter: Optional[str] = None,
    ) -> List[ChildProfile]:
        if actor.role == UserRole.CHILD:
            return [c for c in children if c.child_id == actor.user_id]
        if actor.role == UserRole.PARENT:
            return [c for c in children if c.parent_id == actor.user_id]
        if actor.role == UserRole.TEACHER:
            return [c for c in children if c.teacher_id == actor.user_id]
        if actor.role == UserRole.THERAPIST:
            return [c for c in children if c.therapist_id == actor.user_id]
        if actor.role == UserRole.ADMIN:
            if role_filter == "teacher" and user_id_filter:
                return [c for c in children if c.teacher_id == user_id_filter]
            if role_filter == "therapist" and user_id_filter:
                return [c for c in children if c.therapist_id == user_id_filter]
            if role_filter == "parent" and user_id_filter:
                return [c for c in children if c.parent_id == user_id_filter]
            return list(children)
        return []

    # ── Identity and Users ───────────────────────────────────────────────────
    def get_user_by_id(self, user_id: str) -> Optional[User]:
        with self._db._get_store_lock():
            user = self._db.users.get(user_id) or self._db.registered_users.get(user_id)
            return self._copy_model(user)

    def get_user_by_email(self, email: str) -> Optional[User]:
        target = (email or "").strip().casefold()
        if not target:
            return None
        with self._db._get_store_lock():
            for user in list(self._db.users.values()) + list(self._db.registered_users.values()):
                if (user.email or "").strip().casefold() == target:
                    return user.model_copy(deep=True)
            return None

    def list_users(self) -> List[User]:
        with self._db._get_store_lock():
            return [u.model_copy(deep=True) for u in self._db.users.values()]

    def get_nirmaan_user_id_by_firebase_uid(self, firebase_uid: str) -> Optional[str]:
        if not firebase_uid or not hasattr(self._db, "firebase_uid_map"):
            return None
        with self._db._get_uid_map_lock():
            mapped = self._db.firebase_uid_map.get(firebase_uid)
            return mapped if isinstance(mapped, str) else None

    def get_firebase_uid_for_child(self, child_id: str) -> Optional[str]:
        return self._db.get_firebase_uid_for_child(child_id)

    def get_firebase_uid_for_user(self, user_id: str) -> Optional[str]:
        if not user_id:
            return None
        return self._db.get_firebase_uid_for_child(user_id)

    def bind_child_firebase_uid(self, firebase_uid: str, child_id: str) -> None:
        self._db.bind_child_firebase_uid(firebase_uid, child_id)

    def create_registered_user(self, user: User) -> User:
        created = self._db.create_registered_user(user.model_copy(deep=True))
        return created.model_copy(deep=True)

    def register_firebase_uid(self, firebase_uid: str, nirmaan_user_id: str) -> None:
        self._db.register_firebase_uid(firebase_uid, nirmaan_user_id)

    # ── Learner Profiles ─────────────────────────────────────────────────────
    def get_child_profile(self, child_id: str) -> Optional[ChildProfile]:
        with self._db._get_store_lock():
            return self._copy_model(self._db.child_profiles.get(child_id))

    def list_child_profiles(self, *, include_inactive: bool = True) -> List[ChildProfile]:
        with self._db._get_store_lock():
            children = self._db.child_profiles.values()
            if not include_inactive:
                return [c.model_copy(deep=True) for c in children if c.is_active]
            return [c.model_copy(deep=True) for c in children]

    def list_children_for_actor(
        self,
        actor: User,
        *,
        role_filter: Optional[str] = None,
        user_id_filter: Optional[str] = None,
        include_inactive: bool = False,
    ) -> List[ChildProfile]:
        allow_inactive = actor.role == UserRole.ADMIN and include_inactive
        with self._db._get_store_lock():
            pool = [
                c.model_copy(deep=True)
                for c in self._db.child_profiles.values()
                if allow_inactive or c.is_active
            ]
        return self._filter_children_by_actor(
            pool,
            actor,
            role_filter=role_filter,
            user_id_filter=user_id_filter,
        )

    def create_child_profile(
        self,
        data: ChildCreateRequest,
        actor: Optional[User] = None,
    ) -> ChildProfile:
        return self._db.create_child_profile(data, actor=actor).model_copy(deep=True)

    def update_child_profile(
        self,
        child_id: str,
        request: ChildUpdateRequest,
        actor: User,
    ) -> ChildProfile:
        return self._db.update_child_profile(child_id, request, actor).model_copy(deep=True)

    def update_child_assignments(
        self,
        child_id: str,
        request: ChildAssignmentUpdateRequest,
        actor: User,
    ) -> ChildProfile:
        return self._db.update_child_assignments(child_id, request, actor).model_copy(deep=True)

    def set_child_active_status(
        self,
        child_id: str,
        is_active: bool,
        reason: Optional[Union[OperationalAuditReason, str]],
        actor: User,
    ) -> ChildProfile:
        return self._db.set_child_active_status(
            child_id,
            is_active=is_active,
            reason=reason,
            actor=actor,
        ).model_copy(deep=True)

    # ── Goals, Activities, and Assignments ───────────────────────────────────
    def add_child_goal(
        self,
        child_id: str,
        request: ChildGoalCreateRequest,
        actor: User,
    ) -> ChildGoal:
        return self._db.add_child_goal(child_id, request, actor).model_copy(deep=True)

    def update_child_goal(
        self,
        child_id: str,
        goal_id: str,
        request: ChildGoalUpdateRequest,
        actor: User,
    ) -> ChildGoal:
        return self._db.update_child_goal(child_id, goal_id, request, actor).model_copy(deep=True)

    def list_child_assignments(self, child_id: str) -> List[Dict[str, Any]]:
        with self._db._get_store_lock():
            child = self._db.child_profiles.get(child_id)
            if not child:
                return []
            return [
                copy.deepcopy(self._db._ensure_assignment_dict(asgn))
                for asgn in child.active_assignments
            ]

    def assign_child_activity(
        self,
        child_id: str,
        request: AssignmentCreateRequest,
        actor: User,
    ) -> Dict[str, Any]:
        return copy.deepcopy(self._db.assign_child_activity(child_id, request, actor))

    def update_child_activity_assignment(
        self,
        child_id: str,
        assignment_id: str,
        request: AssignmentUpdateRequest,
        actor: User,
    ) -> Dict[str, Any]:
        return copy.deepcopy(
            self._db.update_child_activity_assignment(child_id, assignment_id, request, actor)
        )

    def remove_child_activity_assignment(
        self,
        child_id: str,
        assignment_id: str,
        actor: User,
    ) -> ChildProfile:
        return self._db.remove_child_activity_assignment(
            child_id, assignment_id, actor
        ).model_copy(deep=True)

    def list_activities(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._db._get_store_lock():
            items = list(self._db.activities.values())
            if category:
                items = [a for a in items if a.get("category") == category]
            return copy.deepcopy(items)

    def get_activity_metadata(self, activity_id: str) -> Optional[Dict[str, Any]]:
        with self._db._get_store_lock():
            meta = self._db.activities.get(activity_id)
            return copy.deepcopy(meta) if meta is not None else None

    def get_assignable_activities(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._db._get_store_lock():
            return copy.deepcopy(self._db.get_assignable_activities(category=category))

    def get_content_bank(self, activity_id: str) -> Optional[Dict[str, Any]]:
        with self._db._get_store_lock():
            bank = self._db.content_banks.get(activity_id)
            return copy.deepcopy(bank) if bank is not None else None

    # ── Activity Sessions ────────────────────────────────────────────────────
    def create_activity_session(
        self,
        session: ActivitySessionRecord,
    ) -> ActivitySessionRecord:
        return self._db.create_activity_session(session.model_copy(deep=True)).model_copy(deep=True)

    def get_activity_session(
        self,
        session_id: str,
    ) -> Optional[ActivitySessionRecord]:
        return self._copy_model(self._db.get_activity_session(session_id))

    def get_activity_session_by_idempotency_key(
        self,
        idempotency_key: str,
    ) -> Optional[ActivitySessionRecord]:
        clean_key = (idempotency_key or "").strip()
        if not clean_key:
            return None
        with self._db._get_store_lock():
            for existing in self._db.activity_sessions.values():
                if existing.idempotency_key == clean_key:
                    return existing.model_copy(deep=True)
            return None

    def get_child_activity_sessions(
        self,
        child_id: str,
    ) -> List[ActivitySessionRecord]:
        return [
            s.model_copy(deep=True)
            for s in self._db.get_child_activity_sessions(child_id)
        ]

    def update_activity_session_progress(
        self,
        session_id: str,
        progress: ActivitySessionProgressRequest,
    ) -> ActivitySessionRecord:
        return self._db.update_activity_session_progress(session_id, progress).model_copy(deep=True)

    def update_activity_session_status(
        self,
        session_id: str,
        new_status: ActivitySessionStatus,
        interruption_reason: Optional[str] = None,
        duration_seconds: Optional[float] = None,
        attempt_id: Optional[str] = None,
    ) -> ActivitySessionRecord:
        return self._db.update_activity_session_status(
            session_id=session_id,
            new_status=new_status,
            interruption_reason=interruption_reason,
            duration_seconds=duration_seconds,
            attempt_id=attempt_id,
        ).model_copy(deep=True)

    def complete_activity_session_atomic(
        self,
        *,
        session_id: str,
        complete_req: ActivitySessionCompleteRequest,
        skill: str,
        adaptive_evaluator: Any,
        vision_analyzer: Any = None,
    ) -> Dict[str, Any]:
        result = self._db.complete_activity_session_atomic(
            session_id=session_id,
            complete_req=complete_req,
            skill=skill,
            adaptive_evaluator=adaptive_evaluator,
            vision_analyzer=vision_analyzer,
        )
        return {
            "already_completed": bool(result["already_completed"]),
            "session": result["session"].model_copy(deep=True),
            "attempt": self._copy_model(result.get("attempt")),
            "recommendation": self._copy_model(result.get("recommendation")),
        }

    # ── Historical Records and Reporting Bundles ─────────────────────────────
    def add_attempt(self, attempt: AttemptRecord) -> None:
        self._db.add_attempt(attempt.model_copy(deep=True))

    def get_attempts_for_child(self, child_id: str) -> List[AttemptRecord]:
        with self._db._get_store_lock():
            return [a.model_copy(deep=True) for a in self._db.attempts if a.child_id == child_id]

    def add_assessment(self, rubric: AssessmentRubricRecord) -> None:
        self._db.add_assessment(rubric.model_copy(deep=True))

    def list_assessments_for_child(self, child_id: str) -> List[AssessmentRubricRecord]:
        with self._db._get_store_lock():
            return [s.model_copy(deep=True) for s in self._db.assessments if s.child_id == child_id]

    def save_baseline_assessment(
        self,
        sub: BaselineAssessmentSubmission,
    ) -> BaselineAssessmentRecord:
        return self._db.save_baseline_assessment(sub).model_copy(deep=True)

    def list_baselines_for_child(self, child_id: str) -> List[BaselineAssessmentRecord]:
        with self._db._get_store_lock():
            return [
                b.model_copy(deep=True)
                for b in self._db.baseline_assessments
                if b.child_id == child_id
            ]

    def add_recommendation(self, rec: AdaptiveRecommendation) -> None:
        self._db.add_recommendation(rec.model_copy(deep=True))

    def get_recommendation_by_id(
        self,
        recommendation_id: str,
    ) -> Optional[AdaptiveRecommendation]:
        with self._db._get_store_lock():
            match = next(
                (r for r in self._db.recommendations if r.recommendation_id == recommendation_id),
                None,
            )
            return self._copy_model(match)

    def list_recommendations_for_child(
        self,
        child_id: str,
    ) -> List[AdaptiveRecommendation]:
        return self.list_recommendations(child_id=child_id)

    def list_recommendations(
        self,
        *,
        child_id: Optional[str] = None,
        child_ids: Optional[Sequence[str]] = None,
        status: Optional[str] = None,
    ) -> List[AdaptiveRecommendation]:
        allowed_ids = set(child_ids) if child_ids is not None else None
        with self._db._get_store_lock():
            recs = list(self._db.recommendations)
            if child_id is not None:
                recs = [r for r in recs if r.child_id == child_id]
            elif allowed_ids is not None:
                recs = [r for r in recs if r.child_id in allowed_ids]
            if status:
                recs = [r for r in recs if r.status.value == status]
            return [r.model_copy(deep=True) for r in recs]

    def get_child_report_bundle(self, child_id: str) -> Optional[ChildReportBundle]:
        with self._db._get_store_lock():
            child_obj = self._db.child_profiles.get(child_id)
            if not child_obj:
                return None
            return ChildReportBundle(
                child=child_obj.model_copy(deep=True),
                sessions=[
                    s.model_copy(deep=True)
                    for s in self._db.activity_sessions.values()
                    if s.child_id == child_id
                ],
                attempts=[
                    a.model_copy(deep=True)
                    for a in self._db.attempts
                    if a.child_id == child_id
                ],
                assessments=[
                    s.model_copy(deep=True)
                    for s in self._db.assessments
                    if s.child_id == child_id
                ],
                recommendations=[
                    r.model_copy(deep=True)
                    for r in self._db.recommendations
                    if r.child_id == child_id
                ],
                baselines=[
                    b.model_copy(deep=True)
                    for b in self._db.baseline_assessments
                    if b.child_id == child_id
                ],
            )

    def get_admin_overview_bundle(self) -> AdminOverviewBundle:
        with self._db._get_store_lock():
            return AdminOverviewBundle(
                children={
                    cid: c.model_copy(deep=True)
                    for cid, c in self._db.child_profiles.items()
                },
                sessions=[
                    s.model_copy(deep=True)
                    for s in self._db.activity_sessions.values()
                ],
                attempts=[a.model_copy(deep=True) for a in self._db.attempts],
            )

    # ── Administration and Provisioning ──────────────────────────────────────
    def get_audit_logs(
        self,
        target_id: Optional[str] = None,
        action: Optional[str] = None,
    ) -> List[AuditLogRecord]:
        with self._db._get_store_lock():
            return [
                al.model_copy(deep=True)
                for al in self._db.get_audit_logs(target_id=target_id, action=action)
            ]

    def upsert_provisioning_operation(
        self,
        op: ProvisioningOperationRecord,
        child_updates: Optional[Dict[str, Any]] = None,
        audit_record: Optional[AuditLogRecord] = None,
    ) -> ProvisioningOperationRecord:
        saved = self._db.upsert_provisioning_operation(
            op.model_copy(deep=True),
            child_updates=copy.deepcopy(child_updates) if child_updates is not None else None,
            audit_record=self._copy_model(audit_record),
        )
        return saved.model_copy(deep=True)

    def get_latest_provisioning_op(
        self,
        child_id: str,
    ) -> Optional[ProvisioningOperationRecord]:
        return self._copy_model(self._db.get_latest_provisioning_op(child_id))

    def set_child_auth_suspended(
        self,
        child_id: str,
        suspended: bool,
        reason: Optional[Union[OperationalAuditReason, str]],
        actor: User,
        sync_pending_reason: Optional[str] = None,
    ) -> ChildProfile:
        return self._db.set_child_auth_suspended(
            child_id,
            suspended=suspended,
            reason=reason,
            actor=actor,
            sync_pending_reason=sync_pending_reason,
        ).model_copy(deep=True)

    def update_recommendation_status(
        self,
        rec_id: str,
        status: RecommendationStatus,
        reviewer_id: str,
        new_target_level: Optional[str] = None,
    ) -> Optional[AdaptiveRecommendation]:
        return self._copy_model(
            self._db.update_recommendation_status(
                rec_id=rec_id,
                status=status,
                reviewer_id=reviewer_id,
                new_target_level=new_target_level,
            )
        )

