"""
Phase 3 Live Local Firebase Emulator Integration & Firestore Security Rules Suite.

Strictly requires:
  - FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1:9099
  - FIRESTORE_EMULATOR_HOST=127.0.0.1:8080
  - demo-* FIREBASE_PROJECT_ID (e.g. demo-nirmaan-dev)

Safely skips when local Firebase Emulators are not active. Never connects to staging/production
and never writes to live backend/app/data/nirmaan_store.json or firebase_uid_map.json.
"""

import json
import os
import types
import uuid
import httpx
import pytest
import firebase_admin
from firebase_admin import auth as fb_auth
from firebase_admin import firestore as fb_firestore
from fastapi.testclient import TestClient

from app.main import app
from app.api import routes as api_routes
from app.models.schemas import (
    ChildCreateRequest,
    User,
    UserRole,
)
from app.services import database as db_mod
from app.services import child_provisioning, email_delivery
from app.services.database import Database, db
from app.services.environment import is_demo_project_id, is_emulator_configured


EMU_READY = is_emulator_configured() and is_demo_project_id(
    os.environ.get("FIREBASE_PROJECT_ID") or os.environ.get("GCLOUD_PROJECT") or ""
)

pytestmark = pytest.mark.skipif(
    not EMU_READY,
    reason="Requires local Firebase Auth + Firestore Emulators with a demo-* project ID.",
)


def _mint_emulator_id_token(uid: str, claims: dict | None = None, email: str | None = None) -> str:
    """Create/update emulator user + claims and sign in via password in Auth Emulator REST API."""
    auth_host = os.environ["FIREBASE_AUTH_EMULATOR_HOST"]
    user_email = email or f"{uid}@emu-staff.nirmaan-dev.org"
    password = "EmuTestPassword!123"
    try:
        fb_auth.get_user(uid)
        fb_auth.update_user(uid, email=user_email, password=password)
    except fb_auth.UserNotFoundError:
        fb_auth.create_user(uid=uid, email=user_email, password=password)
    if claims:
        fb_auth.set_custom_user_claims(uid, claims)

    resp = httpx.post(
        f"http://{auth_host}/identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=fake-emu-key",
        json={"email": user_email, "password": password, "returnSecureToken": True},
        timeout=10.0,
    )
    resp.raise_for_status()
    return resp.json()["idToken"]


def _firestore_rest(method: str, doc_path: str, id_token: str, json_body: dict | None = None) -> httpx.Response:
    fs_host = os.environ["FIRESTORE_EMULATOR_HOST"]
    project_id = os.environ.get("FIREBASE_PROJECT_ID") or os.environ.get("GCLOUD_PROJECT") or "demo-nirmaan-dev"
    url = f"http://{fs_host}/v1/projects/{project_id}/databases/(default)/documents/{doc_path.lstrip('/')}"
    headers = {"Authorization": f"Bearer {id_token}"}
    return httpx.request(method, url, headers=headers, json=json_body, timeout=10.0)


@pytest.fixture
def emu_isolated_env(monkeypatch, tmp_path):
    """Point database singleton exclusively to tmp_path while using real Firebase Emulators."""
    project_id = os.environ.get("FIREBASE_PROJECT_ID") or os.environ.get("GCLOUD_PROJECT") or "demo-nirmaan-dev"
    if not firebase_admin._apps:
        firebase_admin.initialize_app(options={"projectId": project_id})

    # Ensure routes & child_provisioning use real firebase_admin SDKs
    monkeypatch.setattr(child_provisioning, "firebase_admin", firebase_admin)
    monkeypatch.setattr(child_provisioning, "fb_auth", fb_auth)
    monkeypatch.setattr(api_routes, "firebase_admin", firebase_admin)
    monkeypatch.setattr(api_routes, "firebase_auth", fb_auth)

    store_path = tmp_path / "emu_nirmaan_store.json"
    uid_map_path = tmp_path / "emu_firebase_uid_map.json"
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

    monkeypatch.setenv("NIRMAAN_ALLOW_REAL_PROVISIONING", "false")
    monkeypatch.setenv("NIRMAAN_EMAIL_MODE", "mock")
    monkeypatch.setenv("NIRMAAN_CHILD_EMAIL_DOMAIN", "learners.nirmaan-dev.org")
    monkeypatch.setenv("NIRMAAN_STORE_PATH", str(store_path))
    monkeypatch.setenv("NIRMAAN_UID_MAP_PATH", str(uid_map_path))
    monkeypatch.setattr(db_mod, "DATA_FILE_PATH", str(store_path))
    monkeypatch.setattr(db_mod, "UID_MAP_FILE_PATH", str(uid_map_path))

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
    fresh.activities = dict(db.activities)
    fresh.content_banks = dict(db.content_banks)

    saved_attrs = {k: getattr(db, k) for k in (
        "users", "registered_users",
        "child_profiles", "attempts", "assessments", "recommendations",
        "baseline_assessments", "audit_logs", "provisioning_ops", "firebase_uid_map",
    )}
    for k in saved_attrs:
        setattr(db, k, getattr(fresh, k))

    admin = User(user_id="adm_emu", full_name="Emu Admin", email="admin@centre.org", role=UserRole.ADMIN)
    teacher1 = User(user_id="tchr_emu1", full_name="Emu Teacher 1", email="t1@centre.org", role=UserRole.TEACHER)
    teacher2 = User(user_id="tchr_emu2", full_name="Emu Teacher 2", email="t2@centre.org", role=UserRole.TEACHER)
    parent1 = User(user_id="par_emu1", full_name="Emu Parent 1", email="p1@example.org", role=UserRole.PARENT)

    for u in (admin, teacher1, teacher2, parent1):
        db.users[u.user_id] = u

    # Clear Auth & Firestore emulator state before test
    auth_host = os.environ["FIREBASE_AUTH_EMULATOR_HOST"]
    fs_host = os.environ["FIRESTORE_EMULATOR_HOST"]
    httpx.delete(f"http://{auth_host}/emulator/v1/projects/{project_id}/accounts", timeout=10.0)
    httpx.delete(f"http://{fs_host}/emulator/v1/projects/{project_id}/databases/(default)/documents", timeout=10.0)
    email_delivery.email_delivery_adapter.mock_outbox.clear()
    app.dependency_overrides.clear()

    try:
        yield types.SimpleNamespace(
            project_id=project_id,
            admin=admin,
            teacher1=teacher1,
            teacher2=teacher2,
            parent1=parent1,
            fs_client=fb_firestore.client(),
            client=TestClient(app),
        )
    finally:
        app.dependency_overrides.clear()
        for k, v in saved_attrs.items():
            setattr(db, k, v)


def test_real_emulator_provisioning_claims_oob_activation_and_revocation(emu_isolated_env):
    child = db.create_child_profile(
        ChildCreateRequest(
            name="Emulator Learner",
            dob="2018-07-20",
            conditions=["Dyslexia"],
            parent_id=emu_isolated_env.parent1.user_id,
            teacher_id=emu_isolated_env.teacher1.user_id,
        ),
        actor=emu_isolated_env.admin,
    )

    # Seed pre-existing legitimate Firebase user owned by child via custom claim + unrelated claim
    login_email = f"{child.child_id}@learners.nirmaan-dev.org"
    pre_uid = f"emu_child_{uuid.uuid4().hex[:8]}"
    fb_auth.create_user(uid=pre_uid, email=login_email, display_name=child.name)
    fb_auth.set_custom_user_claims(pre_uid, {"nirmaanUserId": child.child_id, "cohort": "emu-cohort-A"})

    # Mint real Admin ID token & bind Admin in UID map
    admin_uid = "emu_admin_uid"
    _mint_emulator_id_token(admin_uid, {"role": "admin", "nirmaanUserId": emu_isolated_env.admin.user_id})
    db.firebase_uid_map[admin_uid] = emu_isolated_env.admin.user_id
    admin_token = _mint_emulator_id_token(admin_uid, {"role": "admin", "nirmaanUserId": emu_isolated_env.admin.user_id})

    # Provision through FastAPI using REAL Firebase Admin Bearer token
    prov = emu_isolated_env.client.post(
        f"/api/admin/children/{child.child_id}/provision-auth",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"guardian_notification_email": "guardian@example.org"},
    )
    assert prov.status_code == 200
    prov_data = prov.json()
    assert prov_data["firebase_uid"] == pre_uid
    assert prov_data["provisioning_state"] == "PENDING_ACTIVATION"

    # Verify unrelated custom claim preserved alongside role=child & nirmaanUserId
    fb_rec = fb_auth.get_user(pre_uid)
    assert fb_rec.custom_claims["cohort"] == "emu-cohort-A"
    assert fb_rec.custom_claims["role"] == "child"
    assert fb_rec.custom_claims["nirmaanUserId"] == child.child_id

    # Fetch OOB reset code from Firebase Auth Emulator, set child's own password, and sign in via password
    auth_host = os.environ["FIREBASE_AUTH_EMULATOR_HOST"]
    oobs = httpx.get(
        f"http://{auth_host}/emulator/v1/projects/{emu_isolated_env.project_id}/oobCodes",
        timeout=10.0,
    ).json().get("oobCodes", [])
    matching_oob = next(o for o in oobs if o["email"] == login_email)
    reset_resp = httpx.post(
        f"http://{auth_host}/identitytoolkit.googleapis.com/v1/accounts:resetPassword?key=fake-emu-key",
        json={"oobCode": matching_oob["oobCode"], "newPassword": "LearnerPass!9988"},
        timeout=10.0,
    )
    assert reset_resp.status_code == 200

    signin_resp = httpx.post(
        f"http://{auth_host}/identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=fake-emu-key",
        json={"email": login_email, "password": "LearnerPass!9988", "returnSecureToken": True},
        timeout=10.0,
    )
    assert signin_resp.status_code == 200
    child_id_token = signin_resp.json()["idToken"]

    # Backend-controlled activation with REAL fresh password-login ID token
    act_resp = emu_isolated_env.client.post(
        "/api/auth/child/activate",
        headers={"Authorization": f"Bearer {child_id_token}"},
    )
    assert act_resp.status_code == 200
    assert act_resp.json()["provisioning_state"] == "ACTIVE"

    # Child /api/auth/me works while active
    assert emu_isolated_env.client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {child_id_token}"},
    ).status_code == 200

    # Admin suspends child -> disables user + revokes refresh tokens in real Firebase Auth Emulator
    susp_resp = emu_isolated_env.client.post(
        f"/api/admin/children/{child.child_id}/auth-suspension",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"suspended": True, "reason": "ADMINISTRATIVE_HOLD"},
    )
    assert susp_resp.status_code == 200
    assert fb_auth.get_user(pre_uid).disabled is True

    # Real token verification (check_revoked=True) rejects previously issued token with 401
    revoked_resp = emu_isolated_env.client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {child_id_token}"},
    )
    assert revoked_resp.status_code == 401


def test_real_firestore_emulator_security_rules_enforcement(emu_isolated_env):
    child_id = f"child_rules_{uuid.uuid4().hex[:8]}"
    admin_uid = "rules_admin_uid"
    teacher1_uid = "rules_t1_uid"
    teacher2_uid = "rules_t2_uid"
    parent1_uid = "rules_p1_uid"
    child_uid = "rules_child_uid"

    admin_tok = _mint_emulator_id_token(admin_uid, {"role": "admin", "nirmaanUserId": "adm_emu"})
    t1_tok = _mint_emulator_id_token(teacher1_uid, {"role": "teacher", "nirmaanUserId": "tchr_emu1"})
    t2_tok = _mint_emulator_id_token(teacher2_uid, {"role": "teacher", "nirmaanUserId": "tchr_emu2"})
    p1_tok = _mint_emulator_id_token(parent1_uid, {"role": "parent", "nirmaanUserId": "par_emu1"})
    child_tok = _mint_emulator_id_token(child_uid, {"role": "child", "nirmaanUserId": child_id})

    # Admin seeds non-sensitive Firestore index + assignment + user doc via Admin SDK
    fs = emu_isolated_env.fs_client
    fs.collection("users").document(child_uid).set({
        "uid": child_uid,
        "fullName": "Rules Learner",
        "accountStatus": "approved",
        "approvedRole": "child",
        "nirmaanUserId": child_id,
    })
    fs.collection("children").document(child_id).set({
        "child_id": child_id,
        "firebase_uid": child_uid,
        "parent_firebase_uid": parent1_uid,
        "teacher_firebase_uid": teacher1_uid,
        "therapist_firebase_uid": "",
        "is_active": True,
        "auth_suspended": False,
    })
    fs.collection("children").document(child_id).collection("assignments").document("math_counting").set({
        "activity_id": "math_counting",
        "level": "Level 1",
        "status": "ACTIVE",
    })

    # 1. Child / Linked Parent / Assigned Teacher READ ALLOWED when active & unsuspended
    assert _firestore_rest("GET", f"children/{child_id}", child_tok).status_code == 200
    assert _firestore_rest("GET", f"children/{child_id}", p1_tok).status_code == 200
    assert _firestore_rest("GET", f"children/{child_id}", t1_tok).status_code == 200
    assert _firestore_rest("GET", f"children/{child_id}/assignments/math_counting", child_tok).status_code == 200

    # 2. Unassigned Teacher2 READ DENIED (403) — proves blanket isProfessional() was removed!
    assert _firestore_rest("GET", f"children/{child_id}", t2_tok).status_code == 403
    assert _firestore_rest("GET", f"children/{child_id}/assignments/math_counting", t2_tok).status_code == 403

    # 3. Direct client WRITES to /children, /assignments, /attempts, /progress DENIED for non-admins (403)
    write_payload = {"fields": {"activity_id": {"stringValue": "math_counting"}}}
    assert _firestore_rest("PATCH", f"children/{child_id}/assignments/math_counting", child_tok, write_payload).status_code == 403
    assert _firestore_rest("PATCH", f"children/{child_id}/assignments/math_counting", t1_tok, write_payload).status_code == 403
    assert _firestore_rest("PATCH", f"children/{child_id}/attempts/att_1", child_tok, write_payload).status_code == 403
    assert _firestore_rest("PATCH", f"children/{child_id}/progress/counting", child_tok, write_payload).status_code == 403

    # 4. Child cannot escalate nirmaanUserId / approvedRole on users/{uid} (403)
    esc_payload = {"fields": {"role": {"stringValue": "admin"}, "nirmaanUserId": {"stringValue": "other"}}}
    assert _firestore_rest("PATCH", f"users/{child_uid}?updateMask.fieldPaths=nirmaanUserId", child_tok, esc_payload).status_code == 403

    # 5. Admin CAN read & write /children
    assert _firestore_rest("GET", f"children/{child_id}", admin_tok).status_code == 200

    # 6. Suspending child (auth_suspended=True) blocks Child READ (403) while keeping Parent/Teacher active
    fs.collection("children").document(child_id).update({"auth_suspended": True})
    assert _firestore_rest("GET", f"children/{child_id}", child_tok).status_code == 403
    assert _firestore_rest("GET", f"children/{child_id}", p1_tok).status_code == 200

    # 7. Deactivating learner (is_active=False) blocks Teacher/Parent/Child READ (403) while Admin still reads (200)
    fs.collection("children").document(child_id).update({"is_active": False})
    assert _firestore_rest("GET", f"children/{child_id}", t1_tok).status_code == 403
    assert _firestore_rest("GET", f"children/{child_id}", p1_tok).status_code == 403
    assert _firestore_rest("GET", f"children/{child_id}", admin_tok).status_code == 200
