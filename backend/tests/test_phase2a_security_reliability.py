"""
Phase 2A Regression Tests — Security, Reliability & Readiness Hardening.

Covers:
1. Vision endpoint (`POST /api/vision/analyze-trace`) child ownership & role authorization.
2. Logout (`POST /api/auth/logout`) token verification & explicit `revoke_all_sessions` behavior.
3. Admin approval split-brain recovery, fault-injection, idempotency, and UID conflict handling.
4. Database readiness & liveness health checks (`/health`, `/health/live`, `/health/ready`).
"""

from pathlib import Path
import sys
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

import app.api.routes as routes_mod  # noqa: E402
import app.main as main_mod  # noqa: E402
import app.services.admin_approval as approval_mod  # noqa: E402
import app.services.database as db_mod  # noqa: E402
import app.services.db_factory as db_factory_mod  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models.schemas import (  # noqa: E402
    ChildProfile,
    DisabilityCategory,
    User,
    UserRole,
)
from app.services.database import Database  # noqa: E402
from app.services.json_repository import JsonDatabaseRepository  # noqa: E402


def _make_isolated_db(tmp_path: Path) -> Database:
    store = tmp_path / "store.json"
    uid_map = tmp_path / "uid_map.json"
    db = Database(store_path=str(store), uid_map_path=str(uid_map))
    db.users.clear()
    db.registered_users.clear()
    db.child_profiles.clear()
    db.firebase_uid_map.clear()
    db.firebase_uid_map.update(
        {
            "fb_admin": "admin_1",
            "fb_teacher": "teacher_1",
            "fb_therapist": "therapist_1",
            "fb_parent": "parent_1",
            "fb_child_1": "child_1",
            "fb_child_2": "child_2",
        }
    )
    for u in (
        User(user_id="admin_1", full_name="Admin", email="admin@syn.test", role=UserRole.ADMIN),
        User(user_id="teacher_1", full_name="Teacher", email="teacher@syn.test", role=UserRole.TEACHER),
        User(user_id="therapist_1", full_name="Therapist", email="therapist@syn.test", role=UserRole.THERAPIST),
        User(user_id="parent_1", full_name="Parent", email="parent@syn.test", role=UserRole.PARENT),
        User(user_id="child_1", full_name="Child One", email="c1@syn.test", role=UserRole.CHILD),
        User(user_id="child_2", full_name="Child Two", email="c2@syn.test", role=UserRole.CHILD),
    ):
        db.create_registered_user(u)
    db.child_profiles["child_1"] = ChildProfile(
        child_id="child_1",
        name="Child One",
        age=7,
        parent_id="parent_1",
        teacher_id="teacher_1",
        therapist_id="therapist_1",
        disabilities=[DisabilityCategory.DYSGRAPHIA],
        is_active=True,
    )
    db.child_profiles["child_2"] = ChildProfile(
        child_id="child_2",
        name="Child Two",
        age=8,
        parent_id="parent_other",
        teacher_id="teacher_other",
        therapist_id="therapist_other",
        disabilities=[DisabilityCategory.DYSGRAPHIA],
        is_active=True,
    )
    db._save_to_disk()
    db.save_uid_map()
    return db


@pytest.fixture
def phase2a_env(tmp_path, monkeypatch):
    db = _make_isolated_db(tmp_path)
    repo = JsonDatabaseRepository(db)
    monkeypatch.setattr(db_mod, "db", db)
    monkeypatch.setattr(routes_mod, "get_repository", lambda *a, **kw: repo)
    monkeypatch.setattr(approval_mod, "get_repository", lambda *a, **kw: repo)
    monkeypatch.setattr(db_factory_mod, "get_repository", lambda *a, **kw: repo)
    monkeypatch.setattr(main_mod, "get_repository", lambda *a, **kw: repo)

    app = create_app()
    return app, db, repo


class _FakeAuthExc(Exception):
    pass


class _RevokedIdTokenError(_FakeAuthExc):
    pass


class _FakeFirebaseAuth:
    ExpiredIdTokenError = _FakeAuthExc
    RevokedIdTokenError = _RevokedIdTokenError

    def __init__(self):
        self.revoked_uids = set()
        self.revoke_calls = []

    def verify_id_token(self, token: str, check_revoked: bool = False):
        if not token or token == "invalid":
            raise _FakeAuthExc("invalid token")
        uid = token.replace("tok_", "")
        if check_revoked and uid in self.revoked_uids:
            raise _RevokedIdTokenError("token revoked")
        return {"uid": uid}

    def revoke_refresh_tokens(self, uid: str):
        self.revoke_calls.append(uid)
        self.revoked_uids.add(uid)

    def get_user(self, uid: str):
        return SimpleNamespace(uid=uid)


# ── 1. Vision Analysis Endpoint Authorization ─────────────────────────────────


def test_vision_analyze_trace_enforces_child_and_role_authorization(phase2a_env, monkeypatch):
    app, _db, _repo = phase2a_env
    fake_auth = _FakeFirebaseAuth()
    monkeypatch.setattr(routes_mod, "firebase_admin", SimpleNamespace(_apps={"default": True}))
    monkeypatch.setattr(routes_mod, "firebase_auth", fake_auth)

    base_payload = {
        "template_type": "circle",
        "stroke_points": [{"x": 100, "y": 100}, {"x": 120, "y": 110}, {"x": 140, "y": 130}],
        "canvas_width": 400,
        "canvas_height": 400,
    }

    with TestClient(app) as client:
        # Unauthenticated -> 401
        assert client.post("/api/vision/analyze-trace", json=base_payload).status_code == 401

        # Child own access (omitted child_id and explicit own child_id) -> 200
        h_child = {"Authorization": "Bearer tok_fb_child_1"}
        assert client.post("/api/vision/analyze-trace", json=base_payload, headers=h_child).status_code == 200
        assert (
            client.post(
                "/api/vision/analyze-trace",
                json={**base_payload, "child_id": "child_1"},
                headers=h_child,
            ).status_code
            == 200
        )
        # Child accessing another child -> 403
        assert (
            client.post(
                "/api/vision/analyze-trace",
                json={**base_payload, "child_id": "child_2"},
                headers=h_child,
            ).status_code
            == 403
        )

        # Parent: own child 200, unrelated child 403, omitted child_id 403
        h_parent = {"Authorization": "Bearer tok_fb_parent"}
        assert (
            client.post(
                "/api/vision/analyze-trace",
                json={**base_payload, "child_id": "child_1"},
                headers=h_parent,
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/vision/analyze-trace",
                json={**base_payload, "child_id": "child_2"},
                headers=h_parent,
            ).status_code
            == 403
        )
        assert client.post("/api/vision/analyze-trace", json=base_payload, headers=h_parent).status_code == 403

        # Teacher: assigned child 200, unassigned child 403
        h_teacher = {"Authorization": "Bearer tok_fb_teacher"}
        assert (
            client.post(
                "/api/vision/analyze-trace",
                json={**base_payload, "child_id": "child_1"},
                headers=h_teacher,
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/vision/analyze-trace",
                json={**base_payload, "child_id": "child_2"},
                headers=h_teacher,
            ).status_code
            == 403
        )

        # Therapist: assigned child 200, unassigned child 403
        h_therapist = {"Authorization": "Bearer tok_fb_therapist"}
        assert (
            client.post(
                "/api/vision/analyze-trace",
                json={**base_payload, "child_id": "child_1"},
                headers=h_therapist,
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/vision/analyze-trace",
                json={**base_payload, "child_id": "child_2"},
                headers=h_therapist,
            ).status_code
            == 403
        )

        # Admin: any valid child 200, omitted child_id 403
        h_admin = {"Authorization": "Bearer tok_fb_admin"}
        assert (
            client.post(
                "/api/vision/analyze-trace",
                json={**base_payload, "child_id": "child_2"},
                headers=h_admin,
            ).status_code
            == 200
        )
        assert client.post("/api/vision/analyze-trace", json=base_payload, headers=h_admin).status_code == 403


# ── 2. Logout and Token Revocation ────────────────────────────────────────────


def test_logout_verifies_token_and_supports_explicit_global_revocation(phase2a_env, monkeypatch):
    app, _db, _repo = phase2a_env
    fake_auth = _FakeFirebaseAuth()
    monkeypatch.setattr(routes_mod, "firebase_admin", SimpleNamespace(_apps={"default": True}))
    monkeypatch.setattr(routes_mod, "firebase_auth", fake_auth)

    with TestClient(app) as client:
        # Unauthenticated / invalid logout -> 401
        assert client.post("/api/auth/logout").status_code == 401
        assert (
            client.post("/api/auth/logout", headers={"Authorization": "Bearer invalid"}).status_code
            == 401
        )

        h_teacher = {"Authorization": "Bearer tok_fb_teacher"}

        # Default logout: single-device acknowledgement without global revocation
        res_default = client.post("/api/auth/logout", headers=h_teacher)
        assert res_default.status_code == 200
        assert res_default.json()["revoked_all_sessions"] is False
        assert fake_auth.revoke_calls == []
        assert client.get("/api/auth/me", headers=h_teacher).status_code == 200

        # Explicit global logout: revokes refresh tokens; subsequent requests fail check_revoked=True
        res_global = client.post(
            "/api/auth/logout",
            json={"revoke_all_sessions": True},
            headers=h_teacher,
        )
        assert res_global.status_code == 200
        assert res_global.json()["revoked_all_sessions"] is True
        assert fake_auth.revoke_calls == ["fb_teacher"]
        assert client.get("/api/auth/me", headers=h_teacher).status_code == 401


# ── 3. Admin Approval Recovery & Fault-Injection ──────────────────────────────


class _FakeSnapshot:
    def __init__(self, data):
        self._data = data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _FakeDocRef:
    def __init__(self, store: dict, uid: str):
        self._store = store
        self._uid = uid

    def get(self, transaction=None):
        return _FakeSnapshot(self._store.get(self._uid))


class _FakeTransaction:
    def __init__(self, store: dict):
        self._store = store
        self._pending = []

    def update(self, ref: _FakeDocRef, fields: dict):
        self._pending.append((ref._uid, fields))

    def commit(self):
        for uid, fields in self._pending:
            self._store[uid] = {**self._store.get(uid, {}), **fields}


class _FakeFirestoreClient:
    def __init__(self, docs: dict):
        self._docs = docs

    def collection(self, name: str):
        assert name == "users"
        return self

    def document(self, uid: str):
        return _FakeDocRef(self._docs, uid)

    def transaction(self):
        return _FakeTransaction(self._docs)


def _fake_transactional(fn):
    def wrapper(tx):
        res = fn(tx)
        tx.commit()
        return res

    return wrapper


def test_admin_approval_fault_injection_recovery_and_conflicts(phase2a_env, monkeypatch):
    _app, db, repo = phase2a_env
    admin_user = User(user_id="admin_1", full_name="Admin", email="admin@syn.test", role=UserRole.ADMIN)
    fake_auth = _FakeFirebaseAuth()
    docs = {
        "fb_pending_1": {
            "fullName": "New Teacher",
            "email": "newt@syn.test",
            "requestedRole": "teacher",
            "accountStatus": "pending",
        },
        "fb_pending_2": {
            "fullName": "Second Teacher",
            "email": "secondt@syn.test",
            "requestedRole": "teacher",
            "accountStatus": "pending",
        },
    }
    fs = _FakeFirestoreClient(docs)
    monkeypatch.setattr(approval_mod, "firebase_auth", fake_auth)
    monkeypatch.setattr(approval_mod, "fb_firestore", SimpleNamespace(transactional=_fake_transactional))
    monkeypatch.setattr(approval_mod, "_get_firestore_client", lambda: fs)

    # A. Firestore succeeds, repo.create_registered_user fails -> 503 (never false success)
    orig_create = repo.create_registered_user
    monkeypatch.setattr(repo, "create_registered_user", lambda _u: (_ for _ in ()).throw(RuntimeError("disk full")))
    with pytest.raises(Exception) as exc1:
        approval_mod.approve_registration_transaction("fb_pending_1", admin_user)
    assert exc1.value.status_code == 503
    assert docs["fb_pending_1"]["accountStatus"] == "approved"
    nid_1 = docs["fb_pending_1"]["nirmaanUserId"]
    assert repo.get_user_by_id(nid_1) is None

    # B. Retry: create_registered_user succeeds, register_firebase_uid fails -> 503
    monkeypatch.setattr(repo, "create_registered_user", orig_create)
    orig_reg_uid = repo.register_firebase_uid
    monkeypatch.setattr(repo, "register_firebase_uid", lambda _u, _n: (_ for _ in ()).throw(RuntimeError("uid io fail")))
    with pytest.raises(Exception) as exc2:
        approval_mod.approve_registration_transaction("fb_pending_1", admin_user)
    assert exc2.value.status_code == 503
    assert repo.get_user_by_id(nid_1) is not None
    assert repo.get_nirmaan_user_id_by_firebase_uid("fb_pending_1") is None

    # C. Retry after partial failure -> recovers cleanly with NO duplicate user records
    monkeypatch.setattr(repo, "register_firebase_uid", orig_reg_uid)
    recovered = approval_mod.approve_registration_transaction("fb_pending_1", admin_user)
    assert recovered.status == "success"
    assert recovered.nirmaan_user_id == nid_1
    assert repo.get_nirmaan_user_id_by_firebase_uid("fb_pending_1") == nid_1
    assert len([u for u in db.registered_users.values() if u.user_id == nid_1]) == 1

    # D. Repeated approval after full completion -> 409 without duplicate user records
    with pytest.raises(Exception) as exc_dup:
        approval_mod.approve_registration_transaction("fb_pending_1", admin_user)
    assert exc_dup.value.status_code == 409
    assert len([u for u in db.registered_users.values() if u.user_id == nid_1]) == 1

    # E. UID mapping conflict: Firestore doc points to nirmaanUserId already linked to fb_pending_1
    docs["fb_pending_2"]["nirmaanUserId"] = nid_1
    with pytest.raises(Exception) as exc_conflict:
        approval_mod.approve_registration_transaction("fb_pending_2", admin_user)
    assert exc_conflict.value.status_code == 409


# ── 4. Database Readiness & Health Checks ─────────────────────────────────────


def test_health_readiness_json_postgres_unavailable_and_exception(phase2a_env, monkeypatch):
    app, _db, repo = phase2a_env

    with TestClient(app) as client:
        # Healthy JSON backend
        r_json = client.get("/health")
        assert r_json.status_code == 200
        assert r_json.json()["status"] == "healthy"
        assert r_json.json()["readiness"] == "ready"
        assert r_json.json()["database"] == "ready"
        assert r_json.json()["database_backend"] == "json"
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 200

        # Healthy PostgreSQL backend (mocked repository & backend name)
        monkeypatch.setattr(main_mod, "get_active_backend_name", lambda: "postgresql")
        monkeypatch.setattr(
            main_mod,
            "get_repository",
            lambda: SimpleNamespace(verify_connectivity=lambda: True),
        )
        r_pg = client.get("/health")
        assert r_pg.status_code == 200
        assert r_pg.json()["database_backend"] == "postgresql"
        assert r_pg.json()["database"] == "ready"

        # Database unavailable (verify_connectivity returns False) -> 503
        monkeypatch.setattr(
            main_mod,
            "get_repository",
            lambda: SimpleNamespace(verify_connectivity=lambda: False),
        )
        r_down = client.get("/health")
        assert r_down.status_code == 503
        assert r_down.json()["status"] == "unhealthy"
        assert r_down.json()["readiness"] == "not_ready"
        assert r_down.json()["database"] == "unavailable"
        assert client.get("/health/live").status_code == 200

        # Repository connectivity exception -> 503 without leaking DSN/secrets
        def _boom():
            raise RuntimeError("postgresql://secretuser:SuperSecretPass@db.internal:5432/nirmaan")

        monkeypatch.setattr(main_mod, "get_repository", _boom)
        r_exc = client.get("/health")
        assert r_exc.status_code == 503
        body_text = r_exc.text
        assert "SuperSecretPass" not in body_text
        assert "secretuser" not in body_text
        assert "db.internal" not in body_text


def test_phase2a2_json_repository_readiness_and_corrupted_state(tmp_path, monkeypatch):
    """
    Phase 2A.2: Verify JsonDatabaseRepository.verify_connectivity() and /health/ready
    accurately reflect _store_load_failed, _uid_map_load_failed, and missing attributes.
    """
    from app.services.database import CorruptedStoreError

    # 1 & 6. Healthy isolated JSON database -> verify_connectivity() True, /health/ready 200
    healthy_db = _make_isolated_db(tmp_path)
    healthy_repo = JsonDatabaseRepository(healthy_db)
    assert healthy_repo.verify_connectivity() is True

    app = create_app()
    monkeypatch.setattr(main_mod, "get_repository", lambda *a, **kw: healthy_repo)
    with TestClient(app) as client:
        assert client.get("/health/ready").status_code == 200
        assert client.get("/health/live").status_code == 200

        # 2 & 7. Corrupted store -> _store_load_failed=True, verify_connectivity() False, /health/ready 503
        bad_store = tmp_path / "corrupt_store.json"
        bad_store.write_text("{}", encoding="utf-8")
        ok_uid = tmp_path / "ok_uid_map.json"
        ok_uid.write_text("{}", encoding="utf-8")
        corrupt_store_db = Database(store_path=str(bad_store), uid_map_path=str(ok_uid))
        bad_store.write_text("{corrupt-json", encoding="utf-8")
        with pytest.raises(CorruptedStoreError):
            corrupt_store_db._load_from_disk()
        assert corrupt_store_db._store_load_failed is True
        corrupt_store_repo = JsonDatabaseRepository(corrupt_store_db)
        assert corrupt_store_repo.verify_connectivity() is False
        assert bad_store.read_text(encoding="utf-8") == "{corrupt-json"

        monkeypatch.setattr(main_mod, "get_repository", lambda *a, **kw: corrupt_store_repo)
        r_store_fail = client.get("/health/ready")
        assert r_store_fail.status_code == 503
        assert r_store_fail.json()["database"] == "unavailable"
        assert client.get("/health/live").status_code == 200

        # 3 & 8. Corrupted UID map -> _uid_map_load_failed=True, verify_connectivity() False, /health/ready 503
        ok_store = tmp_path / "ok_store.json"
        ok_store.write_text("{}", encoding="utf-8")
        bad_uid = tmp_path / "corrupt_uid_map.json"
        bad_uid.write_text("{}", encoding="utf-8")
        corrupt_uid_db = Database(store_path=str(ok_store), uid_map_path=str(bad_uid))
        bad_uid.write_text("{corrupt-uid-map", encoding="utf-8")
        with pytest.raises(Exception):
            corrupt_uid_db._load_uid_map()
        assert corrupt_uid_db._uid_map_load_failed is True
        corrupt_uid_repo = JsonDatabaseRepository(corrupt_uid_db)
        assert corrupt_uid_repo.verify_connectivity() is False
        assert bad_uid.read_text(encoding="utf-8") == "{corrupt-uid-map"

        monkeypatch.setattr(main_mod, "get_repository", lambda *a, **kw: corrupt_uid_repo)
        r_uid_fail = client.get("/health/ready")
        assert r_uid_fail.status_code == 503
        assert r_uid_fail.json()["database"] == "unavailable"
        assert client.get("/health/live").status_code == 200

        # 4. Missing failure-state attributes on wrapped db handled safely without AttributeError
        minimal_db = SimpleNamespace()
        minimal_repo = JsonDatabaseRepository(minimal_db)
        assert minimal_repo.verify_connectivity() is True
        minimal_repo._db = None
        assert minimal_repo.verify_connectivity() is False


