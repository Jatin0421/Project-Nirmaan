"""
PostgreSQL Repository Adapter for Project Nirmaan (Phase 5, Step 2B-3B).

Implements `DatabaseRepository` using SQLAlchemy 2.0 Core + `psycopg3` against
the Step 2A.2 / 2B-2 16-table schema without runtime DDL execution or ORM
lazy-loading. Preserves every JSON repository behavioral contract, error code,
nullable handling, UTC timestamp semantics, and atomic transaction boundary.
"""

from __future__ import annotations

import copy
from datetime import date as _date, datetime, timezone
import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
import uuid

from sqlalchemy import and_, func, insert, null as sql_null, or_, select, text, update, delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from app.models.schemas import (
    ActivityCategory,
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
from app.services.catalog import (
    PHASE3_ASSIGNABLE_ACTIVITY_IDS,
    get_catalog_content_bank,
)
from app.services.postgres_config import (
    PostgresConfig,
    create_postgres_engine,
    dispose_postgres_engine,
    resolve_postgres_config,
    sanitize_postgres_url,
    verify_postgres_connectivity,
)
from app.services.postgres_schema import (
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
from app.services.repository import AdminOverviewBundle, ChildReportBundle

logger = logging.getLogger("nirmaan.postgres.repo")

_ALLOWED_PROVISIONING_CHILD_UPDATE_COLUMNS = frozenset({
    "auth_provisioning_state",
    "learner_login_email",
    "guardian_notification_email",
    "auth_suspended",
    "auth_suspended_at",
    "auth_suspended_by",
    "auth_sync_pending_reason",
    "updated_by",
    "updated_at",
})


class PostgresDatabaseRepository:
    """SQLAlchemy 2.0 Core implementation of `DatabaseRepository` backed by PostgreSQL."""

    def __init__(
        self,
        *,
        config: Optional[PostgresConfig] = None,
        engine: Optional[Engine] = None,
        own_engine: bool = True,
    ):
        if engine is not None:
            self._engine = engine
            self._config = config
            self._own_engine = own_engine
        else:
            resolved = config if config is not None else resolve_postgres_config()
            self._config = resolved
            self._engine = create_postgres_engine(resolved)
            self._own_engine = True

    def __repr__(self) -> str:
        safe_dsn = (
            sanitize_postgres_url(self._config.sqlalchemy_url)
            if self._config is not None
            else "<injected-engine>"
        )
        return f"PostgresDatabaseRepository(target={safe_dsn!r})"

    @property
    def engine(self) -> Engine:
        """Expose underlying SQLAlchemy Core engine without leaking credentials."""
        return self._engine

    def dispose(self) -> None:
        """Dispose owned SQLAlchemy engine/connection pool cleanly."""
        if self._own_engine and self._engine is not None:
            dispose_postgres_engine(self._engine)

    def verify_connectivity(self) -> bool:
        """Verify lightweight PostgreSQL connectivity (`SELECT 1`)."""
        return verify_postgres_connectivity(self._engine)

    # ── Scalar, Date & Timestamp Normalization Helpers ───────────────────────

    @staticmethod
    def _now_ts() -> float:
        return datetime.now(timezone.utc).timestamp()

    @staticmethod
    def _ts_to_dt(ts: Optional[float]) -> Optional[datetime]:
        if ts is None:
            return None
        return datetime.fromtimestamp(float(ts), tz=timezone.utc)

    @staticmethod
    def _dt_to_ts(dt: Optional[datetime]) -> Optional[float]:
        if dt is None:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()

    @staticmethod
    def _parse_date(date_str: Optional[str], *, field_name: str = "date") -> Optional[_date]:
        if date_str is None:
            return None
        clean = str(date_str).strip()
        if not clean:
            return None
        try:
            return _date.fromisoformat(clean)
        except ValueError as exc:
            raise ValueError(f"Invalid ISO {field_name} '{date_str}'; expected YYYY-MM-DD.") from exc

    @staticmethod
    def _fmt_date(d: Optional[_date]) -> Optional[str]:
        return d.isoformat() if d is not None else None

    @staticmethod
    def _normalize_name(name: str) -> str:
        return " ".join(name.casefold().split())

    @staticmethod
    def _calculate_age_from_dob(dob_str: str) -> int:
        today = _date.today()
        dob = _date.fromisoformat(dob_str)
        age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
        return max(age, 0)

    @staticmethod
    def _normalize_audit_reason(
        reason: Optional[Union[OperationalAuditReason, str]],
        default: OperationalAuditReason,
    ) -> OperationalAuditReason:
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

    @staticmethod
    def _parse_optional_audit_reason(raw: Optional[str]) -> Optional[OperationalAuditReason]:
        if not raw:
            return None
        try:
            return OperationalAuditReason(raw)
        except ValueError:
            return None

    @staticmethod
    def _advisory_lock_key(tag: str) -> Tuple[int, int]:
        """Deterministic 2x int32 advisory lock key using stdlib SHA-256 (zero PG extensions needed)."""
        import hashlib
        digest = hashlib.sha256(tag.encode("utf-8")).digest()
        k1 = int.from_bytes(digest[:4], "big", signed=True)
        k2 = int.from_bytes(digest[4:8], "big", signed=True)
        return k1, k2

    def _acquire_advisory_xact_lock(self, conn: Connection, tag: str) -> None:
        k1, k2 = self._advisory_lock_key(tag)
        conn.execute(
            text("SELECT pg_advisory_xact_lock(:k1, :k2)"),
            {"k1": k1, "k2": k2},
        )

    # ── Row-to-Model Hydration Helpers ───────────────────────────────────────

    @classmethod
    def _row_to_user(cls, row: Any, *, fallback_email: Optional[str] = None) -> User:
        # Unprovisioned child rows intentionally store NULL in PostgreSQL users.email
        # so duplicate child names never violate uq_users_email_lower.
        resolved_email = row.email if row.email is not None else (fallback_email or "")
        return User(
            user_id=row.user_id,
            full_name=row.full_name,
            email=resolved_email,
            role=UserRole(row.role),
            created_at=cls._dt_to_ts(row.created_at) or 0.0,
        )

    @staticmethod
    def _row_to_activity_dict(row: Any) -> Dict[str, Any]:
        return {
            "activity_id": row.activity_id,
            "title": row.title,
            "category": ActivityCategory(row.category),
            "description": row.description or "",
            "levels": copy.deepcopy(list(row.levels or [])),
            "sub_levels": copy.deepcopy(list(row.sub_levels or [])),
            "theme": row.theme,
            "supported_disabilities": copy.deepcopy(list(row.supported_disabilities or [])),
        }

    @classmethod
    def _assignment_row_to_dict(cls, row: Any) -> Dict[str, Any]:
        return {
            "assignment_id": row.assignment_id,
            "activity_id": row.activity_id,
            "level": row.level,
            "sub_level": row.sub_level,
            "goal_id": row.goal_id,
            "due_date": cls._fmt_date(getattr(row, "due_date", None)),
            "assigned_by": row.assigned_by,
            "assigned_by_role": row.assigned_by_role,
            "status": row.status,
            "source": row.source,
            "source_recommendation_id": row.source_recommendation_id,
            "created_at": cls._dt_to_ts(row.created_at),
            "updated_at": cls._dt_to_ts(row.updated_at),
        }

    @classmethod
    def _history_row_to_dict(cls, row: Any) -> Dict[str, Any]:
        return {
            "history_id": row.history_id,
            "assignment_id": row.assignment_id,
            "child_id": row.child_id,
            "activity_id": row.activity_id,
            "event_type": row.event_type,
            "previous_level": row.previous_level,
            "previous_sub_level": row.previous_sub_level,
            "previous_status": row.previous_status,
            "new_level": row.new_level,
            "new_sub_level": row.new_sub_level,
            "new_status": row.new_status,
            "source_recommendation_id": row.source_recommendation_id,
            "actor_user_id": row.actor_user_id,
            "actor_role": row.actor_role,
            "timestamp": cls._dt_to_ts(row.timestamp),
        }

    def _hydrate_children(self, conn: Connection, child_rows: Sequence[Any]) -> List[ChildProfile]:
        if not child_rows:
            return []

        child_ids = [r.child_id for r in child_rows]

        contexts_by_child: Dict[str, List[DisabilityCategory]] = {cid: [] for cid in child_ids}
        for row in conn.execute(
            select(child_support_contexts_table.c.child_id, child_support_contexts_table.c.category)
            .where(child_support_contexts_table.c.child_id.in_(child_ids))
            .order_by(child_support_contexts_table.c.category.asc())
        ):
            contexts_by_child[row.child_id].append(DisabilityCategory(row.category))

        goals_by_child: Dict[str, List[ChildGoal]] = {cid: [] for cid in child_ids}
        for row in conn.execute(
            select(child_goals_table)
            .where(child_goals_table.c.child_id.in_(child_ids))
            .order_by(child_goals_table.c.target_date.asc(), child_goals_table.c.goal_id.asc())
        ):
            goals_by_child[row.child_id].append(
                ChildGoal(
                    goal_id=row.goal_id,
                    title=row.title,
                    category=ActivityCategory(row.category),
                    target_date=self._fmt_date(row.target_date) or "",
                    status=row.status,
                )
            )

        assignments_by_child: Dict[str, List[Dict[str, Any]]] = {cid: [] for cid in child_ids}
        for row in conn.execute(
            select(child_assignments_table)
            .where(
                and_(
                    child_assignments_table.c.child_id.in_(child_ids),
                    child_assignments_table.c.status != "REMOVED",
                )
            )
            .order_by(
                child_assignments_table.c.created_at.asc(),
                child_assignments_table.c.assignment_id.asc(),
            )
        ):
            assignments_by_child[row.child_id].append(self._assignment_row_to_dict(row))

        history_by_child: Dict[str, List[Dict[str, Any]]] = {cid: [] for cid in child_ids}
        for row in conn.execute(
            select(assignment_history_table)
            .where(assignment_history_table.c.child_id.in_(child_ids))
            .order_by(
                assignment_history_table.c.timestamp.asc(),
                assignment_history_table.c.history_id.asc(),
            )
        ):
            history_by_child[row.child_id].append(self._history_row_to_dict(row))

        profiles: List[ChildProfile] = []
        for row in child_rows:
            cid = row.child_id
            profiles.append(
                ChildProfile(
                    child_id=cid,
                    name=row.name,
                    age=int(row.age),
                    dob=self._fmt_date(row.dob),
                    support_context=contexts_by_child[cid],
                    strengths=copy.deepcopy(list(row.strengths or [])),
                    difficulties=copy.deepcopy(list(row.difficulties or [])),
                    teacher_id=row.teacher_id,
                    therapist_id=row.therapist_id,
                    parent_id=row.parent_id,
                    goals=goals_by_child[cid],
                    active_assignments=assignments_by_child[cid],
                    is_active=bool(row.is_active),
                    guardian_contact=row.guardian_contact,
                    initial_observations=row.initial_observations,
                    baseline_status=row.baseline_status,
                    created_by=row.created_by,
                    created_at=self._dt_to_ts(row.created_at),
                    updated_by=row.updated_by,
                    updated_at=self._dt_to_ts(row.updated_at),
                    deactivated_by=row.deactivated_by,
                    deactivated_at=self._dt_to_ts(row.deactivated_at),
                    interests=copy.deepcopy(list(row.interests or [])),
                    auth_provisioning_state=ChildProvisioningState(row.auth_provisioning_state),
                    learner_login_email=row.learner_login_email,
                    guardian_notification_email=row.guardian_notification_email,
                    auth_suspended=bool(row.auth_suspended),
                    auth_suspended_at=self._dt_to_ts(row.auth_suspended_at),
                    auth_suspended_by=row.auth_suspended_by,
                    auth_sync_pending_reason=row.auth_sync_pending_reason,
                    assignment_history=history_by_child[cid],
                )
            )
        return profiles

    def _hydrate_sessions(
        self,
        conn: Connection,
        session_rows: Sequence[Any],
    ) -> List[ActivitySessionRecord]:
        if not session_rows:
            return []

        session_ids = [r.session_id for r in session_rows]

        attempt_by_session: Dict[str, str] = {}
        for row in conn.execute(
            select(attempts_table.c.session_id, attempts_table.c.attempt_id).where(
                attempts_table.c.session_id.in_(session_ids)
            )
        ):
            if row.session_id is not None:
                attempt_by_session[row.session_id] = row.attempt_id

        events_by_session: Dict[str, List[str]] = {sid: [] for sid in session_ids}
        for row in conn.execute(
            select(
                session_processed_events_table.c.session_id,
                session_processed_events_table.c.event_id,
            )
            .where(session_processed_events_table.c.session_id.in_(session_ids))
            .order_by(
                session_processed_events_table.c.processed_at.asc(),
                session_processed_events_table.c.event_id.asc(),
            )
        ):
            events_by_session[row.session_id].append(row.event_id)

        records: List[ActivitySessionRecord] = []
        for row in session_rows:
            sid = row.session_id
            records.append(
                ActivitySessionRecord(
                    session_id=sid,
                    child_id=row.child_id,
                    assignment_id=row.assignment_id,
                    activity_id=row.activity_id,
                    level=row.level,
                    sub_level=row.sub_level,
                    status=ActivitySessionStatus(row.status),
                    started_at=self._dt_to_ts(row.started_at) or 0.0,
                    last_activity_at=self._dt_to_ts(row.last_activity_at) or 0.0,
                    last_heartbeat_at=self._dt_to_ts(row.last_heartbeat_at),
                    completed_at=self._dt_to_ts(row.completed_at),
                    duration_seconds=float(row.duration_seconds),
                    elapsed_seconds=float(row.elapsed_seconds),
                    steps_total=int(row.steps_total),
                    steps_completed=int(row.steps_completed),
                    completion_percentage=float(row.completion_percentage),
                    items_attempted=int(row.items_attempted),
                    items_correct=int(row.items_correct),
                    items_incorrect=int(row.items_incorrect),
                    retry_count=int(row.retry_count),
                    score=row.score,
                    max_score=row.max_score,
                    accuracy=row.accuracy,
                    error_patterns=copy.deepcopy(list(row.error_patterns or [])),
                    interruption_reason=row.interruption_reason,
                    attempt_id=attempt_by_session.get(sid),
                    recommendation_id=row.recommendation_id,
                    activity_metrics=copy.deepcopy(dict(row.activity_metrics or {})),
                    created_at=self._dt_to_ts(row.created_at) or 0.0,
                    updated_at=self._dt_to_ts(row.updated_at) or 0.0,
                    idempotency_key=row.idempotency_key,
                    processed_event_ids=events_by_session[sid],
                )
            )
        return records

    @classmethod
    def _row_to_attempt(cls, row: Any) -> AttemptRecord:
        return AttemptRecord(
            attempt_id=row.attempt_id,
            child_id=row.child_id,
            activity_id=row.activity_id,
            skill=row.skill,
            level=row.level,
            sub_level=row.sub_level,
            accuracy=float(row.accuracy),
            time_spent_seconds=float(row.time_spent_seconds),
            attempts_count=int(row.attempts_count),
            error_patterns=copy.deepcopy(list(row.error_patterns or [])),
            path_points=copy.deepcopy(row.path_points) if row.path_points is not None else None,
            notes=row.notes,
            path_accuracy=row.path_accuracy,
            deviation_score=row.deviation_score,
            timestamp=cls._dt_to_ts(row.timestamp) or 0.0,
            session_id=row.session_id,
            assignment_id=row.assignment_id,
        )

    @classmethod
    def _row_to_assessment(cls, row: Any) -> AssessmentRubricRecord:
        return AssessmentRubricRecord(
            assessment_id=row.assessment_id,
            child_id=row.child_id,
            evaluator_id=row.evaluator_id,
            evaluator_role=UserRole(row.evaluator_role),
            attempt_id=row.attempt_id,
            skill=row.skill,
            letter_formation_score=row.letter_formation_score,
            spacing_alignment_score=row.spacing_alignment_score,
            readability_clarity_score=row.readability_clarity_score,
            engagement_focus_score=row.engagement_focus_score,
            behavioral_observations=row.behavioral_observations or "",
            intervention_notes=row.intervention_notes or "",
            timestamp=cls._dt_to_ts(row.timestamp) or 0.0,
        )

    @classmethod
    def _row_to_baseline(cls, row: Any) -> BaselineAssessmentRecord:
        return BaselineAssessmentRecord(
            status=row.status,
            assessment_id=row.assessment_id,
            child_id=row.child_id,
            evaluator_id=row.evaluator_id,
            evaluator_role=UserRole(row.evaluator_role),
            math_score=int(row.math_score),
            literacy_score=int(row.literacy_score),
            motor_score=int(row.motor_score),
            visual_motor_score=int(row.visual_motor_score),
            strengths=copy.deepcopy(list(row.strengths or [])),
            difficulties=copy.deepcopy(list(row.difficulties or [])),
            recommendation_ids=copy.deepcopy(list(row.recommendation_ids or [])),
            observations=row.observations or "",
            timestamp=cls._dt_to_ts(row.timestamp) or 0.0,
        )

    @classmethod
    def _row_to_recommendation(cls, row: Any) -> AdaptiveRecommendation:
        return AdaptiveRecommendation(
            recommendation_id=row.recommendation_id,
            child_id=row.child_id,
            activity_id=row.activity_id,
            skill=row.skill,
            current_level=row.current_level,
            current_sub_level=row.current_sub_level,
            recommended_action=RecommendationAction(row.recommended_action),
            target_level=row.target_level,
            target_sub_level=row.target_sub_level,
            reason=row.reason,
            metrics_summary=copy.deepcopy(dict(row.metrics_summary or {})),
            status=RecommendationStatus(row.status),
            reviewed_by=row.reviewed_by,
            created_at=cls._dt_to_ts(row.created_at) or 0.0,
            reviewed_at=cls._dt_to_ts(row.reviewed_at),
        )

    @classmethod
    def _row_to_audit(cls, row: Any) -> AuditLogRecord:
        return AuditLogRecord(
            audit_id=row.audit_id,
            timestamp=cls._dt_to_ts(row.timestamp) or 0.0,
            actor_user_id=row.actor_user_id,
            actor_role=row.actor_role,
            action=row.action,
            target_type=row.target_type,
            target_id=row.target_id,
            changed_fields=copy.deepcopy(list(row.changed_fields or [])),
            assignment_changes=copy.deepcopy(row.assignment_changes) if row.assignment_changes is not None else None,
            reason=cls._parse_optional_audit_reason(row.reason),
        )

    @classmethod
    def _row_to_provisioning_op(cls, row: Any) -> ProvisioningOperationRecord:
        return ProvisioningOperationRecord(
            operation_id=row.operation_id,
            child_id=row.child_id,
            learner_login_email=row.learner_login_email,
            firebase_uid=row.firebase_uid,
            state=ChildProvisioningState(row.state),
            last_completed_step=row.last_completed_step,
            idempotency_key=row.idempotency_key,
            actor_user_id=row.actor_user_id,
            attempt_count=int(row.attempt_count),
            last_error_code=row.last_error_code,
            sync_pending_reason=row.sync_pending_reason,
            created_at=cls._dt_to_ts(row.created_at) or 0.0,
            updated_at=cls._dt_to_ts(row.updated_at) or 0.0,
        )

    # ── Shared In-Transaction Domain Helpers ─────────────────────────────────

    @staticmethod
    def _require_active_learner_row(child_row: Any, action_label: str) -> None:
        if not child_row.is_active:
            raise ValueError(
                f"INACTIVE_LEARNER:Learner '{child_row.child_id}' is deactivated. "
                f"An administrator must reactivate this learner before {action_label}."
            )

    def _validate_role_for_field(
        self,
        conn: Connection,
        field_name: str,
        user_id: str,
        expected_role: UserRole,
    ) -> None:
        row = conn.execute(
            select(users_table.c.user_id, users_table.c.role).where(users_table.c.user_id == user_id)
        ).first()
        if row is None:
            raise ValueError(f"User '{user_id}' assigned to '{field_name}' was not found.")
        if row.role != expected_role.value:
            raise ValueError(
                f"User '{user_id}' assigned to '{field_name}' has role '{row.role}' "
                f"but expected '{expected_role.value}'."
            )

    def _validate_assignable_activity(
        self,
        conn: Connection,
        activity_id: str,
        level: str,
        sub_level: Optional[str],
    ) -> None:
        if activity_id not in PHASE3_ASSIGNABLE_ACTIVITY_IDS:
            allowed = ", ".join(sorted(PHASE3_ASSIGNABLE_ACTIVITY_IDS))
            raise ValueError(
                f"Activity '{activity_id}' is not enabled for Phase 3 assignment. "
                f"Permitted games: {allowed}."
            )
        row = conn.execute(
            select(activities_table).where(activities_table.c.activity_id == activity_id)
        ).first()
        if row is None or not row.is_assignable:
            allowed = ", ".join(sorted(PHASE3_ASSIGNABLE_ACTIVITY_IDS))
            raise ValueError(
                f"Activity '{activity_id}' is not enabled for Phase 3 assignment. "
                f"Permitted games: {allowed}."
            )
        levels = list(row.levels or [])
        sub_levels = list(row.sub_levels or [])
        if level not in levels:
            raise ValueError(
                f"Invalid level '{level}' for '{activity_id}'. Allowed: {levels}."
            )
        if sub_level is not None and sub_level not in sub_levels:
            raise ValueError(
                f"Invalid sub_level '{sub_level}' for '{activity_id}'. Allowed: {sub_levels}."
            )

    def _insert_audit_log(self, conn: Connection, audit: AuditLogRecord) -> None:
        conn.execute(
            insert(audit_logs_table).values(
                audit_id=audit.audit_id,
                timestamp=self._ts_to_dt(audit.timestamp) or datetime.now(timezone.utc),
                actor_user_id=audit.actor_user_id,
                actor_role=audit.actor_role,
                action=audit.action,
                target_type=audit.target_type,
                target_id=audit.target_id,
                changed_fields=list(audit.changed_fields or []),
                assignment_changes=(
                    copy.deepcopy(audit.assignment_changes)
                    if audit.assignment_changes is not None
                    else sql_null()
                ),
                reason=audit.reason.value if isinstance(audit.reason, OperationalAuditReason) else audit.reason,
            )
        )

    def _upsert_pending_recommendation(
        self,
        conn: Connection,
        rec: AdaptiveRecommendation,
    ) -> AdaptiveRecommendation:
        """
        Update an existing PENDING_REVIEW recommendation for (child_id, skill) in place,
        or insert a new row. Never deletes referenced recommendation rows.
        """
        existing = conn.execute(
            select(adaptive_recommendations_table.c.recommendation_id)
            .where(
                and_(
                    adaptive_recommendations_table.c.child_id == rec.child_id,
                    adaptive_recommendations_table.c.skill == rec.skill,
                    adaptive_recommendations_table.c.status == RecommendationStatus.PENDING.value,
                )
            )
            .order_by(adaptive_recommendations_table.c.created_at.desc())
            .limit(1)
            .with_for_update()
        ).first()

        rec_copy = rec.model_copy(deep=True)
        action_val = (
            rec_copy.recommended_action.value
            if hasattr(rec_copy.recommended_action, "value")
            else str(rec_copy.recommended_action)
        )
        status_val = (
            rec_copy.status.value
            if hasattr(rec_copy.status, "value")
            else str(rec_copy.status)
        )

        if existing is not None and status_val == RecommendationStatus.PENDING.value:
            # Update in place and keep existing recommendation_id so FK references stay valid
            rec_copy.recommendation_id = existing.recommendation_id
            conn.execute(
                update(adaptive_recommendations_table)
                .where(adaptive_recommendations_table.c.recommendation_id == existing.recommendation_id)
                .values(
                    activity_id=rec_copy.activity_id,
                    current_level=rec_copy.current_level,
                    current_sub_level=rec_copy.current_sub_level,
                    recommended_action=action_val,
                    target_level=rec_copy.target_level,
                    target_sub_level=rec_copy.target_sub_level,
                    reason=rec_copy.reason,
                    metrics_summary=copy.deepcopy(dict(rec_copy.metrics_summary or {})),
                    reviewed_by=rec_copy.reviewed_by,
                    created_at=self._ts_to_dt(rec_copy.created_at) or datetime.now(timezone.utc),
                    reviewed_at=self._ts_to_dt(rec_copy.reviewed_at),
                )
            )
            return rec_copy

        conn.execute(
            insert(adaptive_recommendations_table).values(
                recommendation_id=rec_copy.recommendation_id,
                child_id=rec_copy.child_id,
                activity_id=rec_copy.activity_id,
                skill=rec_copy.skill,
                current_level=rec_copy.current_level,
                current_sub_level=rec_copy.current_sub_level,
                recommended_action=action_val,
                target_level=rec_copy.target_level,
                target_sub_level=rec_copy.target_sub_level,
                reason=rec_copy.reason,
                metrics_summary=copy.deepcopy(dict(rec_copy.metrics_summary or {})),
                status=status_val,
                reviewed_by=rec_copy.reviewed_by,
                created_at=self._ts_to_dt(rec_copy.created_at) or datetime.now(timezone.utc),
                reviewed_at=self._ts_to_dt(rec_copy.reviewed_at),
            )
        )
        return rec_copy

    def _upsert_assignment_in_tx(
        self,
        conn: Connection,
        *,
        child_id: str,
        activity_id: str,
        level: str,
        sub_level: Optional[str],
        actor_id: str,
        actor_role: str,
        goal_id: Optional[str] = None,
        due_date: Optional[_date] = None,
        due_date_specified: bool = False,
        source: str = "MANUAL",
        source_recommendation_id: Optional[str] = None,
        status: str = "ACTIVE",
        now_ts: float,
    ) -> Tuple[Dict[str, Any], bool]:
        """Upsert non-REMOVED assignment row & append assignment_history. Returns (dict, was_existing)."""
        if source_recommendation_id:
            already_synced = conn.execute(
                select(assignment_history_table.c.history_id)
                .where(
                    and_(
                        assignment_history_table.c.child_id == child_id,
                        assignment_history_table.c.source_recommendation_id == source_recommendation_id,
                    )
                )
                .limit(1)
            ).first()
            if already_synced is not None:
                existing_row = conn.execute(
                    select(child_assignments_table)
                    .where(
                        and_(
                            child_assignments_table.c.child_id == child_id,
                            child_assignments_table.c.activity_id == activity_id,
                            child_assignments_table.c.status != "REMOVED",
                        )
                    )
                    .limit(1)
                ).first()
                if existing_row is not None:
                    return self._assignment_row_to_dict(existing_row), True

        existing = conn.execute(
            select(child_assignments_table)
            .where(
                and_(
                    child_assignments_table.c.child_id == child_id,
                    child_assignments_table.c.activity_id == activity_id,
                    child_assignments_table.c.status != "REMOVED",
                )
            )
            .with_for_update()
        ).first()

        now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)

        if existing is not None:
            resolved_goal = goal_id if goal_id is not None else existing.goal_id
            resolved_source_rec = source_recommendation_id or existing.source_recommendation_id
            resolved_due_date = due_date if due_date_specified else getattr(existing, "due_date", None)
            conn.execute(
                update(child_assignments_table)
                .where(child_assignments_table.c.assignment_id == existing.assignment_id)
                .values(
                    level=level,
                    sub_level=sub_level,
                    goal_id=resolved_goal,
                    due_date=resolved_due_date,
                    assigned_by=actor_id,
                    assigned_by_role=actor_role,
                    status=status,
                    source=source,
                    source_recommendation_id=resolved_source_rec,
                    updated_at=now_dt,
                )
            )
            conn.execute(
                insert(assignment_history_table).values(
                    history_id=f"ah_{uuid.uuid4().hex[:8]}",
                    assignment_id=existing.assignment_id,
                    child_id=child_id,
                    activity_id=activity_id,
                    event_type="RECOMMENDATION_SYNCED" if source_recommendation_id else "UPDATED",
                    previous_level=existing.level,
                    previous_sub_level=existing.sub_level,
                    previous_status=existing.status,
                    new_level=level,
                    new_sub_level=sub_level,
                    new_status=status,
                    source_recommendation_id=source_recommendation_id,
                    actor_user_id=actor_id,
                    actor_role=actor_role,
                    timestamp=now_dt,
                )
            )
            updated_row = conn.execute(
                select(child_assignments_table).where(
                    child_assignments_table.c.assignment_id == existing.assignment_id
                )
            ).one()
            return self._assignment_row_to_dict(updated_row), True

        asgn_id = f"asgn_{uuid.uuid4().hex[:8]}"
        conn.execute(
            insert(child_assignments_table).values(
                assignment_id=asgn_id,
                child_id=child_id,
                activity_id=activity_id,
                level=level,
                sub_level=sub_level,
                goal_id=goal_id,
                due_date=due_date,
                assigned_by=actor_id,
                assigned_by_role=actor_role,
                status=status,
                source=source,
                source_recommendation_id=source_recommendation_id,
                created_at=now_dt,
                updated_at=now_dt,
            )
        )
        conn.execute(
            insert(assignment_history_table).values(
                history_id=f"ah_{uuid.uuid4().hex[:8]}",
                assignment_id=asgn_id,
                child_id=child_id,
                activity_id=activity_id,
                event_type="RECOMMENDATION_SYNCED" if source_recommendation_id else "CREATED",
                previous_level=None,
                previous_sub_level=None,
                previous_status=None,
                new_level=level,
                new_sub_level=sub_level,
                new_status=status,
                source_recommendation_id=source_recommendation_id,
                actor_user_id=actor_id,
                actor_role=actor_role,
                timestamp=now_dt,
            )
        )
        created_row = conn.execute(
            select(child_assignments_table).where(
                child_assignments_table.c.assignment_id == asgn_id
            )
        ).one()
        return self._assignment_row_to_dict(created_row), False

    # ── Identity and Users ───────────────────────────────────────────────────

    def get_user_by_id(self, user_id: str) -> Optional[User]:
        if not user_id:
            return None
        with self._engine.connect() as conn:
            row = conn.execute(
                select(users_table).where(users_table.c.user_id == user_id)
            ).first()
            if row is None:
                return None
            fallback = None
            if row.email is None and row.role == UserRole.CHILD.value:
                cp = conn.execute(
                    select(child_profiles_table.c.learner_login_email).where(
                        child_profiles_table.c.child_id == user_id
                    )
                ).first()
                if cp is not None and cp.learner_login_email:
                    fallback = cp.learner_login_email
            return self._row_to_user(row, fallback_email=fallback)

    def get_user_by_email(self, email: str) -> Optional[User]:
        target = (email or "").strip().casefold()
        if not target:
            return None
        with self._engine.connect() as conn:
            row = conn.execute(
                select(users_table).where(
                    and_(
                        users_table.c.email.is_not(None),
                        func.lower(func.btrim(users_table.c.email)) == target,
                    )
                )
            ).first()
            return self._row_to_user(row) if row is not None else None

    def list_users(self) -> List[User]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(users_table).order_by(users_table.c.created_at.asc(), users_table.c.user_id.asc())
            ).all()
            child_login_emails = {
                r.child_id: r.learner_login_email
                for r in conn.execute(
                    select(
                        child_profiles_table.c.child_id,
                        child_profiles_table.c.learner_login_email,
                    ).where(child_profiles_table.c.learner_login_email.is_not(None))
                )
            }
            return [
                self._row_to_user(row, fallback_email=child_login_emails.get(row.user_id))
                for row in rows
            ]

    def get_nirmaan_user_id_by_firebase_uid(self, firebase_uid: str) -> Optional[str]:
        if not firebase_uid:
            return None
        with self._engine.connect() as conn:
            return conn.execute(
                select(firebase_identities_table.c.nirmaan_user_id).where(
                    firebase_identities_table.c.firebase_uid == firebase_uid
                )
            ).scalar_one_or_none()

    def get_firebase_uid_for_child(self, child_id: str) -> Optional[str]:
        if not child_id:
            return None
        with self._engine.connect() as conn:
            return conn.execute(
                select(firebase_identities_table.c.firebase_uid).where(
                    firebase_identities_table.c.nirmaan_user_id == child_id
                )
            ).scalar_one_or_none()

    def get_firebase_uid_for_user(self, user_id: str) -> Optional[str]:
        return self.get_firebase_uid_for_child(user_id)

    def bind_child_firebase_uid(self, firebase_uid: str, child_id: str) -> None:
        if not isinstance(firebase_uid, str) or not isinstance(child_id, str):
            raise ValueError("Both firebase_uid and child_id must be strings.")
        clean_uid = firebase_uid.strip()
        clean_cid = child_id.strip()
        if not clean_uid or not clean_cid:
            raise ValueError("Both firebase_uid and child_id are required.")

        with self._engine.begin() as conn:
            self._acquire_advisory_xact_lock(conn, f"fb_bind:{clean_uid}")
            self._acquire_advisory_xact_lock(conn, f"child_bind:{clean_cid}")

            existing_by_uid = conn.execute(
                select(firebase_identities_table.c.nirmaan_user_id).where(
                    firebase_identities_table.c.firebase_uid == clean_uid
                )
            ).scalar_one_or_none()
            if existing_by_uid and existing_by_uid != clean_cid:
                raise ValueError(
                    "CONFLICT:Firebase UID is already mapped to another user."
                )

            existing_by_child = conn.execute(
                select(firebase_identities_table.c.firebase_uid).where(
                    firebase_identities_table.c.nirmaan_user_id == clean_cid
                )
            ).scalar_one_or_none()
            if existing_by_child and existing_by_child != clean_uid:
                raise ValueError(
                    "CONFLICT:Learner is already mapped to another Firebase UID."
                )

            if existing_by_uid == clean_cid:
                return

            user_exists = conn.execute(
                select(users_table.c.user_id).where(users_table.c.user_id == clean_cid)
            ).first()
            if user_exists is None:
                raise ValueError("NOT_FOUND:User does not exist for Firebase UID binding.")

            try:
                with conn.begin_nested():
                    conn.execute(
                        insert(firebase_identities_table).values(
                            firebase_uid=clean_uid,
                            nirmaan_user_id=clean_cid,
                            linked_at=datetime.now(timezone.utc),
                        )
                    )
            except IntegrityError as exc:
                raise ValueError("CONFLICT:Firebase UID binding conflicted with an existing record.") from exc

    def create_registered_user(self, user: User) -> User:
        clean_email = (user.email or "").strip() or None
        if user.role != UserRole.CHILD and not clean_email:
            raise ValueError("Email is required for non-child user accounts.")

        created_dt = self._ts_to_dt(user.created_at) or datetime.now(timezone.utc)
        with self._engine.begin() as conn:
            try:
                with conn.begin_nested():
                    stmt = pg_insert(users_table).values(
                        user_id=user.user_id,
                        full_name=user.full_name,
                        email=clean_email,
                        role=user.role.value,
                        created_at=created_dt,
                    )
                    stmt = stmt.on_conflict_do_update(
                        index_elements=[users_table.c.user_id],
                        set_={
                            "full_name": user.full_name,
                            "email": clean_email,
                            "role": user.role.value,
                        },
                    )
                    conn.execute(stmt)
            except IntegrityError as exc:
                raise ValueError(f"CONFLICT:User email or ID conflicts with an existing user.") from exc

            row = conn.execute(
                select(users_table).where(users_table.c.user_id == user.user_id)
            ).one()
            return self._row_to_user(row)

    def register_firebase_uid(self, firebase_uid: str, nirmaan_user_id: str) -> None:
        if not isinstance(firebase_uid, str) or not isinstance(nirmaan_user_id, str):
            raise ValueError("Both firebase_uid and nirmaan_user_id must be strings.")
        clean_uid = firebase_uid.strip()
        clean_nid = nirmaan_user_id.strip()
        if not clean_uid or not clean_nid:
            raise ValueError("Both firebase_uid and nirmaan_user_id are required.")

        with self._engine.begin() as conn:
            self._acquire_advisory_xact_lock(conn, f"fb_bind:{clean_uid}")
            self._acquire_advisory_xact_lock(conn, f"child_bind:{clean_nid}")

            user_exists = conn.execute(
                select(users_table.c.user_id).where(users_table.c.user_id == clean_nid)
            ).first()
            if user_exists is None:
                raise ValueError("NOT_FOUND:User does not exist for Firebase UID mapping.")

            existing_by_user = conn.execute(
                select(firebase_identities_table.c.firebase_uid).where(
                    firebase_identities_table.c.nirmaan_user_id == clean_nid
                )
            ).scalar_one_or_none()
            if existing_by_user and existing_by_user != clean_uid:
                raise ValueError(
                    "CONFLICT:User is already mapped to another Firebase UID."
                )

            existing_by_uid = conn.execute(
                select(firebase_identities_table.c.nirmaan_user_id).where(
                    firebase_identities_table.c.firebase_uid == clean_uid
                )
            ).scalar_one_or_none()
            if existing_by_uid == clean_nid:
                return
            if existing_by_uid and existing_by_uid != clean_nid:
                raise ValueError(
                    "CONFLICT:Firebase UID is already mapped to another user."
                )

            try:
                with conn.begin_nested():
                    conn.execute(
                        insert(firebase_identities_table).values(
                            firebase_uid=clean_uid,
                            nirmaan_user_id=clean_nid,
                            linked_at=datetime.now(timezone.utc),
                        )
                    )
            except IntegrityError as exc:
                raise ValueError(
                    "CONFLICT:Firebase UID mapping conflicted with an existing record."
                ) from exc

    # ── Learner Profiles ─────────────────────────────────────────────────────

    def get_child_profile(self, child_id: str) -> Optional[ChildProfile]:
        if not child_id:
            return None
        with self._engine.connect() as conn:
            row = conn.execute(
                select(child_profiles_table).where(child_profiles_table.c.child_id == child_id)
            ).first()
            if row is None:
                return None
            return self._hydrate_children(conn, [row])[0]

    def list_child_profiles(self, *, include_inactive: bool = True) -> List[ChildProfile]:
        with self._engine.connect() as conn:
            stmt = select(child_profiles_table)
            if not include_inactive:
                stmt = stmt.where(child_profiles_table.c.is_active.is_(True))
            stmt = stmt.order_by(child_profiles_table.c.child_id.asc())
            rows = conn.execute(stmt).all()
            return self._hydrate_children(conn, rows)

    def list_children_for_actor(
        self,
        actor: User,
        *,
        role_filter: Optional[str] = None,
        user_id_filter: Optional[str] = None,
        include_inactive: bool = False,
    ) -> List[ChildProfile]:
        allow_inactive = actor.role == UserRole.ADMIN and include_inactive
        conditions = []
        if not allow_inactive:
            conditions.append(child_profiles_table.c.is_active.is_(True))

        if actor.role == UserRole.CHILD:
            conditions.append(child_profiles_table.c.child_id == actor.user_id)
        elif actor.role == UserRole.PARENT:
            conditions.append(child_profiles_table.c.parent_id == actor.user_id)
        elif actor.role == UserRole.TEACHER:
            conditions.append(child_profiles_table.c.teacher_id == actor.user_id)
        elif actor.role == UserRole.THERAPIST:
            conditions.append(child_profiles_table.c.therapist_id == actor.user_id)
        elif actor.role == UserRole.ADMIN:
            if role_filter == "teacher" and user_id_filter:
                conditions.append(child_profiles_table.c.teacher_id == user_id_filter)
            elif role_filter == "therapist" and user_id_filter:
                conditions.append(child_profiles_table.c.therapist_id == user_id_filter)
            elif role_filter == "parent" and user_id_filter:
                conditions.append(child_profiles_table.c.parent_id == user_id_filter)
        else:
            return []

        with self._engine.connect() as conn:
            stmt = select(child_profiles_table)
            if conditions:
                stmt = stmt.where(and_(*conditions))
            stmt = stmt.order_by(child_profiles_table.c.child_id.asc())
            rows = conn.execute(stmt).all()
            return self._hydrate_children(conn, rows)

    def create_child_profile(
        self,
        data: ChildCreateRequest,
        actor: Optional[User] = None,
    ) -> ChildProfile:
        canonical_name = (data.full_name or data.name or "").strip()
        if not canonical_name:
            raise ValueError("Learner name must not be empty.")
        normalized = self._normalize_name(canonical_name)
        dob_date = self._parse_date(data.dob, field_name="dob")
        if dob_date is None:
            raise ValueError("Learner date of birth (dob) is required.")
        age = self._calculate_age_from_dob(dob_date.isoformat())

        with self._engine.begin() as conn:
            self._acquire_advisory_xact_lock(conn, f"child_dup:{normalized}|{dob_date.isoformat()}")

            existing_dup = conn.execute(
                select(child_profiles_table.c.child_id).where(
                    and_(
                        func.lower(func.btrim(child_profiles_table.c.name)) == normalized,
                        child_profiles_table.c.dob == dob_date,
                    )
                )
            ).first()
            if existing_dup is not None:
                raise ValueError(f"DUPLICATE_LEARNER:{existing_dup.child_id}")

            if data.teacher_id:
                self._validate_role_for_field(conn, "teacher_id", data.teacher_id, UserRole.TEACHER)
            if data.therapist_id:
                self._validate_role_for_field(conn, "therapist_id", data.therapist_id, UserRole.THERAPIST)
            if data.parent_id:
                self._validate_role_for_field(conn, "parent_id", data.parent_id, UserRole.PARENT)

            child_id = None
            for _ in range(10):
                candidate_id = f"child_{uuid.uuid4().hex}"
                hit = conn.execute(
                    select(users_table.c.user_id).where(users_table.c.user_id == candidate_id)
                ).first()
                if hit is None:
                    child_id = candidate_id
                    break
            if child_id is None:
                raise RuntimeError("Could not generate a unique child_id after 10 attempts.")

            now_ts = self._now_ts()
            now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)

            # Store email=NULL on child user row to guarantee duplicate child names never collide.
            conn.execute(
                insert(users_table).values(
                    user_id=child_id,
                    full_name=canonical_name,
                    email=None,
                    role=UserRole.CHILD.value,
                    created_at=now_dt,
                )
            )
            conn.execute(
                insert(child_profiles_table).values(
                    child_id=child_id,
                    name=canonical_name,
                    age=age,
                    dob=dob_date,
                    strengths=[],
                    difficulties=[],
                    interests=list(data.interests or []),
                    teacher_id=data.teacher_id,
                    therapist_id=data.therapist_id,
                    parent_id=data.parent_id,
                    is_active=True,
                    guardian_contact=data.guardian_contact,
                    initial_observations=data.initial_observations,
                    baseline_status="PENDING",
                    created_by=actor.user_id if actor else None,
                    created_at=now_dt,
                    auth_provisioning_state=ChildProvisioningState.NOT_PROVISIONED.value,
                    auth_suspended=False,
                )
            )

            seen_ctx = set()
            for ctx in data.support_context:
                ctx_val = ctx.value if hasattr(ctx, "value") else str(ctx)
                if ctx_val not in seen_ctx:
                    seen_ctx.add(ctx_val)
                    conn.execute(
                        insert(child_support_contexts_table).values(
                            child_id=child_id,
                            category=ctx_val,
                        )
                    )

            goal_id = f"g_{uuid.uuid4().hex[:6]}"
            while (
                conn.execute(
                    select(child_goals_table.c.goal_id).where(child_goals_table.c.goal_id == goal_id)
                ).first()
                is not None
            ):
                goal_id = f"g_{uuid.uuid4().hex[:6]}"

            conn.execute(
                insert(child_goals_table).values(
                    goal_id=goal_id,
                    child_id=child_id,
                    title="Complete baseline assessment & initial supportive practice",
                    category=ActivityCategory.MATHEMATICS.value,
                    target_date=_date(2026, 12, 31),
                    status="IN_PROGRESS",
                )
            )

            audit = AuditLogRecord(
                audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                timestamp=now_ts,
                actor_user_id=actor.user_id if actor else "system",
                actor_role=actor.role.value if actor else "system",
                action="LEARNER_CREATED",
                target_type="ChildProfile",
                target_id=child_id,
                changed_fields=[
                    "name",
                    "dob",
                    "support_context",
                    "teacher_id",
                    "therapist_id",
                    "parent_id",
                    "is_active",
                ],
                assignment_changes={
                    "teacher_id": {"old": None, "new": data.teacher_id},
                    "therapist_id": {"old": None, "new": data.therapist_id},
                    "parent_id": {"old": None, "new": data.parent_id},
                },
                reason=OperationalAuditReason.LEARNER_ENROLLED,
            )
            self._insert_audit_log(conn, audit)

            created_row = conn.execute(
                select(child_profiles_table).where(child_profiles_table.c.child_id == child_id)
            ).one()
            return self._hydrate_children(conn, [created_row])[0]

    def update_child_profile(
        self,
        child_id: str,
        request: ChildUpdateRequest,
        actor: User,
    ) -> ChildProfile:
        with self._engine.begin() as conn:
            existing_row = conn.execute(
                select(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .with_for_update()
            ).first()
            if existing_row is None:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")

            current_profile = self._hydrate_children(conn, [existing_row])[0]
            updates: Dict[str, Any] = {}
            changed_fields: List[str] = []

            new_name: Optional[str] = None
            if request.full_name is not None:
                new_name = request.full_name.strip()
            elif request.name is not None:
                new_name = request.name.strip()

            effective_name = current_profile.name
            effective_dob_date = existing_row.dob

            if new_name and new_name != current_profile.name:
                target_dob = self._parse_date(request.dob, field_name="dob") if request.dob is not None else existing_row.dob
                norm_new = self._normalize_name(new_name)
                if target_dob is not None:
                    self._acquire_advisory_xact_lock(conn, f"child_dup:{norm_new}|{target_dob.isoformat()}")
                    dup = conn.execute(
                        select(child_profiles_table.c.child_id).where(
                            and_(
                                child_profiles_table.c.child_id != child_id,
                                func.lower(func.btrim(child_profiles_table.c.name)) == norm_new,
                                child_profiles_table.c.dob == target_dob,
                            )
                        )
                    ).first()
                    if dup is not None:
                        raise ValueError(f"DUPLICATE_LEARNER:{dup.child_id}")
                updates["name"] = new_name
                effective_name = new_name
                changed_fields.append("name")

            if request.dob is not None and request.dob != current_profile.dob:
                new_dob = self._parse_date(request.dob, field_name="dob")
                norm_eff = self._normalize_name(effective_name)
                if new_dob is not None:
                    self._acquire_advisory_xact_lock(conn, f"child_dup:{norm_eff}|{new_dob.isoformat()}")
                    dup = conn.execute(
                        select(child_profiles_table.c.child_id).where(
                            and_(
                                child_profiles_table.c.child_id != child_id,
                                func.lower(func.btrim(child_profiles_table.c.name)) == norm_eff,
                                child_profiles_table.c.dob == new_dob,
                            )
                        )
                    ).first()
                    if dup is not None:
                        raise ValueError(f"DUPLICATE_LEARNER:{dup.child_id}")
                    updates["dob"] = new_dob
                    updates["age"] = self._calculate_age_from_dob(new_dob.isoformat())
                else:
                    updates["dob"] = None
                effective_dob_date = new_dob
                changed_fields.append("dob")

            if request.support_context is not None and request.support_context != current_profile.support_context:
                conn.execute(
                    delete(child_support_contexts_table).where(
                        child_support_contexts_table.c.child_id == child_id
                    )
                )
                seen_ctx = set()
                for ctx in request.support_context:
                    ctx_val = ctx.value if hasattr(ctx, "value") else str(ctx)
                    if ctx_val not in seen_ctx:
                        seen_ctx.add(ctx_val)
                        conn.execute(
                            insert(child_support_contexts_table).values(
                                child_id=child_id,
                                category=ctx_val,
                            )
                        )
                changed_fields.append("support_context")

            if request.guardian_contact is not None and request.guardian_contact != current_profile.guardian_contact:
                updates["guardian_contact"] = request.guardian_contact
                changed_fields.append("guardian_contact")

            if request.interests is not None and request.interests != current_profile.interests:
                updates["interests"] = list(request.interests)
                changed_fields.append("interests")

            if request.initial_observations is not None and request.initial_observations != current_profile.initial_observations:
                updates["initial_observations"] = request.initial_observations
                changed_fields.append("initial_observations")

            if not changed_fields:
                return current_profile

            now_ts = self._now_ts()
            now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)
            updates["updated_by"] = actor.user_id
            updates["updated_at"] = now_dt

            if "name" in updates:
                conn.execute(
                    update(users_table)
                    .where(users_table.c.user_id == child_id)
                    .values(full_name=updates["name"])
                )

            conn.execute(
                update(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .values(**updates)
            )

            audit = AuditLogRecord(
                audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                timestamp=now_ts,
                actor_user_id=actor.user_id,
                actor_role=actor.role.value,
                action="PROFILE_UPDATED",
                target_type="ChildProfile",
                target_id=child_id,
                changed_fields=changed_fields,
                reason=OperationalAuditReason.PROFILE_UPDATED,
            )
            self._insert_audit_log(conn, audit)

            updated_row = conn.execute(
                select(child_profiles_table).where(child_profiles_table.c.child_id == child_id)
            ).one()
            return self._hydrate_children(conn, [updated_row])[0]

    def update_child_assignments(
        self,
        child_id: str,
        request: ChildAssignmentUpdateRequest,
        actor: User,
    ) -> ChildProfile:
        normalized_reason = self._normalize_audit_reason(
            request.reason,
            OperationalAuditReason.STAFF_REASSIGNED,
        )
        with self._engine.begin() as conn:
            existing_row = conn.execute(
                select(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .with_for_update()
            ).first()
            if existing_row is None:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")

            updates: Dict[str, Any] = {}
            assignment_changes: Dict[str, Any] = {}
            changed_fields: List[str] = []

            if request.teacher_id is not None and request.teacher_id != existing_row.teacher_id:
                self._validate_role_for_field(conn, "teacher_id", request.teacher_id, UserRole.TEACHER)
                assignment_changes["teacher_id"] = {"old": existing_row.teacher_id, "new": request.teacher_id}
                updates["teacher_id"] = request.teacher_id
                changed_fields.append("teacher_id")

            if request.therapist_id is not None and request.therapist_id != existing_row.therapist_id:
                self._validate_role_for_field(conn, "therapist_id", request.therapist_id, UserRole.THERAPIST)
                assignment_changes["therapist_id"] = {"old": existing_row.therapist_id, "new": request.therapist_id}
                updates["therapist_id"] = request.therapist_id
                changed_fields.append("therapist_id")

            if request.parent_id is not None and request.parent_id != existing_row.parent_id:
                self._validate_role_for_field(conn, "parent_id", request.parent_id, UserRole.PARENT)
                assignment_changes["parent_id"] = {"old": existing_row.parent_id, "new": request.parent_id}
                updates["parent_id"] = request.parent_id
                changed_fields.append("parent_id")

            if not changed_fields:
                return self._hydrate_children(conn, [existing_row])[0]

            now_ts = self._now_ts()
            now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)
            updates["updated_by"] = actor.user_id
            updates["updated_at"] = now_dt

            conn.execute(
                update(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .values(**updates)
            )
            audit = AuditLogRecord(
                audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                timestamp=now_ts,
                actor_user_id=actor.user_id,
                actor_role=actor.role.value,
                action="ASSIGNMENTS_UPDATED",
                target_type="ChildProfile",
                target_id=child_id,
                changed_fields=changed_fields,
                assignment_changes=assignment_changes,
                reason=normalized_reason,
            )
            self._insert_audit_log(conn, audit)

            updated_row = conn.execute(
                select(child_profiles_table).where(child_profiles_table.c.child_id == child_id)
            ).one()
            return self._hydrate_children(conn, [updated_row])[0]

    def set_child_active_status(
        self,
        child_id: str,
        is_active: bool,
        reason: Optional[Union[OperationalAuditReason, str]],
        actor: User,
    ) -> ChildProfile:
        default_reason = (
            OperationalAuditReason.LEARNER_RETURNED
            if is_active
            else OperationalAuditReason.ADMINISTRATIVE_HOLD
        )
        normalized_reason = self._normalize_audit_reason(reason, default_reason)

        with self._engine.begin() as conn:
            existing_row = conn.execute(
                select(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .with_for_update()
            ).first()
            if existing_row is None:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")

            if bool(existing_row.is_active) == bool(is_active):
                return self._hydrate_children(conn, [existing_row])[0]

            old_status = bool(existing_row.is_active)
            now_ts = self._now_ts()
            now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)

            updates: Dict[str, Any] = {
                "is_active": bool(is_active),
                "updated_by": actor.user_id,
                "updated_at": now_dt,
            }
            if not is_active:
                updates["deactivated_by"] = actor.user_id
                updates["deactivated_at"] = now_dt
            else:
                updates["deactivated_by"] = None
                updates["deactivated_at"] = None

            conn.execute(
                update(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .values(**updates)
            )
            action = "LEARNER_REACTIVATED" if is_active else "LEARNER_DEACTIVATED"
            audit = AuditLogRecord(
                audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                timestamp=now_ts,
                actor_user_id=actor.user_id,
                actor_role=actor.role.value,
                action=action,
                target_type="ChildProfile",
                target_id=child_id,
                changed_fields=["is_active"],
                assignment_changes={"is_active": {"old": old_status, "new": bool(is_active)}},
                reason=normalized_reason,
            )
            self._insert_audit_log(conn, audit)

            updated_row = conn.execute(
                select(child_profiles_table).where(child_profiles_table.c.child_id == child_id)
            ).one()
            return self._hydrate_children(conn, [updated_row])[0]

    # ── Goals, Activities, and Assignments ───────────────────────────────────

    def add_child_goal(
        self,
        child_id: str,
        request: ChildGoalCreateRequest,
        actor: User,
    ) -> ChildGoal:
        target_date_obj = self._parse_date(request.target_date, field_name="target_date")
        if target_date_obj is None:
            raise ValueError("Goal target_date is required.")

        with self._engine.begin() as conn:
            child_row = conn.execute(
                select(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .with_for_update()
            ).first()
            if child_row is None:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")
            self._require_active_learner_row(child_row, "creating goals")

            goal_id = f"g_{uuid.uuid4().hex[:6]}"
            while (
                conn.execute(
                    select(child_goals_table.c.goal_id).where(child_goals_table.c.goal_id == goal_id)
                ).first()
                is not None
            ):
                goal_id = f"g_{uuid.uuid4().hex[:6]}"

            cat_val = request.category.value if hasattr(request.category, "value") else str(request.category)
            conn.execute(
                insert(child_goals_table).values(
                    goal_id=goal_id,
                    child_id=child_id,
                    title=request.title,
                    category=cat_val,
                    target_date=target_date_obj,
                    status="IN_PROGRESS",
                )
            )
            now_ts = self._now_ts()
            now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)
            conn.execute(
                update(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .values(updated_by=actor.user_id, updated_at=now_dt)
            )
            self._insert_audit_log(
                conn,
                AuditLogRecord(
                    audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                    timestamp=now_ts,
                    actor_user_id=actor.user_id,
                    actor_role=actor.role.value,
                    action="GOAL_CREATED",
                    target_type="ChildProfile",
                    target_id=child_id,
                    changed_fields=["goals"],
                    reason=OperationalAuditReason.GOAL_CREATED,
                ),
            )
            return ChildGoal(
                goal_id=goal_id,
                title=request.title,
                category=ActivityCategory(cat_val),
                target_date=target_date_obj.isoformat(),
                status="IN_PROGRESS",
            )

    def update_child_goal(
        self,
        child_id: str,
        goal_id: str,
        request: ChildGoalUpdateRequest,
        actor: User,
    ) -> ChildGoal:
        with self._engine.begin() as conn:
            child_row = conn.execute(
                select(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .with_for_update()
            ).first()
            if child_row is None:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")
            self._require_active_learner_row(child_row, "modifying goals")

            goal_row = conn.execute(
                select(child_goals_table)
                .where(
                    and_(
                        child_goals_table.c.goal_id == goal_id,
                        child_goals_table.c.child_id == child_id,
                    )
                )
                .with_for_update()
            ).first()
            if goal_row is None:
                raise ValueError(f"NOT_FOUND:Goal '{goal_id}' not found on learner '{child_id}'.")

            goal_updates: Dict[str, Any] = {}
            if request.title is not None:
                goal_updates["title"] = request.title.strip()
            if request.category is not None:
                goal_updates["category"] = (
                    request.category.value if hasattr(request.category, "value") else str(request.category)
                )
            if request.target_date is not None:
                goal_updates["target_date"] = self._parse_date(request.target_date, field_name="target_date")
            if request.status is not None:
                goal_updates["status"] = request.status

            if goal_updates:
                conn.execute(
                    update(child_goals_table)
                    .where(child_goals_table.c.goal_id == goal_id)
                    .values(**goal_updates)
                )

            now_ts = self._now_ts()
            now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)
            conn.execute(
                update(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .values(updated_by=actor.user_id, updated_at=now_dt)
            )
            self._insert_audit_log(
                conn,
                AuditLogRecord(
                    audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                    timestamp=now_ts,
                    actor_user_id=actor.user_id,
                    actor_role=actor.role.value,
                    action="GOAL_UPDATED",
                    target_type="ChildProfile",
                    target_id=child_id,
                    changed_fields=["goals"],
                    reason=OperationalAuditReason.GOAL_UPDATED,
                ),
            )

            updated_goal = conn.execute(
                select(child_goals_table).where(child_goals_table.c.goal_id == goal_id)
            ).one()
            return ChildGoal(
                goal_id=updated_goal.goal_id,
                title=updated_goal.title,
                category=ActivityCategory(updated_goal.category),
                target_date=self._fmt_date(updated_goal.target_date) or "",
                status=updated_goal.status,
            )

    def list_child_assignments(self, child_id: str) -> List[Dict[str, Any]]:
        if not child_id:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(child_assignments_table)
                .where(
                    and_(
                        child_assignments_table.c.child_id == child_id,
                        child_assignments_table.c.status != "REMOVED",
                    )
                )
                .order_by(
                    child_assignments_table.c.created_at.asc(),
                    child_assignments_table.c.assignment_id.asc(),
                )
            ).all()
            return [self._assignment_row_to_dict(r) for r in rows]

    def assign_child_activity(
        self,
        child_id: str,
        request: AssignmentCreateRequest,
        actor: User,
    ) -> Dict[str, Any]:
        with self._engine.begin() as conn:
            child_row = conn.execute(
                select(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .with_for_update()
            ).first()
            if child_row is None:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")
            self._require_active_learner_row(child_row, "assigning activities")
            self._validate_assignable_activity(conn, request.activity_id, request.level, request.sub_level)

            if request.goal_id:
                goal_hit = conn.execute(
                    select(child_goals_table.c.goal_id).where(
                        and_(
                            child_goals_table.c.goal_id == request.goal_id,
                            child_goals_table.c.child_id == child_id,
                        )
                    )
                ).first()
                if goal_hit is None:
                    raise ValueError(f"Goal '{request.goal_id}' was not found on learner '{child_id}'.")

            now_ts = self._now_ts()
            due_date_obj = self._parse_date(request.due_date, field_name="due_date")
            assigned, was_existing = self._upsert_assignment_in_tx(
                conn,
                child_id=child_id,
                activity_id=request.activity_id,
                level=request.level,
                sub_level=request.sub_level,
                actor_id=actor.user_id,
                actor_role=actor.role.value,
                goal_id=request.goal_id,
                due_date=due_date_obj,
                due_date_specified=True,
                source="MANUAL",
                status="ACTIVE",
                now_ts=now_ts,
            )

            now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)
            conn.execute(
                update(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .values(updated_by=actor.user_id, updated_at=now_dt)
            )
            self._insert_audit_log(
                conn,
                AuditLogRecord(
                    audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                    timestamp=now_ts,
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
                ),
            )
            return assigned

    def update_child_activity_assignment(
        self,
        child_id: str,
        assignment_id: str,
        request: AssignmentUpdateRequest,
        actor: User,
    ) -> Dict[str, Any]:
        with self._engine.begin() as conn:
            child_row = conn.execute(
                select(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .with_for_update()
            ).first()
            if child_row is None:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")
            self._require_active_learner_row(child_row, "updating assignments")

            match = conn.execute(
                select(child_assignments_table)
                .where(
                    and_(
                        child_assignments_table.c.child_id == child_id,
                        child_assignments_table.c.status != "REMOVED",
                        or_(
                            child_assignments_table.c.assignment_id == assignment_id,
                            child_assignments_table.c.activity_id == assignment_id,
                        ),
                    )
                )
                .with_for_update()
            ).first()
            if match is None:
                raise ValueError(f"NOT_FOUND:Assignment '{assignment_id}' not found on learner '{child_id}'.")

            new_level = request.level or match.level or "Level 1"
            new_sub = request.sub_level if request.sub_level is not None else match.sub_level
            new_status = request.status or match.status or "ACTIVE"
            self._validate_assignable_activity(conn, match.activity_id, new_level, new_sub)

            if request.goal_id:
                goal_hit = conn.execute(
                    select(child_goals_table.c.goal_id).where(
                        and_(
                            child_goals_table.c.goal_id == request.goal_id,
                            child_goals_table.c.child_id == child_id,
                        )
                    )
                ).first()
                if goal_hit is None:
                    raise ValueError(f"Goal '{request.goal_id}' was not found on learner '{child_id}'.")

            now_ts = self._now_ts()
            fields_set = getattr(request, "model_fields_set", None)
            if fields_set is None:
                fields_set = getattr(request, "__fields_set__", set())
            due_date_specified = "due_date" in fields_set
            due_date_obj = (
                self._parse_date(request.due_date, field_name="due_date")
                if due_date_specified and request.due_date is not None
                else None
            )
            updated, _ = self._upsert_assignment_in_tx(
                conn,
                child_id=child_id,
                activity_id=match.activity_id,
                level=new_level,
                sub_level=new_sub,
                goal_id=request.goal_id if request.goal_id is not None else match.goal_id,
                due_date=due_date_obj,
                due_date_specified=due_date_specified,
                actor_id=actor.user_id,
                actor_role=actor.role.value,
                source=match.source,
                source_recommendation_id=match.source_recommendation_id,
                status=new_status,
                now_ts=now_ts,
            )

            now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)
            conn.execute(
                update(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .values(updated_by=actor.user_id, updated_at=now_dt)
            )
            self._insert_audit_log(
                conn,
                AuditLogRecord(
                    audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                    timestamp=now_ts,
                    actor_user_id=actor.user_id,
                    actor_role=actor.role.value,
                    action="ASSIGNMENT_UPDATED",
                    target_type="ChildProfile",
                    target_id=child_id,
                    changed_fields=["active_assignments"],
                    reason=OperationalAuditReason.ASSIGNMENT_UPDATED,
                ),
            )
            return updated

    def remove_child_activity_assignment(
        self,
        child_id: str,
        assignment_id: str,
        actor: User,
    ) -> ChildProfile:
        with self._engine.begin() as conn:
            child_row = conn.execute(
                select(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .with_for_update()
            ).first()
            if child_row is None:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")
            self._require_active_learner_row(child_row, "removing assignments")

            target = conn.execute(
                select(child_assignments_table)
                .where(
                    and_(
                        child_assignments_table.c.child_id == child_id,
                        child_assignments_table.c.status != "REMOVED",
                        or_(
                            child_assignments_table.c.assignment_id == assignment_id,
                            child_assignments_table.c.activity_id == assignment_id,
                        ),
                    )
                )
                .with_for_update()
            ).first()
            if target is None:
                raise ValueError(f"NOT_FOUND:Assignment '{assignment_id}' not found on learner '{child_id}'.")

            now_ts = self._now_ts()
            now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)

            # Soft-archive as REMOVED (never DELETE) so historical attempts/sessions keep valid FKs.
            conn.execute(
                update(child_assignments_table)
                .where(child_assignments_table.c.assignment_id == target.assignment_id)
                .values(status="REMOVED", updated_at=now_dt)
            )
            conn.execute(
                insert(assignment_history_table).values(
                    history_id=f"ah_{uuid.uuid4().hex[:8]}",
                    assignment_id=target.assignment_id,
                    child_id=child_id,
                    activity_id=target.activity_id,
                    event_type="REMOVED",
                    previous_level=target.level,
                    previous_sub_level=target.sub_level,
                    previous_status=target.status,
                    new_level=None,
                    new_sub_level=None,
                    new_status="REMOVED",
                    source_recommendation_id=None,
                    actor_user_id=actor.user_id,
                    actor_role=actor.role.value,
                    timestamp=now_dt,
                )
            )
            conn.execute(
                update(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .values(updated_by=actor.user_id, updated_at=now_dt)
            )
            self._insert_audit_log(
                conn,
                AuditLogRecord(
                    audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                    timestamp=now_ts,
                    actor_user_id=actor.user_id,
                    actor_role=actor.role.value,
                    action="ASSIGNMENT_REMOVED",
                    target_type="ChildProfile",
                    target_id=child_id,
                    changed_fields=["active_assignments"],
                    reason=OperationalAuditReason.ASSIGNMENT_REMOVED,
                ),
            )
            updated_row = conn.execute(
                select(child_profiles_table).where(child_profiles_table.c.child_id == child_id)
            ).one()
            return self._hydrate_children(conn, [updated_row])[0]

    def list_activities(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._engine.connect() as conn:
            stmt = select(activities_table)
            if category:
                stmt = stmt.where(activities_table.c.category == category)
            stmt = stmt.order_by(activities_table.c.activity_id.asc())
            return [self._row_to_activity_dict(r) for r in conn.execute(stmt)]

    def get_activity_metadata(self, activity_id: str) -> Optional[Dict[str, Any]]:
        if not activity_id:
            return None
        with self._engine.connect() as conn:
            row = conn.execute(
                select(activities_table).where(activities_table.c.activity_id == activity_id)
            ).first()
            return self._row_to_activity_dict(row) if row is not None else None

    def get_assignable_activities(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._engine.connect() as conn:
            stmt = select(activities_table).where(
                and_(
                    activities_table.c.is_assignable.is_(True),
                    activities_table.c.activity_id.in_(sorted(PHASE3_ASSIGNABLE_ACTIVITY_IDS)),
                )
            )
            if category:
                stmt = stmt.where(activities_table.c.category == category)
            stmt = stmt.order_by(activities_table.c.activity_id.asc())
            return [self._row_to_activity_dict(r) for r in conn.execute(stmt)]

    def get_content_bank(self, activity_id: str) -> Optional[Dict[str, Any]]:
        return get_catalog_content_bank(activity_id)

    # ── Activity Sessions ────────────────────────────────────────────────────

    def create_activity_session(
        self,
        session: ActivitySessionRecord,
    ) -> ActivitySessionRecord:
        clean_idem = session.idempotency_key.strip() if session.idempotency_key else None
        with self._engine.begin() as conn:
            if clean_idem:
                self._acquire_advisory_xact_lock(conn, f"sess_idem:{clean_idem}")
                existing = conn.execute(
                    select(activity_sessions_table).where(
                        activity_sessions_table.c.idempotency_key == clean_idem
                    )
                ).first()
                if existing is not None:
                    if (
                        existing.child_id == session.child_id
                        and existing.activity_id == session.activity_id
                        and (existing.assignment_id or None) == (session.assignment_id or None)
                    ):
                        return self._hydrate_sessions(conn, [existing])[0]
                    raise ValueError(
                        f"CONFLICT: Idempotency key '{clean_idem}' was reused for a different session."
                    )

            dup_id = conn.execute(
                select(activity_sessions_table.c.session_id).where(
                    activity_sessions_table.c.session_id == session.session_id
                )
            ).first()
            if dup_id is not None:
                raise ValueError(f"CONFLICT: Session '{session.session_id}' already exists.")

            now_dt = datetime.now(timezone.utc)
            try:
                with conn.begin_nested():
                    conn.execute(
                        insert(activity_sessions_table).values(
                            session_id=session.session_id,
                            child_id=session.child_id,
                            assignment_id=session.assignment_id,
                            activity_id=session.activity_id,
                            level=session.level,
                            sub_level=session.sub_level,
                            status=session.status.value,
                            started_at=self._ts_to_dt(session.started_at) or now_dt,
                            last_activity_at=self._ts_to_dt(session.last_activity_at) or now_dt,
                            last_heartbeat_at=self._ts_to_dt(session.last_heartbeat_at),
                            completed_at=self._ts_to_dt(session.completed_at),
                            duration_seconds=float(session.duration_seconds),
                            elapsed_seconds=float(session.elapsed_seconds),
                            steps_total=int(session.steps_total),
                            steps_completed=int(session.steps_completed),
                            completion_percentage=float(session.completion_percentage),
                            items_attempted=int(session.items_attempted),
                            items_correct=int(session.items_correct),
                            items_incorrect=int(session.items_incorrect),
                            retry_count=int(session.retry_count),
                            score=session.score,
                            max_score=session.max_score,
                            accuracy=session.accuracy,
                            error_patterns=list(session.error_patterns or []),
                            interruption_reason=session.interruption_reason,
                            recommendation_id=session.recommendation_id,
                            activity_metrics=copy.deepcopy(dict(session.activity_metrics or {})),
                            created_at=self._ts_to_dt(session.created_at) or now_dt,
                            updated_at=self._ts_to_dt(session.updated_at) or now_dt,
                            idempotency_key=clean_idem,
                        )
                    )
            except IntegrityError as exc:
                raise ValueError(
                    f"CONFLICT: Activity session '{session.session_id}' violates relational/uniqueness constraints."
                ) from exc

            for eid in session.processed_event_ids:
                if eid and str(eid).strip():
                    conn.execute(
                        pg_insert(session_processed_events_table)
                        .values(
                            session_id=session.session_id,
                            event_id=str(eid).strip(),
                            processed_at=now_dt,
                        )
                        .on_conflict_do_nothing(
                            index_elements=[
                                session_processed_events_table.c.session_id,
                                session_processed_events_table.c.event_id,
                            ]
                        )
                    )

            created_row = conn.execute(
                select(activity_sessions_table).where(
                    activity_sessions_table.c.session_id == session.session_id
                )
            ).one()
            return self._hydrate_sessions(conn, [created_row])[0]

    def get_activity_session(self, session_id: str) -> Optional[ActivitySessionRecord]:
        if not session_id:
            return None
        with self._engine.connect() as conn:
            row = conn.execute(
                select(activity_sessions_table).where(
                    activity_sessions_table.c.session_id == session_id
                )
            ).first()
            if row is None:
                return None
            return self._hydrate_sessions(conn, [row])[0]

    def get_activity_session_by_idempotency_key(
        self,
        idempotency_key: str,
    ) -> Optional[ActivitySessionRecord]:
        clean_key = (idempotency_key or "").strip()
        if not clean_key:
            return None
        with self._engine.connect() as conn:
            row = conn.execute(
                select(activity_sessions_table).where(
                    activity_sessions_table.c.idempotency_key == clean_key
                )
            ).first()
            if row is None:
                return None
            return self._hydrate_sessions(conn, [row])[0]

    def get_child_activity_sessions(self, child_id: str) -> List[ActivitySessionRecord]:
        if not child_id:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(activity_sessions_table)
                .where(activity_sessions_table.c.child_id == child_id)
                .order_by(
                    activity_sessions_table.c.started_at.asc(),
                    activity_sessions_table.c.session_id.asc(),
                )
            ).all()
            return self._hydrate_sessions(conn, rows)

    def update_activity_session_progress(
        self,
        session_id: str,
        progress: ActivitySessionProgressRequest,
    ) -> ActivitySessionRecord:
        with self._engine.begin() as conn:
            row = conn.execute(
                select(activity_sessions_table)
                .where(activity_sessions_table.c.session_id == session_id)
                .with_for_update()
            ).first()
            if row is None:
                raise ValueError(f"NOT_FOUND: Session '{session_id}' not found.")

            existing = self._hydrate_sessions(conn, [row])[0]
            if existing.status in (ActivitySessionStatus.COMPLETED, ActivitySessionStatus.ABANDONED):
                raise ValueError(
                    f"Cannot update progress on a terminal session ({existing.status.value})."
                )

            now_ts = self._now_ts()
            now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)

            if progress.event_id:
                clean_event_id = progress.event_id.strip()
                if clean_event_id:
                    inserted_event = conn.execute(
                        pg_insert(session_processed_events_table)
                        .values(
                            session_id=session_id,
                            event_id=clean_event_id,
                            processed_at=now_dt,
                        )
                        .on_conflict_do_nothing(
                            index_elements=[
                                session_processed_events_table.c.session_id,
                                session_processed_events_table.c.event_id,
                            ]
                        )
                        .returning(session_processed_events_table.c.event_id)
                    ).first()
                    if inserted_event is None:
                        return existing

            candidate = existing.model_copy(deep=True)
            candidate.last_activity_at = now_ts
            candidate.updated_at = now_ts

            if progress.is_heartbeat:
                candidate.last_heartbeat_at = now_ts

            if candidate.status == ActivitySessionStatus.STARTED:
                candidate.status = ActivitySessionStatus.IN_PROGRESS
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

            candidate.elapsed_seconds = max(0.0, round(now_ts - candidate.started_at, 2))
            max_active_increment = 30.0
            if progress.active_duration_increment is not None and progress.active_duration_increment > 0:
                bounded_inc = min(progress.active_duration_increment, max_active_increment)
                candidate.duration_seconds = round(candidate.duration_seconds + bounded_inc, 2)
            elif progress.is_heartbeat:
                delta_since_last = max(0.0, now_ts - existing.last_activity_at)
                bounded_inc = min(delta_since_last, max_active_increment)
                candidate.duration_seconds = round(candidate.duration_seconds + bounded_inc, 2)

            if progress.event_id and progress.event_id.strip():
                candidate.processed_event_ids.append(progress.event_id.strip())

            validated = ActivitySessionRecord.model_validate(candidate.model_dump())

            conn.execute(
                update(activity_sessions_table)
                .where(activity_sessions_table.c.session_id == session_id)
                .values(
                    status=validated.status.value,
                    last_activity_at=self._ts_to_dt(validated.last_activity_at),
                    last_heartbeat_at=self._ts_to_dt(validated.last_heartbeat_at),
                    updated_at=self._ts_to_dt(validated.updated_at),
                    interruption_reason=validated.interruption_reason,
                    steps_total=validated.steps_total,
                    steps_completed=validated.steps_completed,
                    completion_percentage=validated.completion_percentage,
                    items_attempted=validated.items_attempted,
                    items_correct=validated.items_correct,
                    items_incorrect=validated.items_incorrect,
                    retry_count=validated.retry_count,
                    score=validated.score,
                    max_score=validated.max_score,
                    accuracy=validated.accuracy,
                    error_patterns=list(validated.error_patterns),
                    activity_metrics=copy.deepcopy(dict(validated.activity_metrics)),
                    elapsed_seconds=validated.elapsed_seconds,
                    duration_seconds=validated.duration_seconds,
                )
            )
            return validated

    def update_activity_session_status(
        self,
        session_id: str,
        new_status: ActivitySessionStatus,
        interruption_reason: Optional[str] = None,
        duration_seconds: Optional[float] = None,
        attempt_id: Optional[str] = None,
    ) -> ActivitySessionRecord:
        with self._engine.begin() as conn:
            row = conn.execute(
                select(activity_sessions_table)
                .where(activity_sessions_table.c.session_id == session_id)
                .with_for_update()
            ).first()
            if row is None:
                raise ValueError(f"NOT_FOUND: Session '{session_id}' not found.")

            existing = self._hydrate_sessions(conn, [row])[0]
            if existing.status == new_status:
                return existing
            if not existing.can_transition_to(new_status):
                raise ValueError(
                    f"INVALID_TRANSITION: Cannot transition session from "
                    f"'{existing.status.value}' to '{new_status.value}'."
                )

            candidate = existing.model_copy(deep=True)
            now_ts = self._now_ts()
            candidate.status = new_status
            candidate.last_activity_at = now_ts
            candidate.updated_at = now_ts
            candidate.elapsed_seconds = max(0.0, round(now_ts - candidate.started_at, 2))

            if duration_seconds is not None and duration_seconds >= 0:
                candidate.duration_seconds = round(duration_seconds, 2)

            if new_status == ActivitySessionStatus.COMPLETED:
                candidate.completed_at = now_ts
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

            conn.execute(
                update(activity_sessions_table)
                .where(activity_sessions_table.c.session_id == session_id)
                .values(
                    status=validated.status.value,
                    last_activity_at=self._ts_to_dt(validated.last_activity_at),
                    updated_at=self._ts_to_dt(validated.updated_at),
                    completed_at=self._ts_to_dt(validated.completed_at),
                    elapsed_seconds=validated.elapsed_seconds,
                    duration_seconds=validated.duration_seconds,
                    steps_completed=validated.steps_completed,
                    completion_percentage=validated.completion_percentage,
                    interruption_reason=validated.interruption_reason,
                )
            )
            return validated

    def complete_activity_session_atomic(
        self,
        *,
        session_id: str,
        complete_req: ActivitySessionCompleteRequest,
        skill: str,
        adaptive_evaluator: Any,
        vision_analyzer: Any = None,
    ) -> Dict[str, Any]:
        with self._engine.begin() as conn:
            row = conn.execute(
                select(activity_sessions_table)
                .where(activity_sessions_table.c.session_id == session_id)
                .with_for_update()
            ).first()
            if row is None:
                raise ValueError(f"NOT_FOUND: Session '{session_id}' not found.")

            child_row = conn.execute(
                select(child_profiles_table).where(
                    child_profiles_table.c.child_id == row.child_id
                )
            ).first()
            if child_row is None:
                raise ValueError(f"NOT_FOUND: Learner profile '{row.child_id}' not found.")
            self._require_active_learner_row(child_row, "completing an activity session")

            existing = self._hydrate_sessions(conn, [row])[0]

            if existing.status == ActivitySessionStatus.COMPLETED:
                attempt_row = conn.execute(
                    select(attempts_table).where(attempts_table.c.session_id == session_id)
                ).first()
                rec_row = (
                    conn.execute(
                        select(adaptive_recommendations_table).where(
                            adaptive_recommendations_table.c.recommendation_id == existing.recommendation_id
                        )
                    ).first()
                    if existing.recommendation_id
                    else None
                )
                return {
                    "already_completed": True,
                    "session": existing,
                    "attempt": self._row_to_attempt(attempt_row) if attempt_row is not None else None,
                    "recommendation": self._row_to_recommendation(rec_row) if rec_row is not None else None,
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

            now_ts = self._now_ts()
            now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)
            elapsed_seconds = max(0.0, round(now_ts - existing.started_at, 2))
            max_tail_increment = 30.0
            tail_delta = min(max(0.0, now_ts - existing.last_activity_at), max_tail_increment)
            active_duration = round(existing.duration_seconds + tail_delta, 2)

            candidate = existing.model_copy(deep=True)
            candidate.status = ActivitySessionStatus.COMPLETED
            candidate.completed_at = now_ts
            candidate.last_activity_at = now_ts
            candidate.updated_at = now_ts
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

            attempt_id = f"att_{uuid.uuid4().hex[:12]}"
            while (
                conn.execute(
                    select(attempts_table.c.attempt_id).where(attempts_table.c.attempt_id == attempt_id)
                ).first()
                is not None
            ):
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
                timestamp=now_ts,
                session_id=session_id,
                assignment_id=existing.assignment_id,
            )

            validated_session = ActivitySessionRecord.model_validate(candidate.model_dump())

            persisted_rec: Optional[AdaptiveRecommendation] = None
            if adaptive_evaluator is not None:
                history_rows = conn.execute(
                    select(attempts_table)
                    .where(attempts_table.c.child_id == existing.child_id)
                    .order_by(attempts_table.c.timestamp.asc(), attempts_table.c.attempt_id.asc())
                ).all()
                history_attempts = [self._row_to_attempt(r) for r in history_rows]
                eval_rec = adaptive_evaluator(
                    child_id=existing.child_id,
                    activity_id=existing.activity_id,
                    skill=skill,
                    current_level=existing.level,
                    current_sub_level=existing.sub_level,
                    attempts_history=history_attempts + [attempt_record],
                )
                if eval_rec is not None:
                    persisted_rec = self._upsert_pending_recommendation(conn, eval_rec)
                    validated_session.recommendation_id = persisted_rec.recommendation_id

            conn.execute(
                update(activity_sessions_table)
                .where(activity_sessions_table.c.session_id == session_id)
                .values(
                    status=validated_session.status.value,
                    completed_at=now_dt,
                    last_activity_at=now_dt,
                    updated_at=now_dt,
                    elapsed_seconds=validated_session.elapsed_seconds,
                    duration_seconds=validated_session.duration_seconds,
                    steps_total=validated_session.steps_total,
                    steps_completed=validated_session.steps_completed,
                    completion_percentage=validated_session.completion_percentage,
                    items_attempted=validated_session.items_attempted,
                    items_correct=validated_session.items_correct,
                    items_incorrect=validated_session.items_incorrect,
                    score=validated_session.score,
                    max_score=validated_session.max_score,
                    accuracy=validated_session.accuracy,
                    error_patterns=list(validated_session.error_patterns),
                    activity_metrics=copy.deepcopy(dict(validated_session.activity_metrics)),
                    recommendation_id=validated_session.recommendation_id,
                )
            )
            conn.execute(
                insert(attempts_table).values(
                    attempt_id=attempt_record.attempt_id,
                    child_id=attempt_record.child_id,
                    activity_id=attempt_record.activity_id,
                    skill=attempt_record.skill,
                    level=attempt_record.level,
                    sub_level=attempt_record.sub_level,
                    accuracy=float(attempt_record.accuracy),
                    time_spent_seconds=float(attempt_record.time_spent_seconds),
                    attempts_count=int(attempt_record.attempts_count),
                    error_patterns=list(attempt_record.error_patterns or []),
                    path_points=(
                        copy.deepcopy(attempt_record.path_points)
                        if attempt_record.path_points is not None
                        else sql_null()
                    ),
                    notes=attempt_record.notes,
                    path_accuracy=attempt_record.path_accuracy,
                    deviation_score=attempt_record.deviation_score,
                    timestamp=now_dt,
                    session_id=attempt_record.session_id,
                    assignment_id=attempt_record.assignment_id,
                )
            )

            return {
                "already_completed": False,
                "session": validated_session,
                "attempt": attempt_record,
                "recommendation": persisted_rec,
            }

    # ── Historical Records and Reporting Bundles ─────────────────────────────

    def add_attempt(self, attempt: AttemptRecord) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                insert(attempts_table).values(
                    attempt_id=attempt.attempt_id,
                    child_id=attempt.child_id,
                    activity_id=attempt.activity_id,
                    skill=attempt.skill,
                    level=attempt.level,
                    sub_level=attempt.sub_level,
                    accuracy=float(attempt.accuracy),
                    time_spent_seconds=float(attempt.time_spent_seconds),
                    attempts_count=int(attempt.attempts_count),
                    error_patterns=list(attempt.error_patterns or []),
                    path_points=(
                        copy.deepcopy(attempt.path_points)
                        if attempt.path_points is not None
                        else sql_null()
                    ),
                    notes=attempt.notes,
                    path_accuracy=attempt.path_accuracy,
                    deviation_score=attempt.deviation_score,
                    timestamp=self._ts_to_dt(attempt.timestamp) or datetime.now(timezone.utc),
                    session_id=attempt.session_id,
                    assignment_id=attempt.assignment_id,
                )
            )

    def get_attempts_for_child(self, child_id: str) -> List[AttemptRecord]:
        if not child_id:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(attempts_table)
                .where(attempts_table.c.child_id == child_id)
                .order_by(attempts_table.c.timestamp.asc(), attempts_table.c.attempt_id.asc())
            ).all()
            return [self._row_to_attempt(r) for r in rows]

    def add_assessment(self, rubric: AssessmentRubricRecord) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                insert(assessments_table).values(
                    assessment_id=rubric.assessment_id,
                    child_id=rubric.child_id,
                    evaluator_id=rubric.evaluator_id,
                    evaluator_role=rubric.evaluator_role.value,
                    attempt_id=rubric.attempt_id,
                    skill=rubric.skill,
                    letter_formation_score=rubric.letter_formation_score,
                    spacing_alignment_score=rubric.spacing_alignment_score,
                    readability_clarity_score=rubric.readability_clarity_score,
                    engagement_focus_score=rubric.engagement_focus_score,
                    behavioral_observations=rubric.behavioral_observations or "",
                    intervention_notes=rubric.intervention_notes or "",
                    timestamp=self._ts_to_dt(rubric.timestamp) or datetime.now(timezone.utc),
                )
            )

    def list_assessments_for_child(self, child_id: str) -> List[AssessmentRubricRecord]:
        if not child_id:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(assessments_table)
                .where(assessments_table.c.child_id == child_id)
                .order_by(assessments_table.c.timestamp.asc(), assessments_table.c.assessment_id.asc())
            ).all()
            return [self._row_to_assessment(r) for r in rows]

    def save_baseline_assessment(
        self,
        sub: BaselineAssessmentSubmission,
    ) -> BaselineAssessmentRecord:
        with self._engine.begin() as conn:
            child_row = conn.execute(
                select(child_profiles_table)
                .where(child_profiles_table.c.child_id == sub.child_id)
                .with_for_update()
            ).first()
            if child_row is None:
                raise ValueError(f"Child profile {sub.child_id} not found")

            strengths: List[str] = []
            difficulties: List[str] = []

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

            pending_recs: List[AdaptiveRecommendation] = []
            if sub.math_score <= 2:
                pending_recs.append(
                    AdaptiveRecommendation(
                        recommendation_id=f"rec_asmt_{uuid.uuid4().hex[:6]}",
                        child_id=sub.child_id,
                        activity_id="math_counting",
                        skill="MATH_COUNTING",
                        current_level="Level 1",
                        current_sub_level=None,
                        recommended_action=RecommendationAction.BRANCH_SUBLEVEL_EASIER,
                        target_level="Level 1",
                        target_sub_level="A",
                        reason=(
                            f"Baseline assessment indicates difficulty with one-to-one counting (Score {sub.math_score}/5). "
                            "Recommending Level 1 Sub-level A with visual counter scaffolding and animal theme."
                        ),
                        metrics_summary={"baseline_score": sub.math_score, "domain": "mathematics"},
                        status=RecommendationStatus.PENDING,
                    )
                )

            if sub.motor_score <= 2:
                pending_recs.append(
                    AdaptiveRecommendation(
                        recommendation_id=f"rec_asmt_{uuid.uuid4().hex[:6]}",
                        child_id=sub.child_id,
                        activity_id="motor_trace",
                        skill="MOTOR_LINE_TRACE",
                        current_level="Level 1",
                        current_sub_level=None,
                        recommended_action=RecommendationAction.BRANCH_SUBLEVEL_EASIER,
                        target_level="Level 1",
                        target_sub_level="A",
                        reason=(
                            f"Baseline assessment indicates fine-motor line deviation (Score {sub.motor_score}/5). "
                            "Recommending supportive shape tracing with wider borders."
                        ),
                        metrics_summary={"baseline_score": sub.motor_score, "domain": "motor_control"},
                        status=RecommendationStatus.PENDING,
                    )
                )

            if sub.literacy_score <= 2:
                pending_recs.append(
                    AdaptiveRecommendation(
                        recommendation_id=f"rec_asmt_{uuid.uuid4().hex[:6]}",
                        child_id=sub.child_id,
                        activity_id="lit_phonics",
                        skill="LIT_PHONICS_SOUNDS",
                        current_level="Level 1",
                        current_sub_level=None,
                        recommended_action=RecommendationAction.MAINTAIN_LEVEL,
                        target_level="Level 1",
                        target_sub_level=None,
                        reason=(
                            f"Baseline assessment indicates letter-sound association support needed (Score {sub.literacy_score}/5). "
                            "Recommending foundational Phonics Explorer."
                        ),
                        metrics_summary={"baseline_score": sub.literacy_score, "domain": "literacy"},
                        status=RecommendationStatus.PENDING,
                    )
                )

            if sub.visual_motor_score <= 2:
                pending_recs.append(
                    AdaptiveRecommendation(
                        recommendation_id=f"rec_asmt_{uuid.uuid4().hex[:6]}",
                        child_id=sub.child_id,
                        activity_id="vm_fish_tap",
                        skill="VISUAL_MOTOR_TRACKING",
                        current_level="Level 1",
                        current_sub_level=None,
                        recommended_action=RecommendationAction.BRANCH_SUBLEVEL_EASIER,
                        target_level="Level 1",
                        target_sub_level="A",
                        reason=(
                            f"Baseline assessment indicates visual tracking support needed (Score {sub.visual_motor_score}/5). "
                            "Recommending Fish Tapping with larger targets and reduced speed."
                        ),
                        metrics_summary={"baseline_score": sub.visual_motor_score, "domain": "visual_motor"},
                        status=RecommendationStatus.PENDING,
                    )
                )

            if not pending_recs:
                pending_recs.append(
                    AdaptiveRecommendation(
                        recommendation_id=f"rec_asmt_{uuid.uuid4().hex[:6]}",
                        child_id=sub.child_id,
                        activity_id="math_money",
                        skill="MATH_CHANGE_CALC",
                        current_level="Level 1",
                        current_sub_level=None,
                        recommended_action=RecommendationAction.MAINTAIN_LEVEL,
                        target_level="Level 1",
                        target_sub_level=None,
                        reason=(
                            "Baseline assessment demonstrates balanced foundational abilities across all domains. "
                            "Recommending practical mathematics store activity."
                        ),
                        metrics_summary={"math": sub.math_score, "literacy": sub.literacy_score},
                        status=RecommendationStatus.PENDING,
                    )
                )

            rec_ids: List[str] = []
            for rec in pending_recs:
                saved_rec = self._upsert_pending_recommendation(conn, rec)
                rec_ids.append(saved_rec.recommendation_id)

            conn.execute(
                update(child_profiles_table)
                .where(child_profiles_table.c.child_id == sub.child_id)
                .values(strengths=strengths, difficulties=difficulties)
            )

            now_ts = self._now_ts()
            now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)
            asmt_id = f"base_asmt_{uuid.uuid4().hex[:6]}"
            while (
                conn.execute(
                    select(baseline_assessments_table.c.assessment_id).where(
                        baseline_assessments_table.c.assessment_id == asmt_id
                    )
                ).first()
                is not None
            ):
                asmt_id = f"base_asmt_{uuid.uuid4().hex[:6]}"

            asmt_record = BaselineAssessmentRecord(
                assessment_id=asmt_id,
                child_id=sub.child_id,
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
                timestamp=now_ts,
            )

            conn.execute(
                insert(baseline_assessments_table).values(
                    assessment_id=asmt_record.assessment_id,
                    status=asmt_record.status,
                    child_id=asmt_record.child_id,
                    evaluator_id=asmt_record.evaluator_id,
                    evaluator_role=asmt_record.evaluator_role.value,
                    math_score=asmt_record.math_score,
                    literacy_score=asmt_record.literacy_score,
                    motor_score=asmt_record.motor_score,
                    visual_motor_score=asmt_record.visual_motor_score,
                    strengths=list(strengths),
                    difficulties=list(difficulties),
                    recommendation_ids=list(rec_ids),
                    observations=asmt_record.observations,
                    timestamp=now_dt,
                )
            )
            return asmt_record

    def list_baselines_for_child(self, child_id: str) -> List[BaselineAssessmentRecord]:
        if not child_id:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(baseline_assessments_table)
                .where(baseline_assessments_table.c.child_id == child_id)
                .order_by(
                    baseline_assessments_table.c.timestamp.asc(),
                    baseline_assessments_table.c.assessment_id.asc(),
                )
            ).all()
            return [self._row_to_baseline(r) for r in rows]

    def add_recommendation(self, rec: AdaptiveRecommendation) -> None:
        with self._engine.begin() as conn:
            self._upsert_pending_recommendation(conn, rec)

    def get_recommendation_by_id(
        self,
        recommendation_id: str,
    ) -> Optional[AdaptiveRecommendation]:
        if not recommendation_id:
            return None
        with self._engine.connect() as conn:
            row = conn.execute(
                select(adaptive_recommendations_table).where(
                    adaptive_recommendations_table.c.recommendation_id == recommendation_id
                )
            ).first()
            return self._row_to_recommendation(row) if row is not None else None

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
        conditions = []
        if child_id is not None:
            conditions.append(adaptive_recommendations_table.c.child_id == child_id)
        elif child_ids is not None:
            ids_list = list(child_ids)
            if not ids_list:
                return []
            conditions.append(adaptive_recommendations_table.c.child_id.in_(ids_list))
        if status:
            conditions.append(adaptive_recommendations_table.c.status == status)

        with self._engine.connect() as conn:
            stmt = select(adaptive_recommendations_table)
            if conditions:
                stmt = stmt.where(and_(*conditions))
            stmt = stmt.order_by(
                adaptive_recommendations_table.c.created_at.asc(),
                adaptive_recommendations_table.c.recommendation_id.asc(),
            )
            return [self._row_to_recommendation(r) for r in conn.execute(stmt)]

    def get_child_report_bundle(self, child_id: str) -> Optional[ChildReportBundle]:
        if not child_id:
            return None
        with self._engine.connect() as conn:
            conn = conn.execution_options(isolation_level="REPEATABLE READ")
            with conn.begin():
                child_row = conn.execute(
                    select(child_profiles_table).where(
                        child_profiles_table.c.child_id == child_id
                    )
                ).first()
                if child_row is None:
                    return None
                child = self._hydrate_children(conn, [child_row])[0]
                session_rows = conn.execute(
                    select(activity_sessions_table)
                    .where(activity_sessions_table.c.child_id == child_id)
                    .order_by(
                        activity_sessions_table.c.started_at.asc(),
                        activity_sessions_table.c.session_id.asc(),
                    )
                ).all()
                sessions = self._hydrate_sessions(conn, session_rows)
                attempts = [
                    self._row_to_attempt(r)
                    for r in conn.execute(
                        select(attempts_table)
                        .where(attempts_table.c.child_id == child_id)
                        .order_by(attempts_table.c.timestamp.asc(), attempts_table.c.attempt_id.asc())
                    )
                ]
                assessments = [
                    self._row_to_assessment(r)
                    for r in conn.execute(
                        select(assessments_table)
                        .where(assessments_table.c.child_id == child_id)
                        .order_by(assessments_table.c.timestamp.asc(), assessments_table.c.assessment_id.asc())
                    )
                ]
                recommendations = [
                    self._row_to_recommendation(r)
                    for r in conn.execute(
                        select(adaptive_recommendations_table)
                        .where(adaptive_recommendations_table.c.child_id == child_id)
                        .order_by(
                            adaptive_recommendations_table.c.created_at.asc(),
                            adaptive_recommendations_table.c.recommendation_id.asc(),
                        )
                    )
                ]
                baselines = [
                    self._row_to_baseline(r)
                    for r in conn.execute(
                        select(baseline_assessments_table)
                        .where(baseline_assessments_table.c.child_id == child_id)
                        .order_by(
                            baseline_assessments_table.c.timestamp.asc(),
                            baseline_assessments_table.c.assessment_id.asc(),
                        )
                    )
                ]
                return ChildReportBundle(
                    child=child,
                    sessions=sessions,
                    attempts=attempts,
                    assessments=assessments,
                    recommendations=recommendations,
                    baselines=baselines,
                )

    def get_admin_overview_bundle(self) -> AdminOverviewBundle:
        with self._engine.connect() as conn:
            conn = conn.execution_options(isolation_level="REPEATABLE READ")
            with conn.begin():
                child_rows = conn.execute(
                    select(child_profiles_table).order_by(child_profiles_table.c.child_id.asc())
                ).all()
                children = {
                    c.child_id: c
                    for c in self._hydrate_children(conn, child_rows)
                }
                session_rows = conn.execute(
                    select(activity_sessions_table).order_by(
                        activity_sessions_table.c.started_at.asc(),
                        activity_sessions_table.c.session_id.asc(),
                    )
                ).all()
                sessions = self._hydrate_sessions(conn, session_rows)
                attempts = [
                    self._row_to_attempt(r)
                    for r in conn.execute(
                        select(attempts_table).order_by(
                            attempts_table.c.timestamp.asc(),
                            attempts_table.c.attempt_id.asc(),
                        )
                    )
                ]
                return AdminOverviewBundle(
                    children=children,
                    sessions=sessions,
                    attempts=attempts,
                )

    # ── Administration and Provisioning ──────────────────────────────────────

    def get_audit_logs(
        self,
        target_id: Optional[str] = None,
        action: Optional[str] = None,
    ) -> List[AuditLogRecord]:
        conditions = []
        if target_id:
            conditions.append(audit_logs_table.c.target_id == target_id)
        if action:
            conditions.append(audit_logs_table.c.action == action)

        with self._engine.connect() as conn:
            stmt = select(audit_logs_table)
            if conditions:
                stmt = stmt.where(and_(*conditions))
            stmt = stmt.order_by(
                audit_logs_table.c.timestamp.desc(),
                audit_logs_table.c.audit_id.desc(),
            )
            return [self._row_to_audit(r) for r in conn.execute(stmt)]

    def upsert_provisioning_operation(
        self,
        op: ProvisioningOperationRecord,
        child_updates: Optional[Dict[str, Any]] = None,
        audit_record: Optional[AuditLogRecord] = None,
    ) -> ProvisioningOperationRecord:
        with self._engine.begin() as conn:
            state_val = op.state.value if hasattr(op.state, "value") else str(op.state)
            created_dt = self._ts_to_dt(op.created_at) or datetime.now(timezone.utc)
            updated_dt = self._ts_to_dt(op.updated_at) or datetime.now(timezone.utc)

            stmt = pg_insert(provisioning_operations_table).values(
                operation_id=op.operation_id,
                child_id=op.child_id,
                learner_login_email=op.learner_login_email,
                firebase_uid=op.firebase_uid,
                state=state_val,
                last_completed_step=op.last_completed_step,
                idempotency_key=op.idempotency_key,
                actor_user_id=op.actor_user_id,
                attempt_count=int(op.attempt_count),
                last_error_code=op.last_error_code,
                sync_pending_reason=op.sync_pending_reason,
                created_at=created_dt,
                updated_at=updated_dt,
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=[provisioning_operations_table.c.operation_id],
                set_={
                    "learner_login_email": op.learner_login_email,
                    "firebase_uid": op.firebase_uid,
                    "state": state_val,
                    "last_completed_step": op.last_completed_step,
                    "actor_user_id": op.actor_user_id,
                    "attempt_count": int(op.attempt_count),
                    "last_error_code": op.last_error_code,
                    "sync_pending_reason": op.sync_pending_reason,
                    "updated_at": updated_dt,
                },
            )
            conn.execute(stmt)

            if child_updates:
                sanitized_updates: Dict[str, Any] = {}
                for k, v in child_updates.items():
                    if k not in _ALLOWED_PROVISIONING_CHILD_UPDATE_COLUMNS:
                        raise ValueError(f"Unsupported child update column '{k}' in provisioning operation.")
                    if k == "auth_provisioning_state":
                        sanitized_updates[k] = v.value if hasattr(v, "value") else str(v)
                    elif k in ("auth_suspended_at", "updated_at") and isinstance(v, (int, float)):
                        sanitized_updates[k] = self._ts_to_dt(float(v))
                    else:
                        sanitized_updates[k] = v
                if sanitized_updates:
                    conn.execute(
                        update(child_profiles_table)
                        .where(child_profiles_table.c.child_id == op.child_id)
                        .values(**sanitized_updates)
                    )

            if audit_record is not None:
                self._insert_audit_log(conn, audit_record)

            return op.model_copy(deep=True)

    def get_latest_provisioning_op(
        self,
        child_id: str,
    ) -> Optional[ProvisioningOperationRecord]:
        if not child_id:
            return None
        with self._engine.connect() as conn:
            row = conn.execute(
                select(provisioning_operations_table)
                .where(provisioning_operations_table.c.child_id == child_id)
                .order_by(
                    provisioning_operations_table.c.updated_at.desc(),
                    provisioning_operations_table.c.created_at.desc(),
                )
                .limit(1)
            ).first()
            return self._row_to_provisioning_op(row) if row is not None else None

    def set_child_auth_suspended(
        self,
        child_id: str,
        suspended: bool,
        reason: Optional[Union[OperationalAuditReason, str]],
        actor: User,
        sync_pending_reason: Optional[str] = None,
    ) -> ChildProfile:
        default_reason = (
            OperationalAuditReason.CHILD_AUTH_SUSPENDED
            if suspended
            else OperationalAuditReason.CHILD_AUTH_REACTIVATED
        )
        normalized_reason = self._normalize_audit_reason(reason, default_reason)

        with self._engine.begin() as conn:
            existing_row = conn.execute(
                select(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .with_for_update()
            ).first()
            if existing_row is None:
                raise ValueError(f"NOT_FOUND:Learner '{child_id}' not found.")

            now_ts = self._now_ts()
            now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)
            old_suspended = bool(existing_row.auth_suspended)

            updates: Dict[str, Any] = {
                "auth_suspended": bool(suspended),
                "auth_sync_pending_reason": sync_pending_reason,
                "updated_by": actor.user_id,
                "updated_at": now_dt,
            }
            if suspended:
                updates["auth_suspended_by"] = actor.user_id
                updates["auth_suspended_at"] = now_dt
                updates["auth_provisioning_state"] = ChildProvisioningState.SUSPENDED.value
            else:
                updates["auth_suspended_by"] = None
                updates["auth_suspended_at"] = None
                if existing_row.auth_provisioning_state == ChildProvisioningState.SUSPENDED.value:
                    has_uid = conn.execute(
                        select(firebase_identities_table.c.firebase_uid).where(
                            firebase_identities_table.c.nirmaan_user_id == child_id
                        )
                    ).scalar_one_or_none()
                    updates["auth_provisioning_state"] = (
                        ChildProvisioningState.ACTIVE.value
                        if has_uid
                        else ChildProvisioningState.NOT_PROVISIONED.value
                    )

            conn.execute(
                update(child_profiles_table)
                .where(child_profiles_table.c.child_id == child_id)
                .values(**updates)
            )
            action = "CHILD_AUTH_SUSPENDED" if suspended else "CHILD_AUTH_REACTIVATED"
            self._insert_audit_log(
                conn,
                AuditLogRecord(
                    audit_id=f"audit_{uuid.uuid4().hex[:8]}",
                    timestamp=now_ts,
                    actor_user_id=actor.user_id,
                    actor_role=actor.role.value,
                    action=action,
                    target_type="ChildProfile",
                    target_id=child_id,
                    changed_fields=["auth_suspended", "auth_provisioning_state"],
                    assignment_changes={"auth_suspended": {"old": old_suspended, "new": bool(suspended)}},
                    reason=normalized_reason,
                ),
            )
            updated_row = conn.execute(
                select(child_profiles_table).where(child_profiles_table.c.child_id == child_id)
            ).one()
            return self._hydrate_children(conn, [updated_row])[0]

    def update_recommendation_status(
        self,
        rec_id: str,
        status: RecommendationStatus,
        reviewer_id: str,
        new_target_level: Optional[str] = None,
    ) -> Optional[AdaptiveRecommendation]:
        with self._engine.begin() as conn:
            rec_row = conn.execute(
                select(adaptive_recommendations_table)
                .where(adaptive_recommendations_table.c.recommendation_id == rec_id)
                .with_for_update()
            ).first()
            if rec_row is None:
                return None

            if rec_row.status == status.value and (not new_target_level or rec_row.target_level == new_target_level):
                return self._row_to_recommendation(rec_row)

            now_ts = self._now_ts()
            now_dt = self._ts_to_dt(now_ts) or datetime.now(timezone.utc)
            target_level = new_target_level or rec_row.target_level

            if status in (RecommendationStatus.APPROVED, RecommendationStatus.MODIFIED):
                child_row = conn.execute(
                    select(child_profiles_table)
                    .where(child_profiles_table.c.child_id == rec_row.child_id)
                    .with_for_update()
                ).first()
                if child_row is not None:
                    self._require_active_learner_row(child_row, "approving or syncing adaptive recommendations")

                    if rec_row.activity_id in PHASE3_ASSIGNABLE_ACTIVITY_IDS:
                        reviewer_row = conn.execute(
                            select(users_table.c.role).where(users_table.c.user_id == reviewer_id)
                        ).first()
                        reviewer_role = reviewer_row.role if reviewer_row is not None else "teacher"
                        self._upsert_assignment_in_tx(
                            conn,
                            child_id=rec_row.child_id,
                            activity_id=rec_row.activity_id,
                            level=target_level,
                            sub_level=rec_row.target_sub_level,
                            actor_id=reviewer_id,
                            actor_role=reviewer_role,
                            source="ADAPTIVE_APPROVED",
                            source_recommendation_id=rec_id,
                            status="ACTIVE",
                            now_ts=now_ts,
                        )
                        conn.execute(
                            update(child_profiles_table)
                            .where(child_profiles_table.c.child_id == rec_row.child_id)
                            .values(updated_by=reviewer_id, updated_at=now_dt)
                        )

            conn.execute(
                update(adaptive_recommendations_table)
                .where(adaptive_recommendations_table.c.recommendation_id == rec_id)
                .values(
                    status=status.value,
                    reviewed_by=reviewer_id,
                    reviewed_at=now_dt,
                    target_level=target_level,
                )
            )
            updated_rec = conn.execute(
                select(adaptive_recommendations_table).where(
                    adaptive_recommendations_table.c.recommendation_id == rec_id
                )
            ).one()
            return self._row_to_recommendation(updated_rec)
