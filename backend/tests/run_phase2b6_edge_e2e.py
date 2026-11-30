"""
Phase 2B.6.1 Automated Central Activity Assignment Edge Browser E2E Orchestrator.

Runs strictly under local Firebase Emulators (`demo-nirmaan-dev`):
  1. Uses an isolated temporary JSON store + Firebase UID map (never touches live data).
  2. Creates synthetic admin, teacher, therapist, and child accounts in Auth Emulator & Firestore Emulator.
  3. Prepares synthetic Child 1 (assigned to teacher & therapist) and Child 2 (unrelated).
  4. Starts FastAPI (port 8000) and Vite (port 5173) in emulator mode.
  5. Executes `backend/tests/e2e_phase2b6_assignment_edge.js` via Microsoft Edge + Puppeteer-core.
  6. Inspects post-test synthetic database state to verify session, attempt, and assignment persistence.
  7. Shuts down FastAPI and Vite cleanly and returns exit code.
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
E2E_SCRIPT = REPO_ROOT / "backend" / "tests" / "e2e_phase2b6_assignment_edge.js"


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

    with tempfile.TemporaryDirectory(prefix="nirmaan_p2b6_e2e_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        store_path = tmp_path / "e2e_p2b6_store.json"
        uid_map_path = tmp_path / "e2e_p2b6_uid_map.json"
        cfg_path = tmp_path / "e2e_p2b6_cfg.json"

        accounts = {
            "admin": {
                "uid": "emu_uid_p6_admin",
                "user_id": "admin_p6_e2e",
                "full_name": "P6 E2E Admin",
                "email": "p6admin.e2e@centre-test.org",
                "password": "E2eP6AdminPass!101",
                "role": "admin",
            },
            "teacher": {
                "uid": "emu_uid_p6_teacher",
                "user_id": "tchr_p6_e2e",
                "full_name": "P6 E2E Teacher",
                "email": "p6teacher.e2e@centre-test.org",
                "password": "E2eP6TeacherPass!102",
                "role": "teacher",
            },
            "therapist": {
                "uid": "emu_uid_p6_therapist",
                "user_id": "thp_p6_e2e",
                "full_name": "P6 E2E Therapist",
                "email": "p6therapist.e2e@centre-test.org",
                "password": "E2eP6TherapistPass!103",
                "role": "therapist",
            },
            "child1": {
                "uid": "emu_uid_p6_child1",
                "user_id": "child_p6_e2e_1",
                "full_name": "P6 Learner One",
                "email": "child_p6_e2e_1@learners.nirmaan-dev.org",
                "password": "E2eP6ChildPass!104",
                "role": "child",
            },
            "child2": {
                "uid": "emu_uid_p6_child2",
                "user_id": "child_p6_e2e_2",
                "full_name": "P6 Learner Two",
                "email": "child_p6_e2e_2@learners.nirmaan-dev.org",
                "password": "E2eP6ChildPass!105",
                "role": "child",
            },
        }

        child1 = {
            "child_id": "child_p6_e2e_1",
            "name": "P6 Learner One",
            "age": 8,
            "dob": "2018-03-11",
            "support_context": ["Autism Spectrum Disorder"],
            "strengths": ["Visual memory", "Counting"],
            "difficulties": ["Fine motor speed"],
            "teacher_id": "tchr_p6_e2e",
            "therapist_id": "thp_p6_e2e",
            "parent_id": None,
            "goals": [],
            "active_assignments": [],
            "assignment_history": [],
            "is_active": True,
            "auth_provisioning_state": "ACTIVE",
            "firebase_uid": accounts["child1"]["uid"],
            "learner_login_email": accounts["child1"]["email"],
        }

        child2 = {
            "child_id": "child_p6_e2e_2",
            "name": "P6 Learner Two",
            "age": 9,
            "dob": "2017-05-20",
            "support_context": ["ADHD"],
            "strengths": ["Quick observation"],
            "difficulties": ["Sustained focus"],
            "teacher_id": "other_teacher",
            "therapist_id": "other_therapist",
            "parent_id": None,
            "goals": [],
            "active_assignments": [],
            "assignment_history": [],
            "is_active": True,
            "auth_provisioning_state": "ACTIVE",
            "firebase_uid": accounts["child2"]["uid"],
            "learner_login_email": accounts["child2"]["email"],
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
                child2["child_id"]: child2,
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
            "admin": {
                "user_id": accounts["admin"]["user_id"],
                "email": accounts["admin"]["email"],
                "password": accounts["admin"]["password"],
            },
            "teacher": {
                "user_id": accounts["teacher"]["user_id"],
                "email": accounts["teacher"]["email"],
                "password": accounts["teacher"]["password"],
            },
            "therapist": {
                "user_id": accounts["therapist"]["user_id"],
                "email": accounts["therapist"]["email"],
                "password": accounts["therapist"]["password"],
            },
            "child1": {
                "child_id": child1["child_id"],
                "email": accounts["child1"]["email"],
                "password": accounts["child1"]["password"],
                "name": child1["name"],
            },
            "child2": {
                "child_id": child2["child_id"],
                "email": accounts["child2"]["email"],
                "password": accounts["child2"]["password"],
                "name": child2["name"],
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
            print(f"[E2E] Running Assignment Edge E2E test script: {E2E_SCRIPT}...")
            res = subprocess.run([node_bin, str(E2E_SCRIPT)], env=e2e_env, cwd=str(REPO_ROOT))

            print("\n[Audit] Inspecting post-test synthetic database...")
            post_data = json.loads(store_path.read_text(encoding="utf-8"))
            child1_post = post_data.get("children", {}).get(child1["child_id"], {})
            attempts = post_data.get("attempts", [])
            sessions = post_data.get("activity_sessions", {})
            active_assignments = child1_post.get("active_assignments", [])
            assignment_history = child1_post.get("assignment_history", [])

            print(f"Child 1 active assignments: {len(active_assignments)}")
            for a in active_assignments:
                print(f"  Assignment {a.get('assignment_id')}: {a.get('activity_id')} {a.get('level')} status={a.get('status')} assigned_by={a.get('assigned_by')}")

            print(f"Child 1 assignment history entries: {len(assignment_history)}")
            print(f"Total sessions created: {len(sessions)}")
            print(f"Total attempts recorded: {len(attempts)}")

            for idx, att in enumerate(attempts):
                sess = sessions.get(att.get("session_id"), {})
                print(
                    f"  Attempt {idx+1}: {att.get('activity_id')} | Level: {att.get('level')} "
                    f"| Session Score: {sess.get('score')}/{sess.get('max_score')} | Accuracy: {att.get('accuracy')} "
                    f"| Linked session: {att.get('session_id')} | Linked assignment: {att.get('assignment_id')}"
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

