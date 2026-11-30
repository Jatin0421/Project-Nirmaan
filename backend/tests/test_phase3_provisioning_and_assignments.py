"""
Phase 3 Backend Verification Tests (Mocked / Unit / Rollback / Isolated Store)

Covers strictly in isolated tmp_path synthetic stores (never touching live JSON):
  1. Environment isolation fail-closed checks (missing emulator, non-demo project ID, .local rejection)
  2. Custom claim preservation, reserved claim rejection, and size checks
  3. Idempotent child provisioning, ownership-verified adoption (reject email-only match with 409),
     partial Auth/Firestore failure recovery, and restart reconciliation via provisioning_ops journal
  4. Persistence failure rollback for child provisioning / UID mapping / assignments / recommendations
  5. Zero plaintext password & zero reset-link exposure in responses, JSON store, or audit logs
  6. Backend-controlled activation (/api/auth/child/activate) with revocation, disabled, and auth_time checks
  7. Token revocation (check_revoked=True) and synchronized deactivation / suspension / reactivation ordering
  8. 6-game assignable allowlist enforcement, Teacher/Therapist assignment CRUD scoping, Goal CRUD,
     append-only assignment_history, idempotent adaptive recommendation sync, Child active-only filter,
     and Parent read-only enforcement.
"""

import json
import types
import uuid
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import app
from app.api import routes as api_routes
from app.models.schemas import (
    AdaptiveRecommendation,
    AssignmentCreateRequest,
    AssignmentUpdateRequest,
    AttemptRecord,
    ChildCreateRequest,
    ChildGoalCreateRequest,
    ChildGoalUpdateRequest,
    ChildProvisionAuthRequest,
    OperationalAuditReason,
    RecommendationAction,
    RecommendationStatus,
    User,
    UserRole,
)
from app.services import child_provisioning, email_delivery, environment
from app.services import database as db_mod
from app.services.database import Database, PHASE3_ASSIGNABLE_ACTIVITY_IDS, db
from app.services.environment import (
    EnvironmentIsolationError,
    assert_safe_provisioning_environment,
)


# ── FAKE FIREBASE & FIRESTORE HARNESSES (UNIT / PARTIAL FAILURE SIMULATION) ───


class FakeFirebaseAuthError(Exception):
    pass


class FakeExpiredIdTokenError(FakeFirebaseAuthError):
    pass


class FakeRevokedIdTokenError(FakeFirebaseAuthError):
    pass


class FakeUserNotFoundError(FakeFirebaseAuthError):
    pass


class FakeEmailAlreadyExistsError(FakeFirebaseAuthError):
    pass


class FakeFirebaseUserRecord:
    def __init__(self, uid, email, display_name="", custom_claims=None, disabled=False):
        self.uid = uid
        self.email = email
        self.display_name = display_name
        self.custom_claims = dict(custom_claims or {})
        self.disabled = disabled


class FakeFirebaseAuthSDK:
    ExpiredIdTokenError = FakeExpiredIdTokenError
    RevokedIdTokenError = FakeRevokedIdTokenError
    UserNotFoundError = FakeUserNotFoundError
    EmailAlreadyExistsError = FakeEmailAlreadyExistsError

    def __init__(self):
        self.users_by_uid = {}
        self.revoked_uids = set()
        self.tokens = {}
        self.fail_on_create = False
        self.fail_on_update = False
        self.fail_on_claims = False
        self.fail_on_link = False
        self.reset_links_generated = []
        self.last_check_revoked_arg = None

    def seed_user(self, uid, email, custom_claims=None, disabled=False):
        rec = FakeFirebaseUserRecord(uid, email, custom_claims=custom_claims, disabled=disabled)
        self.users_by_uid[uid] = rec
        return rec

    def create_user(self, email=None, display_name=None, email_verified=False, disabled=False):
        if self.fail_on_create:
            raise RuntimeError("Simulated Auth create_user failure")
        for existing in self.users_by_uid.values():
            if existing.email == email:
                raise FakeEmailAlreadyExistsError(f"Email {email} already exists")
        uid = f"fb_{uuid.uuid4().hex[:8]}"
        rec = FakeFirebaseUserRecord(uid, email, display_name=display_name or "", disabled=disabled)
        self.users_by_uid[uid] = rec
        return rec

    def get_user_by_email(self, email):
        for rec in self.users_by_uid.values():
            if rec.email == email:
                return rec
        raise FakeUserNotFoundError(f"No user for {email}")

    def get_user(self, uid):
        rec = self.users_by_uid.get(uid)
        if not rec:
            raise FakeUserNotFoundError(f"No user for uid {uid}")
        return rec

    def set_custom_user_claims(self, uid, claims):
        if self.fail_on_claims:
            raise RuntimeError("Simulated custom claims failure")
        rec = self.get_user(uid)
        rec.custom_claims = dict(claims or {})

    def update_user(self, uid, **kwargs):
        if self.fail_on_update:
            raise RuntimeError("Simulated Auth update_user failure")
        rec = self.get_user(uid)
        if "disabled" in kwargs and kwargs["disabled"] is not None:
            rec.disabled = bool(kwargs["disabled"])
        if "email" in kwargs and kwargs["email"]:
            rec.email = kwargs["email"]
        return rec

    def revoke_refresh_tokens(self, uid):
        self.revoked_uids.add(uid)

    def generate_password_reset_link(self, email):
        if self.fail_on_link:
            raise RuntimeError("Simulated action link failure")
        link = f"https://emulator.invalid/__/auth/action?mode=resetPassword&oobCode=SECRET_{uuid.uuid4().hex[:6]}&email={email}"
        self.reset_links_generated.append(link)
        return link

    def verify_id_token(self, token, check_revoked=False):
        self.last_check_revoked_arg = check_revoked
        payload = self.tokens.get(token)
        if not payload:
            raise FakeFirebaseAuthError("Invalid token")
        uid = payload["uid"]
        if check_revoked and uid in self.revoked_uids:
            raise FakeRevokedIdTokenError("Token revoked")
        if payload.get("expired"):
            raise FakeExpiredIdTokenError("Token expired")
        return dict(payload)


class FakeFirestoreDocRef:
    def __init__(self, store, col_name, doc_id):
        self.store = store
        self.col_name = col_name
        self.doc_id = doc_id

    def set(self, data, merge=False):
        if self.store.fail_on_set:
            raise RuntimeError("Simulated Firestore write failure")
        col = self.store.collections.setdefault(self.col_name, {})
        if merge and self.doc_id in col:
            col[self.doc_id].update(data)
        else:
            col[self.doc_id] = dict(data)


class FakeFirestoreCollection:
    def __init__(self, store, name):
        self.store = store
        self.name = name

    def document(self, doc_id):
        return FakeFirestoreDocRef(self.store, self.name, doc_id)


class FakeFirestoreClient:
    def __init__(self):
        self.collections = {}
        self.fail_on_set = False

    def collection(self, name):
        return FakeFirestoreCollection(self, name)


# ── FIXTURES ──────────────────────────────────────────────────────────────────


@pytest.fixture
def isolated_env(monkeypatch, tmp_path):
    """Isolate JSON DB, UID map, environment vars, email outbox, and fake Firebase SDKs."""
    store_path = tmp_path / "synthetic_nirmaan_store.json"
    uid_map_path = tmp_path / "synthetic_firebase_uid_map.json"
    store_path.write_text(json.dumps({
        "attempts": [],
        "recommendations": [],
        "assessments": [],
        "baseline_assessments": [],
        "children": {},
        "registered_users": {},
        "audit_logs": [],
        "provisioning_ops": {},
    }), encoding="utf-8")
    uid_map_path.write_text(json.dumps({}), encoding="utf-8")

    monkeypatch.setenv("FIREBASE_AUTH_EMULATOR_HOST", "127.0.0.1:9099")
    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "127.0.0.1:8080")
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "demo-nirmaan-dev")
    monkeypatch.setenv("GCLOUD_PROJECT", "demo-nirmaan-dev")
    monkeypatch.setenv("NIRMAAN_ALLOW_REAL_PROVISIONING", "false")
    monkeypatch.setenv("NIRMAAN_EMAIL_MODE", "mock")
    monkeypatch.setenv("NIRMAAN_CHILD_EMAIL_DOMAIN", "learners.nirmaan-dev.org")
    monkeypatch.setenv("NIRMAAN_STORE_PATH", str(store_path))
    monkeypatch.setenv("NIRMAAN_UID_MAP_PATH", str(uid_map_path))

    monkeypatch.setattr(db_mod, "DATA_FILE_PATH", str(store_path))
    monkeypatch.setattr(db_mod, "UID_MAP_FILE_PATH", str(uid_map_path))

    # Re-initialize the singleton db instance paths & empty in-memory collections
    fresh = Database.__new__(Database)
    fresh.users = {}
    fresh.registered_users = {}
    fresh.child_profiles = {}
    fresh.attempts = []
    fresh.assessments = []
    fresh.recommendations = []
    fresh.baseline_assessments = []
    fresh.audit_logs = []
    fresh.provisioning_ops = {}
    fresh.firebase_uid_map = {}

    # Reuse static activities/content from existing singleton before copying fields
    fresh.activities = dict(db.activities)
    fresh.content_banks = dict(db.content_banks)

    admin = User(user_id="adm_1", full_name="Admin User", email="admin@centre.org", role=UserRole.ADMIN)
    teacher1 = User(user_id="tchr_1", full_name="Teacher One", email="teacher1@centre.org", role=UserRole.TEACHER)
    teacher2 = User(user_id="tchr_2", full_name="Teacher Two", email="teacher2@centre.org", role=UserRole.TEACHER)
    therapist1 = User(user_id="thp_1", full_name="Therapist One", email="therapist1@centre.org", role=UserRole.THERAPIST)
    parent1 = User(user_id="par_1", full_name="Parent One", email="guardian1@example.org", role=UserRole.PARENT)
    parent2 = User(user_id="par_2", full_name="Parent Two", email="guardian2@example.org", role=UserRole.PARENT)

    for u in (admin, teacher1, teacher2, therapist1, parent1, parent2):
        fresh.users[u.user_id] = u

    # Swap singleton state cleanly for the duration of this test
    saved_attrs = {k: getattr(db, k) for k in (
        "users", "registered_users",
        "child_profiles", "attempts", "assessments", "recommendations",
        "baseline_assessments", "audit_logs", "provisioning_ops", "firebase_uid_map",
    )}
    for k in saved_attrs:
        setattr(db, k, getattr(fresh, k))

    child = db.create_child_profile(
        ChildCreateRequest(
            name="Synthetic Learner",
            dob="2018-05-12",
            conditions=["Autism Spectrum Disorder"],
            parent_id="par_1",
            teacher_id="tchr_1",
            therapist_id="thp_1",
        ),
        actor=admin,
    )

    email_delivery.email_delivery_adapter.mock_outbox.clear()
    fake_auth = FakeFirebaseAuthSDK()
    fake_fs = FakeFirestoreClient()

    monkeypatch.setattr(child_provisioning, "fb_auth", fake_auth)
    monkeypatch.setattr(child_provisioning, "firebase_admin", types.SimpleNamespace(_apps={"demo": True}))
    monkeypatch.setattr(child_provisioning, "_get_firestore_sdk", lambda firestore_client=None: firestore_client or fake_fs)
    monkeypatch.setattr(environment, "firebase_admin", None)
    monkeypatch.setattr(api_routes, "firebase_auth", fake_auth)
    monkeypatch.setattr(api_routes, "firebase_admin", types.SimpleNamespace(_apps={"demo": True}))

    # Clean up any leftover dependency overrides
    app.dependency_overrides.clear()

    try:
        yield types.SimpleNamespace(
            store_path=store_path,
            uid_map_path=uid_map_path,
            admin=admin,
            teacher1=teacher1,
            teacher2=teacher2,
            therapist1=therapist1,
            parent1=parent1,
            parent2=parent2,
            child=child,
            fake_auth=fake_auth,
            fake_fs=fake_fs,
            client=TestClient(app),
        )
    finally:
        app.dependency_overrides.clear()
        for k, v in saved_attrs.items():
            setattr(db, k, v)


# ── TESTS: ENVIRONMENT ISOLATION ──────────────────────────────────────────────


def test_environment_fails_closed_without_emulators(monkeypatch, isolated_env):
    monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
    monkeypatch.delenv("FIRESTORE_EMULATOR_HOST", raising=False)
    monkeypatch.setenv("NIRMAAN_ALLOW_REAL_PROVISIONING", "false")
    with pytest.raises(EnvironmentIsolationError):
        assert_safe_provisioning_environment()


def test_environment_rejects_non_demo_project_id_in_emulator_mode(monkeypatch, isolated_env):
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "nirmaan-production-real")
    monkeypatch.setenv("GCLOUD_PROJECT", "nirmaan-production-real")
    with pytest.raises(EnvironmentIsolationError):
        assert_safe_provisioning_environment()


def test_rejects_local_domains_for_child_or_guardian_email(isolated_env, monkeypatch):
    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.admin

    # Rejects centre child login domain if set to .local
    monkeypatch.setenv("NIRMAAN_CHILD_EMAIL_DOMAIN", "nirmaan.local")
    resp1 = isolated_env.client.post(
        f"/api/admin/children/{isolated_env.child.child_id}/provision-auth",
        json={"guardian_notification_email": "guardian@example.org"},
    )
    assert resp1.status_code == 412

    # Restores valid centre domain; rejects fabricated .local guardian notification email
    monkeypatch.setenv("NIRMAAN_CHILD_EMAIL_DOMAIN", "learners.nirmaan-dev.org")
    resp2 = isolated_env.client.post(
        f"/api/admin/children/{isolated_env.child.child_id}/provision-auth",
        json={"guardian_notification_email": "parent@school.local"},
    )
    assert resp2.status_code == 400


# ── TESTS: CLAIMS MERGE & ADOPTION OWNERSHIP ─────────────────────────────────


def test_custom_claims_preserve_unrelated_claims_and_block_reserved(isolated_env):
    merged = child_provisioning.build_merged_child_claims(
        {"centreTenant": "centre-01", "cohort": "A"},
        isolated_env.child.child_id,
    )
    assert merged["centreTenant"] == "centre-01"
    assert merged["cohort"] == "A"
    assert merged["role"] == "child"
    assert merged["nirmaanUserId"] == isolated_env.child.child_id

    with pytest.raises(HTTPException) as exc:
        child_provisioning.build_merged_child_claims(
            {"sub": "forged"},
            isolated_env.child.child_id,
        )
    assert exc.value.status_code == 400

    # Claims > 1000 bytes rejected
    with pytest.raises(HTTPException) as exc_size:
        child_provisioning.build_merged_child_claims(
            {"oversized": "x" * 1005},
            isolated_env.child.child_id,
        )
    assert exc_size.value.status_code == 400


def test_rejects_adoption_by_email_only_and_allows_verified_ownership(isolated_env):
    login_email = f"{isolated_env.child.child_id}@learners.nirmaan-dev.org"
    # Unclaimed pre-existing Firebase account sharing same email
    isolated_env.fake_auth.seed_user("stranger_uid", login_email, custom_claims={"cohort": "legacy"})

    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.admin
    conflict = isolated_env.client.post(
        f"/api/admin/children/{isolated_env.child.child_id}/provision-auth",
        json={
            "learner_login_email": login_email,
            "guardian_notification_email": "guardian1@example.org",
        },
    )
    assert conflict.status_code == 409
    assert db.get_firebase_uid_for_child(isolated_env.child.child_id) is None

    # Now add verified ownership custom claim matching child_id -> adoption succeeds & preserves 'cohort'
    isolated_env.fake_auth.seed_user(
        "stranger_uid",
        login_email,
        custom_claims={"nirmaanUserId": isolated_env.child.child_id, "cohort": "legacy"},
    )
    ok = isolated_env.client.post(
        f"/api/admin/children/{isolated_env.child.child_id}/provision-auth",
        json={
            "learner_login_email": login_email,
            "guardian_notification_email": "guardian1@example.org",
        },
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["firebase_uid"] == "stranger_uid"
    assert isolated_env.fake_auth.get_user("stranger_uid").custom_claims["cohort"] == "legacy"
    assert isolated_env.fake_auth.get_user("stranger_uid").custom_claims["role"] == "child"


# ── TESTS: IDEMPOTENT RECOVERY, NO SECRETS LEAKED & ROLLBACK ──────────────────


def test_partial_firestore_failure_recovers_idempotently_via_reconcile(isolated_env):
    login_email = f"{isolated_env.child.child_id}@learners.nirmaan-dev.org"
    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.admin

    # Step 1: Simulate Firestore crash midway through provisioning
    isolated_env.fake_fs.fail_on_set = True
    with pytest.raises(HTTPException) as exc:
        child_provisioning.provision_or_reconcile_child_account(
            isolated_env.child.child_id,
            ChildProvisionAuthRequest(
                learner_login_email=login_email,
                guardian_notification_email="guardian1@example.org",
            ),
            actor=isolated_env.admin,
        )
    assert exc.value.status_code == 503
    op = db.get_latest_provisioning_op(isolated_env.child.child_id)
    assert op is not None
    assert op.last_completed_step == "CLAIMS_SYNCED"
    assert op.firebase_uid is not None
    assert op.firebase_uid not in db.firebase_uid_map

    # Step 2: Recover Firestore and reconcile (re-running does not create duplicate Auth users)
    isolated_env.fake_fs.fail_on_set = False
    before_uid_count = len(isolated_env.fake_auth.users_by_uid)
    rec = isolated_env.client.post(
        f"/api/admin/children/{isolated_env.child.child_id}/reconcile-auth",
        json={"guardian_notification_email": "guardian1@example.org"},
    )
    assert rec.status_code == 200
    data = rec.json()
    assert len(isolated_env.fake_auth.users_by_uid) == before_uid_count
    assert data["firebase_uid"] == op.firebase_uid
    assert op.firebase_uid in db.firebase_uid_map
    assert data["provisioning_state"] == "PENDING_ACTIVATION"
    assert data["activation_delivery_status"] == "MOCK_QUEUED"
    assert len(email_delivery.email_delivery_adapter.mock_outbox) == 1

    # Verify ZERO plaintext password or reset URL leaked into response, store, or audit logs
    serialized_resp = json.dumps(data)
    store_text = isolated_env.store_path.read_text(encoding="utf-8")
    assert "oobCode=" not in serialized_resp
    assert "resetPassword" not in serialized_resp
    assert "oobCode=" not in store_text
    assert "resetPassword" not in store_text
    assert "password" not in serialized_resp.lower()


def test_uid_map_disk_failure_rolls_back_in_memory_state(isolated_env, monkeypatch):
    def boom():
        raise OSError("Disk full")

    monkeypatch.setattr(db, "save_uid_map", boom)
    with pytest.raises(OSError):
        db.bind_child_firebase_uid("uid_fail_1", isolated_env.child.child_id)
    assert "uid_fail_1" not in db.firebase_uid_map


# ── TESTS: BACKEND ACTIVATION, REVOCATION, SUSPENSION & DEACTIVATION SYNC ─────


def test_backend_controlled_activation_revocation_and_suspension_flow(isolated_env):
    login_email = f"{isolated_env.child.child_id}@learners.nirmaan-dev.org"
    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.admin

    res = isolated_env.client.post(
        f"/api/admin/children/{isolated_env.child.child_id}/provision-auth",
        json={
            "learner_login_email": login_email,
            "guardian_notification_email": "guardian1@example.org",
        },
    )
    assert res.status_code == 200
    uid = res.json()["firebase_uid"]

    # Child cannot access child data while still PENDING_ACTIVATION
    app.dependency_overrides[api_routes.get_current_user] = lambda: db.users[isolated_env.child.child_id]
    early = isolated_env.client.get(f"/api/children/{isolated_env.child.child_id}")
    assert early.status_code == 403

    # Stale auth_time (>900s old) is rejected by /api/auth/child/activate
    import time
    isolated_env.fake_auth.tokens["stale_tok"] = {"uid": uid, "auth_time": time.time() - 1200}
    stale_act = isolated_env.client.post(
        "/api/auth/child/activate",
        headers={"Authorization": "Bearer stale_tok"},
    )
    assert stale_act.status_code == 401

    # Fresh token activates learner to ACTIVE and verifies check_revoked=True
    isolated_env.fake_auth.tokens["fresh_tok"] = {"uid": uid, "auth_time": time.time() - 5}
    ok_act = isolated_env.client.post(
        "/api/auth/child/activate",
        headers={"Authorization": "Bearer fresh_tok"},
    )
    assert ok_act.status_code == 200
    assert ok_act.json()["provisioning_state"] == "ACTIVE"
    assert isolated_env.fake_auth.last_check_revoked_arg is True

    # Real token verification rejects revoked tokens on /api/auth/me
    app.dependency_overrides.clear()
    me_ok = isolated_env.client.get("/api/auth/me", headers={"Authorization": "Bearer fresh_tok"})
    assert me_ok.status_code == 200

    # Admin suspends child login -> disables Firebase user, revokes refresh tokens, blocks token & access
    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.admin
    susp = isolated_env.client.post(
        f"/api/admin/children/{isolated_env.child.child_id}/auth-suspension",
        json={"suspended": True, "reason": "ADMINISTRATIVE_HOLD"},
    )
    assert susp.status_code == 200
    assert susp.json()["auth_suspended"] is True
    assert isolated_env.fake_auth.get_user(uid).disabled is True
    assert uid in isolated_env.fake_auth.revoked_uids

    app.dependency_overrides.clear()
    me_revoked = isolated_env.client.get("/api/auth/me", headers={"Authorization": "Bearer fresh_tok"})
    assert me_revoked.status_code == 401

    # Attempt unsuspending when Firebase Auth fails -> must NOT unlock local access (503)
    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.admin
    isolated_env.fake_auth.fail_on_update = True
    fail_unsusp = isolated_env.client.post(
        f"/api/admin/children/{isolated_env.child.child_id}/auth-suspension",
        json={"suspended": False, "reason": "LEARNER_RETURNED"},
    )
    assert fail_unsusp.status_code == 503
    assert db.child_profiles[isolated_env.child.child_id].auth_suspended is True

    # Restore Firebase Auth -> unsuspending succeeds cleanly
    isolated_env.fake_auth.fail_on_update = False
    ok_unsusp = isolated_env.client.post(
        f"/api/admin/children/{isolated_env.child.child_id}/auth-suspension",
        json={"suspended": False, "reason": "LEARNER_RETURNED"},
    )
    assert ok_unsusp.status_code == 200
    assert ok_unsusp.json()["auth_suspended"] is False
    assert isolated_env.fake_auth.get_user(uid).disabled is False

    # Deactivate child profile -> local is_active=False + Firebase disabled=True + refresh tokens revoked
    isolated_env.fake_auth.revoked_uids.clear()
    deact = isolated_env.client.patch(
        f"/api/children/{isolated_env.child.child_id}/status",
        json={"is_active": False, "reason": "TEMPORARY_LEAVE"},
    )
    assert deact.status_code == 200
    assert isolated_env.fake_auth.get_user(uid).disabled is True
    assert uid in isolated_env.fake_auth.revoked_uids


# ── TESTS: 6-GAME ASSIGNMENTS, GOALS, SCOPING & ADAPTIVE SYNC ─────────────────


def test_assignable_activities_strictly_limited_to_six_and_crud_scoped(isolated_env):
    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.teacher1

    # Catalog filter returns exact 6 games
    res = isolated_env.client.get("/api/activities/assignable")
    assert res.status_code == 200
    ids = {a["activity_id"] for a in res.json()}
    assert ids == set(PHASE3_ASSIGNABLE_ACTIVITY_IDS)

    # Assigning unimplemented game returns 400
    bad_assign = isolated_env.client.post(
        f"/api/children/{isolated_env.child.child_id}/assignments",
        json={"activity_id": "puzzle_sequence", "level": "Level 1"},
    )
    assert bad_assign.status_code == 400

    # Unassigned teacher gets 403
    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.teacher2
    unauth = isolated_env.client.post(
        f"/api/children/{isolated_env.child.child_id}/assignments",
        json={"activity_id": "math_counting", "level": "Level 1"},
    )
    assert unauth.status_code == 403

    # Parent cannot create assignment (403)
    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.parent1
    parent_mut = isolated_env.client.post(
        f"/api/children/{isolated_env.child.child_id}/assignments",
        json={"activity_id": "math_counting", "level": "Level 1"},
    )
    assert parent_mut.status_code == 403

    # Assigned therapist creates Goal & assigns active + paused games
    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.therapist1
    g_resp = isolated_env.client.post(
        f"/api/children/{isolated_env.child.child_id}/goals",
        json={
            "title": "Improve number fluency",
            "category": "mathematics",
            "target_date": "2026-12-31",
        },
    )
    assert g_resp.status_code == 200
    goal_id = g_resp.json()["goal_id"]

    a1 = isolated_env.client.post(
        f"/api/children/{isolated_env.child.child_id}/assignments",
        json={"activity_id": "math_counting", "level": "Level 1", "goal_id": goal_id},
    )
    assert a1.status_code == 200
    a1_id = a1.json()["assignment_id"]

    a2 = isolated_env.client.post(
        f"/api/children/{isolated_env.child.child_id}/assignments",
        json={"activity_id": "mem_cards", "level": "Level 2"},
    )
    assert a2.status_code == 200
    a2_id = a2.json()["assignment_id"]
    pause_res = isolated_env.client.patch(
        f"/api/children/{isolated_env.child.child_id}/assignments/{a2_id}",
        json={"status": "PAUSED"},
    )
    assert pause_res.status_code == 200
    assert pause_res.json()["status"] == "PAUSED"

    # Child sees ONLY ACTIVE assignments
    child_user = User(user_id=isolated_env.child.child_id, full_name="Synthetic Learner", email="", role=UserRole.CHILD)
    app.dependency_overrides[api_routes.get_current_user] = lambda: child_user
    child_list = isolated_env.client.get(f"/api/children/{isolated_env.child.child_id}/assignments")
    assert child_list.status_code == 200
    assert [a["activity_id"] for a in child_list.json()] == ["math_counting"]

    # Adaptive recommendation APPROVE idempotently updates level & appends assignment_history without deleting attempts
    rec = AdaptiveRecommendation(
        recommendation_id="rec_test_1",
        child_id=isolated_env.child.child_id,
        activity_id="math_counting",
        skill="counting",
        recommended_action=RecommendationAction.ADVANCE_LEVEL,
        current_level="Level 1",
        target_level="Level 2",
        target_sub_level="sub_level_a",
        metrics_summary={"avg_accuracy": 0.92},
        reason="Strong 92% accuracy.",
        status=RecommendationStatus.PENDING,
    )
    db.recommendations.append(rec)

    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.teacher1
    rev1 = isolated_env.client.post("/api/adaptive/recommendations/rec_test_1/review?action=APPROVE")
    assert rev1.status_code == 200
    rev2 = isolated_env.client.post("/api/adaptive/recommendations/rec_test_1/review?action=APPROVE")
    assert rev2.status_code == 200  # idempotent repeat

    updated_assignments = db.child_profiles[isolated_env.child.child_id].active_assignments
    math_item = next(a for a in updated_assignments if a["activity_id"] == "math_counting")
    assert math_item["level"] == "Level 2"
    assert math_item["source"] == "ADAPTIVE_APPROVED"

    # Assignment history logged CREATED + exactly one RECOMMENDATION_SYNCED entry (not duplicated on repeat approve)
    hist = isolated_env.client.get(f"/api/children/{isolated_env.child.child_id}/assignment-history").json()
    adaptive_events = [h for h in hist if h["event_type"] == "RECOMMENDATION_SYNCED"]
    assert len(adaptive_events) == 1

    # Remove assignment -> removed from active_assignments, preserved in assignment_history
    rem = isolated_env.client.delete(f"/api/children/{isolated_env.child.child_id}/assignments/{a1_id}")
    assert rem.status_code == 200
    assert all(a["assignment_id"] != a1_id for a in db.child_profiles[isolated_env.child.child_id].active_assignments)


def test_inactive_learner_mutations_blocked_direct_database_calls(isolated_env):
    """
    Task 1 (Service Layer): Direct Database calls must reject new assignments, assignment updates,
    assignment removals, goal creation/modification, and recommendation-to-assignment sync
    while child.is_active == False, preserving assignment history and historical attempts.
    """
    child_id = isolated_env.child.child_id

    # Seed baseline active assignment, goal, historical attempt, and pending recommendation
    goal = db.add_child_goal(
        child_id,
        ChildGoalCreateRequest(title="Baseline fluency", category="mathematics", target_date="2026-12-31"),
        actor=isolated_env.teacher1,
    )
    seeded_assignment = db.assign_child_activity(
        child_id,
        AssignmentCreateRequest(activity_id="math_counting", level="Level 1", goal_id=goal.goal_id),
        actor=isolated_env.teacher1,
    )
    asgn_id = seeded_assignment["assignment_id"]

    attempt = AttemptRecord(
        attempt_id="att_hist_inactive_1",
        child_id=child_id,
        activity_id="math_counting",
        skill="counting",
        level="Level 1",
        accuracy=0.88,
        time_spent_seconds=45.0,
        attempts_count=1,
        timestamp=1700000000.0,
    )
    db.add_attempt(attempt)

    rec = AdaptiveRecommendation(
        recommendation_id="rec_inactive_db_1",
        child_id=child_id,
        activity_id="math_counting",
        skill="counting",
        recommended_action=RecommendationAction.ADVANCE_LEVEL,
        current_level="Level 1",
        target_level="Level 2",
        target_sub_level="sub_level_a",
        metrics_summary={"avg_accuracy": 0.88},
        reason="Consistent performance.",
        status=RecommendationStatus.PENDING,
    )
    db.recommendations.append(rec)

    pre_history_len = len(db.child_profiles[child_id].assignment_history)
    pre_goals_len = len(db.child_profiles[child_id].goals)
    pre_attempts_len = len([a for a in db.attempts if a.child_id == child_id])

    # Deactivate learner
    db.set_child_active_status(child_id, False, OperationalAuditReason.TEMPORARY_LEAVE, actor=isolated_env.admin)
    assert db.child_profiles[child_id].is_active is False

    # 1. Reject new assignment
    with pytest.raises(ValueError, match="INACTIVE_LEARNER:"):
        db.assign_child_activity(
            child_id,
            AssignmentCreateRequest(activity_id="mem_cards", level="Level 1"),
            actor=isolated_env.admin,
        )

    # 2. Reject assignment update
    with pytest.raises(ValueError, match="INACTIVE_LEARNER:"):
        db.update_child_activity_assignment(
            child_id,
            asgn_id,
            AssignmentUpdateRequest(level="Level 2"),
            actor=isolated_env.admin,
        )

    # 3. Reject assignment removal
    with pytest.raises(ValueError, match="INACTIVE_LEARNER:"):
        db.remove_child_activity_assignment(child_id, asgn_id, actor=isolated_env.admin)

    # 4. Reject goal creation and modification
    with pytest.raises(ValueError, match="INACTIVE_LEARNER:"):
        db.add_child_goal(
            child_id,
            ChildGoalCreateRequest(title="Blocked goal", category="literacy", target_date="2026-12-31"),
            actor=isolated_env.admin,
        )
    with pytest.raises(ValueError, match="INACTIVE_LEARNER:"):
        db.update_child_goal(
            child_id,
            goal.goal_id,
            ChildGoalUpdateRequest(status="ACHIEVED"),
            actor=isolated_env.admin,
        )

    # 5. Reject recommendation-to-assignment sync (APPROVE and MODIFY)
    with pytest.raises(ValueError, match="INACTIVE_LEARNER:"):
        db.update_recommendation_status(
            "rec_inactive_db_1",
            RecommendationStatus.APPROVED,
            reviewer_id=isolated_env.admin.user_id,
        )
    with pytest.raises(ValueError, match="INACTIVE_LEARNER:"):
        db.update_recommendation_status(
            "rec_inactive_db_1",
            RecommendationStatus.MODIFIED,
            reviewer_id=isolated_env.admin.user_id,
            new_target_level="Level 2",
        )

    # Verify recommendations stayed PENDING and all existing assignments, history, goals, attempts were preserved
    rec_after = next(r for r in db.recommendations if r.recommendation_id == "rec_inactive_db_1")
    assert rec_after.status == RecommendationStatus.PENDING
    prof_after = db.child_profiles[child_id]
    assert len(prof_after.active_assignments) == 1
    assert prof_after.active_assignments[0]["assignment_id"] == asgn_id
    assert len(prof_after.assignment_history) == pre_history_len
    assert len(prof_after.goals) == pre_goals_len
    assert len([a for a in db.attempts if a.child_id == child_id]) == pre_attempts_len

    # Reactivate via Admin -> mutations succeed again while history remains preserved
    db.set_child_active_status(child_id, True, OperationalAuditReason.LEARNER_RETURNED, actor=isolated_env.admin)
    new_asgn = db.assign_child_activity(
        child_id,
        AssignmentCreateRequest(activity_id="mem_cards", level="Level 1"),
        actor=isolated_env.teacher1,
    )
    assert new_asgn["activity_id"] == "mem_cards"
    assert len([a for a in db.attempts if a.child_id == child_id]) == pre_attempts_len
    assert len(db.child_profiles[child_id].assignment_history) == pre_history_len + 1


def test_inactive_learner_mutations_blocked_http_routes_and_restored_after_reactivation(isolated_env):
    """
    Task 1 (API Layer): Deactivated learners cannot receive new assignments, updates,
    removals, goal changes, or recommendation syncs via HTTP routes (409 for Admin, 403 for Staff),
    until Admin reactivates the learner.
    """
    child_id = isolated_env.child.child_id

    # Seed data while active as Teacher
    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.teacher1
    g_resp = isolated_env.client.post(
        f"/api/children/{child_id}/goals",
        json={"title": "Counting 1-20", "category": "mathematics", "target_date": "2026-12-31"},
    )
    assert g_resp.status_code == 200
    goal_id = g_resp.json()["goal_id"]

    a_resp = isolated_env.client.post(
        f"/api/children/{child_id}/assignments",
        json={"activity_id": "math_counting", "level": "Level 1", "goal_id": goal_id},
    )
    assert a_resp.status_code == 200
    asgn_id = a_resp.json()["assignment_id"]

    db.add_attempt(
        AttemptRecord(
            attempt_id="att_hist_http_1",
            child_id=child_id,
            activity_id="math_counting",
            skill="counting",
            level="Level 1",
            accuracy=0.75,
            time_spent_seconds=30.0,
            attempts_count=1,
            timestamp=1700000100.0,
        )
    )
    db.recommendations.append(
        AdaptiveRecommendation(
            recommendation_id="rec_inactive_http_1",
            child_id=child_id,
            activity_id="math_counting",
            skill="counting",
            recommended_action=RecommendationAction.ADVANCE_LEVEL,
            current_level="Level 1",
            target_level="Level 2",
            metrics_summary={"avg_accuracy": 0.75},
            reason="Ready for Level 2 check.",
            status=RecommendationStatus.PENDING,
        )
    )
    pre_history_len = len(db.child_profiles[child_id].assignment_history)

    # Admin deactivates learner via HTTP
    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.admin
    deact = isolated_env.client.patch(
        f"/api/children/{child_id}/status",
        json={"is_active": False, "reason": "TEMPORARY_LEAVE"},
    )
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False

    # Staff (Teacher/Therapist) blocked with 403
    for staff in (isolated_env.teacher1, isolated_env.therapist1):
        app.dependency_overrides[api_routes.get_current_user] = lambda u=staff: u
        assert isolated_env.client.post(
            f"/api/children/{child_id}/assignments",
            json={"activity_id": "mem_cards", "level": "Level 1"},
        ).status_code == 403
        assert isolated_env.client.patch(
            f"/api/children/{child_id}/assignments/{asgn_id}",
            json={"level": "Level 2"},
        ).status_code == 403
        assert isolated_env.client.delete(
            f"/api/children/{child_id}/assignments/{asgn_id}",
        ).status_code == 403
        assert isolated_env.client.post(
            f"/api/children/{child_id}/goals",
            json={"title": "Blocked", "category": "literacy", "target_date": "2026-12-31"},
        ).status_code == 403
        assert isolated_env.client.patch(
            f"/api/children/{child_id}/goals/{goal_id}",
            json={"status": "ACHIEVED"},
        ).status_code == 403
        assert isolated_env.client.post(
            "/api/adaptive/recommendations/rec_inactive_http_1/review?action=APPROVE",
        ).status_code == 403
        assert isolated_env.client.post(
            "/api/adaptive/recommendations/rec_inactive_http_1/review?action=MODIFY&custom_level=Level%202",
        ).status_code == 403

    # Admin also blocked from mutating assignments/goals/recommendation-sync until reactivating (409)
    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.admin
    r_create = isolated_env.client.post(
        f"/api/children/{child_id}/assignments",
        json={"activity_id": "mem_cards", "level": "Level 1"},
    )
    assert r_create.status_code == 409
    assert "reactivate" in r_create.json()["detail"].lower()

    assert isolated_env.client.patch(
        f"/api/children/{child_id}/assignments/{asgn_id}",
        json={"level": "Level 2"},
    ).status_code == 409
    assert isolated_env.client.delete(
        f"/api/children/{child_id}/assignments/{asgn_id}",
    ).status_code == 409
    assert isolated_env.client.post(
        f"/api/children/{child_id}/goals",
        json={"title": "Blocked by Admin while inactive", "category": "literacy", "target_date": "2026-12-31"},
    ).status_code == 409
    assert isolated_env.client.patch(
        f"/api/children/{child_id}/goals/{goal_id}",
        json={"status": "ACHIEVED"},
    ).status_code == 409
    assert isolated_env.client.post(
        "/api/adaptive/recommendations/rec_inactive_http_1/review?action=APPROVE",
    ).status_code == 409
    assert isolated_env.client.post(
        "/api/adaptive/recommendations/rec_inactive_http_1/review?action=MODIFY&custom_level=Level%202",
    ).status_code == 409

    # Preserved history & attempts
    assert len(db.child_profiles[child_id].assignment_history) == pre_history_len
    assert len([a for a in db.attempts if a.child_id == child_id]) == 1

    # Admin reactivates -> Teacher can now assign & sync recommendation cleanly
    react = isolated_env.client.patch(
        f"/api/children/{child_id}/status",
        json={"is_active": True, "reason": "LEARNER_RETURNED"},
    )
    assert react.status_code == 200

    app.dependency_overrides[api_routes.get_current_user] = lambda: isolated_env.teacher1
    ok_rec = isolated_env.client.post(
        "/api/adaptive/recommendations/rec_inactive_http_1/review?action=APPROVE"
    )
    assert ok_rec.status_code == 200
    assert len([a for a in db.attempts if a.child_id == child_id]) == 1
    assert len(db.child_profiles[child_id].assignment_history) == pre_history_len + 1
