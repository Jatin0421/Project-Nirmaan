"""
Session Tracker Service for Project Nirmaan — Phase 4.
Centralizes session lifecycle management, authoritative timestamping,
state machine transition validation, progress checkpointing, and idempotency.

Preserves strict isolation from the adaptive engine:
Incomplete, abandoned, and interrupted sessions NEVER pollute db.attempts
or trigger adaptive difficulty adjustments.
"""

import logging
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional, Any, Union

logger = logging.getLogger("nirmaan.session_tracker")

from app.models.schemas import (
    ActivitySessionRecord,
    ActivitySessionStatus,
    ActivitySessionStartRequest,
    ActivitySessionApiStartRequest,
    ActivitySessionProgressRequest,
    ActivitySessionCompleteRequest,
    ChildProvisioningState,
)
from app.services.database import Database, PHASE3_ASSIGNABLE_ACTIVITY_IDS
from app.services.db_factory import get_repository
from app.services.json_repository import JsonDatabaseRepository
from app.services.repository import DatabaseRepository

ACTIVITY_SKILL_MAP: Dict[str, str] = {
    "math_counting": "MATH_COUNTING",
    "math_money": "MATH_CHANGE_CALC",
    "lit_phonics": "LIT_PHONICS_SOUNDS",
    "motor_trace": "MOTOR_LINE_TRACE",
    "vm_fish_tap": "VISUAL_MOTOR_TRACKING",
    "mem_cards": "COGNITIVE_WORKING_MEMORY",
}


class SessionTrackerService:
    """Service encapsulating business logic for child activity session lifecycle."""

    def __init__(
        self,
        db_instance: Optional[Union[Database, DatabaseRepository]] = None,
        *,
        repository: Optional[DatabaseRepository] = None,
        event_bus: Optional[Any] = None,
    ):
        self._explicit_backend = repository if repository is not None else db_instance
        self._event_bus = event_bus

    @property
    def event_bus(self) -> Any:
        if self._event_bus is not None:
            return self._event_bus
        from app.services.event_bus import event_bus
        return event_bus

    @property
    def _repo(self) -> DatabaseRepository:
        return get_repository(self._explicit_backend)

    @property
    def repository(self) -> DatabaseRepository:
        return self._repo

    @property
    def database(self) -> Any:
        repo = self._repo
        if isinstance(repo, JsonDatabaseRepository):
            return repo.raw_database
        return repo

    @property
    def _db(self) -> Any:
        # Compatibility shim for legacy Phase 4 QA tests that inspect tracker._db directly.
        return self.database

    def start_session(
        self,
        child_id: str,
        request: ActivitySessionStartRequest,
        actor_user_id: Optional[str] = None,
    ) -> ActivitySessionRecord:
        """
        Create a new activity session or return an existing session idempotently.
        
        Rules:
        - Authenticated learner identity is enforced.
        - Child profile must exist and must be active.
        - Activity ID must be valid and assignable.
        - Idempotency key prevents duplicate session creation on retries.
        - Initial status is always STARTED.
        - Start timestamp is generated authoritatively on the server.
        """
        cid = (child_id or "").strip()
        if not cid:
            raise ValueError("child_id must not be empty.")

        # Ensure learner profile exists and is active
        child = self._repo.get_child_profile(cid)
        if not child:
            raise ValueError(f"NOT_FOUND: Learner profile '{cid}' not found.")
        if not child.is_active:
            raise ValueError(
                f"FORBIDDEN: Learner profile '{cid}' has been deactivated. "
                "New activity sessions cannot be started."
            )

        # Activity verification
        act_id = (request.activity_id or "").strip()
        if not act_id:
            raise ValueError("activity_id must not be empty.")
        if act_id not in PHASE3_ASSIGNABLE_ACTIVITY_IDS:
            raise ValueError(
                f"INVALID_ACTIVITY: Activity '{act_id}' is not recognized or assignable."
            )

        # Idempotency check: if an idempotency_key is supplied, check for existing sessions
        if request.idempotency_key:
            clean_key = request.idempotency_key.strip()
            existing = self._repo.get_activity_session_by_idempotency_key(clean_key)
            if existing is not None:
                # Key matches: check child_id
                if existing.child_id != cid:
                    raise ValueError(
                        f"CONFLICT: Idempotency key '{clean_key}' belongs to another learner."
                    )
                # Check activity_id
                if existing.activity_id != act_id:
                    raise ValueError(
                        f"CONFLICT: Idempotency key '{clean_key}' was reused for a different activity "
                        f"('{existing.activity_id}' vs '{act_id}')."
                    )
                # Check assignment_id
                if (existing.assignment_id or None) != (request.assignment_id or None):
                    raise ValueError(
                        f"CONFLICT: Idempotency key '{clean_key}' was reused for a different assignment "
                        f"('{existing.assignment_id}' vs '{request.assignment_id}')."
                    )
                # Safe idempotent return of existing session
                return existing

        now = datetime.now(timezone.utc).timestamp()
        session_id = f"sess_{uuid.uuid4().hex}"

        new_session = ActivitySessionRecord(
            session_id=session_id,
            child_id=cid,
            assignment_id=request.assignment_id,
            activity_id=act_id,
            level=request.level or "Level 1",
            sub_level=request.sub_level,
            status=ActivitySessionStatus.STARTED,
            started_at=now,
            last_activity_at=now,
            duration_seconds=0.0,
            elapsed_seconds=0.0,
            steps_total=request.steps_total or 0,
            steps_completed=0,
            completion_percentage=0.0,
            items_attempted=0,
            items_correct=0,
            items_incorrect=0,
            retry_count=0,
            score=None,
            max_score=request.max_score,
            accuracy=None,
            error_patterns=[],
            interruption_reason=None,
            attempt_id=None,
            created_at=now,
            updated_at=now,
            idempotency_key=request.idempotency_key.strip() if request.idempotency_key else None,
            processed_event_ids=[],
        )

        return self._repo.create_activity_session(new_session)

    def record_progress(
        self,
        session_id: str,
        progress: ActivitySessionProgressRequest,
        authenticated_child_id: Optional[str] = None,
    ) -> ActivitySessionRecord:
        """
        Record a progress checkpoint for an active session.

        Rules:
        - Authenticated child may only update their own session.
        - Terminal sessions (COMPLETED, ABANDONED) reject progress updates.
        - Duplicate event_id requests are handled idempotently.
        - Automatically transitions STARTED -> IN_PROGRESS on first progress event.
        - Automatically resumes INTERRUPTED -> IN_PROGRESS.
        """
        session = self._repo.get_activity_session(session_id)
        if not session:
            raise ValueError(f"NOT_FOUND: Session '{session_id}' not found.")

        if authenticated_child_id and session.child_id != authenticated_child_id.strip():
            raise ValueError(
                f"FORBIDDEN: Learner '{authenticated_child_id}' is not authorized to "
                f"update session '{session_id}'."
            )

        return self._repo.update_activity_session_progress(session_id, progress)

    def update_session_status(
        self,
        session_id: str,
        new_status: ActivitySessionStatus,
        interruption_reason: Optional[str] = None,
        duration_seconds: Optional[float] = None,
        attempt_id: Optional[str] = None,
        authenticated_child_id: Optional[str] = None,
    ) -> ActivitySessionRecord:
        """
        Transition an activity session to a new lifecycle state.

        Rules:
        - Authenticated child may only transition their own session.
        - State transitions are strictly validated against ALLOWED_SESSION_TRANSITIONS.
        - COMPLETED and ABANDONED states are terminal.
        - INTERRUPTED sessions may transition to IN_PROGRESS (safe resume).
        - Attempt ID is associated only upon COMPLETED state.
        """
        session = self._repo.get_activity_session(session_id)
        if not session:
            raise ValueError(f"NOT_FOUND: Session '{session_id}' not found.")

        if authenticated_child_id and session.child_id != authenticated_child_id.strip():
            raise ValueError(
                f"FORBIDDEN: Learner '{authenticated_child_id}' is not authorized to "
                f"transition session '{session_id}'."
            )

        return self._repo.update_activity_session_status(
            session_id=session_id,
            new_status=new_status,
            interruption_reason=interruption_reason,
            duration_seconds=duration_seconds,
            attempt_id=attempt_id,
        )

    def get_session(
        self,
        session_id: str,
        authenticated_child_id: Optional[str] = None,
    ) -> Optional[ActivitySessionRecord]:
        """Fetch a session by ID with optional learner ownership isolation."""
        session = self._repo.get_activity_session(session_id)
        if not session:
            return None
        if authenticated_child_id and session.child_id != authenticated_child_id.strip():
            raise ValueError(
                f"FORBIDDEN: Learner '{authenticated_child_id}' is not authorized to "
                f"view session '{session_id}'."
            )
        return session

    def _require_eligible_child(self, child_id: str) -> Any:
        cid = (child_id or "").strip()
        if not cid:
            raise ValueError("UNAUTHORIZED: Authenticated learner identity is missing.")
        child = self._repo.get_child_profile(cid)
        if not child:
            raise ValueError(f"NOT_FOUND: Learner profile '{cid}' not found.")
        if not child.is_active:
            raise ValueError(
                f"INACTIVE_LEARNER: Learner profile '{cid}' has been deactivated."
            )
        if child.auth_suspended:
            raise ValueError(
                "FORBIDDEN: Learner sign-in access is currently suspended."
            )
        if child.auth_provisioning_state == ChildProvisioningState.PENDING_ACTIVATION:
            raise ValueError(
                "FORBIDDEN: Learner account activation must be completed before starting or updating activities."
            )
        return child

    def start_authorized_child_session(
        self,
        child_id: str,
        request: ActivitySessionApiStartRequest,
    ) -> ActivitySessionRecord:
        """
        Validate assignment ownership/parameters and start an activity session
        using only the Firebase-authenticated child_id.
        """
        cid = (child_id or "").strip()
        if request.child_id is not None and request.child_id.strip() != cid:
            raise ValueError(
                "FORBIDDEN: Clients cannot specify or substitute another learner's child_id."
            )

        child = self._require_eligible_child(cid)
        act_id = (request.activity_id or "").strip()
        if act_id not in PHASE3_ASSIGNABLE_ACTIVITY_IDS or self._repo.get_activity_metadata(act_id) is None:
            raise ValueError(
                f"INVALID_ACTIVITY: Activity '{act_id}' is not supported for child assignment."
            )

        normalized_assignments = self._repo.list_child_assignments(cid)

        matched_assignment: Optional[Dict[str, Any]] = None
        if request.assignment_id:
            for item in normalized_assignments:
                if item.get("assignment_id") == request.assignment_id:
                    matched_assignment = item
                    break
            if not matched_assignment:
                raise ValueError(
                    "FORBIDDEN: Requested assignment is not assigned to this learner."
                )
            if matched_assignment.get("status", "ACTIVE") != "ACTIVE":
                raise ValueError(
                    f"CONFLICT: Assignment '{request.assignment_id}' is not active "
                    f"(status: {matched_assignment.get('status')})."
                )
            if matched_assignment.get("activity_id") != act_id:
                raise ValueError(
                    f"CONFLICT: Assignment '{request.assignment_id}' is for activity "
                    f"'{matched_assignment.get('activity_id')}', not '{act_id}'."
                )
        else:
            for item in normalized_assignments:
                if (
                    item.get("activity_id") == act_id
                    and item.get("status", "ACTIVE") == "ACTIVE"
                ):
                    matched_assignment = item
                    break
            if not matched_assignment:
                raise ValueError(
                    f"FORBIDDEN: Activity '{act_id}' is not actively assigned to this learner."
                )

        assigned_level = matched_assignment.get("level") or "Level 1"
        assigned_sub_level = matched_assignment.get("sub_level") or None

        if request.level is not None and request.level.strip() != assigned_level:
            raise ValueError(
                f"CONFLICT: Requested level '{request.level.strip()}' does not match "
                f"active assignment level '{assigned_level}'."
            )
        if "sub_level" in request.model_fields_set or request.sub_level is not None:
            requested_sub = request.sub_level.strip() if isinstance(request.sub_level, str) and request.sub_level.strip() else None
            if requested_sub != assigned_sub_level:
                raise ValueError(
                    f"CONFLICT: Requested sub_level '{requested_sub}' does not match "
                    f"active assignment sub_level '{assigned_sub_level}'."
                )

        internal_req = ActivitySessionStartRequest(
            child_id=cid,
            activity_id=act_id,
            assignment_id=matched_assignment["assignment_id"],
            level=assigned_level,
            sub_level=assigned_sub_level,
            idempotency_key=request.idempotency_key,
            steps_total=request.steps_total,
            max_score=request.max_score,
        )
        return self.start_session(child_id=cid, request=internal_req, actor_user_id=cid)

    def _get_owned_session_for_child(self, session_id: str, authenticated_child_id: str) -> ActivitySessionRecord:
        session = self._repo.get_activity_session(session_id)
        if not session:
            raise ValueError("NOT_FOUND: Activity session not found.")
        if session.child_id != (authenticated_child_id or "").strip():
            # Generic message to avoid leaking whether another learner's session exists
            raise ValueError("FORBIDDEN: Access denied for this activity session.")
        return session

    def record_authorized_progress(
        self,
        session_id: str,
        authenticated_child_id: str,
        progress: ActivitySessionProgressRequest,
    ) -> ActivitySessionRecord:
        """Verify learner eligibility + session ownership and record progress idempotently."""
        self._require_eligible_child(authenticated_child_id)
        self._get_owned_session_for_child(session_id, authenticated_child_id)
        return self._repo.update_activity_session_progress(session_id, progress)

    def record_heartbeat(
        self,
        session_id: str,
        authenticated_child_id: str,
        event_id: Optional[str] = None,
    ) -> ActivitySessionRecord:
        """Verify learner eligibility + session ownership and update server heartbeat safely."""
        self._require_eligible_child(authenticated_child_id)
        self._get_owned_session_for_child(session_id, authenticated_child_id)
        heartbeat_prog = ActivitySessionProgressRequest(
            is_heartbeat=True,
            event_id=event_id,
        )
        return self._repo.update_activity_session_progress(session_id, heartbeat_prog)

    def complete_session(
        self,
        session_id: str,
        authenticated_child_id: str,
        complete_req: ActivitySessionCompleteRequest,
        adaptive_evaluator: Any,
        vision_analyzer: Any = None,
    ) -> Dict[str, Any]:
        """Verify ownership/eligibility and atomically complete session + attempt + adaptive eval."""
        self._require_eligible_child(authenticated_child_id)
        session = self._get_owned_session_for_child(session_id, authenticated_child_id)
        skill = ACTIVITY_SKILL_MAP.get(session.activity_id, session.activity_id.upper())

        # 1. Atomic database persistence boundary
        # If persistence, transaction, or evaluation fails, it raises and rolls back here;
        # zero events are published on failure.
        result = self._repo.complete_activity_session_atomic(
            session_id=session_id,
            complete_req=complete_req,
            skill=skill,
            adaptive_evaluator=adaptive_evaluator,
            vision_analyzer=vision_analyzer,
        )

        # 2. Dispatch real-time invalidation event ONLY after confirmed first-time persistence
        already_completed = bool(result.get("already_completed", False))
        if not already_completed:
            saved_session: ActivitySessionRecord = result["session"]
            try:
                from app.services.event_bus import resolve_learner_event_recipients
                recipients = resolve_learner_event_recipients(
                    self._repo,
                    saved_session.child_id,
                    include_admins=True,
                )
                payload = {
                    "event_type": "activity_completed",
                    "child_id": saved_session.child_id,
                    "activity_id": saved_session.activity_id,
                    "session_id": saved_session.session_id,
                    "assignment_id": saved_session.assignment_id,
                    "status": ActivitySessionStatus.COMPLETED.value,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
                self.event_bus.publish(
                    event="learner_progress_updated",
                    data=payload,
                    recipient_user_ids=recipients,
                    event_id=f"evt_comp_{saved_session.session_id}",
                )
            except Exception as exc:
                # Crucial Isolation Guard: EventBus failure must NEVER undo a committed database transaction
                logger.warning(
                    "Real-time event publication failed for completed session %s: %s",
                    session_id,
                    exc,
                )

        return result

    def end_session(
        self,
        session_id: str,
        authenticated_child_id: str,
        outcome: ActivitySessionStatus,
        reason: Optional[str] = None,
    ) -> ActivitySessionRecord:
        """Transition an active session cleanly to ABANDONED or INTERRUPTED without an attempt."""
        if outcome not in (ActivitySessionStatus.ABANDONED, ActivitySessionStatus.INTERRUPTED):
            raise ValueError("Outcome must be ABANDONED or INTERRUPTED.")
        self._require_eligible_child(authenticated_child_id)
        existing_session = self._get_owned_session_for_child(session_id, authenticated_child_id)

        # Check whether a genuine status transition will occur (avoid duplicate events on replayed requests)
        transitioned = (existing_session.status != outcome)
        clean_reason = reason.strip() if isinstance(reason, str) and reason.strip() else None

        # 1. Atomic database persistence boundary
        updated_session = self._repo.update_activity_session_status(
            session_id=session_id,
            new_status=outcome,
            interruption_reason=clean_reason,
        )

        # 2. Dispatch real-time invalidation event ONLY on genuine persisted status transition
        if transitioned:
            try:
                from app.services.event_bus import resolve_learner_event_recipients
                recipients = resolve_learner_event_recipients(
                    self._repo,
                    updated_session.child_id,
                    include_admins=True,
                )
                payload = {
                    "event_type": "learner_session_ended",
                    "child_id": updated_session.child_id,
                    "activity_id": updated_session.activity_id,
                    "session_id": updated_session.session_id,
                    "assignment_id": updated_session.assignment_id,
                    "status": updated_session.status.value,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
                self.event_bus.publish(
                    event="learner_session_ended",
                    data=payload,
                    recipient_user_ids=recipients,
                    event_id=f"evt_end_{updated_session.session_id}_{updated_session.status.value.lower()}",
                )
            except Exception as exc:
                # Crucial Isolation Guard: EventBus failure must NEVER undo a committed database transaction
                logger.warning(
                    "Real-time event publication failed for ended session %s: %s",
                    session_id,
                    exc,
                )

        return updated_session

    def get_child_sessions(self, child_id: str) -> List[ActivitySessionRecord]:
        """Fetch all sessions for a learner, ordered chronologically."""
        return self._repo.get_child_activity_sessions(child_id)


# Module-level default singleton (dynamically resolves active repository backend)
session_tracker = SessionTrackerService()

