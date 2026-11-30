"""
Phase 3 Automated Five-Dashboard Edge Browser E2E Orchestrator.

Runs strictly under local Firebase Emulators (`demo-nirmaan-dev`):
  1. Uses an isolated temporary JSON store + Firebase UID map (never touches live data).
  2. Creates synthetic test accounts in Firebase Auth Emulator & Firestore Emulator.
  3. Starts FastAPI (port 8000) and Vite (port 5173) in emulator mode.
  4. Executes `backend/tests/e2e_phase3_edge.js` via Microsoft Edge + Puppeteer-core.
  5. Shuts down FastAPI and Vite cleanly and reports exit code.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import firebase_admin
from firebase_admin import auth as fb_auth
from firebase_admin import firestore as fb_firestore
from google.auth.credentials import AnonymousCredentials
from firebase_admin import credentials as fb_credentials


REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
E2E_SCRIPT = REPO_ROOT / "backend" / "tests" / "e2e_phase3_edge.js"


def _emu_cred():
    from datetime import datetime, timedelta, timezone

    class _Cred(fb_credentials.Base):
        def get_credential(self):
            return AnonymousCredentials()

        def get_access_token(self):
            return fb_credentials.AccessTokenInfo("owner", datetime.now(timezone.utc) + timedelta(hours=1))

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


def _upsert_emulator_user(uid: str, email: str, password: str, display_name: str, claims: dict, fs_client):
    try:
        fb_auth.get_user(uid)
        fb_auth.update_user(uid, email=email, password=password, display_name=display_name, disabled=False)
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
    project_id = (os.environ.get("FIREBASE_PROJECT_ID") or os.environ.get("GCLOUD_PROJECT") or "demo-nirmaan-dev").strip()

    if not auth_emu or not fs_emu or not project_id.startswith("demo-"):
        print("ERROR: Must run inside Firebase Auth + Firestore Emulators with a demo-* project ID.")
        return 2

    if not firebase_admin._apps:
        firebase_admin.initialize_app(credential=_emu_cred(), options={"projectId": project_id})

    fs_client = fb_firestore.client()

    with tempfile.TemporaryDirectory(prefix="nirmaan_e2e_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        store_path = tmp_path / "e2e_nirmaan_store.json"
        uid_map_path = tmp_path / "e2e_firebase_uid_map.json"
        cfg_path = tmp_path / "e2e_cfg.json"

        accounts = {
            "admin": {
                "uid": "emu_uid_admin_e2e",
                "user_id": "adm_e2e",
                "full_name": "E2E Admin",
                "email": "admin.e2e@centre-test.org",
                "password": "E2eSynthPassword!101",
                "role": "admin",
            },
            "teacher1": {
                "uid": "emu_uid_teacher1_e2e",
                "user_id": "tchr_e2e_1",
                "full_name": "E2E Teacher One",
                "email": "teacher1.e2e@centre-test.org",
                "password": "E2eSynthPassword!102",
                "role": "teacher",
            },
            "teacher2": {
                "uid": "emu_uid_teacher2_e2e",
                "user_id": "tchr_e2e_2",
                "full_name": "E2E Teacher Two",
                "email": "teacher2.e2e@centre-test.org",
                "password": "E2eSynthPassword!103",
                "role": "teacher",
            },
            "therapist1": {
                "uid": "emu_uid_therapist1_e2e",
                "user_id": "thp_e2e_1",
                "full_name": "E2E Therapist One",
                "email": "therapist1.e2e@centre-test.org",
                "password": "E2eSynthPassword!104",
                "role": "therapist",
            },
            "parent1": {
                "uid": "emu_uid_parent1_e2e",
                "user_id": "par_e2e_1",
                "full_name": "E2E Parent One",
                "email": "parent1.e2e@example.org",
                "password": "E2eSynthPassword!105",
                "role": "parent",
            },
            "parent2": {
                "uid": "emu_uid_parent2_e2e",
                "user_id": "par_e2e_2",
                "full_name": "E2E Parent Two",
                "email": "parent2.e2e@example.org",
                "password": "E2eSynthPassword!106",
                "role": "parent",
            },
        }

        child1 = {
            "child_id": "child_e2e_alpha_001",
            "name": "E2E Learner Alpha",
            "age": 8,
            "dob": "2018-04-10",
            "support_context": ["Autism Spectrum Disorder"],
            "strengths": ["Visual memory"],
            "difficulties": ["Counting speed"],
            "teacher_id": "tchr_e2e_1",
            "therapist_id": "thp_e2e_1",
            "parent_id": "par_e2e_1",
            "goals": [],
            "active_assignments": [],
            "is_active": True,
            "auth_provisioning_state": "NOT_PROVISIONED",
            "assignment_history": [],
        }

        child2 = {
            "child_id": "child_e2e_beta_002",
            "name": "E2E Learner Beta",
            "age": 9,
            "dob": "2017-07-15",
            "support_context": ["Dyslexia"],
            "strengths": ["Pattern recall"],
            "difficulties": ["Word fluency"],
            "teacher_id": "tchr_e2e_2",
            "therapist_id": "thp_e2e_2",
            "parent_id": "par_e2e_2",
            "goals": [],
            "active_assignments": [],
            "is_active": True,
            "auth_provisioning_state": "NOT_PROVISIONED",
            "assignment_history": [],
        }

        child_reconcile = {
            "child_id": "child_e2e_reconcile_003",
            "name": "E2E Learner Reconcile",
            "age": 10,
            "dob": "2016-09-20",
            "support_context": ["ADHD"],
            "strengths": ["Audio memory"],
            "difficulties": ["Sustained focus"],
            "teacher_id": "tchr_e2e_2",
            "therapist_id": "thp_e2e_2",
            "parent_id": "par_e2e_2",
            "goals": [],
            "active_assignments": [],
            "is_active": True,
            "auth_provisioning_state": "FAILED_RETRYABLE",
            "guardian_notification_email": "parent2.e2e@example.org",
            "learner_login_email": "child_e2e_reconcile_003@learners.nirmaan-dev.org",
            "assignment_history": [],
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
        registered_users["thp_e2e_2"] = {
            "user_id": "thp_e2e_2",
            "full_name": "E2E Therapist Two",
            "email": "therapist2.e2e@centre-test.org",
            "role": "therapist",
            "created_at": time.time(),
        }

        uid_map = {u["uid"]: u["user_id"] for u in accounts.values()}
        uid_map_path.write_text(json.dumps(uid_map, indent=2), encoding="utf-8")

        store_data = {
            "attempts": [],
            "recommendations": [],
            "assessments": [],
            "baseline_assessments": [],
            "children": {
                child1["child_id"]: child1,
                child2["child_id"]: child2,
                child_reconcile["child_id"]: child_reconcile,
            },
            "registered_users": registered_users,
            "audit_logs": [],
            "provisioning_ops": {
                "prov_reconcile_e2e_1": {
                    "operation_id": "prov_reconcile_e2e_1",
                    "child_id": child_reconcile["child_id"],
                    "learner_login_email": child_reconcile["learner_login_email"],
                    "guardian_notification_email": child_reconcile["guardian_notification_email"],
                    "state": "FAILED_RETRYABLE",
                    "last_completed_step": "INITIATED",
                    "idempotency_key": "idem_reconcile_e2e_1",
                    "actor_user_id": "adm_e2e",
                    "last_error_code": "SimulatedTransientFailure",
                    "created_at": time.time(),
                    "updated_at": time.time(),
                }
            },
        }
        store_path.write_text(json.dumps(store_data, indent=2), encoding="utf-8")

        # Seed Auth Emulator + Firestore Emulator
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
            "admin": {"email": accounts["admin"]["email"], "password": accounts["admin"]["password"], "name": accounts["admin"]["full_name"]},
            "teacher1": {"email": accounts["teacher1"]["email"], "password": accounts["teacher1"]["password"], "name": accounts["teacher1"]["full_name"]},
            "therapist1": {"email": accounts["therapist1"]["email"], "password": accounts["therapist1"]["password"], "name": accounts["therapist1"]["full_name"]},
            "parent1": {"email": accounts["parent1"]["email"], "password": accounts["parent1"]["password"], "name": accounts["parent1"]["full_name"]},
            "child1": {"child_id": child1["child_id"], "name": child1["name"], "password": "E2eChildSecret!789"},
            "child2": {"child_id": child2["child_id"], "name": child2["name"]},
            "childReconcile": {"child_id": child_reconcile["child_id"], "name": child_reconcile["name"]},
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
