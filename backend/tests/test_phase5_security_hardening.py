"""
Phase 5 Step 1: Security & Privacy Hardening Verification Suite
==============================================================

Covers:
1. Learner profile data minimization across all 5 roles on GET /api/children and
   GET /api/children/{child_id} (plus report child_info alignment), without mutating
   stored learner records.
2. Cross-child / unassigned staff / unrelated parent authorization denial (403).
3. User directory (GET /api/auth/users) Admin-only enforcement, 403 for non-admins,
   exclusion of private email addresses, and preservation of assignment workflows.
4. Safe structured logging & sanitized exception handling in routes.py and admin_approval.py.
5. Environment-driven CORS validation, production fail-closed startup validation,
   HTTP security headers, and configurable sliding-window rate limiting.
"""

import asyncio
import concurrent.futures
import json
import logging
import sys
import types

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

import app.api.routes as routes_mod
import app.main as main_mod
import app.services.admin_approval as approval_mod
import app.services.database as db_mod
import app.services.environment as env_mod
from app.models.schemas import (
    AssignmentCreateRequest,
    ChildCreateRequest,
    DisabilityCategory,
    User,
    UserRole,
)
from app.services.database import Database


@pytest.fixture
def sec_env(tmp_path, monkeypatch):
    """Isolated temporary Database wired into the FastAPI app for security tests."""
    store_path = str(tmp_path / "sec_store.json")
    uid_map_path = str(tmp_path / "sec_uid_map.json")
    iso_db = Database(store_path=store_path, uid_map_path=uid_map_path)
    iso_db.users.clear()
    iso_db.child_profiles.clear()
    iso_db.registered_users.clear()
    iso_db.attempts.clear()
    iso_db.activity_sessions.clear()
    iso_db.recommendations.clear()

    admin = User(user_id="sec_admin", full_name="Sec Admin", email="admin@centre.example", role=UserRole.ADMIN)
    teacher_a = User(user_id="sec_teacher_a", full_name="Teacher A", email="ta@centre.example", role=UserRole.TEACHER)
    teacher_b = User(user_id="sec_teacher_b", full_name="Teacher B", email="tb@centre.example", role=UserRole.TEACHER)
    therapist_a = User(user_id="sec_therapist_a", full_name="Therapist A", email="tha@centre.example", role=UserRole.THERAPIST)
    therapist_b = User(user_id="sec_therapist_b", full_name="Therapist B", email="thb@centre.example", role=UserRole.THERAPIST)
    parent_a = User(user_id="sec_parent_a", full_name="Parent A", email="pa@centre.example", role=UserRole.PARENT)
    parent_b = User(user_id="sec_parent_b", full_name="Parent B", email="pb@centre.example", role=UserRole.PARENT)

    for u in (admin, teacher_a, teacher_b, therapist_a, therapist_b, parent_a, parent_b):
        iso_db.create_registered_user(u)

    child_a = iso_db.create_child_profile(
        ChildCreateRequest(
            full_name="Synthetic Learner A",
            dob="2018-03-21",
            support_context=[DisabilityCategory.DYSLEXIA, DisabilityCategory.ADHD],
            teacher_id=teacher_a.user_id,
            therapist_id=therapist_a.user_id,
            parent_id=parent_a.user_id,
            guardian_contact="+91-9000000001",
            interests=["animals", "vehicles"],
            initial_observations="CONFIDENTIAL_CLINICAL_NOTE_ALPHA",
        ),
        actor=admin,
    )
    child_a.guardian_notification_email = "notify-alpha@centre.example"
    child_a.learner_login_email = "learner.alpha@demo-centre.example"
    iso_db._save_to_disk()

    child_b = iso_db.create_child_profile(
        ChildCreateRequest(
            full_name="Synthetic Learner B",
            dob="2017-09-10",
            support_context=[DisabilityCategory.AUTISM],
            teacher_id=teacher_b.user_id,
            therapist_id=therapist_b.user_id,
            parent_id=parent_b.user_id,
            guardian_contact="+91-9000000002",
            interests=["music"],
            initial_observations="CONFIDENTIAL_CLINICAL_NOTE_BETA",
        ),
        actor=admin,
    )

    child_a_user = iso_db.users[child_a.child_id]
    child_b_user = iso_db.users[child_b.child_id]

    monkeypatch.setattr(db_mod, "db", iso_db)
    monkeypatch.setattr(routes_mod, "db", iso_db)
    monkeypatch.setattr(approval_mod, "db", iso_db)

    main_mod.app.state.rate_limiter.reset()
    state = {"current_user": admin}
    main_mod.app.dependency_overrides[routes_mod.get_current_user] = lambda: state["current_user"]
    try:
        with TestClient(main_mod.app) as client:
            yield {
                "db": iso_db,
                "client": client,
                "state": state,
                "child_a": child_a,
                "child_b": child_b,
                "users": {
                    "admin": admin,
                    "teacher_a": teacher_a,
                    "teacher_b": teacher_b,
                    "therapist_a": therapist_a,
                    "therapist_b": therapist_b,
                    "parent_a": parent_a,
                    "parent_b": parent_b,
                    "child_a": child_a_user,
                    "child_b": child_b_user,
                },
            }
    finally:
        main_mod.app.dependency_overrides.clear()
        main_mod.app.state.rate_limiter.reset()


class TestLearnerProfileDataMinimization:
    """Verify role-scoped projections on GET /api/children & GET /api/children/{child_id}."""

    PROHIBITED_SENSITIVE_FIELDS = {
        "dob",
        "guardian_contact",
        "guardian_notification_email",
        "learner_login_email",
        "initial_observations",
        "auth_provisioning_state",
        "auth_suspended",
        "auth_suspended_at",
        "auth_suspended_by",
        "auth_sync_pending_reason",
        "created_by",
        "created_at",
        "updated_by",
        "updated_at",
        "deactivated_by",
        "deactivated_at",
        "assignment_history",
    }

    def test_admin_retains_required_administrative_fields(self, sec_env):
        sec_env["state"]["current_user"] = sec_env["users"]["admin"]
        cid = sec_env["child_a"].child_id

        list_resp = sec_env["client"].get("/api/children")
        detail_resp = sec_env["client"].get(f"/api/children/{cid}")
        assert list_resp.status_code == 200
        assert detail_resp.status_code == 200

        detail = detail_resp.json()
        assert detail["child_id"] == cid
        assert detail["dob"] == "2018-03-21"
        assert detail["guardian_contact"] == "+91-9000000001"
        assert detail["guardian_notification_email"] == "notify-alpha@centre.example"
        assert detail["initial_observations"] == "CONFIDENTIAL_CLINICAL_NOTE_ALPHA"
        assert len(list_resp.json()) == 2

    @pytest.mark.parametrize("staff_key", ["teacher_a", "therapist_a"])
    def test_teacher_and_therapist_receive_only_operational_fields(self, sec_env, staff_key):
        sec_env["state"]["current_user"] = sec_env["users"][staff_key]
        cid = sec_env["child_a"].child_id

        list_resp = sec_env["client"].get("/api/children")
        detail_resp = sec_env["client"].get(f"/api/children/{cid}")
        assert list_resp.status_code == 200
        assert detail_resp.status_code == 200

        items = list_resp.json()
        assert [c["child_id"] for c in items] == [cid]
        for payload in (items[0], detail_resp.json()):
            assert payload["name"] == "Synthetic Learner A"
            assert isinstance(payload["age"], int)
            assert "support_context" in payload
            assert "goals" in payload
            assert "active_assignments" in payload
            for forbidden in self.PROHIBITED_SENSITIVE_FIELDS | {"parent_id"}:
                assert forbidden not in payload
            serialized = str(payload)
            assert "CONFIDENTIAL_CLINICAL_NOTE_ALPHA" not in serialized
            assert "notify-alpha@centre.example" not in serialized
            assert "+91-9000000001" not in serialized
            assert "2018-03-21" not in serialized

    def test_parent_receives_only_linked_child_minimized_fields(self, sec_env):
        sec_env["state"]["current_user"] = sec_env["users"]["parent_a"]
        cid = sec_env["child_a"].child_id

        list_resp = sec_env["client"].get("/api/children")
        detail_resp = sec_env["client"].get(f"/api/children/{cid}")
        assert list_resp.status_code == 200
        assert detail_resp.status_code == 200

        items = list_resp.json()
        assert [c["child_id"] for c in items] == [cid]
        for payload in (items[0], detail_resp.json()):
            assert payload["child_id"] == cid
            assert payload["parent_id"] == "sec_parent_a"
            for forbidden in self.PROHIBITED_SENSITIVE_FIELDS | {
                "support_context",
                "teacher_id",
                "therapist_id",
            }:
                assert forbidden not in payload

    def test_child_never_receives_dob_age_contacts_or_clinical_notes(self, sec_env):
        sec_env["state"]["current_user"] = sec_env["users"]["child_a"]
        cid = sec_env["child_a"].child_id

        list_resp = sec_env["client"].get("/api/children")
        detail_resp = sec_env["client"].get(f"/api/children/{cid}")
        assert list_resp.status_code == 200
        assert detail_resp.status_code == 200

        items = list_resp.json()
        assert [c["child_id"] for c in items] == [cid]
        for payload in (items[0], detail_resp.json()):
            assert set(payload.keys()) == {
                "child_id",
                "name",
                "interests",
                "goals",
                "active_assignments",
                "is_active",
            }
            for forbidden in self.PROHIBITED_SENSITIVE_FIELDS | {
                "age",
                "support_context",
                "strengths",
                "difficulties",
                "baseline_status",
                "teacher_id",
                "therapist_id",
                "parent_id",
            }:
                assert forbidden not in payload

        # Stored DB record must remain intact
        stored = sec_env["db"].child_profiles[cid]
        assert stored.dob == "2018-03-21"
        assert stored.guardian_contact == "+91-9000000001"
        assert stored.initial_observations == "CONFIDENTIAL_CLINICAL_NOTE_ALPHA"

    def test_cross_child_and_unassigned_access_denied_403(self, sec_env):
        cid_b = sec_env["child_b"].child_id
        for role_key in ("teacher_a", "therapist_a", "parent_a", "child_a"):
            sec_env["state"]["current_user"] = sec_env["users"][role_key]
            assert sec_env["client"].get(f"/api/children/{cid_b}").status_code == 403


class TestUserDirectoryRestriction:
    """Verify GET /api/auth/users returns minimal admin directory & blocks non-admin roles."""

    def test_admin_gets_minimal_directory_without_emails(self, sec_env):
        sec_env["state"]["current_user"] = sec_env["users"]["admin"]
        resp = sec_env["client"].get("/api/auth/users")
        assert resp.status_code == 200
        rows = resp.json()
        assert len(rows) >= 7
        for row in rows:
            assert set(row.keys()) == {"user_id", "full_name", "role"}
            assert "email" not in row
            assert "created_at" not in row

    @pytest.mark.parametrize("role_key", ["teacher_a", "therapist_a", "parent_a", "child_a"])
    def test_non_admin_roles_forbidden_from_user_directory(self, sec_env, role_key):
        sec_env["state"]["current_user"] = sec_env["users"][role_key]
        resp = sec_env["client"].get("/api/auth/users")
        assert resp.status_code == 403

    def test_teacher_and_therapist_activity_assignment_workflows_preserved(self, sec_env):
        cid = sec_env["child_a"].child_id
        sec_env["state"]["current_user"] = sec_env["users"]["teacher_a"]
        create_res = sec_env["client"].post(
            f"/api/children/{cid}/assignments",
            json={"activity_id": "math_counting", "level": "Level 1"},
        )
        assert create_res.status_code == 200
        list_res = sec_env["client"].get(f"/api/children/{cid}/assignments")
        assert list_res.status_code == 200
        assert any(a["activity_id"] == "math_counting" for a in list_res.json())


class TestSafeLoggingAndExceptionHandling:
    """Ensure API error responses and logs do not leak SDK exceptions or sensitive PII."""

    def test_register_firestore_failure_sanitized_in_response_and_logs(self, sec_env, monkeypatch, caplog):
        secret_sdk_marker = "SECRET_SDK_DSN_TOKEN_12345_INTERNAL_HOST"

        monkeypatch.setattr(
            routes_mod,
            "_verify_firebase_token",
            lambda auth: {"uid": "reg_uid_1", "email": "new.teacher@centre.example"},
        )

        class _BoomFirestore:
            def collection(self, _name):
                raise RuntimeError(secret_sdk_marker)

        fake_firestore_mod = types.ModuleType("firebase_admin.firestore")
        fake_firestore_mod.client = lambda: _BoomFirestore()
        fake_cloud_mod = types.ModuleType("google.cloud.firestore_v1")
        fake_cloud_mod.SERVER_TIMESTAMP = "SERVER_TS"
        monkeypatch.setitem(sys.modules, "firebase_admin.firestore", fake_firestore_mod)
        monkeypatch.setitem(sys.modules, "google.cloud.firestore_v1", fake_cloud_mod)
        import firebase_admin
        monkeypatch.setattr(firebase_admin, "firestore", fake_firestore_mod, raising=False)

        with caplog.at_level(logging.ERROR, logger="nirmaan.api"):
            resp = sec_env["client"].post(
                "/api/auth/register",
                headers={"Authorization": "Bearer synthetic-valid-token"},
                json={
                    "full_name": "New Teacher",
                    "email": "new.teacher@centre.example",
                    "requested_role": "teacher",
                },
            )

        assert resp.status_code == 503
        assert secret_sdk_marker not in resp.text
        assert "synthetic-valid-token" not in caplog.text
        assert secret_sdk_marker not in caplog.text

    def test_admin_approval_and_listing_errors_do_not_leak_sdk_exceptions(self, sec_env, monkeypatch):
        secret_err = "INTERNAL_FIRESTORE_QUOTA_PROJECT_999_SECRET"
        sec_env["state"]["current_user"] = sec_env["users"]["admin"]

        class _FailClient:
            def collection(self, _name):
                class _Col:
                    def stream(self):
                        raise RuntimeError(secret_err)

                    def document(self, _uid):
                        return object()
                return _Col()

            def transaction(self):
                raise RuntimeError(secret_err)

        monkeypatch.setattr(approval_mod, "_get_firestore_client", lambda: _FailClient())

        list_resp = sec_env["client"].get("/api/admin/registration-requests")
        assert list_resp.status_code == 500
        assert secret_err not in list_resp.text

        class _FakeFbAuth:
            class UserNotFoundError(Exception):
                pass

            def get_user(self, _uid):
                raise RuntimeError(secret_err)

        monkeypatch.setattr(approval_mod, "firebase_auth", _FakeFbAuth())
        approve_resp = sec_env["client"].post("/api/admin/registration-requests/uid_x/approve")
        assert approve_resp.status_code == 503
        assert secret_err not in approve_resp.text


class TestProductionConfigurationAndHardening:
    """Verify environment-driven CORS, production startup checks, headers, and rate limits."""

    def test_cors_and_runtime_validation_by_environment(self, monkeypatch, tmp_path):
        # Development preserves localhost origins
        monkeypatch.setenv("NIRMAAN_ENV", "development")
        monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
        dev_origins = env_mod.resolve_cors_origins()
        assert "http://localhost:5173" in dev_origins
        assert "*" not in dev_origins

        # Wildcard is rejected even in development
        monkeypatch.setenv("ALLOWED_ORIGINS", "*")
        with pytest.raises(env_mod.EnvironmentIsolationError):
            env_mod.resolve_cors_origins()

        # Production rejects missing origins, HTTP origins, localhost, emulators, and missing Firebase creds
        monkeypatch.setenv("NIRMAAN_ENV", "production")
        monkeypatch.delenv("ALLOWED_ORIGINS", raising=False)
        with pytest.raises(env_mod.EnvironmentIsolationError):
            env_mod.resolve_cors_origins()

        monkeypatch.setenv("ALLOWED_ORIGINS", "http://nirmaan.centre.org")
        with pytest.raises(env_mod.EnvironmentIsolationError):
            env_mod.resolve_cors_origins()

        monkeypatch.setenv("ALLOWED_ORIGINS", "https://localhost:5173")
        with pytest.raises(env_mod.EnvironmentIsolationError):
            env_mod.resolve_cors_origins()

        # Valid HTTPS origin passes CORS check, but missing Firebase creds still fails production startup
        monkeypatch.setenv("ALLOWED_ORIGINS", "https://app.centre-nirmaan.org")
        monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
        monkeypatch.delenv("FIREBASE_PROJECT_ID", raising=False)
        monkeypatch.delenv("FIREBASE_CLIENT_EMAIL", raising=False)
        monkeypatch.delenv("FIREBASE_PRIVATE_KEY", raising=False)
        monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
        monkeypatch.delenv("FIRESTORE_EMULATOR_HOST", raising=False)

        with pytest.raises(env_mod.EnvironmentIsolationError):
            main_mod.create_app()

        # Providing creds + production origins succeeds; emulator env vars are rejected in prod
        cred_file = tmp_path / "dummy_cred.json"
        cred_file.write_text('{"type": "service_account"}', encoding="utf-8")
        monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(cred_file))
        monkeypatch.setenv("FIREBASE_AUTH_EMULATOR_HOST", "127.0.0.1:9099")
        monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "127.0.0.1:8080")
        with pytest.raises(env_mod.EnvironmentIsolationError):
            env_mod.validate_runtime_configuration()

        monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
        monkeypatch.delenv("FIRESTORE_EMULATOR_HOST", raising=False)
        cfg = env_mod.validate_runtime_configuration()
        assert cfg["environment"] == "production"
        assert cfg["allowed_origins"] == ["https://app.centre-nirmaan.org"]
        assert cfg["firebase_credentials_configured"] is True

    def test_security_headers_and_rate_limiting_enforced(self, monkeypatch):
        monkeypatch.setenv("NIRMAAN_ENV", "development")
        monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:5173")
        monkeypatch.setenv("NIRMAAN_RATE_LIMIT_ENABLED", "true")
        monkeypatch.setenv("NIRMAAN_RATE_LIMIT_WINDOW_SECONDS", "60")
        monkeypatch.setenv("NIRMAAN_RATE_LIMIT_DEFAULT_MAX", "3")
        monkeypatch.setenv("NIRMAAN_TRUST_PROXY_HEADERS", "false")

        hardened_app = main_mod.create_app()
        with TestClient(hardened_app) as client:
            # /health exempt from API throttling & includes security headers
            for _ in range(5):
                health_resp = client.get("/health")
                assert health_resp.status_code == 200
                assert health_resp.headers["X-Content-Type-Options"] == "nosniff"
                assert health_resp.headers["X-Frame-Options"] == "DENY"
                assert health_resp.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
                assert "camera=()" in health_resp.headers["Permissions-Policy"]
                assert "frame-ancestors 'none'" in health_resp.headers["Content-Security-Policy"]

            # First 3 API requests pass rate limiter (reaching auth layer -> 401)
            for idx in range(3):
                r = client.get(
                    "/api/auth/users",
                    headers={"X-Forwarded-For": f"198.51.100.{idx}"},  # untrusted proxy spoof ignored
                )
                assert r.status_code == 401
                assert r.headers["Cache-Control"] == "no-store"
                assert r.headers["X-RateLimit-Limit"] == "3"

            # 4th API request from same client hits 429 despite spoofed X-Forwarded-For
            blocked = client.get(
                "/api/auth/users",
                headers={"X-Forwarded-For": "198.51.100.250"},
            )
            assert blocked.status_code == 429
            assert blocked.headers["X-RateLimit-Remaining"] == "0"
            assert int(blocked.headers["Retry-After"]) >= 1
            assert blocked.headers["X-Content-Type-Options"] == "nosniff"


class TestPhase5Step12Remediation:
    """Tests for Phase 5 Step 1.2 security & audit findings remediation."""

    def test_admin_provisioning_status_returns_linked_parent_email_only_to_admin(self, sec_env):
        cid = sec_env["child_a"].child_id
        sec_env["state"]["current_user"] = sec_env["users"]["admin"]
        status_resp = sec_env["client"].get(f"/api/admin/provisioning-status/{cid}")
        assert status_resp.status_code == 200
        body = status_resp.json()
        assert body["linked_parent_email"] == "pa@centre.example"
        assert body["guardian_notification_email"] == "notify-alpha@centre.example"

        # Directory remains email-free even after this lookup
        dir_resp = sec_env["client"].get("/api/auth/users")
        assert dir_resp.status_code == 200
        assert all("email" not in row for row in dir_resp.json())

        # Unlinked learner has None for linked_parent_email
        unlinked = sec_env["db"].create_child_profile(
            ChildCreateRequest(full_name="Unlinked Synthetic Child", dob="2019-05-05"),
            actor=sec_env["users"]["admin"],
        )
        unlinked_resp = sec_env["client"].get(f"/api/admin/provisioning-status/{unlinked.child_id}")
        assert unlinked_resp.status_code == 200
        assert unlinked_resp.json()["linked_parent_email"] is None

        # Non-admins remain blocked (403)
        for role_key in ("teacher_a", "therapist_a", "parent_a", "child_a"):
            sec_env["state"]["current_user"] = sec_env["users"][role_key]
            assert sec_env["client"].get(f"/api/admin/provisioning-status/{cid}").status_code == 403

    def test_staging_cors_requires_https_and_allows_explicit_local_opt_in_only(self, monkeypatch):
        monkeypatch.setenv("NIRMAAN_ENV", "staging")
        monkeypatch.delenv("NIRMAAN_ALLOW_LOCAL_STAGING_HTTP", raising=False)

        monkeypatch.setenv("ALLOWED_ORIGINS", "http://staging.centre-nirmaan.org")
        with pytest.raises(env_mod.EnvironmentIsolationError):
            env_mod.resolve_cors_origins()

        monkeypatch.setenv("ALLOWED_ORIGINS", "https://localhost:5173")
        with pytest.raises(env_mod.EnvironmentIsolationError):
            env_mod.resolve_cors_origins()

        monkeypatch.setenv("ALLOWED_ORIGINS", "https://staging.centre-nirmaan.org")
        assert env_mod.resolve_cors_origins() == ["https://staging.centre-nirmaan.org"]

        # Explicit isolated local-staging opt-in permits localhost HTTP only in staging, never external HTTP
        monkeypatch.setenv("NIRMAAN_ALLOW_LOCAL_STAGING_HTTP", "true")
        monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:5173")
        assert env_mod.resolve_cors_origins() == ["http://localhost:5173"]

        monkeypatch.setenv("ALLOWED_ORIGINS", "http://staging.centre-nirmaan.org")
        with pytest.raises(env_mod.EnvironmentIsolationError):
            env_mod.resolve_cors_origins()

        # Production ignores staging HTTP opt-in strictly
        monkeypatch.setenv("NIRMAAN_ENV", "production")
        monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:5173")
        with pytest.raises(env_mod.EnvironmentIsolationError):
            env_mod.resolve_cors_origins()

    def test_rate_limiter_evicts_expired_buckets_and_preserves_active_under_concurrency(self, monkeypatch):
        base_clock = {"t": 1000.0}
        monkeypatch.setattr(main_mod.time, "monotonic", lambda: base_clock["t"])

        limiter = main_mod.SlidingWindowRateLimiter(
            enabled=True,
            window_seconds=10,
            default_max_requests=2,
            max_buckets=5,
            prune_interval=3,
        )

        def _fake_req(ip: str, path: str = "/api/children") -> Request:
            scope = {
                "type": "http",
                "method": "GET",
                "path": path,
                "headers": [],
                "client": (ip, 12345),
            }
            return Request(scope)

        # Populate stale IPs then advance past window
        for idx in range(3):
            allowed, _, _, _ = limiter.check(_fake_req(f"10.0.0.{idx}"))
            assert allowed is True
        assert limiter.bucket_count() == 3

        base_clock["t"] += 15.0  # all 3 buckets expired

        # Active IP hits limit after window passes; expired buckets are evicted leaving active bucket intact
        assert limiter.check(_fake_req("10.1.0.1"))[0] is True
        assert limiter.check(_fake_req("10.1.0.1"))[0] is True
        blocked = limiter.check(_fake_req("10.1.0.1"))
        assert blocked[0] is False  # active window preserved
        assert limiter.bucket_count() == 1  # stale 10.0.0.* keys evicted

        # Hard cap max_buckets=5 bounded under concurrent distinct client traffic
        errors = []

        def _worker(worker_id: int) -> None:
            try:
                for step in range(20):
                    ip = f"10.2.{worker_id}.{step}"
                    limiter.check(_fake_req(ip))
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(_worker, range(6)))

        assert not errors
        assert limiter.bucket_count() <= 5
        # Manual prune on expiry removes all buckets cleanly
        base_clock["t"] += 20.0
        removed = limiter.prune_expired()
        assert removed >= 1
        assert limiter.bucket_count() == 0

    def test_request_body_size_limits_chunked_forged_exact_and_valid_activities(self, sec_env, monkeypatch):
        assert main_mod.resolve_max_request_body_bytes() == 2 * 1024 * 1024

        monkeypatch.setenv("NIRMAAN_ENV", "development")
        monkeypatch.setenv("ALLOWED_ORIGINS", "http://localhost:5173")
        monkeypatch.setenv("NIRMAAN_RATE_LIMIT_ENABLED", "false")
        monkeypatch.setenv("NIRMAAN_MAX_REQUEST_BODY_BYTES", "512")

        sized_app = main_mod.create_app()
        assert sized_app.state.max_request_body_bytes == 512

        # Override auth & db onto sized_app just like sec_env
        state = sec_env["state"]
        state["current_user"] = sec_env["users"]["child_a"]
        sized_app.dependency_overrides[routes_mod.get_current_user] = lambda: state["current_user"]

        # Assign math_counting to child_a so /api/activity-sessions/start works legitimately
        sec_env["db"].assign_child_activity(
            sec_env["child_a"].child_id,
            AssignmentCreateRequest(activity_id="math_counting", level="Level 1"),
            actor=sec_env["users"]["admin"],
        )

        try:
            with TestClient(sized_app) as client:
                # 1. Legitimate activity-session start under limit works normally
                start_resp = client.post(
                    "/api/activity-sessions/start",
                    json={"activity_id": "math_counting", "level": "Level 1"},
                )
                assert start_resp.status_code == 200

                # 2. Legitimate vision-tracing payload under limit works normally
                vision_payload = {
                    "template_type": "circle",
                    "canvas_width": 400,
                    "canvas_height": 400,
                    "stroke_points": [{"x": 100 + i, "y": 100 + i} for i in range(5)],
                }
                vision_resp = client.post("/api/vision/analyze-trace", json=vision_payload)
                assert vision_resp.status_code == 200
                assert "path_accuracy" in vision_resp.json()

                # 3. Exact max body size (512 bytes) succeeds cleanly
                base_dict = {"template_type": "circle", "canvas_width": 400, "canvas_height": 400, "stroke_points": [{"x": 10, "y": 10}, {"x": 20, "y": 20}, {"x": 30, "y": 30}], "pad": ""}
                raw_len = len(json.dumps(base_dict).encode("utf-8"))
                base_dict["pad"] = "a" * (512 - raw_len)
                exact_bytes = json.dumps(base_dict).encode("utf-8")
                assert len(exact_bytes) == 512
                exact_resp = client.post(
                    "/api/vision/analyze-trace",
                    content=exact_bytes,
                    headers={"Content-Type": "application/json"},
                )
                assert exact_resp.status_code == 200

                # 4. 513 bytes exceeds limit -> 413
                over_dict = dict(base_dict, pad=base_dict["pad"] + "x")
                over_bytes = json.dumps(over_dict).encode("utf-8")
                assert len(over_bytes) == 513
                over_resp = client.post(
                    "/api/vision/analyze-trace",
                    content=over_bytes,
                    headers={"Content-Type": "application/json"},
                )
                assert over_resp.status_code == 413
                assert over_resp.headers["X-Content-Type-Options"] == "nosniff"

                # 5. Missing Content-Length + chunked generator within limit succeeds
                def _small_chunks():
                    yield exact_bytes[:256]
                    yield exact_bytes[256:]

                chunk_ok = client.post(
                    "/api/vision/analyze-trace",
                    content=_small_chunks(),
                    headers={"Content-Type": "application/json"},
                )
                assert chunk_ok.status_code == 200

                # 6. Chunked Transfer-Encoding request without Content-Length exceeding limit -> 413
                def _oversized_chunks():
                    yield b'{"template_type":"circle","stroke_points":['
                    yield b'{"x":1,"y":2},' * 60  # pushes total > 512
                    yield b'{"x":3,"y":4}]}'

                chunk_over = client.post(
                    "/api/vision/analyze-trace",
                    content=_oversized_chunks(),
                    headers={"Content-Type": "application/json"},
                )
                assert chunk_over.status_code == 413
                assert chunk_over.headers["X-Content-Type-Options"] == "nosniff"

                # 7. Overstated Content-Length header rejected upfront -> 413; malformed Content-Length -> 400
                over_header_resp = client.post(
                    "/api/vision/analyze-trace",
                    content=b"{}",
                    headers={"Content-Type": "application/json", "Content-Length": "9999"},
                )
                assert over_header_resp.status_code == 413

                bad_cl_resp = client.post(
                    "/api/vision/analyze-trace",
                    content=b"{}",
                    headers={"Content-Type": "application/json", "Content-Length": "not-a-number"},
                )
                assert bad_cl_resp.status_code == 400

                # 8. OPTIONS & /health unaffected
                assert client.get("/health").status_code == 200
                opt_resp = client.options(
                    "/api/vision/analyze-trace",
                    headers={
                        "Origin": "http://localhost:5173",
                        "Access-Control-Request-Method": "POST",
                    },
                )
                assert opt_resp.status_code == 200
        finally:
            sized_app.dependency_overrides.clear()

        # 9. Direct ASGI check: forged understated Content-Length (10 vs 700 streamed bytes)
        # aborts immediately on chunk 2 (600 > 512) without pulling trailing chunk 3 -> 413
        async def _run_forged_smaller_cl():
            sent_messages = []
            trailing_pulled = {"hit": False}
            chunks = [
                {"type": "http.request", "body": b"x" * 300, "more_body": True},
                {"type": "http.request", "body": b"y" * 300, "more_body": True},
                {"type": "http.request", "body": b"z" * 100, "more_body": False},
            ]

            async def fake_receive():
                if not chunks:
                    return {"type": "http.disconnect"}
                msg = chunks.pop(0)
                if not chunks:
                    trailing_pulled["hit"] = True
                return msg

            async def fake_send(msg):
                sent_messages.append(msg)

            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "http",
                "path": "/api/vision/analyze-trace",
                "raw_path": b"/api/vision/analyze-trace",
                "query_string": b"",
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", b"10"),
                ],
                "client": ("127.0.0.1", 50000),
                "server": ("127.0.0.1", 8000),
            }
            await sized_app(scope, fake_receive, fake_send)
            return sent_messages, trailing_pulled["hit"], len(chunks)

        forged_msgs, trailing_hit, remaining_chunks = asyncio.run(_run_forged_smaller_cl())
        start_msg = next(m for m in forged_msgs if m["type"] == "http.response.start")
        assert start_msg["status"] == 413
        assert trailing_hit is False
        assert remaining_chunks == 1

    def test_database_uses_structured_logging_without_print_or_pii(self, tmp_path, caplog):
        with caplog.at_level(logging.INFO, logger="nirmaan.db"):
            db_instance = Database(
                store_path=str(tmp_path / "log_store.json"),
                uid_map_path=str(tmp_path / "log_uid_map.json"),
            )
            admin = User(user_id="db_log_admin", full_name="Admin", email="a@c.example", role=UserRole.ADMIN)
            db_instance.create_child_profile(
                ChildCreateRequest(
                    full_name="Log Check Child",
                    dob="2018-01-01",
                    guardian_contact="+91-9999999999",
                    initial_observations="PRIVATE_OBSERVATION_TEXT",
                ),
                actor=admin,
            )

        assert "Created empty Firebase UID map" in caplog.text
        assert "PRIVATE_OBSERVATION_TEXT" not in caplog.text
        assert "+91-9999999999" not in caplog.text
        assert "2018-01-01" not in caplog.text


