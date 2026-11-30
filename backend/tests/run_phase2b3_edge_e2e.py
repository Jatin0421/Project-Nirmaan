"""
Phase 2B.3.2 Automated Mathematics Adaptation Edge Browser E2E Orchestrator.

Runs strictly under local Firebase Emulators (`demo-nirmaan-dev`):
  1. Uses an isolated temporary JSON store + Firebase UID map (never touches live data).
  2. Creates synthetic child, teacher, therapist, and parent accounts in Auth Emulator & Firestore Emulator.
  3. Pre-assigns canonical Level 1 Counting & Money Change activities.
  4. Pre-queues adaptive recommendations for Teacher review & approval workflow.
  5. Starts FastAPI (port 8000) and Vite (port 5173) in emulator mode.
  6. Executes `backend/tests/e2e_phase2b3_math_edge.js` via Microsoft Edge + Puppeteer-core.
  7. Shuts down FastAPI and Vite cleanly and reports detailed results.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import firebase_admin
from firebase_admin import auth as fb_auth
from firebase_admin import credentials as fb_credentials
from firebase_admin import firestore as fb_firestore
from google.auth.credentials import AnonymousCredentials


REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
E2E_SCRIPT = REPO_ROOT / "backend" / "tests" / "e2e_phase2b3_math_edge.js"


def _emu_cred():
    from datetime import datetime, timedelta, timezone

    class _Cred(fb_credentials.Base):
        def get_credential(self):
            return AnonymousCredentials()

        def get_access_token(self):
            return fb_credentials.AccessTokenInfo(
                "owner", datetime.now(timezone.utc) + timedelta(hours=1)
            )

    return _Cred()


def _wait_http(url: str, timeout: float = 30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                if resp.status < 500:
                    return
        except Exception:
            pass
        time.sleep(0.4)
    raise RuntimeError(f"Timed out waiting for {url}")


def _upsert_emulator_user(
    uid: str, email: str, password: str, display_name: str, claims: dict, fs_client
):
    try:
        fb_auth.get_user(uid)
        fb_auth.update_user(
            uid, email=email, password=password, display_name=display_name, disabled=False
        )
    except fb_auth.UserNotFoundError:
        fb_auth.create_user(uid=uid, email=email, password=password, display_name=display_name)
    fb_auth.set_custom_user_claims(uid, claims)
    fs_client.collection("users").document(uid).set(
        {
            "uid": uid,
            "email": email,
            "fullName": display_name,
            "role": claims["role"],
            "accountStatus": "approved",
        },
        merge=True,
    )


def main() -> int:
    auth_emu = (os.environ.get("FIREBASE_AUTH_EMULATOR_HOST") or "").strip()
    fs_emu = (os.environ.get("FIRESTORE_EMULATOR_HOST") or "").strip()
    project_id = (
        os.environ.get("FIREBASE_PROJECT_ID")
        or os.environ.get("GCLOUD_PROJECT")
        or "demo-nirmaan-dev"
    ).strip()

    if not auth_emu or not fs_emu or not project_id.startswith("demo-"):
        print("ERROR: Must run inside Firebase Auth + Firestore Emulators with a demo-* project ID.")
        return 2

    if not firebase_admin._apps:
        firebase_admin.initialize_app(credential=_emu_cred(), options={"projectId": project_id})

    fs_client = fb_firestore.client()

    with tempfile.TemporaryDirectory(prefix="nirmaan_p2b3_e2e_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        store_path = tmp_path / "e2e_p2b3_store.json"
        uid_map_path = tmp_path / "e2e_p2b3_uid_map.json"
        cfg_path = tmp_path / "e2e_p2b3_cfg.json"

        accounts = {
            "teacher": {
                "uid": "emu_uid_p4_teacher",
                "user_id": "tchr_p4_e2e",
                "full_name": "P4 E2E Teacher",
                "email": "p4teacher.e2e@centre-test.org",
                "password": "E2eP4Password!101",
                "role": "teacher",
            },
            "therapist": {
                "uid": "emu_uid_p4_therapist",
                "user_id": "thp_p4_e2e",
                "full_name": "P4 E2E Therapist",
                "email": "p4therapist.e2e@centre-test.org",
                "password": "E2eP4Password!102",
                "role": "therapist",
            },
            "parent": {
                "uid": "emu_uid_p4_parent",
                "user_id": "par_p4_e2e",
                "full_name": "P4 E2E Parent",
                "email": "p4parent.e2e@example.org",
                "password": "E2eP4Password!103",
                "role": "parent",
            },
            "child1": {
                "uid": "emu_uid_p4_child1",
                "user_id": "child_p4_e2e_1",
                "full_name": "P4 Learner One",
                "email": "child_p4_e2e_1@learners.nirmaan-dev.org",
                "password": "E2eP4ChildPass!104",
                "role": "child",
            },
            "childOther": {
                "uid": "emu_uid_p4_child2",
                "user_id": "child_p4_e2e_other",
                "full_name": "P4 Learner Other",
                "email": "child_p4_e2e_other@learners.nirmaan-dev.org",
                "password": "E2eP4ChildPass!105",
                "role": "child",
            },
        }

        # Child 1 initial assignments: Canonical Level 1 Counting & Money Change
        child1_assignments = [
            {
                "assignment_id": "assign_p2b3_cnt",
                "activity_id": "math_counting",
                "level": "Level 1",
                "sub_level": None,
                "assigned_by": "tchr_p4_e2e",
                "status": "ACTIVE",
                "assigned_at": time.time(),
            },
            {
                "assignment_id": "assign_p2b3_money",
                "activity_id": "math_money",
                "level": "Level 1",
                "sub_level": None,
                "assigned_by": "tchr_p4_e2e",
                "status": "ACTIVE",
                "assigned_at": time.time(),
            },
        ]

        # Child Other initial assignment: Unsupported Level 3
        child_other_assignments = [
            {
                "assignment_id": "assign_p2b3_unsupp",
                "activity_id": "math_counting",
                "level": "Level 3",
                "sub_level": None,
                "assigned_by": "tchr_p4_e2e",
                "status": "ACTIVE",
                "assigned_at": time.time(),
            },
        ]

        child1 = {
            "child_id": "child_p4_e2e_1",
            "name": "P4 Learner One",
            "age": 8,
            "dob": "2018-03-11",
            "support_context": ["Autism Spectrum Disorder"],
            "strengths": ["Visual memory"],
            "difficulties": ["Distractor confusion"],
            "teacher_id": "tchr_p4_e2e",
            "therapist_id": "thp_p4_e2e",
            "parent_id": "par_p4_e2e",
            "goals": [],
            "active_assignments": child1_assignments,
            "assignment_history": [],
            "is_active": True,
            "auth_provisioning_state": "ACTIVE",
            "firebase_uid": accounts["child1"]["uid"],
            "learner_login_email": accounts["child1"]["email"],
        }

        child_other = {
            "child_id": "child_p4_e2e_other",
            "name": "P4 Learner Other",
            "age": 9,
            "dob": "2017-05-20",
            "support_context": ["Dyscalculia"],
            "strengths": ["Verbal recall"],
            "difficulties": ["Arithmetic reasoning"],
            "teacher_id": "tchr_p4_e2e",
            "therapist_id": "thp_p4_e2e",
            "parent_id": "par_p4_e2e",
            "goals": [],
            "active_assignments": child_other_assignments,
            "assignment_history": [],
            "is_active": True,
            "auth_provisioning_state": "ACTIVE",
            "firebase_uid": accounts["childOther"]["uid"],
            "learner_login_email": accounts["childOther"]["email"],
        }

        registered_users = {
            u["user_id"]: {
                "user_id": u["user_id"],
                "full_name": u["full_name"],
                "email": u["email"],
                "role": u["role"],
                "created_at": time.time(),
            }
            for u in accounts.values()
        }

        uid_map = {u["uid"]: u["user_id"] for u in accounts.values()}
        uid_map_path.write_text(json.dumps(uid_map, indent=2), encoding="utf-8")

        # Prepopulate adaptive recommendations for teacher approval workflow
        recommendations = [
            {
                "recommendation_id": "rec_e2e_cnt_l1a",
                "child_id": "child_p4_e2e_1",
                "activity_id": "math_counting",
                "skill": "Counting & Cardinality",
                "current_level": "Level 1",
                "current_sub_level": None,
                "recommended_action": "BRANCH_SUBLEVEL_EASIER",
                "target_level": "Level 1",
                "target_sub_level": "A",
                "reason": "Targeted practice on single item counting with reduced distractors.",
                "metrics_summary": {"window_size": 1, "average_accuracy": 0.5},
                "status": "PENDING_REVIEW",
                "reviewed_by": None,
                "created_at": time.time(),
                "reviewed_at": None,
            },
            {
                "recommendation_id": "rec_e2e_cnt_l2",
                "child_id": "child_p4_e2e_1",
                "activity_id": "math_counting",
                "skill": "Counting & Cardinality",
                "current_level": "Level 1",
                "current_sub_level": None,
                "recommended_action": "ADVANCE_LEVEL",
                "target_level": "Level 2",
                "target_sub_level": None,
                "reason": "Mastery of foundational counting. Advance to 6-10 item sets.",
                "metrics_summary": {"window_size": 2, "average_accuracy": 1.0},
                "status": "PENDING_REVIEW",
                "reviewed_by": None,
                "created_at": time.time(),
                "reviewed_at": None,
            },
            {
                "recommendation_id": "rec_e2e_money_l1a",
                "child_id": "child_p4_e2e_1",
                "activity_id": "math_money",
                "skill": "Money & Change Calculation",
                "current_level": "Level 1",
                "current_sub_level": None,
                "recommended_action": "BRANCH_SUBLEVEL_EASIER",
                "target_level": "Level 1",
                "target_sub_level": "A",
                "reason": "Targeted practice on single small currency exchange.",
                "metrics_summary": {"window_size": 1, "average_accuracy": 0.5},
                "status": "PENDING_REVIEW",
                "reviewed_by": None,
                "created_at": time.time(),
                "reviewed_at": None,
            },
            {
                "recommendation_id": "rec_e2e_money_l2",
                "child_id": "child_p4_e2e_1",
                "activity_id": "math_money",
                "skill": "Money & Change Calculation",
                "current_level": "Level 1",
                "current_sub_level": None,
                "recommended_action": "ADVANCE_LEVEL",
                "target_level": "Level 2",
                "target_sub_level": None,
                "reason": "Mastery of simple store transactions. Advance to higher value calculations.",
                "metrics_summary": {"window_size": 2, "average_accuracy": 1.0},
                "status": "PENDING_REVIEW",
                "reviewed_by": None,
                "created_at": time.time(),
                "reviewed_at": None,
            },
            {
                "recommendation_id": "rec_e2e_cnt_l1_reset",
                "child_id": "child_p4_e2e_1",
                "activity_id": "math_counting",
                "skill": "Counting & Cardinality",
                "current_level": "Level 2",
                "target_level": "Level 1",
                "target_sub_level": None,
                "recommended_action": "MAINTAIN_LEVEL",
                "reason": "Reset to Level 1 for offline fallback test.",
                "metrics_summary": {"window_size": 1, "average_accuracy": 1.0},
                "status": "PENDING_REVIEW",
                "reviewed_by": None,
                "created_at": time.time(),
                "reviewed_at": None,
            },
            {
                "recommendation_id": "rec_e2e_cnt_l1a_reset",
                "child_id": "child_p4_e2e_1",
                "activity_id": "math_counting",
                "skill": "Counting & Cardinality",
                "current_level": "Level 1",
                "target_level": "Level 1",
                "target_sub_level": "A",
                "recommended_action": "BRANCH_SUBLEVEL_EASIER",
                "reason": "Reset to Sub-level A for offline blocking test.",
                "metrics_summary": {"window_size": 1, "average_accuracy": 0.5},
                "status": "PENDING_REVIEW",
                "reviewed_by": None,
                "created_at": time.time(),
                "reviewed_at": None,
            },
            {
                "recommendation_id": "rec_e2e_cnt_l2_reset",
                "child_id": "child_p4_e2e_1",
                "activity_id": "math_counting",
                "skill": "Counting & Cardinality",
                "current_level": "Level 1",
                "target_level": "Level 2",
                "target_sub_level": None,
                "recommended_action": "ADVANCE_LEVEL",
                "reason": "Reset to Level 2 for offline blocking test.",
                "metrics_summary": {"window_size": 1, "average_accuracy": 1.0},
                "status": "PENDING_REVIEW",
                "reviewed_by": None,
                "created_at": time.time(),
                "reviewed_at": None,
            },
        ]

        store_data = {
            "attempts": [],
            "recommendations": recommendations,
            "assessments": [],
            "baseline_assessments": [],
            "activity_sessions": {},
            "children": {
                child1["child_id"]: child1,
                child_other["child_id"]: child_other,
            },
            "registered_users": registered_users,
            "audit_logs": [],
            "provisioning_ops": {},
        }
        store_path.write_text(json.dumps(store_data, indent=2), encoding="utf-8")

        for acc in accounts.values():
            _upsert_emulator_user(
                uid=acc["uid"],
                email=acc["email"],
                password=acc["password"],
                display_name=acc["full_name"],
                claims={"role": acc["role"], "nirmaanUserId": acc["user_id"]},
                fs_client=fs_client,
            )

        cfg_payload = {
            "child1": {
                "child_id": child1["child_id"],
                "email": accounts["child1"]["email"],
                "password": accounts["child1"]["password"],
                "name": child1["name"],
            },
            "childOther": {
                "child_id": child_other["child_id"],
                "email": accounts["childOther"]["email"],
                "password": accounts["childOther"]["password"],
            },
            "teacher": {
                "user_id": accounts["teacher"]["user_id"],
                "email": accounts["teacher"]["email"],
                "password": accounts["teacher"]["password"],
            },
        }
        cfg_path.write_text(json.dumps(cfg_payload), encoding="utf-8")

        backend_env = {
            **os.environ,
            "PYTHONPATH": str(BACKEND_DIR),
            "FIREBASE_PROJECT_ID": project_id,
            "GCLOUD_PROJECT": project_id,
            "NIRMAAN_ALLOW_REAL_PROVISIONING": "false",
            "NIRMAAN_EMAIL_MODE": "mock",
            "NIRMAAN_CHILD_EMAIL_DOMAIN": "learners.nirmaan-dev.org",
            "NIRMAAN_STORE_PATH": str(store_path),
            "NIRMAAN_UID_MAP_PATH": str(uid_map_path),
            "ALLOWED_ORIGINS": "http://127.0.0.1:5173,http://localhost:5173",
        }

        frontend_env = {
            **os.environ,
            "VITE_USE_FIREBASE_EMULATOR": "true",
            "VITE_FIREBASE_PROJECT_ID": project_id,
            "VITE_FIREBASE_AUTH_EMULATOR_URL": f"http://{auth_emu}",
            "VITE_FIRESTORE_EMULATOR_HOST": fs_emu.split(":")[0],
            "VITE_FIRESTORE_EMULATOR_PORT": fs_emu.split(":")[1] if ":" in fs_emu else "8080",
        }

        backend_proc = None
        frontend_proc = None
        try:
            print("[Backend] Starting FastAPI server on port 8000...")
            backend_proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
                cwd=str(BACKEND_DIR),
                env=backend_env,
            )
            _wait_http("http://127.0.0.1:8000/health", timeout=25.0)
            print("[Backend] Health endpoint responded OK.")

            print("[Frontend] Starting Vite server on port 5173...")
            npx_bin = shutil.which("npx.cmd") or shutil.which("npx") or "npx.cmd"
            frontend_proc = subprocess.Popen(
                [npx_bin, "vite", "--host", "127.0.0.1", "--port", "5173", "--strictPort"],
                cwd=str(FRONTEND_DIR),
                env=frontend_env,
            )
            _wait_http("http://127.0.0.1:5173/", timeout=25.0)
            print("[Frontend] Vite dev server responded OK.")

            e2e_env = {
                **os.environ,
                "E2E_CONFIG_JSON": str(cfg_path),
                "E2E_APP_URL": "http://127.0.0.1:5173/",
                "FIREBASE_PROJECT_ID": project_id,
                "FIREBASE_AUTH_EMULATOR_HOST": auth_emu,
            }
            node_bin = shutil.which("node") or "node"
            print(f"[E2E] Running Edge E2E test script: {E2E_SCRIPT}...")
            res = subprocess.run([node_bin, str(E2E_SCRIPT)], env=e2e_env, cwd=str(REPO_ROOT))

            print("\n[Audit] Inspecting post-test synthetic database...")
            post_data = json.loads(store_path.read_text(encoding="utf-8"))
            attempts = post_data.get("attempts", [])
            sessions = post_data.get("activity_sessions", {})
            print(f"Total sessions created: {len(sessions)}")
            print(f"Total attempts recorded: {len(attempts)}")
            for idx, att in enumerate(attempts):
                sess = sessions.get(att.get("session_id"), {})
                print(
                    f"  Attempt {idx+1}: {att.get('activity_id')} | Level: {att.get('level')} | Sub: {att.get('sub_level')} "
                    f"| Session Score: {sess.get('score')}/{sess.get('max_score')} | Accuracy: {att.get('accuracy')} "
                    f"| Error patterns: {att.get('error_patterns')} | Linked session: {att.get('session_id')}"
                )

            return res.returncode
        finally:
            print("\n[Teardown] Shutting down frontend and backend processes...")
            for proc in (frontend_proc, backend_proc):
                if proc and proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
            print("[Teardown] Clean shutdown completed.")


if __name__ == "__main__":
    raise SystemExit(main())

