"""
Phase 4 Step 2: Activity Session API & Role-Based Authorization Tests
====================================================================

Covers:
A. Authentication & Firebase UID Resolution
B. Assignment Validation & Learner Lifecycle Eligibility
C. Complete Session Lifecycle & Duration Separation
D. Idempotency & Concurrent Completion Safety
E. Adaptive Engine Integration & Single-Trigger Enforcement
F. Cross-Role Security & Privacy Preservation
G. Atomic Persistence, Rollback, Reload & Restart Recovery
"""

import copy
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient

from app.main import app
import app.api.routes as routes_mod
import app.services.database as db_mod
from app.services.database import Database
from app.models.schemas import (
    User,
    UserRole,
    ChildProfile,
    DisabilityCategory,
    AttemptRecord,
    RecommendationAction,
    ChildProvisioningState,
    ActivitySessionStatus,
)


# ---------------------------------------------------------------------------
# Isolated Synthetic Test Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def api_env(tmp_path, monkeypatch):
    """
    Create an isolated temporary Database instance wired into FastAPI routes,
    using strictly synthetic users/learners and zero writes to live JSON.
    """
    store_path = str(tmp_path / "p4_step2_store.json")
    uid_map_path = str(tmp_path / "p4_step2_uid_map.json")
    iso_db = Database(store_path=store_path, uid_map_path=uid_map_path)

    # Synthetic staff, parent, admin, and children
    users = {
        "syn_admin": User(
            user_id="syn_admin",
            full_name="Synthetic Admin",
            email="admin@nirmaan.example.org",
            role=UserRole.ADMIN,
        ),
        "syn_teacher_a": User(
            user_id="syn_teacher_a",
            full_name="Synthetic Teacher A",
            email="teacher.a@nirmaan.example.org",
            role=UserRole.TEACHER,
        ),
        "syn_teacher_b": User(
            user_id="syn_teacher_b",
            full_name="Synthetic Teacher B",
            email="teacher.b@nirmaan.example.org",
            role=UserRole.TEACHER,
        ),
        "syn_therapist_a": User(
            user_id="syn_therapist_a",
            full_name="Synthetic Therapist A",
            email="therapist.a@nirmaan.example.org",
            role=UserRole.THERAPIST,
        ),
        "syn_therapist_b": User(
            user_id="syn_therapist_b",
            full_name="Synthetic Therapist B",
            email="therapist.b@nirmaan.example.org",
            role=UserRole.THERAPIST,
        ),
        "syn_parent_a": User(
            user_id="syn_parent_a",
            full_name="Synthetic Parent A",
            email="parent.a@nirmaan.example.org",
            role=UserRole.PARENT,
        ),
        "syn_parent_b": User(
            user_id="syn_parent_b",
            full_name="Synthetic Parent B",
            email="parent.b@nirmaan.example.org",
            role=UserRole.PARENT,
        ),
        "syn_child_a": User(
            user_id="syn_child_a",
            full_name="Synthetic Child A",
            email="child.a@nirmaan.example.org",
            role=UserRole.CHILD,
        ),
        "syn_child_b": User(
            user_id="syn_child_b",
            full_name="Synthetic Child B",
            email="child.b@nirmaan.example.org",
            role=UserRole.CHILD,
        ),
        "syn_child_inactive": User(
            user_id="syn_child_inactive",
            full_name="Inactive Child",
            email="child.inactive@nirmaan.example.org",
            role=UserRole.CHILD,
        ),
        "syn_child_suspended": User(
            user_id="syn_child_suspended",
            full_name="Suspended Child",
            email="child.suspended@nirmaan.example.org",
            role=UserRole.CHILD,
        ),
        "syn_child_pending": User(
            user_id="syn_child_pending",
            full_name="Pending Child",
            email="child.pending@nirmaan.example.org",
            role=UserRole.CHILD,
        ),
    }

    for u in users.values():
        iso_db.users[u.user_id] = u

    iso_db.firebase_uid_map["fb_uid_child_a"] = "syn_child_a"
    iso_db.firebase_uid_map["fb_uid_teacher_a"] = "syn_teacher_a"
    iso_db.save_uid_map()

    iso_db.child_profiles["syn_child_a"] = ChildProfile(
        child_id="syn_child_a",
        name="Synthetic Child A",
        age=7,
        dob="2019-04-10",
        support_context=[DisabilityCategory.AUTISM],
        teacher_id="syn_teacher_a",
        therapist_id="syn_therapist_a",
        parent_id="syn_parent_a",
        is_active=True,
        auth_provisioning_state=ChildProvisioningState.ACTIVE,
        auth_suspended=False,
        active_assignments=[
            {
                "assignment_id": "asgn_child_a_counting",
                "activity_id": "math_counting",
                "level": "Level 1",
                "sub_level": None,
                "status": "ACTIVE",
                "assigned_by": "syn_teacher_a",
            },
            {
                "assignment_id": "asgn_child_a_money_sub",
                "activity_id": "math_money",
                "level": "Level 2",
                "sub_level": "A",
                "status": "ACTIVE",
                "assigned_by": "syn_teacher_a",
            },
            {
                "assignment_id": "asgn_child_a_paused_phonics",
                "activity_id": "lit_phonics",
                "level": "Level 1",
                "sub_level": None,
                "status": "PAUSED",
                "assigned_by": "syn_teacher_a",
            },
        ],
    )

    iso_db.child_profiles["syn_child_b"] = ChildProfile(
        child_id="syn_child_b",
        name="Synthetic Child B",
        age=8,
        dob="2018-02-15",
        support_context=[DisabilityCategory.ADHD],
        teacher_id="syn_teacher_b",
        therapist_id="syn_therapist_b",
        parent_id="syn_parent_b",
        is_active=True,
        auth_provisioning_state=ChildProvisioningState.ACTIVE,
        auth_suspended=False,
        active_assignments=[
            {
                "assignment_id": "asgn_child_b_counting",
                "activity_id": "math_counting",
                "level": "Level 1",
                "sub_level": None,
                "status": "ACTIVE",
                "assigned_by": "syn_teacher_b",
            }
        ],
    )

    iso_db.child_profiles["syn_child_inactive"] = ChildProfile(
        child_id="syn_child_inactive",
        name="Inactive Child",
        age=9,
        teacher_id="syn_teacher_a",
        is_active=False,
        auth_provisioning_state=ChildProvisioningState.ACTIVE,
        active_assignments=[
            {
                "assignment_id": "asgn_inactive_counting",
                "activity_id": "math_counting",
                "level": "Level 1",
                "sub_level": None,
                "status": "ACTIVE",
            }
        ],
    )

    iso_db.child_profiles["syn_child_suspended"] = ChildProfile(
        child_id="syn_child_suspended",
        name="Suspended Child",
        age=9,
        teacher_id="syn_teacher_a",
        is_active=True,
        auth_provisioning_state=ChildProvisioningState.SUSPENDED,
        auth_suspended=True,
        active_assignments=[
            {
                "assignment_id": "asgn_suspended_counting",
                "activity_id": "math_counting",
                "level": "Level 1",
                "sub_level": None,
                "status": "ACTIVE",
            }
        ],
    )

    iso_db.child_profiles["syn_child_pending"] = ChildProfile(
        child_id="syn_child_pending",
        name="Pending Child",
        age=9,
        teacher_id="syn_teacher_a",
        is_active=True,
        auth_provisioning_state=ChildProvisioningState.PENDING_ACTIVATION,
        auth_suspended=False,
        active_assignments=[
            {
                "assignment_id": "asgn_pending_counting",
                "activity_id": "math_counting",
                "level": "Level 1",
                "sub_level": None,
                "status": "ACTIVE",
            }
        ],
    )

    # Pre-existing legacy attempt to verify preservation
    iso_db.attempts.append(
        AttemptRecord(
            attempt_id="att_legacy_preserve_1",
            child_id="syn_child_a",
            activity_id="math_counting",
            skill="MATH_COUNTING",
            level="Level 1",
            accuracy=0.85,
            time_spent_seconds=35.0,
            attempts_count=1,
            timestamp=time.time() - 7200.0,
        )
    )
    iso_db._save_to_disk()

    monkeypatch.setattr(db_mod, "db", iso_db)
    monkeypatch.setattr(routes_mod, "db", iso_db)

    state = {"current_user": users["syn_child_a"]}

    def _override_get_current_user():
        return state["current_user"]

    app.dependency_overrides[routes_mod.get_current_user] = _override_get_current_user
    client = TestClient(app)

    try:
        yield {
            "client": client,
            "db": iso_db,
            "users": users,
            "state": state,
            "store_path": store_path,
            "uid_map_path": uid_map_path,
        }
    finally:
        app.dependency_overrides.pop(routes_mod.get_current_user, None)


# ---------------------------------------------------------------------------
# A. Authentication & Firebase UID Resolution Tests
# ---------------------------------------------------------------------------

class TestSessionApiAuthentication:
    """Verify real token verification, Firebase UID mapping, and child spoofing blocks."""

    def test_unauthenticated_requests_rejected_401(self, tmp_path, monkeypatch):
        iso_db = Database(
            store_path=str(tmp_path / "unauth_store.json"),
            uid_map_path=str(tmp_path / "unauth_uid.json"),
        )
        monkeypatch.setattr(routes_mod, "db", iso_db)
        monkeypatch.setattr(db_mod, "db", iso_db)
        app.dependency_overrides.clear()

        raw_client = TestClient(app)
        assert raw_client.post("/api/activity-sessions/start", json={"activity_id": "math_counting"}).status_code == 401
        assert raw_client.patch("/api/activity-sessions/sess_1/progress", json={"steps_completed": 1}).status_code == 401
        assert raw_client.post("/api/activity-sessions/sess_1/heartbeat", json={}).status_code == 401
        assert raw_client.post("/api/activity-sessions/sess_1/complete", json={"accuracy": 0.9}).status_code == 401
        assert raw_client.post("/api/activity-sessions/sess_1/end", json={"outcome": "ABANDONED"}).status_code == 401
        assert raw_client.get("/api/activity-sessions/child/syn_child_a").status_code == 401

    def test_invalid_or_unmapped_firebase_token_rejected_and_valid_uid_mapped(self, api_env, monkeypatch):
        app.dependency_overrides.pop(routes_mod.get_current_user, None)

        class _FakeExpiredError(Exception):
            pass

        class _FakeRevokedError(Exception):
            pass

        def _fake_verify(token, check_revoked=True):
            assert check_revoked is True
            if token == "good_child_a_token":
                return {"uid": "fb_uid_child_a", "role": "child"}
            if token == "unmapped_uid_token":
                return {"uid": "fb_uid_unknown_999", "role": "child"}
            raise RuntimeError("Invalid JWT")

        fake_fb_admin = SimpleNamespace(_apps={"default": True})
        fake_fb_auth = SimpleNamespace(
            verify_id_token=_fake_verify,
            ExpiredIdTokenError=_FakeExpiredError,
            RevokedIdTokenError=_FakeRevokedError,
        )
        monkeypatch.setattr(routes_mod, "firebase_admin", fake_fb_admin)
        monkeypatch.setattr(routes_mod, "firebase_auth", fake_fb_auth)

        raw_client = TestClient(app)

        bad_resp = raw_client.post(
            "/api/activity-sessions/start",
            headers={"Authorization": "Bearer bad_token"},
            json={"activity_id": "math_counting"},
        )
        assert bad_resp.status_code == 401

        unmapped_resp = raw_client.post(
            "/api/activity-sessions/start",
            headers={"Authorization": "Bearer unmapped_uid_token"},
            json={"activity_id": "math_counting"},
        )
        assert unmapped_resp.status_code == 401

        good_resp = raw_client.post(
            "/api/activity-sessions/start",
            headers={"Authorization": "Bearer good_child_a_token"},
            json={"activity_id": "math_counting"},
        )
        assert good_resp.status_code == 200
        body = good_resp.json()
        assert body["session"]["child_id"] == "syn_child_a"
        assert body["session"]["assignment_id"] == "asgn_child_a_counting"

    def test_client_supplied_child_substitution_rejected(self, api_env):
        client = api_env["client"]
        resp = client.post(
            "/api/activity-sessions/start",
            json={
                "child_id": "syn_child_b",
                "activity_id": "math_counting",
                "assignment_id": "asgn_child_b_counting",
            },
        )
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# B. Assignment Validation & Learner Status Eligibility Tests
# ---------------------------------------------------------------------------

class TestAssignmentAndEligibilityValidation:
    """Verify active assignment matching and rejection of ineligible learners."""

    def test_valid_active_assignment_accepted(self, api_env):
        client = api_env["client"]
        resp = client.post(
            "/api/activity-sessions/start",
            json={
                "activity_id": "math_money",
                "assignment_id": "asgn_child_a_money_sub",
                "level": "Level 2",
                "sub_level": "A",
                "steps_total": 4,
            },
        )
        assert resp.status_code == 200
        sess = resp.json()["session"]
        assert sess["child_id"] == "syn_child_a"
        assert sess["assignment_id"] == "asgn_child_a_money_sub"
        assert sess["activity_id"] == "math_money"
        assert sess["level"] == "Level 2"
        assert sess["sub_level"] == "A"
        assert sess["status"] == "STARTED"

    def test_unassigned_or_paused_or_unknown_activity_rejected(self, api_env):
        client = api_env["client"]

        # Implemented game NOT assigned to syn_child_a
        r_unassigned = client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "mem_cards"},
        )
        assert r_unassigned.status_code == 403

        # Paused assignment rejected
        r_paused = client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "lit_phonics", "assignment_id": "asgn_child_a_paused_phonics"},
        )
        assert r_paused.status_code == 409

        # Unsupported/non-catalog activity rejected
        r_unknown = client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "unapproved_game"},
        )
        assert r_unknown.status_code == 422

    def test_incorrect_assignment_level_and_sublevel_rejected(self, api_env):
        client = api_env["client"]

        # Wrong assignment_id belonging to another learner
        assert client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting", "assignment_id": "asgn_child_b_counting"},
        ).status_code == 403

        # Wrong activity for given assignment_id
        assert client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_money", "assignment_id": "asgn_child_a_counting"},
        ).status_code == 409

        # Wrong level
        assert client.post(
            "/api/activity-sessions/start",
            json={
                "activity_id": "math_money",
                "assignment_id": "asgn_child_a_money_sub",
                "level": "Level 1",
                "sub_level": "A",
            },
        ).status_code == 409

        # Wrong sub_level
        assert client.post(
            "/api/activity-sessions/start",
            json={
                "activity_id": "math_money",
                "assignment_id": "asgn_child_a_money_sub",
                "level": "Level 2",
                "sub_level": "B",
            },
        ).status_code == 409

        # Explicitly null sub_level when assignment has sub_level="A"
        assert client.post(
            "/api/activity-sessions/start",
            json={
                "activity_id": "math_money",
                "assignment_id": "asgn_child_a_money_sub",
                "level": "Level 2",
                "sub_level": None,
            },
        ).status_code == 409

    def test_inactive_suspended_and_pending_learners_rejected(self, api_env):
        client = api_env["client"]
        users = api_env["users"]
        state = api_env["state"]

        state["current_user"] = users["syn_child_inactive"]
        assert client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting"},
        ).status_code == 409

        state["current_user"] = users["syn_child_suspended"]
        assert client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting"},
        ).status_code == 403

        state["current_user"] = users["syn_child_pending"]
        assert client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting"},
        ).status_code == 403


# ---------------------------------------------------------------------------
# C. Session Lifecycle & Duration Separation Tests
# ---------------------------------------------------------------------------

class TestSessionLifecycleApi:
    """Verify full lifecycle transitions, safe resume, heartbeat bounds, and terminal enforcement."""

    def test_start_progress_heartbeat_and_complete_lifecycle(self, api_env):
        client = api_env["client"]
        iso_db = api_env["db"]
        before_attempts = len(iso_db.attempts)

        start_res = client.post(
            "/api/activity-sessions/start",
            json={
                "activity_id": "math_counting",
                "assignment_id": "asgn_child_a_counting",
                "level": "Level 1",
                "steps_total": 3,
                "max_score": 10,
            },
        )
        assert start_res.status_code == 200
        session_id = start_res.json()["session_id"]

        # Progress checkpoint 1
        prog_res = client.patch(
            f"/api/activity-sessions/{session_id}/progress",
            json={
                "event_id": "ev_step_1",
                "steps_completed": 1,
                "items_attempted": 2,
                "items_correct": 2,
                "items_incorrect": 0,
                "score": 4,
                "max_score": 10,
                "active_duration_increment": 12.0,
                "activity_metrics": {"theme": "animals", "round": 1},
            },
        )
        assert prog_res.status_code == 200
        prog_sess = prog_res.json()["session"]
        assert prog_sess["status"] == "IN_PROGRESS"
        assert prog_sess["completion_percentage"] == 33.33
        assert prog_sess["duration_seconds"] == 12.0
        assert prog_sess["activity_metrics"]["round"] == 1
        assert len(iso_db.attempts) == before_attempts

        # Simulate long idle gap (400s) before heartbeat -> active duration must be capped (<= 30s increment)
        iso_db.activity_sessions[session_id].last_activity_at -= 400.0
        hb_res = client.post(
            f"/api/activity-sessions/{session_id}/heartbeat",
            json={"event_id": "hb_1"},
        )
        assert hb_res.status_code == 200
        hb_body = hb_res.json()
        assert hb_body["last_heartbeat_at"] is not None
        assert hb_body["duration_seconds"] == 42.0  # 12.0 + bounded 30.0 max

        # Complete session
        comp_res = client.post(
            f"/api/activity-sessions/{session_id}/complete",
            json={
                "steps_completed": 3,
                "items_attempted": 5,
                "items_correct": 5,
                "items_incorrect": 0,
                "score": 10,
                "max_score": 10,
                "attempts_count": 1,
                "accuracy": 1.0,
                "activity_metrics": {"round": 3, "completed_all": True},
            },
        )
        assert comp_res.status_code == 200
        comp_body = comp_res.json()
        assert comp_body["already_completed"] is False
        assert comp_body["session"]["status"] == "COMPLETED"
        assert comp_body["session"]["completion_percentage"] == 100.0
        assert comp_body["attempt"] is not None
        assert comp_body["attempt"]["session_id"] == session_id
        assert comp_body["attempt"]["assignment_id"] == "asgn_child_a_counting"
        assert comp_body["attempt"]["skill"] == "MATH_COUNTING"
        assert comp_body["session"]["attempt_id"] == comp_body["attempt"]["attempt_id"]
        assert len(iso_db.attempts) == before_attempts + 1

        # Completed is terminal against subsequent mutations
        assert client.patch(
            f"/api/activity-sessions/{session_id}/progress",
            json={"steps_completed": 2},
        ).status_code == 409
        assert client.post(
            f"/api/activity-sessions/{session_id}/heartbeat",
            json={},
        ).status_code == 409
        assert client.post(
            f"/api/activity-sessions/{session_id}/end",
            json={"outcome": "ABANDONED"},
        ).status_code == 409

    def test_abandon_and_interrupt_and_safe_resume(self, api_env):
        client = api_env["client"]
        iso_db = api_env["db"]
        before_attempts = len(iso_db.attempts)

        # Interrupt + safe resume via heartbeat -> complete
        s1 = client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting", "steps_total": 2},
        ).json()["session_id"]

        int_res = client.post(
            f"/api/activity-sessions/{s1}/end",
            json={"outcome": "INTERRUPTED", "reason": "NETWORK_PAUSED"},
        )
        assert int_res.status_code == 200
        assert int_res.json()["session"]["status"] == "INTERRUPTED"
        assert int_res.json()["session"]["interruption_reason"] == "NETWORK_PAUSED"

        # Direct completion while INTERRUPTED is rejected until safely resumed
        assert client.post(
            f"/api/activity-sessions/{s1}/complete",
            json={"accuracy": 0.9},
        ).status_code == 409

        # Safe resume via heartbeat transitions INTERRUPTED -> IN_PROGRESS
        resumed = client.post(f"/api/activity-sessions/{s1}/heartbeat", json={})
        assert resumed.status_code == 200
        assert resumed.json()["session"]["status"] == "IN_PROGRESS"
        assert resumed.json()["session"]["interruption_reason"] is None

        # Abandon another session
        s2 = client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting", "steps_total": 3},
        ).json()["session_id"]
        client.patch(
            f"/api/activity-sessions/{s2}/progress",
            json={"steps_completed": 1, "items_attempted": 1, "items_correct": 1},
        )
        ab_res = client.post(
            f"/api/activity-sessions/{s2}/end",
            json={"outcome": "ABANDONED", "reason": "CHILD_EXITED"},
        )
        assert ab_res.status_code == 200
        ab_sess = ab_res.json()["session"]
        assert ab_sess["status"] == "ABANDONED"
        assert ab_sess["steps_completed"] == 1
        assert ab_sess["interruption_reason"] == "CHILD_EXITED"

        # Abandoned session cannot complete or receive progress
        assert client.post(
            f"/api/activity-sessions/{s2}/complete",
            json={"accuracy": 0.8},
        ).status_code == 409
        assert client.patch(
            f"/api/activity-sessions/{s2}/progress",
            json={"steps_completed": 2},
        ).status_code == 409

        # Neither interrupted nor abandoned created any AttemptRecord
        assert len(iso_db.attempts) == before_attempts


# ---------------------------------------------------------------------------
# D. Idempotency & Concurrency Tests
# ---------------------------------------------------------------------------

class TestSessionIdempotencyAndConcurrency:
    """Verify duplicate start/progress/end/complete safety and concurrent completion."""

    def test_duplicate_start_progress_end_and_completion_idempotent(self, api_env):
        client = api_env["client"]
        iso_db = api_env["db"]

        # Duplicate start
        s1 = client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting", "idempotency_key": "k_same_1", "steps_total": 2},
        )
        s2 = client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting", "idempotency_key": "k_same_1", "steps_total": 2},
        )
        assert s1.status_code == 200 and s2.status_code == 200
        sid = s1.json()["session_id"]
        assert s2.json()["session_id"] == sid

        # Key reuse for different activity or assignment rejected (409)
        assert client.post(
            "/api/activity-sessions/start",
            json={
                "activity_id": "math_money",
                "assignment_id": "asgn_child_a_money_sub",
                "level": "Level 2",
                "sub_level": "A",
                "idempotency_key": "k_same_1",
            },
        ).status_code == 409

        # Duplicate progress event_id does not inflate active duration
        p1 = client.patch(
            f"/api/activity-sessions/{sid}/progress",
            json={"event_id": "dup_ev_1", "steps_completed": 1, "active_duration_increment": 5.0},
        ).json()["session"]
        p2 = client.patch(
            f"/api/activity-sessions/{sid}/progress",
            json={"event_id": "dup_ev_1", "steps_completed": 2, "active_duration_increment": 10.0},
        ).json()["session"]
        assert p1["duration_seconds"] == 5.0
        assert p2["duration_seconds"] == 5.0
        assert p2["steps_completed"] == 1

        # Duplicate complete
        before = len(iso_db.attempts)
        c1 = client.post(f"/api/activity-sessions/{sid}/complete", json={"accuracy": 0.9})
        c2 = client.post(f"/api/activity-sessions/{sid}/complete", json={"accuracy": 0.9})
        assert c1.status_code == 200 and c2.status_code == 200
        assert c1.json()["already_completed"] is False
        assert c2.json()["already_completed"] is True
        assert c1.json()["attempt"]["attempt_id"] == c2.json()["attempt"]["attempt_id"]
        assert len(iso_db.attempts) == before + 1

        # Duplicate end on abandoned session is idempotent
        s_end = client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting"},
        ).json()["session_id"]
        e1 = client.post(f"/api/activity-sessions/{s_end}/end", json={"outcome": "ABANDONED"})
        e2 = client.post(f"/api/activity-sessions/{s_end}/end", json={"outcome": "ABANDONED"})
        assert e1.status_code == 200 and e2.status_code == 200
        assert len(iso_db.attempts) == before + 1

    def test_concurrent_completion_requests_create_exactly_one_attempt(self, api_env):
        client = api_env["client"]
        iso_db = api_env["db"]
        sid = client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting"},
        ).json()["session_id"]
        before = len(iso_db.attempts)

        def _complete_once(_):
            return client.post(f"/api/activity-sessions/{sid}/complete", json={"accuracy": 0.75})

        with ThreadPoolExecutor(max_workers=5) as pool:
            responses = list(pool.map(_complete_once, range(5)))

        assert all(r.status_code == 200 for r in responses)
        attempt_ids = {r.json()["attempt"]["attempt_id"] for r in responses}
        assert len(attempt_ids) == 1
        assert len(iso_db.attempts) == before + 1
        fresh_flags = [r.json()["already_completed"] for r in responses]
        assert fresh_flags.count(False) == 1
        assert fresh_flags.count(True) == 4


# ---------------------------------------------------------------------------
# E. Adaptive Engine Integration Tests
# ---------------------------------------------------------------------------

class TestAdaptiveEngineSessionIntegration:
    """Verify adaptive evaluation fires once on completion only, never on abandoned/incomplete."""

    def test_incomplete_abandoned_interrupted_do_not_trigger_adaptive(self, api_env):
        client = api_env["client"]
        iso_db = api_env["db"]
        before_recs = len(iso_db.recommendations)

        # Two abandoned sessions with low progress scores
        for idx in range(2):
            sid = client.post(
                "/api/activity-sessions/start",
                json={"activity_id": "math_counting"},
            ).json()["session_id"]
            client.patch(
                f"/api/activity-sessions/{sid}/progress",
                json={"items_attempted": 4, "items_correct": 1, "accuracy": 0.25},
            )
            client.post(f"/api/activity-sessions/{sid}/end", json={"outcome": "ABANDONED"})

        # Interrupted low session
        sid_int = client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting"},
        ).json()["session_id"]
        client.patch(
            f"/api/activity-sessions/{sid_int}/progress",
            json={"items_attempted": 4, "items_correct": 0, "accuracy": 0.0},
        )
        client.post(f"/api/activity-sessions/{sid_int}/end", json={"outcome": "INTERRUPTED"})

        assert len(iso_db.recommendations) == before_recs

    def test_completion_triggers_adaptive_once_and_duplicate_complete_does_not_repeat(self, api_env, monkeypatch):
        client = api_env["client"]
        iso_db = api_env["db"]

        eval_calls = {"count": 0}
        orig_eval = routes_mod.adaptive_engine.evaluate_attempts

        def _counting_eval(*args, **kwargs):
            eval_calls["count"] += 1
            return orig_eval(*args, **kwargs)

        monkeypatch.setattr(routes_mod.adaptive_engine, "evaluate_attempts", _counting_eval)

        # Complete two low-accuracy sessions in math_money (< 60% consecutive -> BRANCH_SUBLEVEL_EASIER)
        s1 = client.post(
            "/api/activity-sessions/start",
            json={
                "activity_id": "math_money",
                "assignment_id": "asgn_child_a_money_sub",
                "level": "Level 2",
                "sub_level": "A",
            },
        ).json()["session_id"]
        c1 = client.post(f"/api/activity-sessions/{s1}/complete", json={"accuracy": 0.40})
        assert c1.status_code == 200
        assert eval_calls["count"] == 1

        s2 = client.post(
            "/api/activity-sessions/start",
            json={
                "activity_id": "math_money",
                "assignment_id": "asgn_child_a_money_sub",
                "level": "Level 2",
                "sub_level": "A",
            },
        ).json()["session_id"]
        c2 = client.post(f"/api/activity-sessions/{s2}/complete", json={"accuracy": 0.45})
        assert c2.status_code == 200
        assert eval_calls["count"] == 2
        assert c2.json()["recommendation"] is not None
        assert c2.json()["recommendation"]["recommended_action"] == RecommendationAction.BRANCH_SUBLEVEL_EASIER.value

        # Replay completion of s2 -> adaptive engine must NOT be called again
        recs_before = len(iso_db.recommendations)
        c2_replay = client.post(f"/api/activity-sessions/{s2}/complete", json={"accuracy": 0.45})
        assert c2_replay.status_code == 200
        assert c2_replay.json()["already_completed"] is True
        assert eval_calls["count"] == 2
        assert len(iso_db.recommendations) == recs_before
        assert c2_replay.json()["recommendation"]["recommendation_id"] == c2.json()["recommendation"]["recommendation_id"]


# ---------------------------------------------------------------------------
# F. Cross-Role Security & History Access Tests
# ---------------------------------------------------------------------------

class TestCrossRoleSessionSecurity:
    """Verify strict child-only mutation access and role-scoped history isolation."""

    def test_non_child_roles_cannot_mutate_or_start_sessions(self, api_env):
        client = api_env["client"]
        users = api_env["users"]
        state = api_env["state"]

        # Create a session owned by syn_child_a
        state["current_user"] = users["syn_child_a"]
        sid_a = client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting"},
        ).json()["session_id"]

        for non_child_key in ("syn_admin", "syn_teacher_a", "syn_therapist_a", "syn_parent_a"):
            state["current_user"] = users[non_child_key]
            assert client.post("/api/activity-sessions/start", json={"activity_id": "math_counting"}).status_code == 403
            assert client.patch(f"/api/activity-sessions/{sid_a}/progress", json={"steps_completed": 1}).status_code == 403
            assert client.post(f"/api/activity-sessions/{sid_a}/heartbeat", json={}).status_code == 403
            assert client.post(f"/api/activity-sessions/{sid_a}/complete", json={"accuracy": 0.9}).status_code == 403
            assert client.post(f"/api/activity-sessions/{sid_a}/end", json={"outcome": "ABANDONED"}).status_code == 403

        # Other child (syn_child_b) cannot mutate Child A's session or learn details
        state["current_user"] = users["syn_child_b"]
        for r in (
            client.patch(f"/api/activity-sessions/{sid_a}/progress", json={"steps_completed": 1}),
            client.post(f"/api/activity-sessions/{sid_a}/heartbeat", json={}),
            client.post(f"/api/activity-sessions/{sid_a}/complete", json={"accuracy": 0.9}),
            client.post(f"/api/activity-sessions/{sid_a}/end", json={"outcome": "ABANDONED"}),
        ):
            assert r.status_code == 403
            assert "syn_child_a" not in r.text
            assert "math_counting" not in r.text

    def test_role_scoped_session_history_access(self, api_env):
        client = api_env["client"]
        users = api_env["users"]
        state = api_env["state"]

        state["current_user"] = users["syn_child_a"]
        s1 = client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting"},
        ).json()["session_id"]

        state["current_user"] = users["syn_child_b"]
        client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting"},
        )

        # Authorized readers for syn_child_a
        for allowed_key in ("syn_admin", "syn_teacher_a", "syn_therapist_a", "syn_parent_a", "syn_child_a"):
            state["current_user"] = users[allowed_key]
            res = client.get("/api/activity-sessions/child/syn_child_a?limit=10&offset=0")
            assert res.status_code == 200
            data = res.json()
            assert data["child_id"] == "syn_child_a"
            assert data["total"] == 1
            assert data["items"][0]["session_id"] == s1
            assert "idempotency_key" not in data["items"][0]
            assert "processed_event_ids" not in data["items"][0]

        # Unauthorized readers for syn_child_a
        for denied_key in ("syn_teacher_b", "syn_therapist_b", "syn_parent_b", "syn_child_b"):
            state["current_user"] = users[denied_key]
            assert client.get("/api/activity-sessions/child/syn_child_a").status_code == 403


# ---------------------------------------------------------------------------
# G. Persistence, Atomic Rollback & Restart Recovery Tests
# ---------------------------------------------------------------------------

class TestPersistenceRollbackAndRecovery:
    """Verify reload persistence, rollback on disk/adaptive failure, and history preservation."""

    def test_completed_session_and_attempt_link_survive_reload_and_preserve_legacy(self, api_env):
        client = api_env["client"]
        iso_db = api_env["db"]
        before_assignments = copy.deepcopy(iso_db.child_profiles["syn_child_a"].active_assignments)

        sid = client.post(
            "/api/activity-sessions/start",
            json={
                "activity_id": "math_counting",
                "assignment_id": "asgn_child_a_counting",
                "idempotency_key": "persist_restart_key",
            },
        ).json()["session_id"]
        comp = client.post(
            f"/api/activity-sessions/{sid}/complete",
            json={"accuracy": 0.92, "score": 9, "max_score": 10},
        ).json()
        attempt_id = comp["attempt"]["attempt_id"]

        # Reload fresh Database instance simulating backend restart
        reloaded = Database(store_path=api_env["store_path"], uid_map_path=api_env["uid_map_path"])
        reloaded_sess = reloaded.get_activity_session(sid)
        assert reloaded_sess is not None
        assert reloaded_sess.status == ActivitySessionStatus.COMPLETED
        assert reloaded_sess.attempt_id == attempt_id

        reloaded_att = next((a for a in reloaded.attempts if a.attempt_id == attempt_id), None)
        assert reloaded_att is not None
        assert reloaded_att.session_id == sid
        assert reloaded_att.assignment_id == "asgn_child_a_counting"

        # Pre-existing legacy attempt & assignments untouched
        assert any(a.attempt_id == "att_legacy_preserve_1" for a in reloaded.attempts)
        assert reloaded.child_profiles["syn_child_a"].active_assignments == before_assignments

        # Wire reloaded DB in and verify post-restart duplicate start & complete remain idempotent
        routes_mod.db = reloaded
        db_mod.db = reloaded
        assert client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting", "idempotency_key": "persist_restart_key"},
        ).json()["session_id"] == sid
        replay_after_restart = client.post(
            f"/api/activity-sessions/{sid}/complete",
            json={"accuracy": 0.92},
        )
        assert replay_after_restart.status_code == 200
        assert replay_after_restart.json()["already_completed"] is True
        assert replay_after_restart.json()["attempt"]["attempt_id"] == attempt_id

    def test_disk_failure_rolls_back_session_attempt_and_recommendations(self, api_env, monkeypatch):
        client = api_env["client"]
        iso_db = api_env["db"]
        sid = client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting"},
        ).json()["session_id"]

        snap_attempts = copy.deepcopy(iso_db.attempts)
        snap_recs = copy.deepcopy(iso_db.recommendations)

        def _failing_save():
            raise OSError("Simulated disk failure during completion")

        monkeypatch.setattr(iso_db, "_save_to_disk", _failing_save)
        res = client.post(
            f"/api/activity-sessions/{sid}/complete",
            json={"accuracy": 0.85},
        )
        assert res.status_code == 503
        assert iso_db.activity_sessions[sid].status == ActivitySessionStatus.STARTED
        assert iso_db.activity_sessions[sid].attempt_id is None
        assert iso_db.attempts == snap_attempts
        assert iso_db.recommendations == snap_recs

    def test_adaptive_failure_rolls_back_completion_cleanly(self, api_env, monkeypatch):
        client = api_env["client"]
        iso_db = api_env["db"]
        sid = client.post(
            "/api/activity-sessions/start",
            json={"activity_id": "math_counting"},
        ).json()["session_id"]

        snap_attempts = copy.deepcopy(iso_db.attempts)
        snap_recs = copy.deepcopy(iso_db.recommendations)

        def _exploding_eval(*args, **kwargs):
            raise RuntimeError("Unexpected adaptive evaluator failure")

        monkeypatch.setattr(routes_mod.adaptive_engine, "evaluate_attempts", _exploding_eval)
        res = client.post(
            f"/api/activity-sessions/{sid}/complete",
            json={"accuracy": 0.85},
        )
        assert res.status_code == 500
        assert iso_db.activity_sessions[sid].status == ActivitySessionStatus.STARTED
        assert iso_db.activity_sessions[sid].attempt_id is None
        assert iso_db.attempts == snap_attempts
        assert iso_db.recommendations == snap_recs

