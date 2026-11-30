"""
NIRMAAN — Phase 2B.6: Central Activity Assignment System & Security Verification Suite.

Tests all 16 core security, authorization, lifecycle, and integrity scenarios:
 1. Admin assigning activities to any active learner.
 2. Teacher assigning activities to assigned learners.
 3. Therapist assigning activities to assigned learners.
 4. Teacher attempting to assign an unrelated learner (403 Forbidden).
 5. Therapist attempting to assign an unrelated learner (403 Forbidden).
 6. Parent attempting to create an assignment (403 Forbidden).
 7. Child attempting to create an assignment (403 Forbidden).
 8. Child retrieving their own active assignments only.
 9. Child attempting to retrieve another child's assignments (403 Forbidden).
10. Child launching an unassigned activity (403 Forbidden).
11. Child launching a paused/cancelled assignment (409 Conflict).
12. Invalid activity ID rejected (400 Bad Request).
13. Unsupported level/sub-level combination rejected (400 Bad Request).
14. Duplicate active assignment prevention (single active assignment per activity).
15. Assignment status update (ACTIVE -> PAUSED -> ACTIVE).
16. Historical assignment preservation (audit trail preserved, sessions/attempts intact).
17. Due date format validation (YYYY-MM-DD accepted, invalid rejected with 422).
18. Session completion linkage (attempt links session_id and assignment_id).
"""

import time
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api import routes as api_routes
from app.models.schemas import (
    User,
    UserRole,
    ChildProfile,
    DisabilityCategory,
    ChildProvisioningState,
    ActivitySessionApiStartRequest,
    ActivitySessionCompleteRequest,
)
from app.services.database import Database
from app.services.session_tracker import SessionTrackerService
from app.services.json_repository import JsonDatabaseRepository


@pytest.fixture
def assignment_test_env(tmp_path, monkeypatch):
    store_file = tmp_path / "test_store_p2b6.json"
    uid_map_file = tmp_path / "test_uid_map_p2b6.json"
    db = Database(
        store_path=str(store_file),
        uid_map_path=str(uid_map_file),
        _is_default_singleton=False,
    )
    repo = JsonDatabaseRepository(db_instance=db)
    tracker = SessionTrackerService(repository=repo)

    # 1. Staff & Learners
    admin_user = User(user_id="admin_p6", full_name="Admin P6", email="admin.p6@test.org", role=UserRole.ADMIN)
    teacher_assigned = User(user_id="tchr_p6_1", full_name="Teacher One", email="t1.p6@test.org", role=UserRole.TEACHER)
    teacher_unrelated = User(user_id="tchr_p6_2", full_name="Teacher Two", email="t2.p6@test.org", role=UserRole.TEACHER)
    therapist_assigned = User(user_id="thp_p6_1", full_name="Therapist One", email="th1.p6@test.org", role=UserRole.THERAPIST)
    therapist_unrelated = User(user_id="thp_p6_2", full_name="Therapist Two", email="th2.p6@test.org", role=UserRole.THERAPIST)
    parent_user = User(user_id="par_p6_1", full_name="Parent One", email="p1.p6@test.org", role=UserRole.PARENT)

    child1_user = User(user_id="child_p6_1", full_name="Learner One", email="c1.p6@learners.test.org", role=UserRole.CHILD)
    child2_user = User(user_id="child_p6_2", full_name="Learner Two", email="c2.p6@learners.test.org", role=UserRole.CHILD)

    for u in (admin_user, teacher_assigned, teacher_unrelated, therapist_assigned, therapist_unrelated, parent_user, child1_user, child2_user):
        db.registered_users[u.user_id] = u

    # 2. Child Profiles
    child1_profile = ChildProfile(
        child_id="child_p6_1",
        name="Learner One",
        age=8,
        dob="2018-05-10",
        support_context=[DisabilityCategory.AUTISM],
        strengths=["Visual patterns"],
        difficulties=["Fine motor speed"],
        teacher_id=teacher_assigned.user_id,
        therapist_id=therapist_assigned.user_id,
        parent_id=parent_user.user_id,
        is_active=True,
        auth_provisioning_state=ChildProvisioningState.ACTIVE,
        active_assignments=[],
        assignment_history=[],
    )
    child2_profile = ChildProfile(
        child_id="child_p6_2",
        name="Learner Two",
        age=9,
        dob="2017-08-20",
        support_context=[DisabilityCategory.DYSCALCULIA],
        strengths=["Verbal recall"],
        difficulties=["Counting correspondence"],
        teacher_id=teacher_unrelated.user_id,
        therapist_id=therapist_unrelated.user_id,
        parent_id=None,
        is_active=True,
        auth_provisioning_state=ChildProvisioningState.ACTIVE,
        active_assignments=[],
        assignment_history=[],
    )
    db.child_profiles[child1_profile.child_id] = child1_profile
    db.child_profiles[child2_profile.child_id] = child2_profile
    db._save_to_disk()

    # Wire FastAPI dependency overrides and monkeypatches
    monkeypatch.setattr(api_routes, "db", db)
    monkeypatch.setattr(api_routes, "_get_repository", lambda: repo)
    monkeypatch.setattr(api_routes, "_get_session_tracker", lambda: tracker)
    app.dependency_overrides[api_routes.get_current_user] = lambda: admin_user

    client = TestClient(app)

    yield {
        "client": client,
        "db": db,
        "repo": repo,
        "tracker": tracker,
        "admin": admin_user,
        "teacher_assigned": teacher_assigned,
        "teacher_unrelated": teacher_unrelated,
        "therapist_assigned": therapist_assigned,
        "therapist_unrelated": therapist_unrelated,
        "parent": parent_user,
        "child1": child1_user,
        "child2": child2_user,
    }

    app.dependency_overrides.clear()


# ── TEST 1: Admin assigning activities ─────────────────────────────────────────

def test_admin_can_assign_activity(assignment_test_env):
    env = assignment_test_env
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["admin"]

    res = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "math_counting", "level": "Level 1", "sub_level": "A"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["activity_id"] == "math_counting"
    assert data["level"] == "Level 1"
    assert data["sub_level"] == "A"
    assert data["status"] == "ACTIVE"
    assert data["assigned_by"] == env["admin"].user_id
    assert data["assigned_by_role"] == "admin"
    assert Boolean_is_non_empty_str(data.get("assignment_id"))


# ── TEST 2: Teacher assigning activities to assigned learner ───────────────────

def test_teacher_can_assign_activity_to_assigned_learner(assignment_test_env):
    env = assignment_test_env
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["teacher_assigned"]

    res = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "lit_phonics", "level": "Level 1"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["activity_id"] == "lit_phonics"
    assert data["level"] == "Level 1"
    assert data["assigned_by"] == env["teacher_assigned"].user_id
    assert data["assigned_by_role"] == "teacher"


# ── TEST 3: Therapist assigning activities to assigned learner ─────────────────

def test_therapist_can_assign_activity_to_assigned_learner(assignment_test_env):
    env = assignment_test_env
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["therapist_assigned"]

    res = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "vm_fish_tap", "level": "Level 1", "sub_level": "A"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["activity_id"] == "vm_fish_tap"
    assert data["assigned_by"] == env["therapist_assigned"].user_id
    assert data["assigned_by_role"] == "therapist"


# ── TEST 4: Teacher attempting to assign an unrelated learner ──────────────────

def test_teacher_cannot_assign_unrelated_learner(assignment_test_env):
    env = assignment_test_env
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["teacher_unrelated"]

    res = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "math_counting", "level": "Level 1"},
    )
    assert res.status_code == 403
    assert "Teachers may only assign activities for assigned learners" in res.json()["detail"]


# ── TEST 5: Therapist attempting to assign an unrelated learner ────────────────

def test_therapist_cannot_assign_unrelated_learner(assignment_test_env):
    env = assignment_test_env
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["therapist_unrelated"]

    res = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "motor_trace", "level": "Level 1"},
    )
    assert res.status_code == 403
    assert "Therapists may only assign activities for assigned learners" in res.json()["detail"]


# ── TEST 6: Parent attempting to create an assignment ──────────────────────────

def test_parent_cannot_create_assignment(assignment_test_env):
    env = assignment_test_env
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["parent"]

    res = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "math_counting", "level": "Level 1"},
    )
    assert res.status_code == 403


# ── TEST 7: Child attempting to create an assignment ───────────────────────────

def test_child_cannot_create_assignment(assignment_test_env):
    env = assignment_test_env
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["child1"]

    res = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "math_counting", "level": "Level 1"},
    )
    assert res.status_code == 403


# ── TEST 8: Child retrieving their own assignments ─────────────────────────────

def test_child_can_retrieve_own_active_assignments(assignment_test_env):
    env = assignment_test_env
    # First, Admin assigns 1 active and 1 paused game
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["admin"]
    a1 = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "math_counting", "level": "Level 1"},
    ).json()
    a2 = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "mem_cards", "level": "Level 1"},
    ).json()

    # Pause mem_cards
    env["client"].patch(
        f"/api/children/child_p6_1/assignments/{a2['assignment_id']}",
        json={"status": "PAUSED"},
    )

    # Now child requests their assignments
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["child1"]
    res = env["client"].get("/api/children/child_p6_1/assignments")
    assert res.status_code == 200
    items = res.json()
    # Child must only see the ACTIVE assignment, NOT the PAUSED assignment
    assert len(items) == 1
    assert items[0]["activity_id"] == "math_counting"
    assert items[0]["status"] == "ACTIVE"
    assert "activity_title" in items[0]


# ── TEST 9: Child attempting to retrieve another child's assignments ───────────

def test_child_cannot_retrieve_other_child_assignments(assignment_test_env):
    env = assignment_test_env
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["child1"]

    res = env["client"].get("/api/children/child_p6_2/assignments")
    assert res.status_code == 403
    assert "Students may only access their own profile data" in res.json()["detail"]


# ── TEST 10: Child launching an unassigned activity ────────────────────────────

def test_child_launching_unassigned_activity_blocked(assignment_test_env):
    env = assignment_test_env
    # Child 1 has zero assignments
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["child1"]

    # Child tries to start a session for unassigned game
    req = ActivitySessionApiStartRequest(
        activity_id="math_counting",
        level="Level 1",
    )
    res = env["client"].post(
        "/api/activity-sessions/start",
        json=req.model_dump(),
    )
    assert res.status_code == 403
    assert "Activity 'math_counting' is not actively assigned to this learner" in res.json()["detail"]


# ── TEST 11: Child launching a paused/cancelled assignment ──────────────────────

def test_child_launching_paused_or_cancelled_assignment_blocked(assignment_test_env):
    env = assignment_test_env
    # Admin assigns and pauses lit_phonics
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["admin"]
    asgn = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "lit_phonics", "level": "Level 1"},
    ).json()

    env["client"].patch(
        f"/api/children/child_p6_1/assignments/{asgn['assignment_id']}",
        json={"status": "PAUSED"},
    )

    # Child tries to launch paused assignment by ID
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["child1"]
    req = ActivitySessionApiStartRequest(
        activity_id="lit_phonics",
        assignment_id=asgn["assignment_id"],
        level="Level 1",
    )
    res = env["client"].post(
        "/api/activity-sessions/start",
        json=req.model_dump(),
    )
    assert res.status_code == 409
    assert "is not active (status: PAUSED)" in res.json()["detail"]


# ── TEST 12: Invalid activity ID rejected ──────────────────────────────────────

def test_invalid_activity_id_rejected(assignment_test_env):
    env = assignment_test_env
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["admin"]

    res = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "unapproved_space_invaders", "level": "Level 1"},
    )
    assert res.status_code == 400
    assert "is not enabled for Phase 3 assignment" in res.json()["detail"]


# ── TEST 13: Unsupported level/sub-level combination rejected ──────────────────

def test_unsupported_difficulty_level_rejected(assignment_test_env):
    env = assignment_test_env
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["admin"]

    # Invalid level outside 1-3
    res_bad_lvl = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "math_counting", "level": "Level 99"},
    )
    assert res_bad_lvl.status_code == 422  # Pydantic validator rejects Level 99

    # Invalid sub-level for an activity that has specific sub-levels
    res_bad_sub = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "mem_cards", "level": "Level 1", "sub_level": "NONEXISTENT_SUB"},
    )
    assert res_bad_sub.status_code == 400
    assert "Invalid sub_level" in res_bad_sub.json()["detail"]


# ── TEST 14: Duplicate active assignment prevented ─────────────────────────────

def test_duplicate_active_assignment_prevented(assignment_test_env):
    env = assignment_test_env
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["admin"]

    # Assign math_money Level 1
    res1 = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "math_money", "level": "Level 1"},
    )
    assert res1.status_code == 200

    # Assign math_money again (Level 1, sub_level A)
    res2 = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "math_money", "level": "Level 1", "sub_level": "A"},
    )
    assert res2.status_code == 200

    # Verify that child profile has exactly ONE active assignment for math_money
    assignments = env["client"].get("/api/children/child_p6_1/assignments").json()
    money_assignments = [a for a in assignments if a["activity_id"] == "math_money" and a["status"] == "ACTIVE"]
    assert len(money_assignments) == 1
    assert money_assignments[0]["sub_level"] == "A"


# ── TEST 15: Assignment status update (ACTIVE -> PAUSED -> ACTIVE) ──────────────

def test_assignment_status_update(assignment_test_env):
    env = assignment_test_env
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["teacher_assigned"]

    asgn = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "motor_trace", "level": "Level 1"},
    ).json()

    # Pause
    pause_res = env["client"].patch(
        f"/api/children/child_p6_1/assignments/{asgn['assignment_id']}",
        json={"status": "PAUSED"},
    )
    assert pause_res.status_code == 200
    assert pause_res.json()["status"] == "PAUSED"

    # Resume to ACTIVE
    resume_res = env["client"].patch(
        f"/api/children/child_p6_1/assignments/{asgn['assignment_id']}",
        json={"status": "ACTIVE"},
    )
    assert resume_res.status_code == 200
    assert resume_res.json()["status"] == "ACTIVE"


# ── TEST 16: Historical assignment preservation ────────────────────────────────

def test_historical_assignment_preservation(assignment_test_env):
    env = assignment_test_env
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["admin"]

    # 1. Create assignment
    asgn = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "lit_phonics", "level": "Level 1"},
    ).json()

    # 2. Update assignment
    env["client"].patch(
        f"/api/children/child_p6_1/assignments/{asgn['assignment_id']}",
        json={"level": "Level 2"},
    )

    # 3. Remove assignment
    del_res = env["client"].delete(f"/api/children/child_p6_1/assignments/{asgn['assignment_id']}")
    assert del_res.status_code == 200

    # 4. Check assignment history audit trail
    hist_res = env["client"].get("/api/children/child_p6_1/assignment-history")
    assert hist_res.status_code == 200
    history = hist_res.json()
    assert len(history) >= 3  # CREATED, UPDATED, REMOVED events
    events = [h["event_type"] for h in history if h.get("activity_id") == "lit_phonics"]
    assert "CREATED" in events
    assert "UPDATED" in events
    assert "REMOVED" in events


# ── TEST 17: Due date format validation ────────────────────────────────────────

def test_assignment_due_date_handling(assignment_test_env):
    env = assignment_test_env
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["admin"]

    # Valid ISO date
    res_valid = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={
            "activity_id": "math_counting",
            "level": "Level 1",
            "due_date": "2026-12-31",
        },
    )
    assert res_valid.status_code == 200, res_valid.text
    assert res_valid.json().get("due_date") == "2026-12-31"

    # Invalid date rejected
    res_invalid = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={
            "activity_id": "math_counting",
            "level": "Level 1",
            "due_date": "not-a-date",
        },
    )
    assert res_invalid.status_code == 422


# ── TEST 18: Session completion links assignment_id ────────────────────────────

def test_session_completion_links_assignment_id(assignment_test_env):
    env = assignment_test_env
    # 1. Admin assigns counting
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["admin"]
    asgn = env["client"].post(
        "/api/children/child_p6_1/assignments",
        json={"activity_id": "math_counting", "level": "Level 1"},
    ).json()

    # 2. Child starts session
    app.dependency_overrides[api_routes.get_current_user] = lambda: env["child1"]
    start_res = env["client"].post(
        "/api/activity-sessions/start",
        json={
            "activity_id": "math_counting",
            "assignment_id": asgn["assignment_id"],
            "level": "Level 1",
            "steps_total": 3,
            "max_score": 100.0,
        },
    )
    assert start_res.status_code == 200, start_res.text
    session_id = start_res.json()["session_id"]

    # 3. Child completes session
    complete_res = env["client"].post(
        f"/api/activity-sessions/{session_id}/complete",
        json={
            "score": 100.0,
            "max_score": 100.0,
            "accuracy": 1.0,
            "steps_completed": 3,
            "items_attempted": 3,
            "items_correct": 3,
            "items_incorrect": 0,
        },
    )
    assert complete_res.status_code == 200, complete_res.text
    attempt = complete_res.json()["attempt"]
    assert attempt["session_id"] == session_id
    assert attempt["assignment_id"] == asgn["assignment_id"]
    assert attempt["child_id"] == "child_p6_1"
    assert attempt["accuracy"] == 1.0


def Boolean_is_non_empty_str(val):
    return isinstance(val, str) and len(val.strip()) > 0
