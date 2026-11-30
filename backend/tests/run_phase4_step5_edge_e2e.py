"""
Phase 4 Step 5 Automated Five-Dashboard Edge Browser E2E Orchestrator.

Runs strictly under local Firebase Emulators (`demo-nirmaan-dev`):
  1. Uses an isolated temporary JSON store + Firebase UID map (never touches live data).
  2. Provisions synthetic Admin, Assigned Teacher, Unrelated Teacher, Therapist,
     Linked Parent, Unrelated Parent, and Child accounts in Firebase Auth & Firestore emulators.
  3. Starts FastAPI (port 8000) and Vite (port 5173) in emulator mode.
  4. Executes `backend/tests/e2e_phase4_step5_dashboards_edge.js` in Microsoft Edge.
  5. Terminates servers cleanly and propagates the exact exit code.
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
E2E_SCRIPT = REPO_ROOT / "backend" / "tests" / "e2e_phase4_step5_dashboards_edge.js"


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

    with tempfile.TemporaryDirectory(prefix="nirmaan_p4_step5_e2e_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        store_path = tmp_path / "e2e_p4_s5_store.json"
        uid_map_path = tmp_path / "e2e_p4_s5_uid_map.json"
        cfg_path = tmp_path / "e2e_p4_s5_cfg.json"

        accounts = {
            "admin": {
                "uid": "emu_uid_s5_admin",
                "user_id": "adm_s5_e2e",
                "full_name": "Step5 E2E Admin",
                "email": "s5admin.e2e@centre-test.org",
                "password": "E2eS5Password!100",
                "role": "admin",
            },
            "teacher": {
                "uid": "emu_uid_s5_teacher",
                "user_id": "tchr_s5_e2e",
                "full_name": "Step5 E2E Teacher",
                "email": "s5teacher.e2e@centre-test.org",
                "password": "E2eS5Password!101",
                "role": "teacher",
            },
            "unrelatedTeacher": {
                "uid": "emu_uid_s5_unrel_teacher",
                "user_id": "tchr_unrel_s5",
                "full_name": "Unrelated Teacher",
                "email": "s5unrelteacher@centre-test.org",
                "password": "E2eS5Password!109",
                "role": "teacher",
            },
            "therapist": {
                "uid": "emu_uid_s5_therapist",
                "user_id": "thp_s5_e2e",
                "full_name": "Step5 E2E Therapist",
                "email": "s5therapist.e2e@centre-test.org",
                "password": "E2eS5Password!102",
                "role": "therapist",
            },
            "parent": {
                "uid": "emu_uid_s5_parent",
                "user_id": "par_s5_e2e",
                "full_name": "Step5 E2E Parent",
                "email": "s5parent.e2e@example.org",
                "password": "E2eS5Password!103",
                "role": "parent",
            },
            "unrelatedParent": {
                "uid": "emu_uid_s5_unrel_parent",
                "user_id": "par_unrel_s5",
                "full_name": "Unrelated Parent",
                "email": "s5unrelparent@example.org",
                "password": "E2eS5Password!110",
                "role": "parent",
            },
            "child1": {
                "uid": "emu_uid_s5_child1",
                "user_id": "child_s5_e2e_1",
                "full_name": "Step5 Learner Aarav",
                "email": "child_s5_e2e_1@learners.nirmaan-dev.org",
                "password": "E2eS5ChildPass!104",
                "role": "child",
            },
        }

        child1 = {
            "child_id": "child_s5_e2e_1",
            "name": "Step5 Learner Aarav",
            "age": 8,
            "dob": "2018-04-12",
            "support_context": ["Autism Spectrum Disorder"],
            "strengths": ["Counting"],
            "difficulties": ["Fine motor"],
            "initial_observations": "Secret clinical baseline note",
            "guardian_contact": "secret-guardian@example.org",
            "teacher_id": "tchr_s5_e2e",
            "therapist_id": "thp_s5_e2e",
            "parent_id": "par_s5_e2e",
            "goals": [],
            "active_assignments": [
                {
                    "assignment_id": "assign_s5_cnt",
                    "activity_id": "math_counting",
                    "level": "Level 1",
                    "sub_level": "A",
                    "assigned_by": "tchr_s5_e2e",
                    "status": "ACTIVE",
                    "assigned_at": time.time(),
                }
            ],
            "assignment_history": [],
            "is_active": True,
            "auth_provisioning_state": "ACTIVE",
            "firebase_uid": accounts["child1"]["uid"],
            "learner_login_email": accounts["child1"]["email"],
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
            "children": {child1["child_id"]: child1},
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
            role_key: {
                "user_id": acc["user_id"],
                "email": acc["email"],
                "password": acc["password"],
                "full_name": acc["full_name"],
            }
            for role_key, acc in accounts.items()
        }
        cfg_payload["childId"] = child1["child_id"]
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
            backend_proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"],
                cwd=str(BACKEND_DIR),
                env=backend_env,
            )
            _wait_http("http://127.0.0.1:8000/health", timeout=25.0)

            npx_bin = shutil.which("npx.cmd") or shutil.which("npx") or "npx.cmd"
            frontend_proc = subprocess.Popen(
                [npx_bin, "vite", "--host", "127.0.0.1", "--port", "5173", "--strictPort"],
                cwd=str(FRONTEND_DIR),
                env=frontend_env,
            )
            _wait_http("http://127.0.0.1:5173/", timeout=25.0)

            e2e_env = {
                **os.environ,
                "E2E_CONFIG_JSON": str(cfg_path),
                "E2E_APP_URL": "http://127.0.0.1:5173/",
                "FIREBASE_PROJECT_ID": project_id,
            }
            node_bin = shutil.which("node") or "node"
            res = subprocess.run([node_bin, str(E2E_SCRIPT)], env=e2e_env, cwd=str(REPO_ROOT))
            return res.returncode
        finally:
            for proc in (frontend_proc, backend_proc):
                if proc and proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())

