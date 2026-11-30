"""
Phase 2B.5 Automated Memory Cards Adaptation Edge Browser E2E Orchestrator.

Runs strictly under local Firebase Emulators (`demo-nirmaan-dev`):
  1. Uses an isolated temporary JSON store + Firebase UID map (never touches live data).
  2. Creates synthetic child, teacher, therapist, and parent accounts in Auth Emulator & Firestore Emulator.
  3. Pre-assigns canonical Level 1 Memory Cards (`mem_cards`) to child1.
  4. Pre-assigns unsupported Level 2 Memory Cards (`mem_cards`) to childOther.
  5. Starts FastAPI (port 8000) and Vite (port 5173) in emulator mode.
  6. Executes `backend/tests/e2e_phase2b5_memory_edge.js` via Microsoft Edge + Puppeteer-core.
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
E2E_SCRIPT = REPO_ROOT / "backend" / "tests" / "e2e_phase2b5_memory_edge.js"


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

    with tempfile.TemporaryDirectory(prefix="nirmaan_p2b5_e2e_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        store_path = tmp_path / "e2e_p2b5_store.json"
        uid_map_path = tmp_path / "e2e_p2b5_uid_map.json"
        cfg_path = tmp_path / "e2e_p2b5_cfg.json"

        accounts = {
            "teacher": {
                "uid": "emu_uid_p5_teacher",
                "user_id": "tchr_p5_e2e",
                "full_name": "P5 E2E Teacher",
                "email": "p5teacher.e2e@centre-test.org",
                "password": "E2eP5Password!101",
                "role": "teacher",
            },
            "child1": {
                "uid": "emu_uid_p5_child1",
                "user_id": "child_p5_e2e_1",
                "full_name": "P5 Learner One",
                "email": "child_p5_e2e_1@learners.nirmaan-dev.org",
                "password": "E2eP5ChildPass!104",
                "role": "child",
            },
            "childOther": {
                "uid": "emu_uid_p5_child2",
                "user_id": "child_p5_e2e_other",
                "full_name": "P5 Learner Other",
                "email": "child_p5_e2e_other@learners.nirmaan-dev.org",
                "password": "E2eP5ChildPass!105",
                "role": "child",
            },
        }

        # Child 1 initial assignment: Canonical Level 1 Memory Cards
        child1_assignments = [
            {
                "assignment_id": "assign_p2b5_mem_l1",
                "activity_id": "mem_cards",
                "level": "Level 1",
                "sub_level": None,
                "assigned_by": "tchr_p5_e2e",
                "status": "ACTIVE",
                "assigned_at": time.time(),
            },
        ]

        # Child Other initial assignment: Unsupported Level 2 Memory Cards
        child_other_assignments = [
            {
                "assignment_id": "assign_p2b5_mem_unsupp",
                "activity_id": "mem_cards",
                "level": "Level 2",
                "sub_level": None,
                "assigned_by": "tchr_p5_e2e",
                "status": "ACTIVE",
                "assigned_at": time.time(),
            },
        ]

        child1 = {
            "child_id": "child_p5_e2e_1",
            "name": "P5 Learner One",
            "age": 8,
            "dob": "2018-03-11",
            "support_context": ["Autism Spectrum Disorder"],
            "strengths": ["Visual memory"],
            "difficulties": ["Distractor confusion"],
            "teacher_id": "tchr_p5_e2e",
            "therapist_id": None,
            "parent_id": None,
            "goals": [],
            "active_assignments": child1_assignments,
            "assignment_history": [],
            "is_active": True,
            "auth_provisioning_state": "ACTIVE",
            "firebase_uid": accounts["child1"]["uid"],
            "learner_login_email": accounts["child1"]["email"],
        }

        child_other = {
            "child_id": "child_p5_e2e_other",
            "name": "P5 Learner Other",
            "age": 9,
            "dob": "2017-05-20",
            "support_context": ["ADHD"],
            "strengths": ["Quick observation"],
            "difficulties": ["Sustained focus"],
            "teacher_id": "tchr_p5_e2e",
            "therapist_id": None,
            "parent_id": None,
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

        store_data = {
            "attempts": [],
            "recommendations": [],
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
                "name": child_other["name"],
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
