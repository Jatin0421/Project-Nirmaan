"""
NIRMAAN Phase 2.2: Consolidated End-to-End Integration Verification Suite
========================================================================

Executes one integrated, synthetic learner-to-report end-to-end workflow:
1. Learner Profile & Multi-Role Identity Resolution
2. Multi-Role Authorization & Learner Isolation (403 Forbidden checks)
3. Activity Assignment & Representative Educational Game Tracking (Start, Progress, Complete)
4. Authoritative Reporting Reactivity (Parent, Teacher, Therapist, Admin)
5. EventBus / Real-Time SSE Synchronization
6. Process Restart & Durable Persistence Reconnection

Strict Safety Guarantees:
- Strictly operates in-memory / tmp_path (never modifies live data files).
- Zero production Firebase or external network calls.
- Preserves all existing architectural abstractions and role-based permissions.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import pytest
from fastapi.testclient import TestClient

from app.main import app
import app.api.routes as routes_mod
import app.services.database as db_mod
from app.models.schemas import (
    ActivityCategory,
    ActivitySessionCompleteRequest,
    ActivitySessionProgressRequest,
    ActivitySessionStartRequest,
    ActivitySessionStatus,
    ChildProfile,
    ChildProvisioningState,
    DisabilityCategory,
    User,
    UserRole,
)
from app.services.database import Database
from app.services.db_factory import dispose_repository_resources, get_repository
from app.services.event_bus import event_bus, resolve_learner_event_recipients
from app.services.reporting import build_admin_overview_report, build_child_report


# ---------------------------------------------------------------------------
# Synthetic Personas & Isolated Fixture
# ---------------------------------------------------------------------------

def setup_consolidated_test_env(tmp_path, monkeypatch):
    """
    Sets up an isolated database with synthetic identities representing:
    - 1 Admin
    - 1 Assigned Teacher, 1 Unassigned Teacher
    - 1 Assigned Therapist, 1 Unassigned Therapist
    - 1 Linked Parent, 1 Unlinked Parent
    - 2 Synthetic Learners (Child 1 assigned to staff/parent; Child 2 unlinked/unassigned)
    """
    store_file = tmp_path / "consolidated_store.json"
    uid_file = tmp_path / "consolidated_uid.json"

    monkeypatch.setenv("NIRMAAN_DB_BACKEND", "json")
    monkeypatch.setenv("NIRMAAN_STORE_PATH", str(store_file))
    monkeypatch.setenv("NIRMAAN_UID_MAP_PATH", str(uid_file))

    iso_db = Database(store_path=str(store_file), uid_map_path=str(uid_file))

    # Synthetic Staff & Parents
    users = {
        "admin": User(
            user_id="syn_adm_01",
            full_name="Synthetic Administrator",
            email="admin@nirmaan.test",
            role=UserRole.ADMIN,
        ),
        "teacher_assigned": User(
            user_id="syn_tch_01",
            full_name="Assigned Teacher",
            email="teacher1@nirmaan.test",
            role=UserRole.TEACHER,
        ),
        "teacher_unassigned": User(
            user_id="syn_tch_02",
            full_name="Unassigned Teacher",
            email="teacher2@nirmaan.test",
            role=UserRole.TEACHER,
        ),
        "therapist_assigned": User(
            user_id="syn_thp_01",
            full_name="Assigned Therapist",
            email="therapist1@nirmaan.test",
            role=UserRole.THERAPIST,
        ),
        "therapist_unassigned": User(
            user_id="syn_thp_02",
            full_name="Unassigned Therapist",
            email="therapist2@nirmaan.test",
            role=UserRole.THERAPIST,
        ),
        "parent_linked": User(
            user_id="syn_par_01",
            full_name="Linked Parent",
            email="parent1@nirmaan.test",
            role=UserRole.PARENT,
        ),
        "parent_unlinked": User(
            user_id="syn_par_02",
            full_name="Unlinked Parent",
            email="parent2@nirmaan.test",
            role=UserRole.PARENT,
        ),
        "child_user_01": User(
            user_id="syn_ch_01",
            full_name="Aarav Test",
            email="aarav.test@nirmaan.local",
            role=UserRole.CHILD,
        ),
        "child_user_02": User(
            user_id="syn_ch_02",
            full_name="Diya Test",
            email="diya.test@nirmaan.local",
            role=UserRole.CHILD,
        ),
    }
    for u in users.values():
        iso_db.users[u.user_id] = u

    # Firebase UID mappings
    iso_db.firebase_uid_map["fb_admin_01"] = "syn_adm_01"
    iso_db.firebase_uid_map["fb_tch_01"] = "syn_tch_01"
    iso_db.firebase_uid_map["fb_tch_02"] = "syn_tch_02"
    iso_db.firebase_uid_map["fb_thp_01"] = "syn_thp_01"
    iso_db.firebase_uid_map["fb_thp_02"] = "syn_thp_02"
    iso_db.firebase_uid_map["fb_par_01"] = "syn_par_01"
    iso_db.firebase_uid_map["fb_par_02"] = "syn_par_02"
    iso_db.firebase_uid_map["fb_ch_01"] = "syn_ch_01"
    iso_db.firebase_uid_map["fb_ch_02"] = "syn_ch_02"
    iso_db.save_uid_map()

    # Synthetic Learners
    c1 = ChildProfile(
        child_id="syn_ch_01",
        name="Aarav Test",
        age=8,
        dob="2018-05-12",
        support_context=[DisabilityCategory.DYSLEXIA],
        parent_id="syn_par_01",
        teacher_id="syn_tch_01",
        therapist_id="syn_thp_01",
        is_active=True,
        auth_provisioning_state=ChildProvisioningState.ACTIVE,
        auth_suspended=False,
        active_assignments=[
            {
                "assignment_id": "asgn_test_phonics_01",
                "activity_id": "lit_phonics",
                "level": "Level 1",
                "sub_level": "A",
                "status": "ACTIVE",
                "assigned_by": "syn_tch_01",
            }
        ],
    )
    c2 = ChildProfile(
        child_id="syn_ch_02",
        name="Diya Test",
        age=7,
        dob="2019-08-20",
        support_context=[DisabilityCategory.AUTISM],
        parent_id="syn_par_02",
        teacher_id="syn_tch_02",
        therapist_id="syn_thp_02",
        is_active=True,
        auth_provisioning_state=ChildProvisioningState.ACTIVE,
        auth_suspended=False,
        active_assignments=[],
    )
    iso_db.child_profiles["syn_ch_01"] = c1
    iso_db.child_profiles["syn_ch_02"] = c2
    iso_db._save_to_disk()

    # Patch active repo to use isolated db instance
    monkeypatch.setattr(db_mod, "db", iso_db)
    monkeypatch.setattr(routes_mod, "db", iso_db)
    dispose_repository_resources()

    state = {"current_user": users["admin"]}

    def _override_get_current_user():
        return state["current_user"]

    app.dependency_overrides[routes_mod.get_current_user] = _override_get_current_user
    client = TestClient(app)

    yield {
        "client": client,
        "db": iso_db,
        "users": users,
        "state": state,
        "c1": c1,
        "c2": c2,
        "store_file": store_file,
        "uid_file": uid_file,
    }

    app.dependency_overrides.clear()
    dispose_repository_resources()
    event_bus.clear()


@pytest.fixture
def consolidated_test_env(tmp_path, monkeypatch):
    yield from setup_consolidated_test_env(tmp_path, monkeypatch)


# ---------------------------------------------------------------------------
# Consolidated End-to-End Workflow Test
# ---------------------------------------------------------------------------

def test_consolidated_learner_to_report_end_to_end_workflow(consolidated_test_env):
    """
    Executes the comprehensive, 5-phase consolidated integration workflow:
    A. Learner Identity, Relationships & Authorization Isolation (403 checks)
    B. Activity Retrieval & Representative Game Lifecycle (Start, Progress, Complete)
    C. Authoritative Longitudinal Reporting Reactivity (Parent, Teacher, Therapist, Admin)
    D. Real-time EventBus SSE Notification & Recipient Privacy Isolation
    E. Engine Disconnection, Reconnection & Durable Persistence
    """
    env = consolidated_test_env
    client = env["client"]
    users = env["users"]
    state = env["state"]

    # ──────────────────────────────────────────────────────────────────
    # Phase A: Learner Profile & Multi-Role Authorization Isolation
    # ──────────────────────────────────────────────────────────────────

    # 1. Admin accesses learner profile
    state["current_user"] = users["admin"]
    res_adm = client.get("/api/children/syn_ch_01")
    assert res_adm.status_code == 200
    assert res_adm.json()["child_id"] == "syn_ch_01"
    assert res_adm.json()["teacher_id"] == "syn_tch_01"
    assert res_adm.json()["therapist_id"] == "syn_thp_01"
    assert res_adm.json()["parent_id"] == "syn_par_01"

    # 2. Assigned Teacher accesses learner -> 200
    state["current_user"] = users["teacher_assigned"]
    res_tch = client.get("/api/children/syn_ch_01")
    assert res_tch.status_code == 200

    # 3. Unassigned Teacher accesses learner -> 403 Forbidden
    state["current_user"] = users["teacher_unassigned"]
    res_tch_unauth = client.get("/api/children/syn_ch_01")
    assert res_tch_unauth.status_code == 403

    # 4. Assigned Therapist accesses learner -> 200
    state["current_user"] = users["therapist_assigned"]
    res_thp = client.get("/api/children/syn_ch_01")
    assert res_thp.status_code == 200

    # 5. Unassigned Therapist accesses learner -> 403 Forbidden
    state["current_user"] = users["therapist_unassigned"]
    res_thp_unauth = client.get("/api/children/syn_ch_01")
    assert res_thp_unauth.status_code == 403

    # 6. Linked Parent accesses learner -> 200
    state["current_user"] = users["parent_linked"]
    res_par = client.get("/api/children/syn_ch_01")
    assert res_par.status_code == 200

    # 7. Unlinked Parent accesses learner -> 403 Forbidden
    state["current_user"] = users["parent_unlinked"]
    res_par_unauth = client.get("/api/children/syn_ch_01")
    assert res_par_unauth.status_code == 403

    # 8. Child accesses own profile -> 200; Child accesses other profile -> 403 Forbidden
    state["current_user"] = users["child_user_01"]
    res_ch_own = client.get("/api/children/syn_ch_01")
    assert res_ch_own.status_code == 200
    res_ch_other = client.get("/api/children/syn_ch_02")
    assert res_ch_other.status_code == 403

    # ──────────────────────────────────────────────────────────────────
    # Phase B: Activity Tracking Lifecycle with Representative Game
    # ──────────────────────────────────────────────────────────────────

    # 1. Child retrieves pre-assigned activity: lit_phonics, Level 1, Sub-level A
    res_asgns = client.get("/api/children/syn_ch_01/assignments")
    assert res_asgns.status_code == 200
    assignments = res_asgns.json()
    assert len(assignments) == 1
    assert assignments[0]["activity_id"] == "lit_phonics"
    assert assignments[0]["level"] == "Level 1"
    assert assignments[0]["sub_level"] == "A"
    assignment_id = assignments[0]["assignment_id"]

    # 2. Subscribe EventBus subscribers to monitor real-time SSE dispatch
    sub_tch = event_bus.subscribe("syn_tch_01", UserRole.TEACHER)
    sub_par = event_bus.subscribe("syn_par_01", UserRole.PARENT)
    sub_unassigned = event_bus.subscribe("syn_tch_02", UserRole.TEACHER)

    # 3. Child starts activity session
    start_payload = {
        "activity_id": "lit_phonics",
        "assignment_id": assignment_id,
        "level": "Level 1",
        "sub_level": "A",
        "idempotency_key": "idemp_test_phonics_01",
        "steps_total": 4,
        "max_score": 40.0,
    }
    res_start = client.post("/api/activity-sessions/start", json=start_payload)
    assert res_start.status_code in (200, 201)
    session_id = res_start.json()["session_id"]
    assert session_id.startswith("sess_")
    assert res_start.json()["status"] == ActivitySessionStatus.IN_PROGRESS.value

    # 4. Progress checkpointing telemetry
    prog_payload = {
        "steps_completed": 2,
        "items_attempted": 2,
        "items_correct": 2,
        "score": 20.0,
        "active_duration_increment": 8.0,
        "event_id": "evt_prog_01",
    }
    res_prog = client.patch(f"/api/activity-sessions/{session_id}/progress", json=prog_payload)
    assert res_prog.status_code == 200
    assert res_prog.json()["steps_completed"] == 2
    assert res_prog.json()["score"] == 20.0

    # 5. Atomic Session Completion & Attempt Generation
    comp_payload = {
        "score": 40.0,
        "max_score": 40.0,
        "attempts_count": 4,
        "items_attempted": 4,
        "items_correct": 4,
        "items_incorrect": 0,
        "accuracy": 1.0,
        "completion_percentage": 100.0,
        "steps_completed": 4,
        "steps_total": 4,
    }
    res_comp = client.post(f"/api/activity-sessions/{session_id}/complete", json=comp_payload)
    assert res_comp.status_code == 200
    comp_data = res_comp.json()
    assert comp_data["session"]["status"] == ActivitySessionStatus.COMPLETED.value
    assert comp_data["attempt"]["accuracy"] == 1.0
    assert comp_data["attempt"]["activity_id"] == "lit_phonics"
    assert comp_data["attempt"]["session_id"] == session_id

    # ──────────────────────────────────────────────────────────────────
    # Phase C: Real-Time Synchronization (EventBus / SSE)
    # ──────────────────────────────────────────────────────────────────

    # Verify authorized teacher received progress event
    assert not sub_tch.queue.empty()
    event_tch = sub_tch.queue.get_nowait()
    assert event_tch.event == "learner_progress_updated"
    payload_tch = json.loads(event_tch.data)
    assert payload_tch["child_id"] == "syn_ch_01"
    assert payload_tch["activity_id"] == "lit_phonics"
    assert payload_tch["session_id"] == session_id
    assert payload_tch["status"] == ActivitySessionStatus.COMPLETED.value
    # Assert strict PII exclusion
    assert "full_name" not in payload_tch
    assert "notes" not in payload_tch

    # Verify linked parent received progress event
    assert not sub_par.queue.empty()
    event_par = sub_par.queue.get_nowait()
    assert event_par.event == "learner_progress_updated"

    # Verify unassigned teacher received zero events (strict recipient isolation)
    assert sub_unassigned.queue.empty()

    # Unsubscribe test subscribers
    event_bus.unsubscribe(sub_tch)
    event_bus.unsubscribe(sub_par)
    event_bus.unsubscribe(sub_unassigned)

    # ──────────────────────────────────────────────────────────────────
    # Phase D: Longitudinal Reporting Reactivity & Data Derivation
    # ──────────────────────────────────────────────────────────────────

    # 1. Parent Child Report
    state["current_user"] = users["parent_linked"]
    res_par_rpt = client.get("/api/reports/child/syn_ch_01")
    assert res_par_rpt.status_code == 200
    par_rpt = res_par_rpt.json()
    assert par_rpt["child_info"]["child_id"] == "syn_ch_01"
    phonics_items = [b for b in par_rpt["activity_breakdown"] if b["activity_id"] == "lit_phonics"]
    assert len(phonics_items) >= 1
    assert phonics_items[0]["total_attempts"] == 1
    assert phonics_items[0]["average_accuracy"] == 1.0

    # 2. Teacher Child Report (clinical metrics & recent attempts)
    state["current_user"] = users["teacher_assigned"]
    res_tch_rpt = client.get("/api/reports/child/syn_ch_01")
    assert res_tch_rpt.status_code == 200
    tch_rpt = res_tch_rpt.json()
    assert len(tch_rpt["recent_attempts"]) == 1
    assert tch_rpt["recent_attempts"][0]["session_id"] == session_id
    assert tch_rpt["recent_attempts"][0]["accuracy"] == 1.0

    # 3. Therapist Child Report
    state["current_user"] = users["therapist_assigned"]
    res_thp_rpt = client.get("/api/reports/child/syn_ch_01")
    assert res_thp_rpt.status_code == 200
    thp_rpt = res_thp_rpt.json()
    assert thp_rpt["child_info"]["child_id"] == "syn_ch_01"

    # 4. Admin Overview Report (aggregate statistics derived from real data)
    state["current_user"] = users["admin"]
    res_adm_rpt = client.get("/api/reports/admin/overview")
    assert res_adm_rpt.status_code == 200
    adm_rpt = res_adm_rpt.json()
    assert adm_rpt["summary"]["total_learners"] == 2
    assert adm_rpt["summary"]["total_sessions"] == 1
    assert adm_rpt["summary"]["total_attempts"] == 1

    # ──────────────────────────────────────────────────────────────────
    # Phase E: Process Restart & Durable Persistence Reconnection
    # ──────────────────────────────────────────────────────────────────

    # Dispose repository resources to simulate process restart
    dispose_repository_resources()

    # Instantiate fresh database repository from persisted disk files
    reloaded_db = Database(
        store_path=str(env["store_file"]),
        uid_map_path=str(env["uid_file"]),
    )
    assert reloaded_db.get_activity_session(session_id) is not None
    reloaded_session = reloaded_db.get_activity_session(session_id)
    assert reloaded_session.status == ActivitySessionStatus.COMPLETED
    assert reloaded_session.attempt_id is not None

    attempts = reloaded_db.get_child_attempts("syn_ch_01")
    assert len(attempts) == 1
    assert attempts[0].session_id == session_id
    assert attempts[0].accuracy == 1.0
    print("\n[SUCCESS] Consolidated Learner-to-Report E2E Workflow Fully Verified!")


if __name__ == "__main__":
    import tempfile
    import shutil

    tmp_dir = Path(tempfile.mkdtemp(prefix="nirmaan_consolidated_test_"))
    try:
        class MonkeyPatchHelper:
            def __init__(self):
                self._undo = []

            def setenv(self, k, v):
                old = os.environ.get(k)
                os.environ[k] = v
                self._undo.append(lambda: os.environ.pop(k, None) if old is None else os.environ.__setitem__(k, old))

            def setattr(self, target, name, value):
                old = getattr(target, name)
                setattr(target, name, value)
                self._undo.append(lambda: setattr(target, name, old))

            def undo(self):
                for fn in reversed(self._undo):
                    fn()

        mp = MonkeyPatchHelper()
        try:
            gen = setup_consolidated_test_env(tmp_dir, mp)
            env_data = next(gen)
            test_consolidated_learner_to_report_end_to_end_workflow(env_data)
            try:
                next(gen)
            except StopIteration:
                pass
        finally:
            mp.undo()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

