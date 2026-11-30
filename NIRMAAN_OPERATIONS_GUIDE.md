# NIRMAAN — Centre Operations & Administrator Handbook

**Platform:** NIRMAAN — Adaptive Educational & Rehabilitation Web Platform  
**Audience:** System Administrators, Special-School Staff Coordinators, Technical Support  
**Important Scope Notice:** NIRMAAN provides supportive educational/rehabilitation activities, progress tracking, and explainable rule-based adaptive suggestions under Teacher/Therapist supervision. It is NOT a medical diagnostic or curative system.

---

## 1. Local Environment Setup & Startup

### Prerequisites
- Python 3.12+ with project backend dependencies installed (`fastapi`, `uvicorn`, `firebase-admin`, `pydantic`, `pytest`, OpenCV/vision dependencies).
- Node.js + npm (`frontend/package.json` dependencies installed via `npm install` in `frontend/`).
- Firebase CLI (for local Firebase Auth & Firestore Emulators via `firebase.json` using project `demo-nirmaan-dev`).

### Option A: Local Firebase Emulator Startup (Recommended for Safe Local QA/Training)
Start local Auth (`127.0.0.1:9099`) and Firestore (`127.0.0.1:8080`) emulators (`firebase.json`), then run single-process FastAPI and Vite dev server (`frontend/vite.config.js` proxies `/api` to `http://127.0.0.1:8000`):
```powershell
# Terminal 1 — Start Firebase Emulators
firebase emulators:start --project demo-nirmaan-dev

# Terminal 2 — Start FastAPI (single worker only with JSON persistence)
$env:FIREBASE_AUTH_EMULATOR_HOST="127.0.0.1:9099"
$env:FIRESTORE_EMULATOR_HOST="127.0.0.1:8080"
$env:FIREBASE_PROJECT_ID="demo-nirmaan-dev"
uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000

# Terminal 3 — Start React Vite Dev Server
npm.cmd --prefix frontend run dev
```

### Option B: Standard Local Launcher (`start_nirmaan.bat`)
When configured with a valid local credential file (`backend\service-account.json`), `start_nirmaan.bat` boots the single-worker Uvicorn backend (`127.0.0.1:8000`) and Vite frontend (`5173`).  
> **Never** launch multiple `uvicorn` workers (`--workers > 1`) while JSON persistence (`database.py`) is active.

---

## 2. Staff & Parent Onboarding (Self-Registration Approval Flow)

1. A new Teacher, Therapist, or Parent creates a Firebase login via the frontend registration form; Firestore writes a `pending` profile under `/users/{uid}` (enforced by `firestore.rules` so clients cannot assign their own role).
2. An Administrator signs in to **AdminDashboard** -> **Registration Requests** (`GET /api/admin/registration-requests`).
3. Verify the applicant's identity and centre affiliation offline.
4. Click **Approve** (`POST /api/admin/registration-requests/{uid}/approve`) or **Reject** (`POST /api/admin/registration-requests/{uid}/reject`).
   - Approval atomically transitions the Firestore document via transaction, assigns Firebase custom claims (`role`, `nirmaanUserId`), persists the `User` record to `nirmaan_store.json`, and binds `uid -> user_id` in `firebase_uid_map.json`.
   - Rejected accounts cannot access protected APIs or child records.

---

## 3. Learner Registration & Staff Assignment Lifecycle

1. **Create Learner Profile:** Admin clicks **Register New Learner** (`POST /api/children`). Required: `full_name` (or `name`) and valid past `dob` (`YYYY-MM-DD`). Age is calculated server-side; `(normalized_name, dob)` duplicates return `409 Conflict`.
2. **Assign Teacher, Therapist & Parent:** Admin assigns/updates `teacher_id`, `therapist_id`, and `parent_id` via `LearnerAssignmentModal` (`PATCH /api/children/{child_id}/assignments`) with a controlled `OperationalAuditReason` code (e.g., `STAFF_REASSIGNED`, `TERM_REALLOCATION`). Only users holding the matching validated role can be assigned.
3. **Edit Learner Profile:** Update demographics/support context/interests via `PATCH /api/children/{child_id}`.
4. **Deactivate / Reactivate Learner:** Use `ChildStatusUpdateRequest` (`PATCH /api/children/{child_id}/status`) when a learner leaves or returns.
   - Deactivation preserves longitudinal history (`attempts`, `activity_sessions`, `assessments`, `assignment_history`), immediately blocks API access and new sessions, and syncs Firebase disable/revocation.
   - Reactivation re-enables Firebase Auth (when provisioned and not independently auth-suspended) before unlocking local access.

---

## 4. Child Login Provisioning & Account Activation

- Admin initiates provisioning via `POST /api/children/{child_id}/provision-auth` (`child_provisioning.py`).
- **Environment Gate (`environment.py`):** In local emulator mode (`demo-*` project ID), `EmailDeliveryAdapter` logs delivery metadata to its in-memory mock outbox without sending external emails. In non-emulator environments, provisioning fails closed unless `NIRMAAN_ALLOW_REAL_PROVISIONING=true`, a centre-owned domain, and an explicit transactional email provider are configured. `.local` emails and plaintext passwords/reset links are strictly prohibited.
- **Activation Completion:** When a child signs in and completes activation (`POST /api/children/{child_id}/complete-activation`), backend verifies non-revoked tokens, UID binding, non-suspended/active status, and recent `auth_time` before setting `ACTIVE`.
- **Emergency Suspension / Recovery:** Admin can immediately suspend or unsuspend child login (`POST /api/children/{child_id}/auth-suspension`) or trigger a recovery link (`POST /api/children/{child_id}/send-recovery`) using verified guardian email only.

---

## 5. Assigning Activities & Reviewing Progress Reports

1. **Assign Learning Activities:** Admin, assigned Teacher, or assigned Therapist assigns from the 6 verified activities (`math_counting`, `math_money`, `lit_phonics`, `motor_trace`, `vm_fish_tap`, `mem_cards`) via `POST /api/children/{child_id}/assignments` (`level`: `Level 1`–`Level 3`, optional `sub_level` and `goal_id`). Updates & removals (`PATCH` / `DELETE`) preserve `assignment_history`.
2. **Reviewing Rule-Based Recommendations:** Teachers/Therapists review pending `AdaptiveRecommendation` entries and click **Approve**, **Modify**, or **Reject**. Approving/modifying updates the active assignment and records history atomically.
3. **Reading Progress Reports:**
   - **Admin:** Aggregate non-clinical platform overview (`GET /api/reports/admin/overview`, filters: date range, activity, status, learner).
   - **Teacher / Therapist / Parent:** Assigned/linked learner progress (`GET /api/reports/child/{child_id}`) plus paginated session history (`GET /api/activity-sessions/child/{child_id}`). "No data yet" is displayed honestly whenever zero completed/ended data exists (`None`).

---

## 6. Routine Backups, Verification & Restoration

Follow `NIRMAAN_BACKUP_RECOVERY.md` before upgrades, roster bulk changes, or scheduled centre maintenance:
- Always stop writes and copy **both** `nirmaan_store.json` and `firebase_uid_map.json` together.
- Verify SHA-256 digests (`Get-FileHash -Algorithm SHA256`) match live files and test JSON validity before storing offsite.
- Never run `pytest` against live directories without verifying test isolation; automated tests include SHA-256 pre/post live-file guards in `conftest.py` and `LiveDatabaseWriteBlockedError` in `database.py`.

---

## 7. Common Operational Troubleshooting

| Symptom | Likely Cause | Immediate Diagnostic / Action |
| :--- | :--- | :--- |
| **`401 Unauthorized` / `Firebase token could not be verified`** | Expired JWT, revoked session, or backend Firebase Admin SDK not pointing to same project/emulator as frontend. | Verify `FIREBASE_AUTH_EMULATOR_HOST` / `FIREBASE_PROJECT_ID` match `frontend` emulator config; sign out and back in. |
| **`403 Forbidden` on Child Activity or Dashboard** | Learner is deactivated (`is_active=false`), auth suspended (`auth_suspended=true`), `PENDING_ACTIVATION`, or Teacher/Therapist/Parent not assigned to `child_id`. | Check `child_profiles[child_id]` flags and `teacher_id`/`therapist_id`/`parent_id` assignment in Admin Dashboard. |
| **`503 Database persistence failed` or `ConcurrentDatabaseWriteError`** | Multiple processes wrote to JSON files or disk permissions/locks failed. | Confirm only **one** backend Python process runs against `nirmaan_store.json`; restart cleanly after verifying JSON integrity (`NIRMAAN_BACKUP_RECOVERY.md`). |
| **Provisioning blocked with `EnvironmentIsolationError`** | Non-emulator provisioning attempted without `NIRMAAN_ALLOW_REAL_PROVISIONING=true`, valid centre domain, or transactional email provider. | Use Firebase Emulators (`demo-*`) for dev/QA, or satisfy staging prerequisites (`NIRMAAN_DEPLOYMENT_READINESS.md`). |
| **Game session starts fail with `Assignment ... not active` / `CONFLICT`** | Assignment paused/removed or stale browser tab launched outdated level/assignment. | Refresh Child Dashboard so active `assignment_id` & level reload from `/api/children/{child_id}`. |

---

## 8. Security Incident Response & Rollback Procedure

1. **Immediate Containment (Suspected Unauthorized Access / Credential Exposure):**
   - Revoke/suspend affected learner (`POST /api/children/{child_id}/auth-suspension` -> `suspended: true`, revokes Firebase refresh tokens) or disable compromised user in Firebase Authentication Console immediately.
   - Rotate exposed service account keys / environment secrets cleanly.
2. **Quarantine & Forensic Preservation:**
   - Stop backend writes; copy current `nirmaan_store.json`, `firebase_uid_map.json`, `audit_logs` snapshot, and reverse-proxy access logs into an isolated read-only quarantine folder.
3. **Integrity & Data Verification:**
   - Inspect `GET /api/admin/audit-logs` (`OperationalAuditReason` timeline) and provisioning journal (`provisioning_ops`). Confirm no clinical/guardian PII leaked to logs or unlinked accounts.
4. **Release / Data Rollback:**
   - Application rollback: stop current build, check out prior verified release tag, rebuild `frontend/dist`, restart single-worker backend.
   - Data rollback (only if JSON corruption occurred): restore matched SHA-256 verified pair per `NIRMAAN_BACKUP_RECOVERY.md` Section 3.
5. **Escalation & Recordkeeping:** Report confirmed child-data security incidents to the Rehabilitation Centre Administrator and Project Owner per centre data governance policy before resuming service.

