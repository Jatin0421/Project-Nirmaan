"""
Admin Approval Service — Project Nirmaan (Phase 2)
Provides secure, transaction-safe operations for reviewing, approving,
and rejecting self-registration requests.

Security and Architecture Rules:
  1. Only accessible by administrators (enforced via require_roles(UserRole.ADMIN)).
  2. Concurrency-safe: State transitions in Firestore use transactional locking.
  3. Ordered persistence: Firestore commits first, User entity persisted to disk second,
     Firebase UID mapping persisted third.
  4. Never assigns approved roles from unverified browser data.
  5. Never deletes Firebase Authentication accounts on rejection or rollback.
  6. Does not modify existing administrator accounts or seeded records.
"""

import logging
import time
import uuid
from typing import List, Optional
from fastapi import HTTPException

logger = logging.getLogger("nirmaan.admin_approval")

try:
    import firebase_admin
    from firebase_admin import auth as firebase_auth
    from firebase_admin import firestore as fb_firestore
    from google.cloud.firestore_v1 import SERVER_TIMESTAMP
except ImportError:
    firebase_admin = None
    firebase_auth = None
    fb_firestore = None
    SERVER_TIMESTAMP = None

from app.models.schemas import (
    User,
    UserRole,
    RegistrationRequestRecord,
    RegistrationDecisionResponse,
)
from app.services.database import db
from app.services.db_factory import get_repository
from app.services.repository import DatabaseRepository


def _get_repo() -> DatabaseRepository:
    """Resolve active persistence repository while preserving test `db` monkeypatches."""
    return get_repository(db)

_VALID_APPROVABLE_ROLES = {"teacher", "therapist", "parent"}


def _get_firestore_client():
    """Obtain initialized Firestore client or raise HTTP 503."""
    if not fb_firestore:
        raise HTTPException(
            status_code=503,
            detail="Firebase Admin SDK is not available on this server."
        )
    try:
        return fb_firestore.client()
    except Exception as e:
        logger.error("Firestore client initialization failed error_type=%s", type(e).__name__)
        raise HTTPException(
            status_code=503,
            detail="Registration service is temporarily unavailable."
        )


def list_registration_requests() -> List[RegistrationRequestRecord]:
    """
    List registration requests from Firestore for administrative review.
    Returns pending and recently processed registration records with sanitized fields.
    """
    fs_client = _get_firestore_client()
    records: List[RegistrationRequestRecord] = []

    try:
        users_ref = fs_client.collection("users")
        # Query profiles that have accountStatus populated
        docs = users_ref.stream()

        for doc in docs:
            data = doc.to_dict() or {}
            account_status = (data.get("accountStatus") or "").strip().lower()

            # Only return accounts that went through self-registration
            if not account_status:
                continue

            created_at_raw = data.get("createdAt")
            created_at_ts: Optional[float] = None
            created_at_iso: Optional[str] = None

            if created_at_raw:
                try:
                    # Handle Firestore DatetimeWithNanoseconds
                    if hasattr(created_at_raw, "timestamp"):
                        created_at_ts = created_at_raw.timestamp()
                        created_at_iso = created_at_raw.isoformat()
                    elif isinstance(created_at_raw, (int, float)):
                        created_at_ts = float(created_at_raw)
                except Exception:
                    pass

            records.append(
                RegistrationRequestRecord(
                    uid=doc.id,
                    full_name=data.get("fullName") or "Applicant",
                    email=data.get("email") or "",
                    requested_role=data.get("requestedRole") or "",
                    account_status=account_status,
                    created_at=created_at_ts,
                    created_at_iso=created_at_iso,
                    approved_by=data.get("approvedBy"),
                    rejection_reason=data.get("rejectionReason"),
                )
            )

        # Sort with pending requests first, then by date descending
        records.sort(
            key=lambda r: (
                0 if r.account_status == "pending" else 1,
                -(r.created_at or 0)
            )
        )
        return records

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to query registration requests error_type=%s", type(e).__name__)
        raise HTTPException(
            status_code=500,
            detail="Unable to retrieve registration requests right now."
        )


def approve_registration_transaction(
    target_uid: str,
    admin_user: User
) -> RegistrationDecisionResponse:
    """
    Concurrently safe approval of a pending registration request.

    Execution Flow:
      1. Pre-flight verification (caller is admin, target not already mapped).
      2. Verify user exists in Firebase Authentication.
      3. Atomic Firestore transaction:
         - Verifies accountStatus == "pending"
         - Verifies no existing assigned/approved roles
         - Validates requestedRole is allowed
         - Assigns nirmaanUserId
         - Commits approved status and audit metadata
      4. Local persistence (safe sequential write):
         - Persists User entity to nirmaan_store.json
         - Persists mapping to firebase_uid_map.json
    """
    if admin_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=403,
            detail="Access forbidden: Only platform administrators can approve registrations."
        )

    repo = _get_repo()

    # Pre-flight check: Target cannot already be fully approved & mapped,
    # though a missing User entity with an existing UID mapping is eligible for recovery.
    existing_mapped_nid = repo.get_nirmaan_user_id_by_firebase_uid(target_uid)
    if existing_mapped_nid is not None and repo.get_user_by_id(existing_mapped_nid) is not None:
        raise HTTPException(
            status_code=409,
            detail="An account with this Firebase UID already has an active Nirmaan mapping."
        )

    # Pre-flight check: Verify target user exists in Firebase Authentication
    if firebase_auth:
        try:
            firebase_auth.get_user(target_uid)
        except Exception as auth_err:
            err_name = type(auth_err).__name__
            logger.warning("Approval preflight auth lookup failed error_type=%s", err_name)
            if "UserNotFound" in err_name:
                raise HTTPException(
                    status_code=404,
                    detail="Target user account was not found in authentication service."
                )
            raise HTTPException(
                status_code=503,
                detail="Authentication verification service is temporarily unavailable."
            )

    fs_client = _get_firestore_client()
    user_ref = fs_client.collection("users").document(target_uid)

    # Step 3: Atomic Firestore Transaction
    @fb_firestore.transactional
    def _approve_in_transaction(transaction):
        snapshot = user_ref.get(transaction=transaction)
        if not snapshot.exists:
            raise HTTPException(
                status_code=404,
                detail="Registration request document not found in Firestore."
            )

        data = snapshot.to_dict() or {}
        current_status = (data.get("accountStatus") or "").strip().lower()

        if current_status == "pending":
            if data.get("role") or data.get("approvedRole"):
                raise HTTPException(
                    status_code=409,
                    detail="Profile already has an assigned or approved role."
                )

            requested_role = (data.get("requestedRole") or "").strip().lower()
            if requested_role not in _VALID_APPROVABLE_ROLES:
                raise HTTPException(
                    status_code=400,
                    detail=f"Role '{requested_role}' is not eligible for self-registration approval."
                )

            # Generate or reuse Nirmaan user ID
            existing_nid = data.get("nirmaanUserId")
            if not existing_nid:
                existing_nid = f"{requested_role}_{uuid.uuid4().hex[:6]}"

            transaction.update(user_ref, {
                "accountStatus": "approved",
                "approvedRole": requested_role,
                "nirmaanUserId": existing_nid,
                "approvedAt": SERVER_TIMESTAMP,
                "approvedBy": admin_user.user_id,
            })

            return data, requested_role, existing_nid

        if current_status == "approved":
            approved_role = (data.get("approvedRole") or data.get("requestedRole") or "").strip().lower()
            existing_nid = (data.get("nirmaanUserId") or "").strip()
            mapped_nid = repo.get_nirmaan_user_id_by_firebase_uid(target_uid)
            user_exists = bool(existing_nid and repo.get_user_by_id(existing_nid) is not None)
            if (
                approved_role in _VALID_APPROVABLE_ROLES
                and existing_nid
                and (mapped_nid is None or not user_exists)
            ):
                # Recoverable partial approval: Firestore committed earlier, local projection incomplete.
                return data, approved_role, existing_nid

        raise HTTPException(
            status_code=409,
            detail=f"Registration request is no longer pending (current status: '{current_status}')."
        )

    try:
        transaction = fs_client.transaction()
        doc_data, approved_role, nirmaan_user_id = _approve_in_transaction(transaction)
    except HTTPException:
        raise
    except Exception as tx_err:
        logger.error("Registration approval transaction failed error_type=%s", type(tx_err).__name__)
        raise HTTPException(
            status_code=503,
            detail="Registration approval could not be completed at this time."
        )

    # Step 4: Idempotent Local Store Projection (Recoverable on retry)
    new_user = User(
        user_id=nirmaan_user_id,
        full_name=doc_data.get("fullName") or "User",
        email=doc_data.get("email") or "",
        role=UserRole(approved_role),
        created_at=time.time(),
    )

    # 4a. Persist user entity if not already created
    if repo.get_user_by_id(nirmaan_user_id) is None:
        try:
            repo.create_registered_user(new_user)
        except Exception as repo_err:
            logger.error(
                "Approval local user persistence failed error_type=%s",
                type(repo_err).__name__,
            )
            raise HTTPException(
                status_code=503,
                detail="Registration approved in authentication store, but local persistence failed. Retry approval to complete recovery.",
            )

    # 4b. Persist UID mapping if not already linked
    existing_uid_for_user = repo.get_firebase_uid_for_user(nirmaan_user_id)
    if existing_uid_for_user is not None and existing_uid_for_user != target_uid:
        raise HTTPException(
            status_code=409,
            detail="Target Nirmaan user ID is already linked to a different Firebase UID.",
        )

    if repo.get_nirmaan_user_id_by_firebase_uid(target_uid) is None:
        try:
            repo.register_firebase_uid(target_uid, nirmaan_user_id)
        except ValueError:
            raise HTTPException(
                status_code=409,
                detail="Firebase UID mapping conflict detected during approval recovery.",
            )
        except Exception as map_err:
            logger.error(
                "Approval UID mapping persistence failed error_type=%s",
                type(map_err).__name__,
            )
            raise HTTPException(
                status_code=503,
                detail="Registration approved in authentication store, but UID mapping failed. Retry approval to complete recovery.",
            )

    return RegistrationDecisionResponse(
        status="success",
        message=f"Registration approved. User assigned to role '{approved_role}'.",
        uid=target_uid,
        nirmaan_user_id=nirmaan_user_id,
        assigned_role=approved_role,
    )


def reject_registration_transaction(
    target_uid: str,
    admin_user: User,
    reason: Optional[str] = None
) -> RegistrationDecisionResponse:
    """
    Concurrently safe rejection of a pending registration request.

    Execution Flow:
      1. Pre-flight check (caller is admin).
      2. Atomic Firestore transaction:
         - Verifies accountStatus == "pending"
         - Marks status as "rejected"
         - Preserves applicant data and records decision metadata
      3. Leaves user unmapped and unassigned (cannot access protected APIs).
      4. Does NOT delete Firebase Auth account.
    """
    if admin_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=403,
            detail="Access forbidden: Only platform administrators can reject registrations."
        )

    # Pre-flight check: Target cannot already be an approved active user
    if _get_repo().get_nirmaan_user_id_by_firebase_uid(target_uid) is not None:
        raise HTTPException(
            status_code=409,
            detail="Cannot reject: User already has an active approved mapping in Nirmaan."
        )

    fs_client = _get_firestore_client()
    user_ref = fs_client.collection("users").document(target_uid)

    @fb_firestore.transactional
    def _reject_in_transaction(transaction):
        snapshot = user_ref.get(transaction=transaction)
        if not snapshot.exists:
            raise HTTPException(
                status_code=404,
                detail="Registration request document not found in Firestore."
            )

        data = snapshot.to_dict() or {}
        current_status = (data.get("accountStatus") or "").strip().lower()

        if current_status != "pending":
            raise HTTPException(
                status_code=409,
                detail=f"Registration request is no longer pending (current status: '{current_status}')."
            )

        transaction.update(user_ref, {
            "accountStatus": "rejected",
            "rejectedAt": SERVER_TIMESTAMP,
            "rejectedBy": admin_user.user_id,
            "rejectionReason": (reason or "").strip() or "Application declined by administrator.",
        })

    try:
        transaction = fs_client.transaction()
        _reject_in_transaction(transaction)
    except HTTPException:
        raise
    except Exception as tx_err:
        logger.error("Registration rejection transaction failed error_type=%s", type(tx_err).__name__)
        raise HTTPException(
            status_code=503,
            detail="Registration rejection could not be completed at this time."
        )

    return RegistrationDecisionResponse(
        status="success",
        message="Registration request rejected.",
        uid=target_uid,
    )
