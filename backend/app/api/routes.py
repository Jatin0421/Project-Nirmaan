
"""
Unified REST API routes for Project Nirmaan.
Exposes modular endpoints for Auth, Child Profiles, Activities, Attempts,
Adaptive Engine, OpenCV Vision, Assessments, and Reports.

Authentication Architecture (Firebase):
  - Browser sends Firebase ID token as: Authorization: Bearer <firebase_id_token>
  - FastAPI extracts the token from the Authorization header
  - Firebase Admin SDK verifies the token cryptographically
  - After verification, the trusted Firebase UID is used to look up the
    Nirmaan user profile and role from the backend data store
  - The browser/frontend is NEVER the authority for role or authorization
  - Role from Firebase custom claims is used if available; falls back to
    the Nirmaan user database matched by Firebase UID

Role Authorization:
  - child      : own profile, own attempts, own assignments only
  - teacher    : authorized children's academic data
  - therapist  : authorized children's therapeutic data
  - parent     : own child's data only
  - admin      : full platform access
"""

import asyncio
import os
from fastapi import APIRouter, HTTPException, Query, Header, Depends, Request
from fastapi.responses import StreamingResponse
from typing import List, Optional, Dict, Any
import logging
import time
import uuid

logger = logging.getLogger("nirmaan.api")

try:
    import firebase_admin
    from firebase_admin import auth as firebase_auth
except ImportError:
    firebase_admin = None
    firebase_auth = None

from app.models.schemas import (
    User, UserRole, UserDirectoryEntry, ChildProfile,
    ChildStaffProfile, ChildParentProfile, ChildLearnerProfile, ChildProfileProjection,
    ChildGoal, AttemptSubmission, AttemptRecord,
    AdaptiveRecommendation, RecommendationStatus,
    AssessmentRubricSubmission, AssessmentRubricRecord,
    VisionTraceRequest, VisionTraceResponse, LogoutRequest,
    ChildCreateRequest, ChildUpdateRequest, ChildAssignmentUpdateRequest,
    ChildStatusUpdateRequest, AuditLogRecord,
    BaselineAssessmentSubmission, BaselineAssessmentRecord,
    RegistrationRequest, RegistrationResponse,
    RegistrationRequestRecord, RegistrationDecisionResponse, RegistrationRejectRequest,
    ChildProvisioningState, ChildProvisionAuthRequest, ChildAuthSuspensionRequest,
    ChildProvisionAuthResponse, ChildActivationResponse,
    AssignmentCreateRequest, AssignmentUpdateRequest,
    ChildGoalCreateRequest, ChildGoalUpdateRequest,
    ActivitySessionRecord, ActivitySessionStatus,
    ActivitySessionApiStartRequest, ActivitySessionProgressRequest,
    ActivitySessionHeartbeatRequest, ActivitySessionCompleteRequest,
    ActivitySessionEndRequest, ActivityContentResponse,
)
from app.services.database import db, LiveDatabaseWriteBlockedError, PHASE3_ASSIGNABLE_ACTIVITY_IDS
from app.services.catalog import (
    get_catalog_content_bank,
    get_catalog_activity_metadata,
    is_difficulty_combination_supported,
)
from app.services.db_factory import get_repository
from app.services.repository import DatabaseRepository
from app.services.reporting import (
    build_admin_overview_report,
    build_child_report,
    parse_date_range,
)
from app.services.session_tracker import SessionTrackerService
from app.services.vision_tracker import vision_tracker
from app.services.adaptive_engine import adaptive_engine
from app.services.admin_approval import (
    list_registration_requests,
    approve_registration_transaction,
    reject_registration_transaction,
)
from app.services.child_provisioning import (
    provision_or_reconcile_child_account,
    request_child_recovery_email,
    activate_child_account_from_token,
    sync_child_firebase_disable_status,
)

api_router = APIRouter(prefix="/api")


def _get_repository() -> DatabaseRepository:
    """Resolve the active persistence repository while preserving test `routes.db` monkeypatches."""
    return get_repository(db)


# ── AUTHENTICATION & AUTHORIZATION HELPERS ───────────────────────────────────

def _verify_firebase_token(authorization: Optional[str]) -> Dict[str, Any]:
    """
    Verify a Firebase ID token from the Authorization header.
    Returns the decoded token payload containing uid, email, and claims.
    Raises HTTP 401 on authentication failure.

    FIX:
    Check Firebase Admin SDK initialization at request time,
    instead of caching initialization status during module import.
    """
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Please provide a valid Firebase ID token."
        )

    id_token = authorization.split("Bearer ", 1)[1].strip()

    if not id_token:
        raise HTTPException(
            status_code=401,
            detail="Empty authentication token."
        )

    # FIX: Dynamic Firebase initialization check.
    if (
        firebase_admin is None
        or firebase_auth is None
        or not firebase_admin._apps
    ):
        raise HTTPException(
            status_code=503,
            detail=(
                "Authentication service is not configured. "
                "Firebase Admin SDK credentials are required. "
                "Please contact your system administrator."
            )
        )

    try:
        decoded_token = firebase_auth.verify_id_token(id_token, check_revoked=True)
        return decoded_token

    except firebase_auth.ExpiredIdTokenError:
        raise HTTPException(
            status_code=401,
            detail="Session expired. Please sign in again."
        )

    except firebase_auth.RevokedIdTokenError:
        raise HTTPException(
            status_code=401,
            detail="Session revoked. Please sign in again."
        )

    
    except Exception as e:
        logger.warning("Firebase token verification failed error_type=%s", type(e).__name__)
        raise HTTPException(
            status_code=401,
            detail="Invalid authentication token. Please sign in again."
        )


def _resolve_nirmaan_user(decoded_token: Dict[str, Any]) -> User:
    """
    Resolve the Nirmaan user profile from a verified Firebase decoded token.

    Lookup:
      1. Firebase UID match in db.firebase_uid_map
      2. Unmapped UID -> 401

    Role resolution order:
      1. Custom claim from Firebase ID token
      2. Nirmaan database role for the matched user
    """
    uid = decoded_token.get("uid", "")

    repo = _get_repository()
    user = None

    if uid:
        nirmaan_id = repo.get_nirmaan_user_id_by_firebase_uid(uid)

        if nirmaan_id:
            user = repo.get_user_by_id(nirmaan_id)

    if not user:
        raise HTTPException(
            status_code=401,
            detail=(
                "Your account is not configured in Nirmaan. "
                "Please contact your administrator."
            )
        )

    if user.role == UserRole.CHILD:
        child_profile = repo.get_child_profile(user.user_id)
        if child_profile and (not child_profile.is_active or child_profile.auth_suspended):
            raise HTTPException(
                status_code=403,
                detail="Access forbidden: This learner account is currently inactive or suspended."
            )

    # Use the trusted Firebase custom claim when valid.
    claim_role = decoded_token.get("role")

    if claim_role and claim_role in [r.value for r in UserRole]:
        # Safeguard 12: Prevent unapproved privilege escalation to ADMIN via custom claim
        if user.role != UserRole.ADMIN and claim_role == UserRole.ADMIN.value:
            claim_role = None
        else:
            return User(
                user_id=user.user_id,
                full_name=user.full_name,
                email=user.email,
                role=UserRole(claim_role),
                created_at=user.created_at,
            )

    return user



def get_current_user(
    authorization: Optional[str] = Header(None),
    request: Request = None,
) -> User:
    logger.debug(
        "Auth context verification bearer_present=%s",
        bool(authorization and authorization.startswith("Bearer ")),
    )
    decoded = _verify_firebase_token(authorization)
    logger.debug("Firebase token verified successfully")
    if request is not None and hasattr(request, "state"):
        try:
            request.state.firebase_token_exp = decoded.get("exp")
            request.state.firebase_claims = decoded
        except Exception:
            pass
    return _resolve_nirmaan_user(decoded)


def require_roles(*allowed_roles: UserRole):
    """
    Enforce role-based authorization.
    Returns HTTP 403 when access is not permitted.
    """
    def role_dependency(
        current_user: User = Depends(get_current_user)
    ) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=403,
                detail=(
                    "Access forbidden: Your role does not have "
                    "permission for this action."
                )
            )

        return current_user

    return role_dependency


# ── AUTH ENDPOINTS ────────────────────────────────────────────────────────────

@api_router.get("/auth/me")
def get_current_authenticated_user(
    current_user: User = Depends(get_current_user)
):
    """
    Validate Firebase authentication and return the Nirmaan user profile.
    """
    payload = {
        "user": current_user,
        "role": current_user.role
    }
    if current_user.role == UserRole.CHILD:
        child = _get_repository().get_child_profile(current_user.user_id)
        if child:
            payload["auth_provisioning_state"] = child.auth_provisioning_state.value
            payload["auth_suspended"] = child.auth_suspended
    return payload


@api_router.post(
    "/auth/child/activate",
    response_model=ChildActivationResponse
)
def activate_child_account(
    authorization: Optional[str] = Header(None)
):
    """
    Backend-controlled learner activation after first password setup / sign-in.
    Requires fresh Firebase ID token (checked for revocation and recent auth_time).
    """
    return activate_child_account_from_token(authorization)


@api_router.post("/auth/logout")
def logout(
    body: Optional[LogoutRequest] = None,
    revoke_all_sessions: bool = Query(False),
    authorization: Optional[str] = Header(None),
):
    """
    Verify the caller's Firebase ID token and optionally revoke refresh tokens
    across all sessions when `revoke_all_sessions=true` is explicitly requested.
    Default behavior (`revoke_all_sessions=false`) preserves single-device sign-out.
    """
    decoded_token = _verify_firebase_token(authorization)
    should_revoke_all = bool(
        revoke_all_sessions or (body.revoke_all_sessions if body is not None else False)
    )
    if should_revoke_all:
        uid = decoded_token.get("uid")
        if not uid:
            raise HTTPException(
                status_code=401,
                detail="Authentication token missing user identifier.",
            )
        try:
            firebase_auth.revoke_refresh_tokens(uid)
        except Exception as exc:
            logger.error("Firebase refresh token revocation failed error_type=%s", type(exc).__name__)
            raise HTTPException(
                status_code=503,
                detail="Unable to revoke active sessions right now.",
            )
    return {
        "status": "success",
        "message": "Logged out successfully",
        "revoked_all_sessions": should_revoke_all,
    }


# ── REGISTRATION ENDPOINT ─────────────────────────────────────────────────────

# Roles that are permitted for self-registration.
# Admin and Child are intentionally excluded.
_REGISTERABLE_ROLES = {"teacher", "therapist", "parent"}


@api_router.post("/auth/register", response_model=RegistrationResponse)
def register_new_user(
    body: RegistrationRequest,
    authorization: Optional[str] = Header(None),
):
    """
    Phase 1: Self-registration for Teacher, Therapist, and Parent roles.

    Security model:
      1. The frontend first creates a Firebase Auth account and gets an ID token.
      2. The ID token is sent as a Bearer token — verified here by Firebase Admin SDK.
      3. After verification, a Firestore profile is created with accountStatus=pending.
      4. No role claims are granted; the user cannot log in until an admin approves.
      5. Admin and Child self-registration are blocked.
      6. Duplicate UIDs are blocked (idempotent safe retry allowed for same UID).
    """

    # -- 1. Verify Firebase ID token (raises HTTP 401 on failure)
    decoded_token = _verify_firebase_token(authorization)
    uid = decoded_token.get("uid", "")
    token_email = decoded_token.get("email", "").lower()

    # -- 2. Validate requested role
    requested_role = (body.requested_role or "").strip().lower()
    if requested_role not in _REGISTERABLE_ROLES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Role '{body.requested_role}' is not available for self-registration. "
                "Only 'teacher', 'therapist', and 'parent' may self-register."
            )
        )

    # -- 3. Validate full name
    full_name = (body.full_name or "").strip()
    if len(full_name) < 2:
        raise HTTPException(
            status_code=400,
            detail="Full name must be at least 2 characters."
        )

    # -- 4. Validate email consistency (token email must match submitted email)
    submitted_email = (body.email or "").strip().lower()
    if token_email and submitted_email and token_email != submitted_email:
        raise HTTPException(
            status_code=400,
            detail="Email address does not match the authenticated Firebase account."
        )

    # -- 5. Persist pending profile in Firestore (if Firestore is available)
    try:
        from firebase_admin import firestore as fb_firestore
        from google.cloud.firestore_v1 import SERVER_TIMESTAMP

        fs_client = fb_firestore.client()
        user_ref = fs_client.collection("users").document(uid)
        existing_doc = user_ref.get()

        if existing_doc.exists:
            existing_data = existing_doc.to_dict() or {}
            existing_status = (existing_data.get("accountStatus") or "").strip().lower()

            # Rule: Never overwrite approved, rejected, or privileged profiles.
            # Only allow update when accountStatus is explicitly "pending" AND
            # there are no assigned roles, approved roles, or administrator mappings.
            is_privileged_or_configured = (
                bool(existing_data.get("role")) or
                bool(existing_data.get("approvedRole")) or
                bool(existing_data.get("customClaims")) or
                bool(_get_repository().get_nirmaan_user_id_by_firebase_uid(uid))
            )

            if existing_status != "pending" or is_privileged_or_configured:
                raise HTTPException(
                    status_code=409,
                    detail="An account with this identity already exists and has been processed."
                )

            # Update the existing pending document with latest info
            user_ref.update({
                "fullName": full_name,
                "requestedRole": requested_role,
                "updatedAt": SERVER_TIMESTAMP,
            })
        else:
            # Check if this UID is already configured as an administrator or existing user
            if _get_repository().get_nirmaan_user_id_by_firebase_uid(uid):
                raise HTTPException(
                    status_code=409,
                    detail="An account with this identity already exists and has been configured by an administrator."
                )

            # Create new pending profile document
            user_ref.set({
                "uid": uid,
                "fullName": full_name,
                "email": submitted_email or token_email,
                "requestedRole": requested_role,
                "accountStatus": "pending",
                "createdAt": SERVER_TIMESTAMP,
                "updatedAt": SERVER_TIMESTAMP,
            })

        return RegistrationResponse(
            status="success",
            message=(
                "Registration successful. Your account is pending administrator approval. "
                "You will be notified when access is granted."
            ),
            uid=uid,
        )

    except HTTPException:
        raise

    except Exception as fs_err:
        # Firestore not available (e.g., no Admin SDK credentials in dev).
        # Log only safe exception metadata so sensitive registration fields never enter logs.
        logger.error("Registration Firestore write failed error_type=%s", type(fs_err).__name__)
        raise HTTPException(
            status_code=503,
            detail=(
                "Your Firebase account was created, but the server could not save "
                "your profile at this time. Please contact your administrator."
            )
        )


# ── ADMINISTRATOR APPROVAL ENDPOINTS (PHASE 2) ───────────────────────────────

@api_router.get("/admin/registration-requests", response_model=List[RegistrationRequestRecord])
def get_registration_requests(
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
):
    """
    List registration requests for administrative review.
    Guarded strictly by require_roles(UserRole.ADMIN).
    """
    return list_registration_requests()


@api_router.post("/admin/registration-requests/{uid}/approve", response_model=RegistrationDecisionResponse)
def approve_registration(
    uid: str,
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
):
    """
    Concurrently safe approval of a pending registration request.
    Verifies state in Firestore, generates user, and activates server-side UID mapping.
    """
    return approve_registration_transaction(uid, current_user)


@api_router.post("/admin/registration-requests/{uid}/reject", response_model=RegistrationDecisionResponse)
def reject_registration(
    uid: str,
    body: Optional[RegistrationRejectRequest] = None,
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
):
    """
    Concurrently safe rejection of a pending registration request.
    Marks status as rejected in Firestore without granting access or deleting Firebase user.
    """
    reason = body.reason if body else None
    return reject_registration_transaction(uid, current_user, reason)



@api_router.get("/auth/users", response_model=List[UserDirectoryEntry])
def get_users(
    current_user: User = Depends(require_roles(UserRole.ADMIN))
):
    """Admin-only minimal user directory for staff/parent assignment workflows (excludes emails)."""
    return [
        UserDirectoryEntry(
            user_id=u.user_id,
            full_name=u.full_name,
            role=u.role,
        )
        for u in _get_repository().list_users()
    ]


# ── CHILD PROFILES ────────────────────────────────────────────────────────────

def _authorize_child_access(
    child_id: str,
    current_user: User,
    action_description: str = "access this learner's data",
) -> ChildProfile:
    """
    Enforce role- and assignment-based access control for a single learner record.

    Uses only the Firebase-authenticated current_user identity and role:
      - CHILD     : own profile only (checked before existence lookup)
      - PARENT    : linked child.parent_id == current_user.user_id
      - TEACHER   : assigned child.teacher_id == current_user.user_id
      - THERAPIST : assigned child.therapist_id == current_user.user_id
      - ADMIN     : authorized platform access

    Phase 2: Deactivated learners are blocked for all roles except ADMIN.
    """
    if (
        current_user.role == UserRole.CHILD
        and current_user.user_id != child_id
    ):
        raise HTTPException(
            status_code=403,
            detail="Forbidden: Students may only access their own profile data."
        )

    child = _get_repository().get_child_profile(child_id)

    if not child:
        raise HTTPException(
            status_code=404,
            detail="Child profile not found"
        )

    # Phase 2: Block deactivated learners for all non-Admin roles
    if not child.is_active and current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: This learner profile has been deactivated. Contact the administrator."
        )

    # Phase 3: Block suspended or unactivated child access for the learner role
    if current_user.role == UserRole.CHILD:
        if child.auth_suspended:
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Your learner sign-in access is currently suspended. Contact the administrator."
            )
        if child.auth_provisioning_state == ChildProvisioningState.PENDING_ACTIVATION:
            raise HTTPException(
                status_code=403,
                detail="Forbidden: Learner account activation must be completed before accessing activities."
            )

    if current_user.role in (UserRole.ADMIN, UserRole.CHILD):
        return child

    if (
        current_user.role == UserRole.PARENT
        and child.parent_id != current_user.user_id
    ):
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden: Parents may only {action_description} for their own child."
        )

    if (
        current_user.role == UserRole.TEACHER
        and child.teacher_id != current_user.user_id
    ):
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden: Teachers may only {action_description} for assigned learners."
        )

    if (
        current_user.role == UserRole.THERAPIST
        and child.therapist_id != current_user.user_id
    ):
        raise HTTPException(
            status_code=403,
            detail=f"Forbidden: Therapists may only {action_description} for assigned learners."
        )

    if current_user.role not in {
        UserRole.ADMIN,
        UserRole.CHILD,
        UserRole.PARENT,
        UserRole.TEACHER,
        UserRole.THERAPIST,
    }:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: Role not authorized for learner access."
        )

    return child


def _require_active_child_for_mutation(
    child: ChildProfile,
    action_description: str,
) -> None:
    """Reject assignment, goal, or recommendation-sync mutations when a learner is deactivated."""
    if not child.is_active:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Learner '{child.child_id}' is deactivated. "
                f"An administrator must reactivate this learner before {action_description}."
            ),
        )


def _handle_child_mutation_value_error(exc: ValueError) -> HTTPException:
    msg = str(exc)
    if msg.startswith("NOT_FOUND:"):
        return HTTPException(status_code=404, detail=msg.split(":", 1)[1])
    if msg.startswith("INACTIVE_LEARNER:"):
        return HTTPException(status_code=409, detail=msg.split(":", 1)[1])
    return HTTPException(status_code=400, detail=msg)


def _project_child_for_role(
    child: ChildProfile,
    role: UserRole,
) -> ChildProfileProjection:
    """
    Project a ChildProfile down to the minimum fields authorized for the caller's role.
    Does not mutate underlying persisted learner records.
    """
    if role == UserRole.ADMIN:
        return child

    if role in (UserRole.TEACHER, UserRole.THERAPIST):
        return ChildStaffProfile(
            child_id=child.child_id,
            name=child.name,
            age=child.age,
            support_context=list(child.support_context),
            strengths=list(child.strengths),
            difficulties=list(child.difficulties),
            interests=list(child.interests),
            teacher_id=child.teacher_id,
            therapist_id=child.therapist_id,
            goals=list(child.goals),
            active_assignments=list(child.active_assignments),
            is_active=child.is_active,
            baseline_status=child.baseline_status,
        )

    if role == UserRole.PARENT:
        return ChildParentProfile(
            child_id=child.child_id,
            name=child.name,
            age=child.age,
            strengths=list(child.strengths),
            difficulties=list(child.difficulties),
            interests=list(child.interests),
            parent_id=child.parent_id,
            goals=list(child.goals),
            active_assignments=list(child.active_assignments),
            is_active=child.is_active,
            baseline_status=child.baseline_status,
        )

    return ChildLearnerProfile(
        child_id=child.child_id,
        name=child.name,
        interests=list(child.interests),
        goals=list(child.goals),
        active_assignments=list(child.active_assignments),
        is_active=child.is_active,
    )


@api_router.get("/children", response_model=List[ChildProfileProjection])
def get_children(
    role: Optional[str] = None,
    user_id: Optional[str] = None,
    include_inactive: bool = False,
    current_user: User = Depends(get_current_user)
):
    """List children filtered by role-based access control and data minimization.
    Phase 2: Non-Admin roles never see deactivated learners.
    Admin can pass include_inactive=true to include deactivated learners.
    """
    filtered = _get_repository().list_children_for_actor(
        current_user,
        role_filter=role,
        user_id_filter=user_id,
        include_inactive=include_inactive,
    )
    return [_project_child_for_role(c, current_user.role) for c in filtered]


@api_router.get(
    "/children/{child_id}",
    response_model=ChildProfileProjection
)
def get_child_profile(
    child_id: str,
    current_user: User = Depends(get_current_user)
):
    """Retrieve a role-minimized child profile with role and assignment isolation checks."""
    child = _authorize_child_access(child_id, current_user, "view profile data")
    return _project_child_for_role(child, current_user.role)


@api_router.post(
    "/children",
    response_model=ChildProfile
)
def create_child(
    request: ChildCreateRequest,
    current_user: User = Depends(
        require_roles(UserRole.ADMIN)
    )
):
    """
    Create a child profile (Admin-only centralized learner registration).
    """
    try:
        return _get_repository().create_child_profile(request, actor=current_user)
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith("DUPLICATE_LEARNER:"):
            existing_id = msg.split(":", 1)[1]
            raise HTTPException(
                status_code=409,
                detail=f"A learner with the same name and date of birth already exists (ID: {existing_id})."
            )
        raise HTTPException(status_code=400, detail=msg)
    except OSError:
        raise HTTPException(
            status_code=503,
            detail="Database persistence failed; no changes were saved."
        )


# ── Phase 2: Admin Learner Management Endpoints ──────────────────────────────

@api_router.patch(
    "/children/{child_id}",
    response_model=ChildProfile
)
def update_child_profile(
    child_id: str,
    request: ChildUpdateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN))
):
    """Admin-only: Edit learner profile fields (name, DOB, support context, etc.)."""
    try:
        return _get_repository().update_child_profile(child_id, request, actor=current_user)
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith("NOT_FOUND:"):
            raise HTTPException(status_code=404, detail=msg.split(":", 1)[1])
        if msg.startswith("DUPLICATE_LEARNER:"):
            existing_id = msg.split(":", 1)[1]
            raise HTTPException(
                status_code=409,
                detail=f"A learner with the same name and date of birth already exists (ID: {existing_id})."
            )
        raise HTTPException(status_code=400, detail=msg)
    except OSError:
        raise HTTPException(
            status_code=503,
            detail="Database persistence failed; no changes were saved."
        )


@api_router.patch(
    "/children/{child_id}/assignments",
    response_model=ChildProfile
)
def update_child_assignments(
    child_id: str,
    request: ChildAssignmentUpdateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN))
):
    """Admin-only: Reassign teacher, therapist, or parent for a learner."""
    try:
        return _get_repository().update_child_assignments(child_id, request, actor=current_user)
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith("NOT_FOUND:"):
            raise HTTPException(status_code=404, detail=msg.split(":", 1)[1])
        raise HTTPException(status_code=400, detail=msg)
    except OSError:
        raise HTTPException(
            status_code=503,
            detail="Database persistence failed; no changes were saved."
        )


@api_router.patch(
    "/children/{child_id}/status",
    response_model=ChildProfile
)
def update_child_status(
    child_id: str,
    request: ChildStatusUpdateRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN))
):
    """
    Admin-only: Activate or deactivate a learner profile.
    Coordinated with Firebase Auth disable + token revocation:
      - Deactivation blocks NIRMAAN access immediately and syncs Firebase disable/revoke.
      - Reactivation re-enables Firebase Auth BEFORE unlocking local access when provisioned.
    """
    repo = _get_repository()
    existing_child = repo.get_child_profile(child_id)
    if not existing_child:
        raise HTTPException(status_code=404, detail=f"Learner '{child_id}' not found.")

    has_bound_uid = bool(repo.get_firebase_uid_for_child(child_id))

    if request.is_active and has_bound_uid and not existing_child.auth_suspended:
        sync_error = sync_child_firebase_disable_status(
            child_id,
            should_disable=False,
            actor=current_user,
        )
        if sync_error:
            raise HTTPException(
                status_code=503,
                detail=(
                    "Firebase learner account could not be re-enabled before unlocking access. "
                    f"Learner remains inactive. ({sync_error})"
                )
            )

    try:
        updated_child = repo.set_child_active_status(
            child_id,
            is_active=request.is_active,
            reason=request.reason,
            actor=current_user
        )
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith("NOT_FOUND:"):
            raise HTTPException(status_code=404, detail=msg.split(":", 1)[1])
        raise HTTPException(status_code=400, detail=msg)
    except OSError:
        raise HTTPException(
            status_code=503,
            detail="Database persistence failed; no changes were saved."
        )

    if not request.is_active and has_bound_uid:
        sync_error = sync_child_firebase_disable_status(
            child_id,
            should_disable=True,
            actor=current_user,
        )
        if sync_error:
            try:
                updated_child = repo.set_child_auth_suspended(
                    child_id,
                    suspended=existing_child.auth_suspended,
                    reason=None,
                    actor=current_user,
                    sync_pending_reason=sync_error,
                )
            except OSError:
                pass

    return updated_child


@api_router.post(
    "/admin/children/{child_id}/provision-auth",
    response_model=ChildProvisionAuthResponse
)
def admin_provision_child_auth(
    child_id: str,
    request: ChildProvisionAuthRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN))
):
    """Admin-only: Provision Firebase Auth account + durable journal + mock/staging activation email."""
    return provision_or_reconcile_child_account(
        child_id,
        request,
        actor=current_user,
        reconcile_only=False,
    )


@api_router.post(
    "/admin/children/{child_id}/reconcile-auth",
    response_model=ChildProvisionAuthResponse
)
def admin_reconcile_child_auth(
    child_id: str,
    request: ChildProvisionAuthRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN))
):
    """Admin-only: Idempotently reconcile partial or interrupted Firebase child provisioning."""
    return provision_or_reconcile_child_account(
        child_id,
        request,
        actor=current_user,
        reconcile_only=True,
    )


@api_router.post(
    "/admin/children/{child_id}/auth-suspension",
    response_model=ChildProfile
)
def admin_toggle_child_auth_suspension(
    child_id: str,
    request: ChildAuthSuspensionRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN))
):
    """Admin-only: Suspend or unsuspend learner sign-in independently of clinical record archival."""
    repo = _get_repository()
    existing_child = repo.get_child_profile(child_id)
    if not existing_child:
        raise HTTPException(status_code=404, detail=f"Learner '{child_id}' not found.")

    has_bound_uid = bool(repo.get_firebase_uid_for_child(child_id))

    if request.suspended:
        try:
            updated = repo.set_child_auth_suspended(
                child_id,
                suspended=True,
                reason=request.reason,
                actor=current_user,
                sync_pending_reason=None,
            )
        except OSError:
            raise HTTPException(status_code=503, detail="Database persistence failed; no changes were saved.")

        if has_bound_uid:
            sync_error = sync_child_firebase_disable_status(
                child_id,
                should_disable=True,
                actor=current_user,
            )
            if sync_error:
                try:
                    updated = repo.set_child_auth_suspended(
                        child_id,
                        suspended=True,
                        reason=request.reason,
                        actor=current_user,
                        sync_pending_reason=sync_error,
                    )
                except OSError:
                    pass
        return updated

    # Unsuspending: verify Firebase Auth re-enable succeeds BEFORE unlocking local access
    if has_bound_uid and existing_child.is_active:
        sync_error = sync_child_firebase_disable_status(
            child_id,
            should_disable=False,
            actor=current_user,
        )
        if sync_error:
            raise HTTPException(
                status_code=503,
                detail=(
                    "Could not re-enable Firebase learner account before unsuspending. "
                    f"Learner access remains suspended. ({sync_error})"
                )
            )

    try:
        return repo.set_child_auth_suspended(
            child_id,
            suspended=False,
            reason=request.reason,
            actor=current_user,
            sync_pending_reason=None,
        )
    except OSError:
        raise HTTPException(status_code=503, detail="Database persistence failed; no changes were saved.")


@api_router.post("/admin/children/{child_id}/reset-link")
def admin_send_child_recovery_email(
    child_id: str,
    current_user: User = Depends(require_roles(UserRole.ADMIN))
):
    """Admin-only: Dispatch activation/recovery notification to linked guardian email (never returns link)."""
    return request_child_recovery_email(child_id, actor=current_user)


@api_router.get("/admin/provisioning-status/{child_id}")
def admin_get_child_provisioning_status(
    child_id: str,
    current_user: User = Depends(require_roles(UserRole.ADMIN))
):
    """Admin-only: Retrieve non-secret learner Firebase provisioning status and latest operation journal."""
    repo = _get_repository()
    child = repo.get_child_profile(child_id)
    if not child:
        raise HTTPException(status_code=404, detail=f"Learner '{child_id}' not found.")

    latest_op = repo.get_latest_provisioning_op(child_id)
    linked_parent = repo.get_user_by_id(child.parent_id) if child.parent_id else None
    linked_parent_email = (
        linked_parent.email
        if linked_parent and linked_parent.role == UserRole.PARENT and linked_parent.email
        else None
    )
    return {
        "child_id": child.child_id,
        "auth_provisioning_state": child.auth_provisioning_state.value,
        "learner_login_email": child.learner_login_email,
        "guardian_notification_email": child.guardian_notification_email,
        "linked_parent_email": linked_parent_email,
        "auth_suspended": child.auth_suspended,
        "auth_sync_pending_reason": child.auth_sync_pending_reason,
        "has_firebase_uid": bool(repo.get_firebase_uid_for_child(child_id)),
        "latest_operation": latest_op.model_dump() if latest_op else None,
    }


@api_router.get(
    "/admin/audit-logs",
    response_model=List[AuditLogRecord]
)
def get_audit_logs(
    target_id: Optional[str] = None,
    action: Optional[str] = None,
    current_user: User = Depends(require_roles(UserRole.ADMIN))
):
    """Admin-only: Retrieve privacy-safe operational audit logs."""
    return _get_repository().get_audit_logs(target_id=target_id, action=action)


# ── ACTIVITIES & CONTENT BANKS ────────────────────────────────────────────────

@api_router.get("/activities")
def list_activities(
    category: Optional[str] = None,
    assignable_only: bool = False,
    current_user: User = Depends(get_current_user)
):
    """List activities available on the platform (use assignable_only=true for Phase 3 active games)."""
    repo = _get_repository()
    if assignable_only:
        return repo.get_assignable_activities(category=category)

    return repo.list_activities(category=category)


@api_router.get("/activities/assignable")
def list_assignable_activities(
    category: Optional[str] = None,
    current_user: User = Depends(get_current_user)
):
    """List only the 6 implemented Phase 3 assignable activities."""
    return _get_repository().get_assignable_activities(category=category)


# ── CENTRAL GAME ASSIGNMENTS & GOALS (PHASE 3) ────────────────────────────────

@api_router.get("/children/{child_id}/assignments")
def get_child_assignments(
    child_id: str,
    status: Optional[str] = None,
    current_user: User = Depends(
        require_roles(
            UserRole.ADMIN,
            UserRole.TEACHER,
            UserRole.THERAPIST,
            UserRole.PARENT,
            UserRole.CHILD,
        )
    )
):
    """Fetch learner activity assignments. Children receive only ACTIVE implemented games."""
    _authorize_child_access(child_id, current_user, "view assignments")
    repo = _get_repository()
    raw_assignments = repo.list_child_assignments(child_id)

    if current_user.role == UserRole.CHILD:
        raw_assignments = [
            a for a in raw_assignments
            if a.get("status", "ACTIVE") == "ACTIVE"
            and a.get("activity_id") in PHASE3_ASSIGNABLE_ACTIVITY_IDS
        ]
    elif status:
        clean_status = status.strip().upper()
        raw_assignments = [
            a for a in raw_assignments
            if a.get("status", "ACTIVE") == clean_status
        ]

    enriched = []
    for item in raw_assignments:
        meta = repo.get_activity_metadata(item.get("activity_id", "")) or {}
        enriched.append({
            **item,
            "activity_title": meta.get("title", item.get("activity_id")),
            "activity_category": meta.get("category"),
        })
    return enriched


@api_router.post("/children/{child_id}/assignments")
def create_child_assignment(
    child_id: str,
    request: AssignmentCreateRequest,
    current_user: User = Depends(
        require_roles(
            UserRole.ADMIN,
            UserRole.TEACHER,
            UserRole.THERAPIST,
        )
    )
):
    """Assign an implemented Phase 3 activity to a learner."""
    child = _authorize_child_access(child_id, current_user, "assign activities")
    _require_active_child_for_mutation(child, "assigning activities")
    try:
        return _get_repository().assign_child_activity(child_id, request, actor=current_user)
    except ValueError as exc:
        raise _handle_child_mutation_value_error(exc)
    except OSError:
        raise HTTPException(status_code=503, detail="Database persistence failed; no changes were saved.")


@api_router.patch("/children/{child_id}/assignments/{assignment_id}")
def patch_child_assignment(
    child_id: str,
    assignment_id: str,
    request: AssignmentUpdateRequest,
    current_user: User = Depends(
        require_roles(
            UserRole.ADMIN,
            UserRole.TEACHER,
            UserRole.THERAPIST,
        )
    )
):
    """Update level, sub-level, goal link, instructions, or status for an existing assignment."""
    child = _authorize_child_access(child_id, current_user, "update assignments")
    _require_active_child_for_mutation(child, "updating assignments")
    try:
        return _get_repository().update_child_activity_assignment(child_id, assignment_id, request, actor=current_user)
    except ValueError as exc:
        raise _handle_child_mutation_value_error(exc)
    except OSError:
        raise HTTPException(status_code=503, detail="Database persistence failed; no changes were saved.")


@api_router.delete("/children/{child_id}/assignments/{assignment_id}")
def delete_child_assignment(
    child_id: str,
    assignment_id: str,
    current_user: User = Depends(
        require_roles(
            UserRole.ADMIN,
            UserRole.TEACHER,
            UserRole.THERAPIST,
        )
    )
):
    """Remove an assignment while preserving past attempts and assignment_history."""
    child = _authorize_child_access(child_id, current_user, "remove assignments")
    _require_active_child_for_mutation(child, "removing assignments")
    try:
        _get_repository().remove_child_activity_assignment(child_id, assignment_id, actor=current_user)
        return {"status": "removed", "assignment_id": assignment_id, "child_id": child_id}
    except ValueError as exc:
        raise _handle_child_mutation_value_error(exc)
    except OSError:
        raise HTTPException(status_code=503, detail="Database persistence failed; no changes were saved.")


@api_router.get("/children/{child_id}/assignment-history")
def get_child_assignment_history(
    child_id: str,
    current_user: User = Depends(
        require_roles(
            UserRole.ADMIN,
            UserRole.TEACHER,
            UserRole.THERAPIST,
            UserRole.PARENT,
        )
    )
):
    """Retrieve append-only assignment audit trail for a learner."""
    child = _authorize_child_access(child_id, current_user, "view assignment history")
    return list(child.assignment_history)


@api_router.post("/children/{child_id}/goals", response_model=ChildGoal)
def create_child_goal(
    child_id: str,
    request: ChildGoalCreateRequest,
    current_user: User = Depends(
        require_roles(
            UserRole.ADMIN,
            UserRole.TEACHER,
            UserRole.THERAPIST,
        )
    )
):
    """Create a learning or rehabilitation goal for a learner."""
    child = _authorize_child_access(child_id, current_user, "create learner goals")
    _require_active_child_for_mutation(child, "creating goals")
    try:
        return _get_repository().add_child_goal(child_id, request, actor=current_user)
    except ValueError as exc:
        raise _handle_child_mutation_value_error(exc)
    except OSError:
        raise HTTPException(status_code=503, detail="Database persistence failed; no changes were saved.")


@api_router.patch("/children/{child_id}/goals/{goal_id}", response_model=ChildGoal)
def patch_child_goal(
    child_id: str,
    goal_id: str,
    request: ChildGoalUpdateRequest,
    current_user: User = Depends(
        require_roles(
            UserRole.ADMIN,
            UserRole.TEACHER,
            UserRole.THERAPIST,
        )
    )
):
    """Update an existing learner goal."""
    child = _authorize_child_access(child_id, current_user, "update learner goals")
    _require_active_child_for_mutation(child, "modifying goals")
    try:
        return _get_repository().update_child_goal(child_id, goal_id, request, actor=current_user)
    except ValueError as exc:
        raise _handle_child_mutation_value_error(exc)
    except OSError:
        raise HTTPException(status_code=503, detail="Database persistence failed; no changes were saved.")


# Canonical 13 supported (activity_id, level, sub_level) difficulty combinations
_SUPPORTED_DIFFICULTY_COMBINATIONS = frozenset({
    ("math_counting", "Level 1", None),
    ("math_counting", "Level 1", "A"),
    ("math_counting", "Level 2", None),
    ("math_money", "Level 1", None),
    ("math_money", "Level 1", "A"),
    ("math_money", "Level 2", None),
    ("lit_phonics", "Level 1", None),
    ("lit_phonics", "Level 2", None),
    ("motor_trace", "Level 1", None),
    ("vm_fish_tap", "Level 1", None),
    ("vm_fish_tap", "Level 1", "A"),
    ("vm_fish_tap", "Level 2", None),
    ("mem_cards", "Level 1", None),
})


@api_router.get(
    "/activities/{activity_id}/content",
    response_model=ActivityContentResponse
)
def get_activity_content(
    activity_id: str,
    level: str = Query("Level 1"),
    sub_level: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user)
):
    """
    Fetch canonical difficulty-specific content for an assignable activity.
    Strictly enforces the 13 supported (activity_id, level, sub_level) combinations.
    Never silently downgrades unsupported difficulty requests to Level 1.
    """
    cleaned_activity_id = (activity_id or "").strip()
    cleaned_level = (level or "").strip()
    cleaned_sub_level = sub_level.strip() if sub_level and sub_level.strip() else None

    # 1. Validate activity existence in canonical catalog
    meta = get_catalog_activity_metadata(cleaned_activity_id)
    if not meta:
        raise HTTPException(
            status_code=404,
            detail=f"Activity '{cleaned_activity_id}' not found in canonical catalog."
        )

    # 2. Validate strict supported combination matrix
    if not is_difficulty_combination_supported(cleaned_activity_id, cleaned_level, cleaned_sub_level):
        if cleaned_sub_level is not None:
            raise HTTPException(
                status_code=404,
                detail=(
                    f"Activity '{cleaned_activity_id}' does not support sub-level "
                    f"'{cleaned_sub_level}' at '{cleaned_level}'."
                )
            )
        raise HTTPException(
            status_code=404,
            detail=f"Activity '{cleaned_activity_id}' has no content configured for '{cleaned_level}'."
        )

    # 3. Retrieve raw content bank
    bank = get_catalog_content_bank(cleaned_activity_id)
    if not bank:
        raise HTTPException(
            status_code=500,
            detail=f"Content bank for activity '{cleaned_activity_id}' is missing from catalog."
        )

    # 4. Resolve exact content slice
    raw_content = None
    if cleaned_sub_level is not None:
        sub_key = f"sub_level_{cleaned_sub_level}"
        raw_content = bank.get(sub_key)
    else:
        raw_content = bank.get(cleaned_level)

    if raw_content is None:
        raise HTTPException(
            status_code=500,
            detail=(
                f"Catalog content definition for activity '{cleaned_activity_id}' at "
                f"'{cleaned_level}' (sub-level: {cleaned_sub_level}) is missing or malformed."
            )
        )

    # 5. Format into activity-specific content payload
    if cleaned_activity_id == "math_counting":
        content_payload = {
            "items": raw_content,
            "touch_guidance": "TAP_AUDIO_COUNT",
            "visual_theme": meta.get("theme", "Animals & Nature"),
        }
    elif cleaned_activity_id == "math_money":
        content_payload = {
            "scenarios": raw_content,
            "currency_symbol": "₹",
            "tender_type": "NOTES_AND_COINS",
        }
    elif cleaned_activity_id == "lit_phonics":
        content_payload = {
            "questions": raw_content,
            "phoneme_group": "EARLY_PHONEMES",
        }
    elif cleaned_activity_id == "motor_trace":
        content_payload = raw_content if isinstance(raw_content, dict) else {"templates": raw_content}
    elif cleaned_activity_id == "vm_fish_tap":
        content_payload = raw_content if isinstance(raw_content, dict) else {"config": raw_content}
    elif cleaned_activity_id == "mem_cards":
        content_payload = raw_content if isinstance(raw_content, dict) else {"cards": raw_content}
    else:
        content_payload = {"items": raw_content} if isinstance(raw_content, list) else raw_content

    return ActivityContentResponse(
        activity_id=cleaned_activity_id,
        level=cleaned_level,
        sub_level=cleaned_sub_level,
        content=content_payload,
        source="CATALOG_STATIC",
        content_version="1.0.0",
    )


# ── ATTEMPTS & ADAPTIVE EVALUATION ────────────────────────────────────────────

@api_router.post(
    "/attempts",
    response_model=Dict[str, Any]
)
def submit_attempt(
    submission: AttemptSubmission,
    current_user: User = Depends(require_roles(UserRole.CHILD))
):
    """
    Ingest an activity attempt and run the adaptive engine.
    Strictly restricted to authenticated CHILD users for their own profile.
    """
    if current_user.role != UserRole.CHILD:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: Only authenticated student accounts may submit activity attempts."
        )

    auth_child_id = (current_user.user_id or "").strip() if isinstance(current_user.user_id, str) else ""
    if not auth_child_id:
        raise HTTPException(
            status_code=401,
            detail="Authenticated student identity is missing."
        )

    submitted_child_id = submission.child_id.strip() if isinstance(submission.child_id, str) else ""
    if not submitted_child_id:
        raise HTTPException(
            status_code=400,
            detail="Valid child_id is required."
        )

    if submitted_child_id != auth_child_id:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: Students may only submit attempts for their own profile."
        )

    repo = _get_repository()
    child = repo.get_child_profile(auth_child_id)
    if not child:
        raise HTTPException(
            status_code=404,
            detail="Child profile not found"
        )

    if not child.is_active:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: This learner profile has been deactivated. Contact the administrator."
        )

    attempt_id = f"att_{uuid.uuid4().hex[:8]}"
    path_acc = None
    dev_score = None

    if submission.path_points and len(submission.path_points) >= 3:
        template = submission.notes or "circle"

        vision_result = vision_tracker.analyze_stroke(
            template_type=template,
            stroke_points=submission.path_points
        )

        path_acc = vision_result["path_accuracy"]
        dev_score = vision_result["mean_deviation_pixels"]

        submission.accuracy = round(
            float(path_acc * 0.7 + submission.accuracy * 0.3),
            2
        )

    attempt_record = AttemptRecord(
        attempt_id=attempt_id,
        child_id=auth_child_id,
        activity_id=submission.activity_id,
        skill=submission.skill,
        level=submission.level,
        sub_level=submission.sub_level,
        accuracy=submission.accuracy,
        time_spent_seconds=submission.time_spent_seconds,
        attempts_count=submission.attempts_count,
        error_patterns=submission.error_patterns,
        path_points=submission.path_points,
        notes=submission.notes,
        path_accuracy=path_acc,
        deviation_score=dev_score,
        timestamp=time.time()
    )

    repo.add_attempt(attempt_record)

    rec = adaptive_engine.evaluate_attempts(
        child_id=auth_child_id,
        activity_id=submission.activity_id,
        skill=submission.skill,
        current_level=submission.level,
        current_sub_level=submission.sub_level,
        attempts_history=repo.get_attempts_for_child(auth_child_id)
    )

    if rec:
        repo.add_recommendation(rec)

    return {
        "status": "success",
        "attempt": attempt_record.model_dump(),
        "recommendation": (
            rec.model_dump() if rec else None
        )
    }


@api_router.get(
    "/attempts/{child_id}",
    response_model=List[AttemptRecord]
)
def get_child_attempts(
    child_id: str,
    current_user: User = Depends(get_current_user)
):
    """Fetch attempts for a child with role and assignment isolation."""
    _authorize_child_access(child_id, current_user, "view attempts")

    return _get_repository().get_attempts_for_child(child_id)


# ── ADAPTIVE RECOMMENDATIONS & HUMAN-IN-THE-LOOP ─────────────────────────────

@api_router.get(
    "/adaptive/recommendations",
    response_model=List[AdaptiveRecommendation]
)
def get_recommendations(
    child_id: Optional[str] = None,
    status: Optional[str] = None,
    current_user: User = Depends(
        require_roles(
            UserRole.TEACHER,
            UserRole.THERAPIST,
            UserRole.ADMIN
        )
    )
):
    """List adaptive recommendations scoped to authorized learners."""
    repo = _get_repository()
    if child_id:
        _authorize_child_access(child_id, current_user, "view recommendations")
        return repo.list_recommendations(child_id=child_id, status=status)
    elif current_user.role in (UserRole.TEACHER, UserRole.THERAPIST):
        assigned_ids = [
            c.child_id
            for c in repo.list_children_for_actor(current_user)
        ]
        return repo.list_recommendations(child_ids=assigned_ids, status=status)
    else:
        return repo.list_recommendations(status=status)


@api_router.post(
    "/adaptive/recommendations/{rec_id}/review"
)
def review_recommendation(
    rec_id: str,
    action: str = Query(
        ...,
        pattern="^(APPROVE|MODIFY|REJECT)$"
    ),
    reviewer_id: str = "",
    custom_level: Optional[str] = None,
    current_user: User = Depends(
        require_roles(
            UserRole.TEACHER,
            UserRole.THERAPIST,
            UserRole.ADMIN
        )
    )
):
    """
    Approve, modify, or reject an adaptive recommendation.
    """

    status_map = {
        "APPROVE": RecommendationStatus.APPROVED,
        "MODIFY": RecommendationStatus.MODIFIED,
        "REJECT": RecommendationStatus.REJECTED
    }

    if action == "MODIFY":
        if not custom_level or not custom_level.strip():
            raise HTTPException(
                status_code=400,
                detail="A valid target level must be specified when modifying a recommendation."
            )
        valid_levels = {"Level 1", "Level 2", "Level 3"}
        clean_level = custom_level.strip()
        if clean_level not in valid_levels:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid target level '{custom_level}'. Valid options are: {', '.join(sorted(valid_levels))}."
            )
        custom_level = clean_level

    target_status = status_map[action]
    repo = _get_repository()

    existing_rec = repo.get_recommendation_by_id(rec_id)
    if existing_rec:
        child = _authorize_child_access(
            existing_rec.child_id,
            current_user,
            "review adaptive recommendations"
        )
        if action in ("APPROVE", "MODIFY"):
            _require_active_child_for_mutation(
                child,
                "approving or syncing adaptive recommendations"
            )

    # Use the authenticated reviewer, not the client-provided ID.
    try:
        updated_rec = repo.update_recommendation_status(
            rec_id=rec_id,
            status=target_status,
            reviewer_id=current_user.user_id,
            new_target_level=custom_level
        )
    except ValueError as exc:
        raise _handle_child_mutation_value_error(exc)
    except OSError:
        raise HTTPException(status_code=503, detail="Database persistence failed; no changes were saved.")

    if not updated_rec:
        raise HTTPException(
            status_code=404,
            detail="Recommendation not found"
        )

    return {
        "status": "success",
        "recommendation": updated_rec.model_dump()
    }


# ── OPENCV COMPUTER VISION PATH ANALYSIS ─────────────────────────────────────

@api_router.post(
    "/vision/analyze-trace",
    response_model=VisionTraceResponse
)
def analyze_trace_endpoint(
    request: VisionTraceRequest,
    current_user: User = Depends(get_current_user)
):
    """Analyze geometric tracing performance with OpenCV under learner access controls."""
    target_child_id = (request.child_id or "").strip()
    if target_child_id:
        _authorize_child_access(target_child_id, current_user)
    elif current_user.role == UserRole.CHILD:
        _authorize_child_access(current_user.user_id, current_user)
    else:
        raise HTTPException(
            status_code=403,
            detail="Access forbidden: child_id is required when analyzing traces for a learner.",
        )

    result = vision_tracker.analyze_stroke(
        template_type=request.template_type,
        stroke_points=request.stroke_points,
        width=request.canvas_width,
        height=request.canvas_height
    )

    return VisionTraceResponse(**result)


# ── PROFESSIONAL QUALITATIVE ASSESSMENTS ─────────────────────────────────────

@api_router.post(
    "/assessments",
    response_model=AssessmentRubricRecord
)
def submit_professional_assessment(
    submission: AssessmentRubricSubmission,
    current_user: User = Depends(
        require_roles(
            UserRole.TEACHER,
            UserRole.THERAPIST,
            UserRole.ADMIN
        )
    )
):
    """Submit professional qualitative assessment scores."""
    _authorize_child_access(
        submission.child_id,
        current_user,
        "submit qualitative assessments"
    )

    record = AssessmentRubricRecord(
        assessment_id=f"asmt_{uuid.uuid4().hex[:8]}",
        child_id=submission.child_id,
        evaluator_id=current_user.user_id,
        evaluator_role=current_user.role,
        attempt_id=submission.attempt_id,
        skill=submission.skill,
        letter_formation_score=submission.letter_formation_score,
        spacing_alignment_score=submission.spacing_alignment_score,
        readability_clarity_score=submission.readability_clarity_score,
        engagement_focus_score=submission.engagement_focus_score,
        behavioral_observations=submission.behavioral_observations,
        intervention_notes=submission.intervention_notes,
        timestamp=time.time()
    )

    _get_repository().add_assessment(record)

    return record


@api_router.get(
    "/assessments/{child_id}",
    response_model=List[AssessmentRubricRecord]
)
@api_router.get(
    "/assessments/qualitative/{child_id}",
    response_model=List[AssessmentRubricRecord]
)
def get_child_assessments(
    child_id: str,
    current_user: User = Depends(
        require_roles(
            UserRole.TEACHER,
            UserRole.THERAPIST,
            UserRole.ADMIN,
            UserRole.PARENT
        )
    )
):
    """Fetch qualitative assessments with role and assignment isolation."""
    _authorize_child_access(child_id, current_user, "view qualitative assessments")

    return _get_repository().list_assessments_for_child(child_id)


# ── BASELINE ASSESSMENTS ──────────────────────────────────────────────────────

@api_router.post(
    "/assessments/baseline",
    response_model=BaselineAssessmentRecord
)
def submit_baseline_assessment(
    submission: BaselineAssessmentSubmission,
    current_user: User = Depends(
        require_roles(
            UserRole.TEACHER,
            UserRole.ADMIN
        )
    )
):
    """Submit a baseline assessment."""
    _authorize_child_access(
        submission.child_id,
        current_user,
        "submit baseline assessments"
    )
    secured_submission = submission.model_copy(
        update={
            "evaluator_id": current_user.user_id,
            "evaluator_role": current_user.role,
        }
    )

    return _get_repository().save_baseline_assessment(secured_submission)


@api_router.get(
    "/assessments/baseline/{child_id}",
    response_model=List[BaselineAssessmentRecord]
)
def get_child_baseline_assessments(
    child_id: str,
    current_user: User = Depends(
        require_roles(
            UserRole.TEACHER,
            UserRole.THERAPIST,
            UserRole.ADMIN,
            UserRole.PARENT
        )
    )
):
    """Fetch baseline assessments with role and assignment isolation."""
    _authorize_child_access(child_id, current_user, "view baseline assessments")

    return _get_repository().list_baselines_for_child(child_id)


# ── LONGITUDINAL PROGRESS & REPORTS ──────────────────────────────────────────

@api_router.get("/reports/admin/overview")
def get_admin_overview_report(
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    activity_id: Optional[str] = None,
    status: Optional[ActivitySessionStatus] = None,
    child_id: Optional[str] = None,
    recent_limit: int = Query(30, ge=1, le=200),
    current_user: User = Depends(require_roles(UserRole.ADMIN)),
):
    """System-wide aggregate activity & session overview (Admin only, privacy-safe)."""
    try:
        return build_admin_overview_report(
            _get_repository(),
            date_from=date_from,
            date_to=date_to,
            activity_id=activity_id,
            status=status,
            child_id=child_id,
            recent_limit=recent_limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc).split(":", 1)[-1].strip())


@api_router.get("/reports/child/{child_id}")
def get_child_report(
    child_id: str,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    activity_id: Optional[str] = None,
    session_limit: int = 50,
    current_user: User = Depends(get_current_user),
):
    """Fetch centralized longitudinal child progress report with role and assignment isolation."""
    _authorize_child_access(child_id, current_user, "view progress reports")
    if session_limit < 1 or session_limit > 200:
        raise HTTPException(status_code=422, detail="session_limit must be between 1 and 200.")
    try:
        return build_child_report(
            _get_repository(),
            child_id=child_id,
            viewer_role=current_user.role,
            date_from=date_from,
            date_to=date_to,
            activity_id=activity_id,
            session_limit=session_limit,
        )
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith("NOT_FOUND:"):
            raise HTTPException(status_code=404, detail=msg.split(":", 1)[1].strip())
        raise HTTPException(status_code=422, detail=msg.split(":", 1)[-1].strip())


# ── ACTIVITY SESSION LIFECYCLE APIs (PHASE 4 STEP 2) ──────────────────────────

def _get_session_tracker() -> SessionTrackerService:
    """Bind SessionTrackerService to the currently active repository instance."""
    return SessionTrackerService(repository=_get_repository())


def _handle_session_value_error(exc: ValueError) -> HTTPException:
    msg = str(exc)
    if msg.startswith("UNAUTHORIZED:"):
        return HTTPException(status_code=401, detail=msg.split(":", 1)[1].strip())
    if msg.startswith("FORBIDDEN:"):
        return HTTPException(status_code=403, detail=msg.split(":", 1)[1].strip())
    if msg.startswith("NOT_FOUND:"):
        return HTTPException(status_code=404, detail=msg.split(":", 1)[1].strip())
    if (
        msg.startswith("INACTIVE_LEARNER:")
        or msg.startswith("CONFLICT:")
        or msg.startswith("INVALID_TRANSITION:")
        or msg.startswith("TERMINAL_SESSION:")
        or "Cannot update progress on a terminal session" in msg
    ):
        detail = msg.split(":", 1)[1].strip() if ":" in msg else msg
        return HTTPException(status_code=409, detail=detail)
    detail = msg.split(":", 1)[1].strip() if ":" in msg else msg
    return HTTPException(status_code=422, detail=detail)


def _serialize_activity_session(session: ActivitySessionRecord) -> Dict[str, Any]:
    """Serialize session fields for API responses without exposing internal dedup/idempotency keys."""
    return {
        "session_id": session.session_id,
        "child_id": session.child_id,
        "assignment_id": session.assignment_id,
        "activity_id": session.activity_id,
        "level": session.level,
        "sub_level": session.sub_level,
        "status": session.status.value,
        "started_at": session.started_at,
        "last_activity_at": session.last_activity_at,
        "last_heartbeat_at": session.last_heartbeat_at,
        "completed_at": session.completed_at,
        "duration_seconds": session.duration_seconds,
        "elapsed_seconds": session.elapsed_seconds,
        "steps_total": session.steps_total,
        "steps_completed": session.steps_completed,
        "completion_percentage": session.completion_percentage,
        "items_attempted": session.items_attempted,
        "items_correct": session.items_correct,
        "items_incorrect": session.items_incorrect,
        "retry_count": session.retry_count,
        "score": session.score,
        "max_score": session.max_score,
        "accuracy": session.accuracy,
        "error_patterns": list(session.error_patterns),
        "interruption_reason": session.interruption_reason,
        "attempt_id": session.attempt_id,
        "recommendation_id": session.recommendation_id,
        "activity_metrics": dict(session.activity_metrics or {}),
        "created_at": session.created_at,
        "updated_at": session.updated_at,
    }


@api_router.post("/activity-sessions/start")
def start_activity_session(
    request: ActivitySessionApiStartRequest,
    current_user: User = Depends(require_roles(UserRole.CHILD)),
):
    """
    Start an assigned activity session for the Firebase-authenticated child only.
    Client-supplied child substitution is rejected; child_id is always derived from auth.
    """
    tracker = _get_session_tracker()
    try:
        session = tracker.start_authorized_child_session(
            child_id=current_user.user_id,
            request=request,
        )
        return {
            "status": "success",
            "session_id": session.session_id,
            "started_at": session.started_at,
            "session": _serialize_activity_session(session),
        }
    except ValueError as exc:
        raise _handle_session_value_error(exc)
    except (OSError, LiveDatabaseWriteBlockedError):
        raise HTTPException(status_code=503, detail="Database persistence failed; session was not created.")


@api_router.patch("/activity-sessions/{session_id}/progress")
def update_activity_session_progress_route(
    session_id: str,
    progress: ActivitySessionProgressRequest,
    current_user: User = Depends(require_roles(UserRole.CHILD)),
):
    """Record idempotent progress checkpoints for an owned, active session (CHILD only)."""
    tracker = _get_session_tracker()
    try:
        session = tracker.record_authorized_progress(
            session_id=session_id,
            authenticated_child_id=current_user.user_id,
            progress=progress,
        )
        return {
            "status": "success",
            "session": _serialize_activity_session(session),
        }
    except ValueError as exc:
        raise _handle_session_value_error(exc)
    except (OSError, LiveDatabaseWriteBlockedError):
        raise HTTPException(status_code=503, detail="Database persistence failed; progress was rolled back.")


@api_router.post("/activity-sessions/{session_id}/heartbeat")
def record_activity_session_heartbeat(
    session_id: str,
    heartbeat: Optional[ActivitySessionHeartbeatRequest] = None,
    current_user: User = Depends(require_roles(UserRole.CHILD)),
):
    """Update server heartbeat and bounded active duration for an owned non-terminal session."""
    tracker = _get_session_tracker()
    try:
        event_id = heartbeat.event_id if heartbeat else None
        session = tracker.record_heartbeat(
            session_id=session_id,
            authenticated_child_id=current_user.user_id,
            event_id=event_id,
        )
        return {
            "status": "success",
            "last_heartbeat_at": session.last_heartbeat_at,
            "duration_seconds": session.duration_seconds,
            "session": _serialize_activity_session(session),
        }
    except ValueError as exc:
        raise _handle_session_value_error(exc)
    except (OSError, LiveDatabaseWriteBlockedError):
        raise HTTPException(status_code=503, detail="Database persistence failed; heartbeat was rolled back.")


@api_router.post("/activity-sessions/{session_id}/complete")
def complete_activity_session_route(
    session_id: str,
    completion: ActivitySessionCompleteRequest,
    current_user: User = Depends(require_roles(UserRole.CHILD)),
):
    """
    Atomically complete an owned session, create exactly one linked AttemptRecord,
    and run eligible adaptive evaluation once. Repeated calls replay idempotently.
    """
    tracker = _get_session_tracker()
    try:
        result = tracker.complete_session(
            session_id=session_id,
            authenticated_child_id=current_user.user_id,
            complete_req=completion,
            adaptive_evaluator=adaptive_engine.evaluate_attempts,
            vision_analyzer=vision_tracker,
        )
        session = result["session"]
        attempt = result["attempt"]
        rec = result["recommendation"]
        return {
            "status": "success",
            "already_completed": result["already_completed"],
            "session": _serialize_activity_session(session),
            "attempt": attempt.model_dump() if attempt else None,
            "recommendation": rec.model_dump() if rec else None,
        }
    except ValueError as exc:
        raise _handle_session_value_error(exc)
    except (OSError, LiveDatabaseWriteBlockedError):
        raise HTTPException(status_code=503, detail="Database persistence failed; session completion was rolled back.")
    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Adaptive evaluation or session completion failed safely; no partial changes were saved.",
        )


@api_router.post("/activity-sessions/{session_id}/end")
def end_activity_session_route(
    session_id: str,
    request: ActivitySessionEndRequest,
    current_user: User = Depends(require_roles(UserRole.CHILD)),
):
    """Transition an owned session to ABANDONED or INTERRUPTED without creating an attempt."""
    tracker = _get_session_tracker()
    try:
        session = tracker.end_session(
            session_id=session_id,
            authenticated_child_id=current_user.user_id,
            outcome=request.outcome,
            reason=request.reason,
        )
        return {
            "status": "success",
            "session": _serialize_activity_session(session),
        }
    except ValueError as exc:
        raise _handle_session_value_error(exc)
    except (OSError, LiveDatabaseWriteBlockedError):
        raise HTTPException(status_code=503, detail="Database persistence failed; session transition was rolled back.")


@api_router.get("/activity-sessions/child/{child_id}")
def get_child_activity_session_history(
    child_id: str,
    status: Optional[ActivitySessionStatus] = None,
    activity_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(
        require_roles(
            UserRole.ADMIN,
            UserRole.TEACHER,
            UserRole.THERAPIST,
            UserRole.PARENT,
            UserRole.CHILD,
        )
    ),
):
    """Retrieve paginated activity session history with strict role & assignment isolation."""
    _authorize_child_access(child_id, current_user, "view activity session history")
    try:
        start_ts, end_ts, _, _ = parse_date_range(date_from, date_to)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc).split(":", 1)[-1].strip())

    tracker = _get_session_tracker()
    sessions = list(reversed(tracker.get_child_sessions(child_id)))
    if status is not None:
        sessions = [s for s in sessions if s.status == status]
    if activity_id is not None and activity_id.strip():
        clean_act = activity_id.strip()
        sessions = [s for s in sessions if s.activity_id == clean_act]
    if start_ts is not None:
        sessions = [s for s in sessions if s.started_at >= start_ts]
    if end_ts is not None:
        sessions = [s for s in sessions if s.started_at <= end_ts]

    total = len(sessions)
    page = sessions[offset : offset + limit]
    return {
        "child_id": child_id,
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [_serialize_activity_session(s) for s in page],
    }


# ── REAL-TIME SERVER-SENT EVENTS (SSE) STREAMING (PHASE 2B.7.1) ─────────────────

from app.services.event_bus import (
    event_bus,
    SSE_CONNECTED_COMMENT,
    SSE_KEEPALIVE_COMMENT,
)


@api_router.get("/events/stream")
async def event_stream_route(
    request: Request,
    current_user: User = Depends(get_current_user),
):
    """
    Establish an authenticated Server-Sent Events (SSE) notification stream.

    Security & Authorization Invariants:
    - Requires verified Firebase ID Token via standard `Authorization: Bearer <token>` header.
    - Resolves authoritative Nirmaan User identity and role on the server.
    - Raw Firebase ID tokens passed via URL query parameters are rejected.
    - Delivers role-isolated, sanitized cache-invalidation signals only.
    - Disconnects cleanly on client cancellation and unregisters subscriber queue.
    """
    # Strict Token Security Rule: Do NOT accept raw Firebase tokens in URL query params.
    if "token" in request.query_params or "id_token" in request.query_params:
        logger.warning(
            "Blocked attempt to pass raw token in SSE query parameter from %s",
            request.client.host if request.client else "unknown",
        )
        raise HTTPException(
            status_code=401,
            detail="Authentication tokens in URL query parameters are strictly forbidden. Use Authorization: Bearer <token> header.",
        )

    # Phase 2B.7.4: Read Last-Event-ID if sent by client (in-memory bus uses authoritative REST refresh on reconnect)
    last_event_id = request.headers.get("Last-Event-ID")
    if last_event_id:
        logger.debug(
            "SSE client reconnected with Last-Event-ID '%s' (in-memory bus uses authoritative REST refresh)",
            last_event_id,
        )

    subscriber = event_bus.register(
        user_id=current_user.user_id,
        role=current_user.role,
    )

    # Phase 2B.7.4: Configurable Maximum Connection Lifetime and Verified Token Expiry Bound
    raw_max_lifetime = os.environ.get("NIRMAAN_SSE_MAX_LIFETIME_SECONDS", "3600")
    try:
        configured_max_lifetime = float(raw_max_lifetime)
        if configured_max_lifetime <= 0:
            logger.warning("Invalid NIRMAAN_SSE_MAX_LIFETIME_SECONDS '%s'; defaulting to 3600.0s", raw_max_lifetime)
            configured_max_lifetime = 3600.0
    except ValueError:
        logger.warning("Non-numeric NIRMAAN_SSE_MAX_LIFETIME_SECONDS '%s'; defaulting to 3600.0s", raw_max_lifetime)
        configured_max_lifetime = 3600.0

    token_exp = getattr(request.state, "firebase_token_exp", None)
    safety_margin = float(os.environ.get("NIRMAAN_SSE_EXPIRY_SAFETY_MARGIN_SECONDS", "30.0"))
    if token_exp is not None:
        try:
            token_exp_epoch = float(token_exp)
            now_epoch = time.time()
            remaining_token_lifetime = max(0.0, token_exp_epoch - now_epoch - safety_margin)
            effective_max_lifetime = min(configured_max_lifetime, remaining_token_lifetime)
        except (ValueError, TypeError):
            effective_max_lifetime = configured_max_lifetime
    else:
        effective_max_lifetime = configured_max_lifetime

    async def sse_event_generator():
        heartbeat_interval = float(os.environ.get("NIRMAAN_SSE_HEARTBEAT_SECONDS", "15.0"))
        start_mono = time.monotonic()
        try:
            yield SSE_CONNECTED_COMMENT
            while True:
                elapsed_mono = time.monotonic() - start_mono
                if elapsed_mono >= effective_max_lifetime:
                    logger.info(
                        "SSE stream reached maximum connection lifetime (elapsed=%.1fs, max=%.1fs). Closing stream for re-authentication.",
                        elapsed_mono,
                        effective_max_lifetime,
                    )
                    break

                remaining_lifetime = effective_max_lifetime - elapsed_mono
                wait_timeout = min(heartbeat_interval, max(0.05, remaining_lifetime))

                try:
                    event = await asyncio.wait_for(
                        subscriber.queue.get(),
                        timeout=wait_timeout,
                    )
                    yield event.format()
                    subscriber.queue.task_done()
                except asyncio.TimeoutError:
                    if (time.monotonic() - start_mono) >= effective_max_lifetime:
                        logger.info("SSE stream lifetime reached during wait. Terminating cleanly.")
                        break
                    yield SSE_KEEPALIVE_COMMENT
        except (asyncio.CancelledError, GeneratorExit, Exception):
            pass
        finally:
            event_bus.unregister(subscriber.subscriber_id)

    return StreamingResponse(
        sse_event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )

