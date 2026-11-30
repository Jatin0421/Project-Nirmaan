"""
Phase 2 Acceptance Tests — Central Learner Management System
============================================================

Layered test architecture:
  Layer A — Direct Unit Tests:
    - Database CRUD methods, DOB-to-age calculations, validation,
      duplicate prevention, role validation, atomic privacy-safe audit logging,
      and backward compatibility.
  Layer B — HTTP / API Integration Tests:
    - Uses httpx.AsyncClient with ASGITransport(app=app) and explicit timeouts.
    - Uses FastAPI's app.dependency_overrides[get_current_user] so that real
      require_roles(...) dependencies, request validation, HTTP status codes,
      and JSON serialization run authentically without bypassing authorization.
    - Restores app.dependency_overrides after every test.
  Layer C — Isolation & Data Safety:
    - All tests operate on deep-copied in-memory collections via `isolated_db`
      with `_save_to_disk` patched to a no-op. Never touches nirmaan_store.json
      or firebase_uid_map.json.
"""

import asyncio
import copy
from contextlib import contextmanager
from datetime import date as _date
import os
import re
import uuid
import httpx
import pytest
from pydantic import ValidationError

from app.main import app
from app.api.routes import get_current_user
import app.services.database as db_mod
from app.services.database import db
from app.models.schemas import (
    ChildAssignmentUpdateRequest,
    ChildCreateRequest,
    ChildProfile,
    DisabilityCategory,
    OperationalAuditReason,
    User,
    UserRole,
)


# ---------------------------------------------------------------------------
# HTTP ASGI Helper (Layer B) with explicit timeout
# ---------------------------------------------------------------------------

def _asgi_request(method: str, url: str, **kwargs) -> httpx.Response:
    """Execute an async ASGI request against the FastAPI app with a 10s timeout."""
    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            timeout=10.0,
        ) as client:
            return await getattr(client, method.lower())(url, **kwargs)

    return asyncio.run(asyncio.wait_for(_run(), timeout=10.0))


@contextmanager
def override_current_user(user: User):
    """
    Override FastAPI's get_current_user dependency for HTTP/API tests.
    require_roles(...) still executes and evaluates user.role genuinely.
    """
    previous = app.dependency_overrides.copy()
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield
    finally:
        app.dependency_overrides = previous


# ---------------------------------------------------------------------------
# Shared synthetic test identities (never persisted to disk)
# ---------------------------------------------------------------------------

ADMIN_USER = User(
    user_id="test_admin_phase2",
    full_name="Test Administrator",
    email="admin.phase2@test.local",
    role=UserRole.ADMIN,
)
TEACHER_USER = User(
    user_id="test_teacher_phase2",
    full_name="Test Teacher",
    email="teacher.phase2@test.local",
    role=UserRole.TEACHER,
)
TEACHER_ALT_USER = User(
    user_id="test_teacher_alt_phase2",
    full_name="Alternate Teacher",
    email="teacher.alt@test.local",
    role=UserRole.TEACHER,
)
THERAPIST_USER = User(
    user_id="test_therapist_phase2",
    full_name="Test Therapist",
    email="therapist.phase2@test.local",
    role=UserRole.THERAPIST,
)
PARENT_USER = User(
    user_id="test_parent_phase2",
    full_name="Test Parent",
    email="parent.phase2@test.local",
    role=UserRole.PARENT,
)
CHILD_USER = User(
    user_id="test_child_phase2",
    full_name="Test Child",
    email="child.phase2@test.local",
    role=UserRole.CHILD,
)


# ---------------------------------------------------------------------------
# Isolated DB fixture — patches live db singleton & blocks disk writes
# ---------------------------------------------------------------------------

@pytest.fixture
def isolated_db(monkeypatch):
    """
    Isolate db collections in memory and disable disk persistence so tests
    never mutate nirmaan_store.json or firebase_uid_map.json.
    """
    original_profiles = copy.deepcopy(db.child_profiles)
    original_users = copy.deepcopy(db.users)
    original_registered_users = copy.deepcopy(db.registered_users)
    original_audit_logs = copy.deepcopy(db.audit_logs)
    original_attempts = copy.deepcopy(db.attempts)
    original_recs = copy.deepcopy(db.recommendations)

    db.users.update({
        ADMIN_USER.user_id: ADMIN_USER,
        TEACHER_USER.user_id: TEACHER_USER,
        TEACHER_ALT_USER.user_id: TEACHER_ALT_USER,
        THERAPIST_USER.user_id: THERAPIST_USER,
        PARENT_USER.user_id: PARENT_USER,
        CHILD_USER.user_id: CHILD_USER,
    })
    db.audit_logs = []

    monkeypatch.setattr(db, "_save_to_disk", lambda: None)

    yield db

    db.child_profiles = original_profiles
    db.users = original_users
    db.registered_users = original_registered_users
    db.audit_logs = original_audit_logs
    db.attempts = original_attempts
    db.recommendations = original_recs


# ---------------------------------------------------------------------------
# AT-01: Admin create + DOB age calculation + no fake defaults
# ---------------------------------------------------------------------------

class TestAT01AdminCreate:
    def test_admin_can_create_learner_with_dob_http(self, isolated_db):
        """POST /api/children as Admin calculates age from DOB with no fake defaults."""
        dob_str = "2017-03-15"
        today = _date.today()
        expected_age = today.year - 2017 - ((today.month, today.day) < (3, 15))

        with override_current_user(ADMIN_USER):
            resp = _asgi_request(
                "POST",
                "/api/children",
                json={
                    "full_name": "Priya Test Learner",
                    "dob": dob_str,
                    "support_context": [DisabilityCategory.DYSLEXIA.value],
                    "teacher_id": TEACHER_USER.user_id,
                    "therapist_id": THERAPIST_USER.user_id,
                    "parent_id": PARENT_USER.user_id,
                },
            )

        assert resp.status_code == 200
        body = resp.json()
        assert re.fullmatch(r"child_[0-9a-f]{32}", body["child_id"])
        assert body["name"] == "Priya Test Learner"
        assert body["dob"] == dob_str
        assert body["age"] == expected_age
        assert body["is_active"] is True
        assert body["created_by"] == ADMIN_USER.user_id
        assert body["teacher_id"] == TEACHER_USER.user_id
        assert body["therapist_id"] == THERAPIST_USER.user_id
        assert body["parent_id"] == PARENT_USER.user_id

    def test_admin_can_create_learner_without_optional_assignments(self, isolated_db):
        """Optional staff/parent IDs remain None instead of falling back to teacher_1/parent_1."""
        with override_current_user(ADMIN_USER):
            resp = _asgi_request(
                "POST",
                "/api/children",
                json={
                    "full_name": "Unassigned Learner",
                    "dob": "2018-01-10",
                    "teacher_id": "",
                    "therapist_id": "",
                    "parent_id": "",
                },
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["teacher_id"] is None
        assert body["therapist_id"] is None
        assert body["parent_id"] is None

    def test_dob_validation_rejects_future_date(self, isolated_db):
        future_dob = str(_date.today().replace(year=_date.today().year + 1))
        with pytest.raises(ValidationError):
            ChildCreateRequest(full_name="Future Child", dob=future_dob)

    def test_dob_validation_rejects_invalid_format(self, isolated_db):
        with pytest.raises(ValidationError):
            ChildCreateRequest(full_name="Bad DOB Child", dob="15-03-2017")

    def test_name_required_and_non_blank(self, isolated_db):
        with pytest.raises(ValidationError):
            ChildCreateRequest(dob="2017-03-15")
        with pytest.raises(ValidationError):
            ChildCreateRequest(full_name="   ", dob="2017-03-15")

    def test_child_id_uses_full_uuid_hex_and_handles_collisions(self, isolated_db, monkeypatch):
        """
        Verify child_id uses full uuid.uuid4().hex, skips colliding existing IDs,
        preserves existing learner records, and raises RuntimeError if exhausted.
        """
        colliding_uuid = uuid.UUID("11111111-1111-4111-8111-111111111111")
        unique_uuid = uuid.UUID("22222222-2222-4222-8222-222222222222")
        colliding_id = f"child_{colliding_uuid.hex}"
        expected_id = f"child_{unique_uuid.hex}"

        existing = ChildProfile(
            child_id=colliding_id,
            name="Existing Colliding Child",
            age=9,
            dob="2017-01-01",
            support_context=[],
        )
        db.child_profiles[colliding_id] = existing

        # Deterministic UUID sequence: two collisions before a unique UUID
        real_uuid4 = uuid.uuid4
        seq = iter([colliding_uuid, colliding_uuid, unique_uuid])

        def deterministic_uuid4():
            try:
                return next(seq)
            except StopIteration:
                return real_uuid4()

        monkeypatch.setattr(db_mod.uuid, "uuid4", deterministic_uuid4)

        created = db.create_child_profile(
            ChildCreateRequest(full_name="UUID Collision Safe Child", dob="2017-02-02"),
            actor=ADMIN_USER,
        )
        assert created.child_id == expected_id
        assert re.fullmatch(r"child_[0-9a-f]{32}", created.child_id)
        # Existing record untouched
        assert db.child_profiles[colliding_id] == existing

        # Verify exhaustion raises RuntimeError after 10 consecutive collisions
        monkeypatch.setattr(db_mod.uuid, "uuid4", lambda: colliding_uuid)
        with pytest.raises(RuntimeError, match="Could not generate a unique child_id"):
            db.create_child_profile(
                ChildCreateRequest(full_name="Exhausted Collision Child", dob="2017-04-04"),
                actor=ADMIN_USER,
            )


# ---------------------------------------------------------------------------
# AT-02: Role restrictions on POST /api/children (Admin-only)
# ---------------------------------------------------------------------------

class TestAT02CreatePermissions:
    @pytest.mark.parametrize("user", [TEACHER_USER, CHILD_USER, PARENT_USER, THERAPIST_USER])
    def test_non_admin_create_child_returns_403_http(self, isolated_db, user):
        """TEACHER, CHILD, PARENT, and THERAPIST receive HTTP 403 on POST /api/children."""
        with override_current_user(user):
            resp = _asgi_request(
                "POST",
                "/api/children",
                json={
                    "full_name": "Unauthorized Create",
                    "dob": "2016-06-10",
                },
            )
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# AT-03: Duplicate prevention → 409 Conflict
# ---------------------------------------------------------------------------

class TestAT03DuplicatePrevention:
    def test_same_name_and_dob_returns_409_http(self, isolated_db):
        """Creating two learners with same normalized name + dob returns HTTP 409."""
        payload = {
            "full_name": "Duplicate Child",
            "dob": "2015-07-20",
            "teacher_id": TEACHER_USER.user_id,
            "therapist_id": THERAPIST_USER.user_id,
            "parent_id": PARENT_USER.user_id,
        }
        with override_current_user(ADMIN_USER):
            r1 = _asgi_request("POST", "/api/children", json=payload)
            assert r1.status_code == 200

            r2 = _asgi_request(
                "POST",
                "/api/children",
                json={**payload, "full_name": "  duplicate   child  "},
            )
            assert r2.status_code == 409
            assert "already exists" in r2.json()["detail"].lower()

    def test_same_name_different_dob_allowed_http(self, isolated_db):
        """Same name with a different DOB is allowed and generates a distinct child_id."""
        with override_current_user(ADMIN_USER):
            r1 = _asgi_request(
                "POST",
                "/api/children",
                json={"full_name": "Sibling Child", "dob": "2015-07-20"},
            )
            r2 = _asgi_request(
                "POST",
                "/api/children",
                json={"full_name": "Sibling Child", "dob": "2017-11-05"},
            )
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r1.json()["child_id"] != r2.json()["child_id"]


# ---------------------------------------------------------------------------
# AT-04: Wrong-role assignment → 400 Bad Request
# ---------------------------------------------------------------------------

class TestAT04WrongRoleAssignment:
    def test_assigning_child_as_teacher_returns_400_http(self, isolated_db):
        """Assigning a CHILD account as teacher returns HTTP 400."""
        with override_current_user(ADMIN_USER):
            resp = _asgi_request(
                "POST",
                "/api/children",
                json={
                    "full_name": "Wrong Role Child",
                    "dob": "2015-07-20",
                    "teacher_id": CHILD_USER.user_id,
                    "therapist_id": THERAPIST_USER.user_id,
                    "parent_id": PARENT_USER.user_id,
                },
            )
        assert resp.status_code == 400
        assert "teacher_id" in resp.json()["detail"]

    def test_assigning_unknown_user_as_therapist_returns_400_http(self, isolated_db):
        """Assigning an unknown therapist user_id returns HTTP 400."""
        with override_current_user(ADMIN_USER):
            resp = _asgi_request(
                "POST",
                "/api/children",
                json={
                    "full_name": "Unknown Therapist Child",
                    "dob": "2014-04-10",
                    "teacher_id": TEACHER_USER.user_id,
                    "therapist_id": "nonexistent_therapist_xyz",
                    "parent_id": PARENT_USER.user_id,
                },
            )
        assert resp.status_code == 400
        assert "therapist_id" in resp.json()["detail"]

    def test_reassignment_rejects_wrong_role_with_400_http(self, isolated_db):
        """PATCH /api/children/{id}/assignments rejects wrong role with HTTP 400."""
        profile = db.create_child_profile(
            ChildCreateRequest(full_name="Role Check Child", dob="2016-05-05"),
            actor=ADMIN_USER,
        )
        with override_current_user(ADMIN_USER):
            resp = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}/assignments",
                json={"parent_id": TEACHER_USER.user_id},
            )
        assert resp.status_code == 400
        assert "parent_id" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# AT-05: Profile edit + DOB update recalculates age + child_id unchanged
# ---------------------------------------------------------------------------

class TestAT05ProfileEdit:
    def test_dob_update_recalculates_age_and_preserves_id_http(self, isolated_db):
        """PATCH /api/children/{id} updates DOB, recalculates age, preserves child_id."""
        profile = db.create_child_profile(
            ChildCreateRequest(
                full_name="Editable Child",
                dob="2014-01-01",
                teacher_id=TEACHER_USER.user_id,
            ),
            actor=ADMIN_USER,
        )
        new_dob = "2016-06-15"
        today = _date.today()
        expected_new_age = today.year - 2016 - ((today.month, today.day) < (6, 15))

        with override_current_user(ADMIN_USER):
            resp = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}",
                json={"full_name": "Edited Child Name", "dob": new_dob},
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["child_id"] == profile.child_id
        assert body["name"] == "Edited Child Name"
        assert body["dob"] == new_dob
        assert body["age"] == expected_new_age
        assert db.users[profile.child_id].full_name == "Edited Child Name"

    def test_patch_unknown_learner_returns_404_http(self, isolated_db):
        with override_current_user(ADMIN_USER):
            resp = _asgi_request(
                "PATCH",
                "/api/children/child_does_not_exist",
                json={"full_name": "Nobody"},
            )
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# AT-06: Roster isolation after reassignment
# ---------------------------------------------------------------------------

class TestAT06RosterIsolation:
    def test_reassigned_teacher_loses_http_access(self, isolated_db):
        """After reassignment, old teacher gets 403 and new teacher gets 200."""
        profile = db.create_child_profile(
            ChildCreateRequest(
                full_name="Reassign Test Child",
                dob="2015-09-18",
                teacher_id=TEACHER_USER.user_id,
                therapist_id=THERAPIST_USER.user_id,
                parent_id=PARENT_USER.user_id,
            ),
            actor=ADMIN_USER,
        )

        # Old teacher has access before reassignment
        with override_current_user(TEACHER_USER):
            assert _asgi_request("GET", f"/api/children/{profile.child_id}").status_code == 200

        # Admin reassigns to alternate teacher
        with override_current_user(ADMIN_USER):
            reassign_resp = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}/assignments",
                json={
                    "teacher_id": TEACHER_ALT_USER.user_id,
                    "reason": OperationalAuditReason.TERM_REALLOCATION.value,
                },
            )
        assert reassign_resp.status_code == 200
        assert reassign_resp.json()["teacher_id"] == TEACHER_ALT_USER.user_id

        # Old teacher loses direct and roster access
        with override_current_user(TEACHER_USER):
            assert _asgi_request("GET", f"/api/children/{profile.child_id}").status_code == 403
            roster = _asgi_request("GET", "/api/children")
            assert roster.status_code == 200
            assert profile.child_id not in [c["child_id"] for c in roster.json()]

        # New teacher gains direct and roster access
        with override_current_user(TEACHER_ALT_USER):
            assert _asgi_request("GET", f"/api/children/{profile.child_id}").status_code == 200
            roster2 = _asgi_request("GET", "/api/children")
            assert profile.child_id in [c["child_id"] for c in roster2.json()]


# ---------------------------------------------------------------------------
# AT-07: Non-Admin guard on Admin endpoints → HTTP 403 via ASGITransport
# ---------------------------------------------------------------------------

class TestAT07NonAdminGuard:
    @pytest.mark.parametrize("user", [TEACHER_USER, THERAPIST_USER, PARENT_USER, CHILD_USER])
    def test_patch_children_non_admin_forbidden_http(self, isolated_db, user):
        """PATCH /api/children/{child_id} enforces Admin-only via require_roles (403)."""
        with override_current_user(user):
            resp = _asgi_request(
                "PATCH",
                "/api/children/child_1",
                json={"full_name": "Should Fail"},
            )
        assert resp.status_code == 403

    @pytest.mark.parametrize("user", [TEACHER_USER, THERAPIST_USER, PARENT_USER, CHILD_USER])
    def test_patch_assignments_non_admin_forbidden_http(self, isolated_db, user):
        """PATCH /api/children/{child_id}/assignments returns 403 for non-Admin users."""
        with override_current_user(user):
            resp = _asgi_request(
                "PATCH",
                "/api/children/child_1/assignments",
                json={"teacher_id": TEACHER_USER.user_id},
            )
        assert resp.status_code == 403

    @pytest.mark.parametrize("user", [TEACHER_USER, THERAPIST_USER, PARENT_USER, CHILD_USER])
    def test_patch_status_non_admin_forbidden_http(self, isolated_db, user):
        """PATCH /api/children/{child_id}/status returns 403 for non-Admin users."""
        with override_current_user(user):
            resp = _asgi_request(
                "PATCH",
                "/api/children/child_1/status",
                json={
                    "is_active": False,
                    "reason": OperationalAuditReason.ADMINISTRATIVE_HOLD.value,
                },
            )
        assert resp.status_code == 403

    @pytest.mark.parametrize("user", [TEACHER_USER, THERAPIST_USER, PARENT_USER, CHILD_USER])
    def test_get_audit_logs_non_admin_forbidden_http(self, isolated_db, user):
        """GET /api/admin/audit-logs returns 403 for non-Admin users."""
        with override_current_user(user):
            resp = _asgi_request("GET", "/api/admin/audit-logs")
        assert resp.status_code == 403

    def test_admin_can_get_audit_logs_http(self, isolated_db):
        """GET /api/admin/audit-logs returns 200 and list payload for Admin."""
        with override_current_user(ADMIN_USER):
            resp = _asgi_request("GET", "/api/admin/audit-logs")
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)


# ---------------------------------------------------------------------------
# AT-08: Deactivated learner blocked across protected endpoints
# ---------------------------------------------------------------------------

class TestAT08DeactivatedLearnerBlocked:
    def test_deactivated_learner_blocked_across_protected_endpoints_http(self, isolated_db):
        """
        Deactivated learner is blocked on profile, attempts (GET & POST),
        assessments, baselines, reports, and hidden from non-Admin rosters.
        """
        profile = db.create_child_profile(
            ChildCreateRequest(
                full_name="Deactivated Test Child",
                dob="2014-11-30",
                teacher_id=TEACHER_USER.user_id,
                therapist_id=THERAPIST_USER.user_id,
                parent_id=PARENT_USER.user_id,
            ),
            actor=ADMIN_USER,
        )
        child_account = User(
            user_id=profile.child_id,
            full_name=profile.name,
            email="deactivated.child@test.local",
            role=UserRole.CHILD,
        )
        db.users[profile.child_id] = child_account

        with override_current_user(ADMIN_USER):
            status_resp = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}/status",
                json={
                    "is_active": False,
                    "reason": OperationalAuditReason.TEMPORARY_LEAVE.value,
                },
            )
        assert status_resp.status_code == 200
        assert status_resp.json()["is_active"] is False

        # Assigned Teacher, Therapist, Parent blocked across protected GET endpoints
        for staff_or_parent in (TEACHER_USER, THERAPIST_USER, PARENT_USER):
            with override_current_user(staff_or_parent):
                for path in (
                    f"/api/children/{profile.child_id}",
                    f"/api/attempts/{profile.child_id}",
                    f"/api/assessments/{profile.child_id}",
                    f"/api/assessments/baseline/{profile.child_id}",
                    f"/api/reports/child/{profile.child_id}",
                ):
                    r = _asgi_request("GET", path)
                    assert r.status_code == 403, f"Expected 403 for {staff_or_parent.role} on {path}, got {r.status_code}"

                roster = _asgi_request("GET", "/api/children")
                assert roster.status_code == 200
                assert profile.child_id not in [c["child_id"] for c in roster.json()]

        # Deactivated Child account blocked on both GET and POST /api/attempts
        with override_current_user(child_account):
            assert _asgi_request("GET", f"/api/children/{profile.child_id}").status_code == 403
            attempt_resp = _asgi_request(
                "POST",
                "/api/attempts",
                json={
                    "child_id": profile.child_id,
                    "activity_id": "math_counting",
                    "skill": "COUNTING",
                    "level": "Level 1",
                    "accuracy": 0.9,
                    "time_spent_seconds": 12.0,
                },
            )
            assert attempt_resp.status_code == 403
            assert "deactivated" in attempt_resp.json()["detail"].lower()

    def test_admin_can_see_deactivated_learner_when_include_inactive_true(self, isolated_db):
        """Admin retains visibility via include_inactive=true, hidden when false."""
        profile = db.create_child_profile(
            ChildCreateRequest(
                full_name="Admin Visible Deactivated",
                dob="2015-04-14",
                teacher_id=TEACHER_USER.user_id,
            ),
            actor=ADMIN_USER,
        )
        db.set_child_active_status(
            profile.child_id,
            False,
            OperationalAuditReason.ADMINISTRATIVE_HOLD,
            ADMIN_USER,
        )

        with override_current_user(ADMIN_USER):
            default_list = _asgi_request("GET", "/api/children")
            inactive_list = _asgi_request("GET", "/api/children?include_inactive=true")
            direct_get = _asgi_request("GET", f"/api/children/{profile.child_id}")

        assert default_list.status_code == 200
        assert profile.child_id not in [c["child_id"] for c in default_list.json()]

        assert inactive_list.status_code == 200
        assert profile.child_id in [c["child_id"] for c in inactive_list.json()]

        assert direct_get.status_code == 200
        assert direct_get.json()["is_active"] is False


# ---------------------------------------------------------------------------
# AT-09: History preservation + reactivation restores access
# ---------------------------------------------------------------------------

class TestAT09HistoryPreservation:
    def test_reactivation_restores_access_and_preserves_history_http(self, isolated_db):
        """Reactivating a deactivated learner restores access while preserving history."""
        profile = db.create_child_profile(
            ChildCreateRequest(
                full_name="Reactivatable Child",
                dob="2016-02-29",
                teacher_id=TEACHER_USER.user_id,
                therapist_id=THERAPIST_USER.user_id,
                parent_id=PARENT_USER.user_id,
            ),
            actor=ADMIN_USER,
        )
        attempts_before = len(db.attempts)

        with override_current_user(ADMIN_USER):
            deact = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}/status",
                json={
                    "is_active": False,
                    "reason": OperationalAuditReason.TEMPORARY_LEAVE.value,
                },
            )
            assert deact.status_code == 200

        with override_current_user(TEACHER_USER):
            assert _asgi_request("GET", f"/api/children/{profile.child_id}").status_code == 403

        with override_current_user(ADMIN_USER):
            react = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}/status",
                json={
                    "is_active": True,
                    "reason": OperationalAuditReason.LEARNER_RETURNED.value,
                },
            )
            assert react.status_code == 200
            assert react.json()["is_active"] is True
            assert react.json()["deactivated_by"] is None
            assert react.json()["deactivated_at"] is None

        with override_current_user(TEACHER_USER):
            assert _asgi_request("GET", f"/api/children/{profile.child_id}").status_code == 200

        assert len(db.attempts) == attempts_before


# ---------------------------------------------------------------------------
# AT-10: Atomic audit log (privacy-safe operational fields only)
# ---------------------------------------------------------------------------

class TestAT10AuditLog:
    def test_one_audit_record_per_create_and_excludes_sensitive_values(self, isolated_db):
        """Audit log records exclude DOB values, guardian_contact, and initial_observations."""
        req = ChildCreateRequest(
            full_name="Privacy Safe Child",
            dob="2015-11-11",
            guardian_contact="9876543210",
            initial_observations="Sensitive clinical observation",
            teacher_id=TEACHER_USER.user_id,
            therapist_id=THERAPIST_USER.user_id,
            parent_id=PARENT_USER.user_id,
        )
        profile = db.create_child_profile(req, actor=ADMIN_USER)

        with override_current_user(ADMIN_USER):
            resp = _asgi_request("GET", f"/api/admin/audit-logs?target_id={profile.child_id}")
        assert resp.status_code == 200
        logs = resp.json()
        assert len(logs) == 1
        assert logs[0]["action"] == "LEARNER_CREATED"
        assert logs[0]["actor_user_id"] == ADMIN_USER.user_id

        serialized = str(logs[0])
        assert "9876543210" not in serialized
        assert "Sensitive clinical observation" not in serialized
        assert "2015-11-11" not in serialized

    def test_deactivation_and_reassignment_audit_records(self, isolated_db):
        """Status changes and reassignments append distinct privacy-safe audit logs."""
        profile = db.create_child_profile(
            ChildCreateRequest(
                full_name="Audit Trail Child",
                dob="2016-04-01",
                teacher_id=TEACHER_USER.user_id,
            ),
            actor=ADMIN_USER,
        )
        db.update_child_assignments(
            profile.child_id,
            ChildAssignmentUpdateRequest(
                teacher_id=TEACHER_ALT_USER.user_id,
                reason=OperationalAuditReason.TERM_REALLOCATION,
            ),
            actor=ADMIN_USER,
        )
        db.set_child_active_status(
            profile.child_id,
            False,
            OperationalAuditReason.ADMINISTRATIVE_HOLD,
            ADMIN_USER,
        )

        with override_current_user(ADMIN_USER):
            resp = _asgi_request("GET", f"/api/admin/audit-logs?target_id={profile.child_id}")
        assert resp.status_code == 200
        logs = resp.json()
        actions = [l["action"] for l in logs]
        assert "LEARNER_CREATED" in actions
        assert "ASSIGNMENTS_UPDATED" in actions
        assert "LEARNER_DEACTIVATED" in actions

        assign_log = next(l for l in logs if l["action"] == "ASSIGNMENTS_UPDATED")
        assert assign_log["assignment_changes"]["teacher_id"] == {
            "old": TEACHER_USER.user_id,
            "new": TEACHER_ALT_USER.user_id,
        }
        assert assign_log["reason"] == OperationalAuditReason.TERM_REALLOCATION.value

    @pytest.mark.parametrize(
        "unsafe_reason",
        [
            "Severe ASD clinical observation",
            "DOB 2015-11-11 mismatch",
            "Parent phone 9876543210 requested",
            "Dyslexia support needed",
        ],
    )
    def test_rejects_free_text_and_sensitive_audit_reasons(self, isolated_db, unsafe_reason):
        """Free-text clinical notes, DOBs, contacts, and disabilities are rejected as audit reasons."""
        profile = db.create_child_profile(
            ChildCreateRequest(
                full_name="Audit Privacy Child",
                dob="2016-01-12",
                teacher_id=TEACHER_USER.user_id,
            ),
            actor=ADMIN_USER,
        )
        with override_current_user(ADMIN_USER):
            assign_resp = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}/assignments",
                json={"teacher_id": TEACHER_ALT_USER.user_id, "reason": unsafe_reason},
            )
            assert assign_resp.status_code == 422

            status_resp = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}/status",
                json={"is_active": False, "reason": unsafe_reason},
            )
            assert status_resp.status_code == 422

        with pytest.raises(ValueError):
            db.set_child_active_status(profile.child_id, False, unsafe_reason, ADMIN_USER)


# ---------------------------------------------------------------------------
# AT-11: Backward compatibility & UID map immutability
# ---------------------------------------------------------------------------

class TestAT11BackwardCompatibility:
    def test_pre_phase2_profile_loads_with_safe_defaults(self):
        pre_phase2_data = {
            "child_id": "child_legacy_test",
            "name": "Legacy Child",
            "age": 9,
            "dob": "2017-05-05",
            "support_context": [],
            "strengths": [],
            "difficulties": [],
            "teacher_id": "teacher_1",
            "therapist_id": "therapist_1",
            "parent_id": "parent_1",
            "goals": [],
            "active_assignments": [],
        }
        profile = ChildProfile(**pre_phase2_data)
        assert profile.is_active is True
        assert profile.created_by is None
        assert profile.created_at is None
        assert profile.updated_by is None
        assert profile.updated_at is None
        assert profile.deactivated_by is None
        assert profile.deactivated_at is None
        assert profile.guardian_contact is None
        assert profile.initial_observations is None
        assert profile.baseline_status == "PENDING"

    def test_firebase_uid_map_not_modified_by_phase2_operations(self, isolated_db):
        uid_map_before = copy.deepcopy(db.firebase_uid_map)
        profile = db.create_child_profile(
            ChildCreateRequest(
                full_name="UID Safe Child",
                dob="2015-06-20",
                teacher_id=TEACHER_USER.user_id,
            ),
            actor=ADMIN_USER,
        )
        db.set_child_active_status(
            profile.child_id,
            False,
            OperationalAuditReason.ADMINISTRATIVE_HOLD,
            ADMIN_USER,
        )
        db.set_child_active_status(
            profile.child_id,
            True,
            OperationalAuditReason.LEARNER_RETURNED,
            ADMIN_USER,
        )
        db.update_child_assignments(
            profile.child_id,
            ChildAssignmentUpdateRequest(teacher_id=TEACHER_ALT_USER.user_id),
            actor=ADMIN_USER,
        )
        assert db.firebase_uid_map == uid_map_before


# ---------------------------------------------------------------------------
# Phase 2 Hardening: Failure-injection & in-memory rollback tests (tmp_path)
# ---------------------------------------------------------------------------

@pytest.fixture
def isolated_tmp_store(isolated_db, monkeypatch, tmp_path):
    """
    Bind db._save_to_disk to a real atomic JSON file inside pytest's tmp_path.
    Live nirmaan_store.json is never touched.
    """
    tmp_store = tmp_path / "test_nirmaan_store.json"
    monkeypatch.setattr(db_mod, "DATA_FILE_PATH", str(tmp_store))
    real_save = db_mod.Database._save_to_disk.__get__(db, db_mod.Database)
    monkeypatch.setattr(db, "_save_to_disk", real_save)
    db._save_to_disk()
    return tmp_store


class TestPhase2PersistenceRollback:
    def test_create_rollback_on_save_failure_and_retry_succeeds(self, isolated_tmp_store, monkeypatch):
        disk_before = isolated_tmp_store.read_text(encoding="utf-8")
        profiles_before = copy.deepcopy(db.child_profiles)
        users_before = copy.deepcopy(db.users)
        audits_before = copy.deepcopy(db.audit_logs)

        def fail_save():
            raise OSError("Simulated disk write failure")

        monkeypatch.setattr(db, "_save_to_disk", fail_save)

        payload = {
            "full_name": "Rollback Create Child",
            "dob": "2016-08-14",
            "teacher_id": TEACHER_USER.user_id,
            "therapist_id": THERAPIST_USER.user_id,
            "parent_id": PARENT_USER.user_id,
        }
        with override_current_user(ADMIN_USER):
            fail_resp = _asgi_request("POST", "/api/children", json=payload)

        assert fail_resp.status_code == 503
        assert isolated_tmp_store.read_text(encoding="utf-8") == disk_before
        assert db.child_profiles == profiles_before
        assert db.users == users_before
        assert db.audit_logs == audits_before

        # Retry succeeds once persistence recovers
        real_save = db_mod.Database._save_to_disk.__get__(db, db_mod.Database)
        monkeypatch.setattr(db, "_save_to_disk", real_save)
        with override_current_user(ADMIN_USER):
            ok_resp = _asgi_request("POST", "/api/children", json=payload)

        assert ok_resp.status_code == 200
        created_id = ok_resp.json()["child_id"]
        assert created_id in db.child_profiles
        assert created_id in db.users
        assert len(db.audit_logs) == len(audits_before) + 1
        assert isolated_tmp_store.read_text(encoding="utf-8") != disk_before

    def test_profile_update_rollback_on_save_failure_and_retry_succeeds(self, isolated_tmp_store, monkeypatch):
        profile = db.create_child_profile(
            ChildCreateRequest(
                full_name="Rollback Update Child",
                dob="2015-03-10",
                teacher_id=TEACHER_USER.user_id,
            ),
            actor=ADMIN_USER,
        )
        disk_before = isolated_tmp_store.read_text(encoding="utf-8")
        child_before = db.child_profiles[profile.child_id].model_copy(deep=True)
        user_before = db.users[profile.child_id].model_copy(deep=True)
        audits_before = copy.deepcopy(db.audit_logs)

        monkeypatch.setattr(db, "_save_to_disk", lambda: (_ for _ in ()).throw(OSError("Disk full")))
        with override_current_user(ADMIN_USER):
            fail_resp = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}",
                json={"full_name": "Should Roll Back Name", "dob": "2017-01-20"},
            )

        assert fail_resp.status_code == 503
        assert isolated_tmp_store.read_text(encoding="utf-8") == disk_before
        assert db.child_profiles[profile.child_id] == child_before
        assert db.users[profile.child_id] == user_before
        assert db.audit_logs == audits_before

        real_save = db_mod.Database._save_to_disk.__get__(db, db_mod.Database)
        monkeypatch.setattr(db, "_save_to_disk", real_save)
        with override_current_user(ADMIN_USER):
            ok_resp = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}",
                json={"full_name": "Persisted Updated Name", "dob": "2017-01-20"},
            )

        assert ok_resp.status_code == 200
        assert db.child_profiles[profile.child_id].name == "Persisted Updated Name"
        assert db.users[profile.child_id].full_name == "Persisted Updated Name"
        assert len(db.audit_logs) == len(audits_before) + 1

    def test_reassignment_rollback_on_save_failure_and_retry_succeeds(self, isolated_tmp_store, monkeypatch):
        profile = db.create_child_profile(
            ChildCreateRequest(
                full_name="Rollback Reassign Child",
                dob="2016-07-22",
                teacher_id=TEACHER_USER.user_id,
                therapist_id=THERAPIST_USER.user_id,
                parent_id=PARENT_USER.user_id,
            ),
            actor=ADMIN_USER,
        )
        disk_before = isolated_tmp_store.read_text(encoding="utf-8")
        child_before = db.child_profiles[profile.child_id].model_copy(deep=True)
        audits_before = copy.deepcopy(db.audit_logs)

        monkeypatch.setattr(db, "_save_to_disk", lambda: (_ for _ in ()).throw(OSError("I/O error")))
        with override_current_user(ADMIN_USER):
            fail_resp = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}/assignments",
                json={
                    "teacher_id": TEACHER_ALT_USER.user_id,
                    "reason": OperationalAuditReason.TERM_REALLOCATION.value,
                },
            )

        assert fail_resp.status_code == 503
        assert isolated_tmp_store.read_text(encoding="utf-8") == disk_before
        assert db.child_profiles[profile.child_id] == child_before
        assert db.audit_logs == audits_before

        real_save = db_mod.Database._save_to_disk.__get__(db, db_mod.Database)
        monkeypatch.setattr(db, "_save_to_disk", real_save)
        with override_current_user(ADMIN_USER):
            ok_resp = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}/assignments",
                json={
                    "teacher_id": TEACHER_ALT_USER.user_id,
                    "reason": OperationalAuditReason.TERM_REALLOCATION.value,
                },
            )

        assert ok_resp.status_code == 200
        assert db.child_profiles[profile.child_id].teacher_id == TEACHER_ALT_USER.user_id
        assert len(db.audit_logs) == len(audits_before) + 1

    def test_deactivation_and_reactivation_rollback_on_save_failure(self, isolated_tmp_store, monkeypatch):
        profile = db.create_child_profile(
            ChildCreateRequest(
                full_name="Rollback Status Child",
                dob="2015-09-09",
                teacher_id=TEACHER_USER.user_id,
            ),
            actor=ADMIN_USER,
        )

        # 1. Fail deactivation
        disk_active = isolated_tmp_store.read_text(encoding="utf-8")
        child_active = db.child_profiles[profile.child_id].model_copy(deep=True)
        audits_active = copy.deepcopy(db.audit_logs)

        monkeypatch.setattr(db, "_save_to_disk", lambda: (_ for _ in ()).throw(OSError("Disk error")))
        with override_current_user(ADMIN_USER):
            fail_deact = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}/status",
                json={"is_active": False, "reason": OperationalAuditReason.TEMPORARY_LEAVE.value},
            )

        assert fail_deact.status_code == 503
        assert isolated_tmp_store.read_text(encoding="utf-8") == disk_active
        assert db.child_profiles[profile.child_id] == child_active
        assert db.child_profiles[profile.child_id].is_active is True
        assert db.audit_logs == audits_active

        # Recover and deactivate
        real_save = db_mod.Database._save_to_disk.__get__(db, db_mod.Database)
        monkeypatch.setattr(db, "_save_to_disk", real_save)
        with override_current_user(ADMIN_USER):
            ok_deact = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}/status",
                json={"is_active": False, "reason": OperationalAuditReason.TEMPORARY_LEAVE.value},
            )
        assert ok_deact.status_code == 200
        assert db.child_profiles[profile.child_id].is_active is False

        # 2. Fail reactivation
        disk_inactive = isolated_tmp_store.read_text(encoding="utf-8")
        child_inactive = db.child_profiles[profile.child_id].model_copy(deep=True)
        audits_inactive = copy.deepcopy(db.audit_logs)

        monkeypatch.setattr(db, "_save_to_disk", lambda: (_ for _ in ()).throw(OSError("Disk error")))
        with override_current_user(ADMIN_USER):
            fail_react = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}/status",
                json={"is_active": True, "reason": OperationalAuditReason.LEARNER_RETURNED.value},
            )

        assert fail_react.status_code == 503
        assert isolated_tmp_store.read_text(encoding="utf-8") == disk_inactive
        assert db.child_profiles[profile.child_id] == child_inactive
        assert db.child_profiles[profile.child_id].is_active is False
        assert db.audit_logs == audits_inactive

        # Recover and reactivate
        monkeypatch.setattr(db, "_save_to_disk", real_save)
        with override_current_user(ADMIN_USER):
            ok_react = _asgi_request(
                "PATCH",
                f"/api/children/{profile.child_id}/status",
                json={"is_active": True, "reason": OperationalAuditReason.LEARNER_RETURNED.value},
            )
        assert ok_react.status_code == 200
        assert db.child_profiles[profile.child_id].is_active is True

    def test_tmp_file_cleaned_up_when_os_replace_fails(self, isolated_tmp_store, monkeypatch):
        disk_before = isolated_tmp_store.read_text(encoding="utf-8")
        profiles_before = copy.deepcopy(db.child_profiles)
        users_before = copy.deepcopy(db.users)
        audits_before = copy.deepcopy(db.audit_logs)

        def fail_replace(src, dst):
            assert os.path.exists(src)
            raise OSError("Simulated os.replace permission error")

        monkeypatch.setattr(db_mod.os, "replace", fail_replace)

        with pytest.raises(OSError, match="Simulated os.replace permission error"):
            db.create_child_profile(
                ChildCreateRequest(full_name="Tmp Cleanup Child", dob="2016-12-01"),
                actor=ADMIN_USER,
            )

        assert not os.path.exists(str(isolated_tmp_store) + ".tmp")
        assert isolated_tmp_store.read_text(encoding="utf-8") == disk_before
        assert db.child_profiles == profiles_before
        assert db.users == users_before
        assert db.audit_logs == audits_before
