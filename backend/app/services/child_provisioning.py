"""
Firebase Child Account Provisioning Service — Project Nirmaan (Phase 3)

Implements an idempotent, journaled, recoverable state machine for provisioning
and managing Firebase Authentication + Firestore learner accounts using the
Firebase Admin SDK strictly in isolated emulator/configured environments.

Invariants:
  1. Admin-only invocation (enforced at service and API boundaries).
  2. Fails closed unless local Firebase Emulators + demo-* project ID are active
     (or explicit staging prerequisites + NIRMAAN_ALLOW_REAL_PROVISIONING=true).
  3. Zero plaintext passwords generated, stored, logged, or returned.
  4. Never exposes reset/activation links in API responses, JSON files, or UI.
  5. Never automatically adopts an existing Firebase user by email alone;
     adoption requires matching custom claim nirmaanUserId == child_id OR an
     existing verified UID mapping in firebase_uid_map.
  6. Preserves existing legitimate Firebase custom claims while merging
     role="child" and nirmaanUserId=child_id, validating reserved claims and size.
  7. Backend-controlled account activation checks revoked tokens, UID mapping,
     account status, disabled status, and recent auth_time before setting ACTIVE.
"""

import json
import time
import uuid
from typing import Any, Dict, Optional

from fastapi import HTTPException

try:
    import firebase_admin
    from firebase_admin import auth as fb_auth
    from firebase_admin import firestore as fb_firestore
    from google.cloud.firestore_v1 import SERVER_TIMESTAMP
except ImportError:
    firebase_admin = None
    fb_auth = None
    fb_firestore = None
    SERVER_TIMESTAMP = None

from app.models.schemas import (
    AuditLogRecord,
    ChildActivationResponse,
    ChildProvisionAuthRequest,
    ChildProvisionAuthResponse,
    ChildProvisioningState,
    OperationalAuditReason,
    ProvisioningOperationRecord,
    User,
    UserRole,
)
from app.services.database import db
from app.services.db_factory import get_repository
from app.services.repository import DatabaseRepository
from app.services.email_delivery import email_delivery_adapter
from app.services.environment import (
    EnvironmentIsolationError,
    assert_safe_provisioning_environment,
    get_email_prerequisite_status,
)


def _get_repo() -> DatabaseRepository:
    """Resolve active persistence repository while preserving test `db` monkeypatches."""
    return get_repository(db)

RESERVED_FIREBASE_CLAIMS = frozenset({
    "acr", "amr", "aud", "auth_time", "azp", "cnf", "email", "email_verified",
    "exp", "firebase", "iat", "iss", "jti", "nbf", "nonce", "phone_number",
    "picture", "sub", "uid", "user_id",
})


def _get_auth_sdk(auth_sdk: Optional[Any] = None) -> Any:
    sdk = auth_sdk or fb_auth
    if sdk is None:
        raise HTTPException(
            status_code=503,
            detail="Firebase Auth Admin SDK is unavailable on this server.",
        )
    return sdk


def _get_firestore_sdk(firestore_client: Optional[Any] = None) -> Any:
    if firestore_client is not None:
        return firestore_client
    if fb_firestore is None:
        raise HTTPException(
            status_code=503,
            detail="Firestore Admin SDK is unavailable on this server.",
        )
    return fb_firestore.client()


def build_merged_child_claims(
    existing_claims: Optional[Dict[str, Any]],
    child_id: str,
) -> Dict[str, Any]:
    """
    Merge role='child' and nirmaanUserId=child_id while preserving legitimate
    unrelated custom claims and validating reserved claim names and payload size.
    """
    merged: Dict[str, Any] = {}
    if existing_claims:
        for k, v in existing_claims.items():
            if k in RESERVED_FIREBASE_CLAIMS:
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot preserve reserved Firebase claim '{k}'.",
                )
            merged[k] = v

    existing_nirmaan_id = merged.get("nirmaanUserId")
    if existing_nirmaan_id and existing_nirmaan_id != child_id:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Existing Firebase account belongs to a different NIRMAAN learner "
                f"('{existing_nirmaan_id}'). Admin review required."
            ),
        )

    existing_role = merged.get("role")
    if existing_role and existing_role != UserRole.CHILD.value:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Existing Firebase account already holds non-child role '{existing_role}'. "
                "Admin review required."
            ),
        )

    merged["role"] = UserRole.CHILD.value
    merged["nirmaanUserId"] = child_id

    serialized = json.dumps(merged, separators=(",", ":"))
    if len(serialized.encode("utf-8")) > 1000:
        raise HTTPException(
            status_code=400,
            detail="Merged Firebase custom claims exceed Firebase's 1000-byte payload limit.",
        )
    return merged


def _resolve_learner_login_email(child_id: str) -> str:
    prereqs = get_email_prerequisite_status()
    if not prereqs["ready"] or not prereqs["child_email_domain"]:
        missing = ", ".join(prereqs["missing_prerequisites"])
        raise HTTPException(
            status_code=412,
            detail=(
                "Child provisioning blocked; centre email prerequisites missing: "
                f"{missing}."
            ),
        )
    domain = prereqs["child_email_domain"]
    return f"{child_id}@{domain}".lower()


def _resolve_guardian_notification_email(
    child_id: str,
    requested_email: Optional[str],
) -> str:
    repo = _get_repo()
    child = repo.get_child_profile(child_id)
    if not child:
        raise HTTPException(status_code=404, detail=f"Learner '{child_id}' not found.")
    candidate = requested_email or child.guardian_notification_email
    if not candidate and child.parent_id:
        parent_user = repo.get_user_by_id(child.parent_id)
        if parent_user:
            candidate = parent_user.email
    if not candidate:
        raise HTTPException(
            status_code=400,
            detail=(
                "A verified parent/guardian notification email is required before "
                "provisioning child Firebase access."
            ),
        )
    cleaned = candidate.strip().lower()
    if "@" not in cleaned or cleaned.endswith("@nirmaan.local") or cleaned.endswith(".local"):
        raise HTTPException(
            status_code=400,
            detail=(
                "A valid non-local verified parent/guardian email is required for "
                "activation notifications."
            ),
        )
    return cleaned


def _verify_adoption_ownership(existing_fb_user: Any, child_id: str) -> str:
    """
    Enforce Section 3 recovery rule:
    Adopt an existing Firebase Auth account ONLY when existing NIRMAAN custom claims
    establish child_id OR an existing verified firebase_uid_map entry establishes ownership.
    """
    uid = getattr(existing_fb_user, "uid", None)
    if not uid:
        raise HTTPException(status_code=500, detail="Invalid Firebase user record returned.")

    claims = getattr(existing_fb_user, "custom_claims", None) or {}
    claim_child_id = claims.get("nirmaanUserId")
    mapped_target = _get_repo().get_nirmaan_user_id_by_firebase_uid(uid)

    if mapped_target and mapped_target != child_id:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Firebase UID '{uid}' is already mapped to '{mapped_target}'. "
                "Admin review required."
            ),
        )

    owns_by_claims = claim_child_id == child_id
    owns_by_map = mapped_target == child_id

    if not (owns_by_claims or owns_by_map):
        raise HTTPException(
            status_code=409,
            detail=(
                "An existing Firebase account matches this email without verified "
                "ownership claims or UID mapping for this learner. Admin review required."
            ),
        )
    return uid


def _sync_firestore_child_docs(
    fs_client: Any,
    *,
    uid: str,
    child_id: str,
    learner_login_email: str,
    admin_user: User,
) -> None:
    """Upsert users/{uid} and non-sensitive children/{child_id} access index via Admin SDK."""
    repo = _get_repo()
    child = repo.get_child_profile(child_id)
    if not child:
        raise HTTPException(status_code=404, detail=f"Learner '{child_id}' not found.")
    ts_value = SERVER_TIMESTAMP if SERVER_TIMESTAMP is not None else time.time()

    user_doc_ref = fs_client.collection("users").document(uid)
    user_doc_ref.set({
        "uid": uid,
        "email": learner_login_email,
        "fullName": child.name,
        "accountStatus": "approved",
        "approvedRole": UserRole.CHILD.value,
        "nirmaanUserId": child_id,
        "provisionedBy": admin_user.user_id,
        "updatedAt": ts_value,
    }, merge=True)

    parent_uid = repo.get_firebase_uid_for_user(child.parent_id) if child.parent_id else None
    teacher_uid = repo.get_firebase_uid_for_user(child.teacher_id) if child.teacher_id else None
    therapist_uid = repo.get_firebase_uid_for_user(child.therapist_id) if child.therapist_id else None
    child_doc_ref = fs_client.collection("children").document(child_id)
    child_doc_ref.set({
        "child_id": child_id,
        "firebase_uid": uid,
        "parent_firebase_uid": parent_uid or "",
        "teacher_firebase_uid": teacher_uid or "",
        "therapist_firebase_uid": therapist_uid or "",
        "is_active": child.is_active,
        "auth_suspended": child.auth_suspended,
        "updatedAt": ts_value,
    }, merge=True)


def provision_or_reconcile_child_account(
    child_id: str,
    request: ChildProvisionAuthRequest,
    actor: User,
    *,
    auth_sdk: Optional[Any] = None,
    firestore_client: Optional[Any] = None,
    reconcile_only: bool = False,
) -> ChildProvisionAuthResponse:
    """
    Idempotent, recoverable Firebase Child Auth provisioning workflow.
    Uses durable provisioning_ops journal + safe custom claim merge + atomic UID mapping.
    """
    if actor.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=403,
            detail="Only administrators can provision learner Firebase accounts.",
        )

    try:
        assert_safe_provisioning_environment(allow_mock_sdk=(auth_sdk is not None and firestore_client is not None))
    except EnvironmentIsolationError as env_err:
        raise HTTPException(status_code=503, detail=str(env_err))

    repo = _get_repo()
    child = repo.get_child_profile(child_id)
    if not child:
        raise HTTPException(status_code=404, detail=f"Learner '{child_id}' not found.")
    if not child.is_active:
        raise HTTPException(
            status_code=409,
            detail="Cannot provision or reactivate login for a deactivated learner profile.",
        )

    sdk_auth = _get_auth_sdk(auth_sdk)
    sdk_fs = _get_firestore_sdk(firestore_client)

    learner_login_email = child.learner_login_email or _resolve_learner_login_email(child_id)
    guardian_email = _resolve_guardian_notification_email(
        child_id,
        request.guardian_notification_email,
    )

    now = time.time()
    existing_op = repo.get_latest_provisioning_op(child_id)
    mapped_uid = repo.get_firebase_uid_for_child(child_id)

    # Already active or pending with full UID binding and no explicit failure recovery pending
    if (
        mapped_uid
        and child.auth_provisioning_state in (
            ChildProvisioningState.ACTIVE,
            ChildProvisioningState.PENDING_ACTIVATION,
        )
        and existing_op
        and existing_op.state == child.auth_provisioning_state
    ):
        return ChildProvisionAuthResponse(
            status="success",
            operation_id=existing_op.operation_id,
            child_id=child_id,
            firebase_uid=mapped_uid,
            learner_login_email=learner_login_email,
            provisioning_state=child.auth_provisioning_state,
            activation_delivery_status="ALREADY_PROVISIONED",
            message="Child Firebase account is already provisioned and synchronized.",
        )

    if reconcile_only and existing_op is None and not mapped_uid:
        raise HTTPException(
            status_code=404,
            detail=f"No provisioning operation journal record found for learner '{child_id}'.",
        )

    # Reuse non-terminal / retryable journal operation to preserve idempotency across restarts
    if existing_op and existing_op.state not in (ChildProvisioningState.ACTIVE,):
        op = existing_op.model_copy(deep=True)
        op.attempt_count += 1
        op.updated_at = now
        if request.idempotency_key:
            op.idempotency_key = request.idempotency_key
    else:
        op = ProvisioningOperationRecord(
            operation_id=f"prov_{uuid.uuid4().hex[:10]}",
            child_id=child_id,
            learner_login_email=learner_login_email,
            firebase_uid=mapped_uid,
            state=ChildProvisioningState.PROVISIONING,
            last_completed_step="INITIALIZED",
            idempotency_key=request.idempotency_key or f"idem_{uuid.uuid4().hex[:10]}",
            actor_user_id=actor.user_id,
            created_at=now,
            updated_at=now,
        )

    repo.upsert_provisioning_operation(
        op,
        child_updates={
            "auth_provisioning_state": op.state,
            "learner_login_email": learner_login_email,
            "guardian_notification_email": guardian_email,
        },
    )

    # Step 1: Resolve or create Firebase Auth user (never adopt solely by email)
    try:
        uid = op.firebase_uid or mapped_uid
        fb_user = None
        if uid:
            try:
                fb_user = sdk_auth.get_user(uid)
            except Exception:
                fb_user = None

        if fb_user is None:
            existing_by_email = None
            try:
                existing_by_email = sdk_auth.get_user_by_email(learner_login_email)
            except Exception as lookup_exc:
                exc_name = type(lookup_exc).__name__
                if "UserNotFound" not in exc_name:
                    raise
            if existing_by_email is not None:
                uid = _verify_adoption_ownership(existing_by_email, child_id)
                fb_user = existing_by_email
            else:
                fb_user = sdk_auth.create_user(
                    email=learner_login_email,
                    display_name=child.name,
                    email_verified=False,
                    disabled=child.auth_suspended or (not child.is_active),
                )
                uid = fb_user.uid

        op.firebase_uid = uid
        op.state = ChildProvisioningState.FIREBASE_USER_CREATED
        op.last_completed_step = "FIREBASE_USER_CREATED"
        op.last_error_code = None
        op.updated_at = time.time()
        repo.upsert_provisioning_operation(
            op,
            child_updates={"auth_provisioning_state": ChildProvisioningState.FIREBASE_USER_CREATED},
        )
    except HTTPException:
        raise
    except Exception as exc:
        op.state = ChildProvisioningState.FAILED_RETRYABLE
        op.last_error_code = type(exc).__name__
        op.updated_at = time.time()
        repo.upsert_provisioning_operation(
            op,
            child_updates={"auth_provisioning_state": ChildProvisioningState.FAILED_RETRYABLE},
        )
        raise HTTPException(
            status_code=503,
            detail=f"Firebase Auth provisioning failed cleanly and is retryable ({type(exc).__name__}).",
        )

    # Step 2: Retrieve existing custom claims, preserve legitimate claims, merge role + nirmaanUserId
    try:
        latest_user = sdk_auth.get_user(uid)
        merged_claims = build_merged_child_claims(
            getattr(latest_user, "custom_claims", None),
            child_id,
        )
        sdk_auth.set_custom_user_claims(uid, merged_claims)
        op.state = ChildProvisioningState.CLAIMS_SYNCED
        op.last_completed_step = "CLAIMS_SYNCED"
        op.last_error_code = None
        op.updated_at = time.time()
        repo.upsert_provisioning_operation(
            op,
            child_updates={"auth_provisioning_state": ChildProvisioningState.CLAIMS_SYNCED},
        )
    except HTTPException:
        raise
    except Exception as exc:
        op.state = ChildProvisioningState.FAILED_RETRYABLE
        op.last_error_code = type(exc).__name__
        op.updated_at = time.time()
        repo.upsert_provisioning_operation(
            op,
            child_updates={"auth_provisioning_state": ChildProvisioningState.FAILED_RETRYABLE},
        )
        raise HTTPException(
            status_code=503,
            detail=f"Firebase custom claim synchronization failed ({type(exc).__name__}); retryable.",
        )

    # Step 3: Firestore synchronization (users/{uid} + children/{child_id})
    try:
        _sync_firestore_child_docs(
            sdk_fs,
            uid=uid,
            child_id=child_id,
            learner_login_email=learner_login_email,
            admin_user=actor,
        )
        op.state = ChildProvisioningState.UID_MAPPING_PENDING
        op.last_completed_step = "FIRESTORE_SYNCED"
        op.last_error_code = None
        op.updated_at = time.time()
        repo.upsert_provisioning_operation(
            op,
            child_updates={"auth_provisioning_state": ChildProvisioningState.UID_MAPPING_PENDING},
        )
    except Exception as exc:
        op.state = ChildProvisioningState.FAILED_RETRYABLE
        op.last_error_code = type(exc).__name__
        op.updated_at = time.time()
        repo.upsert_provisioning_operation(
            op,
            child_updates={"auth_provisioning_state": ChildProvisioningState.FAILED_RETRYABLE},
        )
        raise HTTPException(
            status_code=503,
            detail=f"Firestore synchronization failed ({type(exc).__name__}); retryable.",
        )

    # Step 4: Bind permanent child_id <-> firebase_uid in firebase_uid_map.json
    try:
        repo.bind_child_firebase_uid(uid, child_id)
    except ValueError as conflict_exc:
        msg = str(conflict_exc)
        raise HTTPException(status_code=409, detail=msg.replace("CONFLICT:", ""))
    except OSError:
        op.state = ChildProvisioningState.UID_MAPPING_PENDING
        op.last_error_code = "OSError"
        op.sync_pending_reason = "UID_MAP_WRITE_PENDING"
        op.updated_at = time.time()
        try:
            repo.upsert_provisioning_operation(
                op,
                child_updates={
                    "auth_provisioning_state": ChildProvisioningState.UID_MAPPING_PENDING,
                    "auth_sync_pending_reason": "UID_MAP_WRITE_PENDING",
                },
            )
        except OSError:
            pass
        raise HTTPException(
            status_code=503,
            detail="Failed to persist Firebase UID mapping; state remains recoverable via reconcile.",
        )

    # Step 5: Generate password-reset link server-side & deliver via email adapter (never expose URL)
    delivery_status = "NOT_SENT"
    try:
        action_link = sdk_auth.generate_password_reset_link(learner_login_email)
        delivery = email_delivery_adapter.send_activation_or_recovery_link(
            child_id=child_id,
            operation_id=op.operation_id,
            guardian_email=guardian_email,
            action_link=action_link,
            purpose="INITIAL_CHILD_ACTIVATION",
        )
        delivery_status = delivery.delivery_status
    except EnvironmentIsolationError as env_err:
        raise HTTPException(status_code=412, detail=str(env_err))
    except Exception as exc:
        op.state = ChildProvisioningState.PENDING_ACTIVATION
        op.last_completed_step = "UID_MAPPED_ACTIVATION_EMAIL_PENDING"
        op.sync_pending_reason = f"EMAIL_DISPATCH_PENDING:{type(exc).__name__}"
        op.updated_at = time.time()
        repo.upsert_provisioning_operation(
            op,
            child_updates={
                "auth_provisioning_state": ChildProvisioningState.PENDING_ACTIVATION,
                "auth_sync_pending_reason": op.sync_pending_reason,
            },
        )
        return ChildProvisionAuthResponse(
            status="partial",
            operation_id=op.operation_id,
            child_id=child_id,
            firebase_uid=uid,
            learner_login_email=learner_login_email,
            provisioning_state=ChildProvisioningState.PENDING_ACTIVATION,
            activation_delivery_status="DISPATCH_RETRYABLE",
            message="Firebase account mapped, but activation notification requires retry.",
        )

    target_state = (
        ChildProvisioningState.ACTIVE
        if (existing_op and existing_op.last_completed_step == "ACTIVATED")
        else ChildProvisioningState.PENDING_ACTIVATION
    )
    op.state = target_state
    op.last_completed_step = "ACTIVATION_LINK_DISPATCHED"
    op.sync_pending_reason = None
    op.last_error_code = None
    op.updated_at = time.time()

    audit_reason = (
        OperationalAuditReason.CHILD_AUTH_RECONCILED
        if reconcile_only
        else OperationalAuditReason.CHILD_AUTH_PROVISIONED
    )
    audit_record = AuditLogRecord(
        audit_id=f"audit_{uuid.uuid4().hex[:8]}",
        timestamp=op.updated_at,
        actor_user_id=actor.user_id,
        actor_role=actor.role.value,
        action="CHILD_AUTH_RECONCILED" if reconcile_only else "CHILD_AUTH_PROVISIONED",
        target_type="ChildProfile",
        target_id=child_id,
        changed_fields=["auth_provisioning_state", "learner_login_email"],
        reason=audit_reason,
    )
    repo.upsert_provisioning_operation(
        op,
        child_updates={
            "auth_provisioning_state": target_state,
            "auth_sync_pending_reason": None,
        },
        audit_record=audit_record,
    )

    return ChildProvisionAuthResponse(
        status="success",
        operation_id=op.operation_id,
        child_id=child_id,
        firebase_uid=uid,
        learner_login_email=learner_login_email,
        provisioning_state=target_state,
        activation_delivery_status=delivery_status,
        message="Child Firebase account provisioned and activation link dispatched to guardian.",
    )


def request_child_recovery_email(
    child_id: str,
    actor: User,
    *,
    auth_sdk: Optional[Any] = None,
) -> Dict[str, Any]:
    """Generate and deliver a recovery link via the email adapter without exposing the URL."""
    if actor.role != UserRole.ADMIN:
        raise HTTPException(status_code=403, detail="Only administrators can issue recovery notices.")

    try:
        assert_safe_provisioning_environment(allow_mock_sdk=(auth_sdk is not None))
    except EnvironmentIsolationError as err:
        raise HTTPException(status_code=503, detail=str(err))

    repo = _get_repo()
    child = repo.get_child_profile(child_id)
    if not child:
        raise HTTPException(status_code=404, detail=f"Learner '{child_id}' not found.")
    if not child.is_active or child.auth_suspended:
        raise HTTPException(
            status_code=403,
            detail="Recovery links cannot be sent for deactivated or suspended accounts.",
        )

    uid = repo.get_firebase_uid_for_child(child_id)
    if not uid or not child.learner_login_email:
        raise HTTPException(
            status_code=409,
            detail="Learner does not have a provisioned Firebase account yet.",
        )

    guardian_email = _resolve_guardian_notification_email(child_id, None)
    sdk_auth = _get_auth_sdk(auth_sdk)
    action_link = sdk_auth.generate_password_reset_link(child.learner_login_email)
    op = repo.get_latest_provisioning_op(child_id)
    delivery = email_delivery_adapter.send_activation_or_recovery_link(
        child_id=child_id,
        operation_id=op.operation_id if op else f"recov_{uuid.uuid4().hex[:8]}",
        guardian_email=guardian_email,
        action_link=action_link,
        purpose="CREDENTIAL_RECOVERY",
    )
    repo.upsert_provisioning_operation(
        op or ProvisioningOperationRecord(
            operation_id=f"recov_{uuid.uuid4().hex[:8]}",
            child_id=child_id,
            learner_login_email=child.learner_login_email,
            firebase_uid=uid,
            state=child.auth_provisioning_state,
            last_completed_step="RECOVERY_EMAIL_DISPATCHED",
            idempotency_key=f"recov_{uuid.uuid4().hex[:8]}",
            actor_user_id=actor.user_id,
        ),
        audit_record=AuditLogRecord(
            audit_id=f"audit_{uuid.uuid4().hex[:8]}",
            timestamp=time.time(),
            actor_user_id=actor.user_id,
            actor_role=actor.role.value,
            action="CHILD_RECOVERY_REQUESTED",
            target_type="ChildProfile",
            target_id=child_id,
            changed_fields=[],
            reason=OperationalAuditReason.CHILD_RECOVERY_REQUESTED,
        ),
    )
    return {
        "status": "success",
        "child_id": child_id,
        "delivery_status": delivery.delivery_status,
        "message": "Recovery notice dispatched to verified guardian email.",
    }


def activate_child_account_from_token(
    authorization: Optional[str],
    *,
    auth_sdk: Optional[Any] = None,
    max_auth_age_seconds: int = 900,
) -> ChildActivationResponse:
    """
    Section 4 Backend-Controlled Child Activation:
    Verifies revoked-checked Firebase ID token, UID->child_id mapping, provisioning state,
    Firebase Auth enabled status, and fresh auth_time before transitioning to ACTIVE.
    """
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Bearer Firebase ID token is required.")
    token = authorization.split("Bearer ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Empty authentication token.")

    try:
        assert_safe_provisioning_environment(allow_mock_sdk=(auth_sdk is not None))
    except EnvironmentIsolationError as err:
        raise HTTPException(status_code=503, detail=str(err))

    sdk_auth = _get_auth_sdk(auth_sdk)
    try:
        decoded = sdk_auth.verify_id_token(token, check_revoked=True)
    except Exception as exc:
        raise HTTPException(
            status_code=401,
            detail=f"Firebase token verification failed ({type(exc).__name__}).",
        )

    repo = _get_repo()
    uid = decoded.get("uid", "")
    mapped_child_id = repo.get_nirmaan_user_id_by_firebase_uid(uid)
    if not mapped_child_id:
        raise HTTPException(status_code=403, detail="Account is not mapped to a NIRMAAN learner.")

    child = repo.get_child_profile(mapped_child_id)
    if not child:
        raise HTTPException(status_code=404, detail="Mapped learner profile not found.")
    if not child.is_active or child.auth_suspended:
        raise HTTPException(
            status_code=403,
            detail="Learner account is suspended or deactivated and cannot be activated.",
        )

    fb_user = sdk_auth.get_user(uid)
    if getattr(fb_user, "disabled", False):
        raise HTTPException(status_code=403, detail="Firebase account is currently disabled.")

    auth_time = decoded.get("auth_time")
    now = time.time()
    if not isinstance(auth_time, (int, float)) or (now - float(auth_time)) > max_auth_age_seconds:
        raise HTTPException(
            status_code=401,
            detail="Fresh sign-in is required to complete account activation.",
        )

    if child.auth_provisioning_state not in (
        ChildProvisioningState.PENDING_ACTIVATION,
        ChildProvisioningState.ACTIVE,
    ):
        raise HTTPException(
            status_code=409,
            detail=f"Learner provisioning state '{child.auth_provisioning_state.value}' is not eligible for activation.",
        )

    op = repo.get_latest_provisioning_op(mapped_child_id) or ProvisioningOperationRecord(
        operation_id=f"prov_{uuid.uuid4().hex[:10]}",
        child_id=mapped_child_id,
        learner_login_email=child.learner_login_email or getattr(fb_user, "email", ""),
        firebase_uid=uid,
        state=ChildProvisioningState.ACTIVE,
        last_completed_step="ACTIVATED",
        idempotency_key=f"act_{uuid.uuid4().hex[:8]}",
        actor_user_id=mapped_child_id,
        created_at=now,
        updated_at=now,
    )
    op.state = ChildProvisioningState.ACTIVE
    op.last_completed_step = "ACTIVATED"
    op.firebase_uid = uid
    op.sync_pending_reason = None
    op.updated_at = now

    audit_record = (
        AuditLogRecord(
            audit_id=f"audit_{uuid.uuid4().hex[:8]}",
            timestamp=now,
            actor_user_id=mapped_child_id,
            actor_role=UserRole.CHILD.value,
            action="CHILD_AUTH_ACTIVATED",
            target_type="ChildProfile",
            target_id=mapped_child_id,
            changed_fields=["auth_provisioning_state"],
            reason=OperationalAuditReason.CHILD_AUTH_ACTIVATED,
        )
        if child.auth_provisioning_state != ChildProvisioningState.ACTIVE
        else None
    )
    repo.upsert_provisioning_operation(
        op,
        child_updates={
            "auth_provisioning_state": ChildProvisioningState.ACTIVE,
            "auth_sync_pending_reason": None,
        },
        audit_record=audit_record,
    )
    return ChildActivationResponse(
        status="success",
        child_id=mapped_child_id,
        firebase_uid=uid,
        provisioning_state=ChildProvisioningState.ACTIVE,
        activated_at=now,
    )


def sync_child_firebase_disable_status(
    child_id: str,
    *,
    should_disable: bool,
    actor: User,
    auth_sdk: Optional[Any] = None,
) -> Optional[str]:
    """
    Synchronize Firebase Auth disabled flag and refresh token revocation when
    suspending/deactivating or reactivating a provisioned learner.
    Returns None on success (or unmapped child) or a retryable sync_pending_reason.
    """
    uid = _get_repo().get_firebase_uid_for_child(child_id)
    if not uid:
        return None  # No Firebase account mapped yet

    try:
        assert_safe_provisioning_environment(allow_mock_sdk=(auth_sdk is not None))
        sdk_auth = _get_auth_sdk(auth_sdk)
        sdk_auth.update_user(uid, disabled=should_disable)
        if should_disable:
            sdk_auth.revoke_refresh_tokens(uid)
        return None
    except Exception as exc:
        sync_tag = "FIREBASE_DISABLE_PENDING" if should_disable else "FIREBASE_ENABLE_PENDING"
        return f"{sync_tag}:{type(exc).__name__}"

