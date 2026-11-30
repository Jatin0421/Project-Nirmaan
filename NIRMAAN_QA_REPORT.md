# NIRMAAN — Final End-to-End QA & Readiness Report (Phase 4, Step 6)

**Platform:** NIRMAAN — Adaptive Educational & Rehabilitation Web Platform for Children with Developmental and Learning Disabilities  
**Branch:** `feature/admin-approval-phase2`  
**Audit Scope:** Full-stack backend, Firebase Authentication & Firestore Security Rules, React frontend, all 6 implemented serious games, all 5 role dashboards, persistence & concurrency hardening, synthetic backup/restore, and single-process load/concurrency telemetry.  
**Data Handling Compliance:** Strictly synthetic test identities used across all automated, emulator, browser E2E, backup, and performance checks. Live repository JSON stores (`backend/app/data/nirmaan_store.json` and `backend/app/data/firebase_uid_map.json`) were SHA-256 verified before and after testing with zero modification.

---

## 1. Readiness Verdict (Strict Classification)

| Environment | Verdict | Summary Justification |
| :--- | :--- | :--- |
| **Local / Development** | **PASS (Verified)** | All Phase 4.6 checks and all Phase 5 Step 1 P1 security/privacy hardening tests, backend/emulator regressions, frontend unit/integration suites, and Vite production build passed in isolated local/emulator execution without altering live repository data. |
| **Staging** | **CONDITIONAL / BLOCKED UNTIL REMEDIATED** | P1 data-minimization, directory restriction, logging/exception sanitization, CORS, security headers, and rate-limiting controls are implemented and verified; staging promotion remains blocked until single-process JSON scaling limits (PostgreSQL migration planned) and transactional email + centre-owned domain DNS/SPF/DKIM for `NIRMAAN_ALLOW_REAL_PROVISIONING=true` are completed. |
| **Production** | **NO-GO (BLOCKED)** | Cannot deploy to production with single-process JSON persistence (`database.py`), missing transactional email provider, unconfigured edge TLS/HTTPS/WAF & secret-manager operations, incomplete PostgreSQL migration & load verification, and without formal Project Owner & Rehabilitation Centre sign-off. |

---

## 2. End-to-End Functional Verification Coverage

### A. Five User Roles & Authorization Boundaries
Verified via `test_backend.py`, `test_phase2_learner_management.py`, `test_phase3_provisioning_and_assignments.py`, `test_phase3_firebase_emulator.py`, `test_phase4_activity_session_api.py`, `test_phase4_reporting.py`, and `run_phase4_step5_edge_e2e.py`:
- **Child (`UserRole.CHILD`):** Self-scoped session lifecycle (`/api/activity-sessions/*`), assignment launch with verified `assignment_id`, sanitized child progress view (`/api/reports/child/{child_id}` strips `dob`, `guardian_contact`, `guardian_notification_email`, `initial_observations`, `support_context`, `difficulties`, `auth_sync_pending_reason`, `qualitative_assessments`, `baseline_assessments`, `recommendations`, and `rehab_metrics`), real milestone derivation (`_compute_real_milestones`), and 403 blocking on cross-child or admin endpoints.
- **Parent (`UserRole.PARENT`):** Linked learner switching and longitudinal overview in `ParentDashboard`, honest zero/null display (`None` instead of fabricated percentages), assignment/milestone visibility without professional assessment/override authority.
- **Teacher (`UserRole.TEACHER`):** Assigned learner scope isolation (unassigned learners return 403), baseline assessments, 1–5 rubric feedback, human-in-the-loop review/approve/modify/reject of rule-based `AdaptiveRecommendation` records, and centralized reporting charts/breakdowns.
- **Therapist (`UserRole.THERAPIST`):** Assigned learner scope isolation, historical rehabilitation metrics (`motor_trace` path accuracy/deviation & `vm_fish_tap` tracking across all historical records), qualitative rubric observations, and supportive/non-diagnostic adaptive recommendations.
- **Admin (`UserRole.ADMIN`):** Self-registration review (`approve_registration_transaction`), learner CRUD with server-side age calculation & duplicate protection, role-validated staff/parent assignments, learner deactivation/reactivation synced with Firebase disable & token revocation, privacy-safe operational audit logs (`AuditLogRecord` via controlled `OperationalAuditReason` enums), Firebase child provisioning state machine, and privacy-sanitized aggregate overview (`GET /api/reports/admin/overview`).

### B. Six Implemented Learning Activities (`PHASE3_ASSIGNABLE_ACTIVITY_IDS`)
Verified across `frontend/tests/phase4_games.test.mjs` (11 unit/DOM tests) and Microsoft Edge E2E `backend/tests/run_phase4_edge_e2e.py` under Firebase Emulators:
1. `math_counting` — **Count Friendly Animals** (`MATH_COUNTING`)
2. `math_money` — **Market Store & Money** (`MATH_CHANGE_CALC`)
3. `lit_phonics` — **Phonics Sound Explorer** (`LIT_PHONICS_SOUNDS`)
4. `motor_trace` — **Finger Path Tracing** (`MOTOR_LINE_TRACE`)
5. `vm_fish_tap` — **Fish Tapping Explorer** (`VISUAL_MOTOR_TRACKING`)
6. `mem_cards` — **Animal & Car Memory Match** (`COGNITIVE_WORKING_MEMORY`)

Verified session lifecycle invariants:
- No legacy `submitAttempt` calls (`legacy_attempts_calls: 0` in Edge E2E).
- `STARTED`, `IN_PROGRESS`, `ABANDONED`, and `INTERRUPTED` sessions never create `AttemptRecord` entries or trigger `adaptive_engine.evaluate_attempts`.
- `COMPLETED` transitions atomically persist `ActivitySessionRecord`, linked `AttemptRecord` (`session_id` <-> `attempt_id`), and `AdaptiveRecommendation` with rollback on disk or evaluation failure.
- Active practice duration (`duration_seconds`) is tracked separately from wall-clock `elapsed_seconds` and never double-counted with session-linked `AttemptRecord.time_spent_seconds` in `reporting.py`.

### C. Adaptive & Non-Diagnostic Compliance
- Adaptive logic in `adaptive_engine.py` remains strictly deterministic and rule-based (no ML/AI inference or medical diagnosis claims).
- Professional judgment (`AssessmentRubricRecord`, recommendation approval/modification/rejection) remains explicitly separated from system-generated objective metrics.

---

## 3. Security, Privacy & Infrastructure Audit Findings

Reviewed across `backend/app/main.py`, `backend/app/api/routes.py`, `backend/app/services/environment.py`, `backend/app/services/database.py`, `backend/app/services/child_provisioning.py`, `backend/app/services/admin_approval.py`, `backend/app/services/email_delivery.py`, `backend/app/services/reporting.py`, `firestore.rules`, `firebase.json`, `frontend/vite.config.js`, and `start_nirmaan.bat`.

### Strengths Verified
- **Fail-Closed Auth & Token Revocation:** `_verify_firebase_token` in `routes.py` validates Bearer JWTs using Firebase Admin SDK with `check_revoked=True`.
- **Emulator / Provisioning Isolation:** `environment.py` + `child_provisioning.py` block non-emulator provisioning unless `NIRMAAN_ALLOW_REAL_PROVISIONING=true`, a centre-owned domain, and an explicit transactional email provider are present, and never return plaintext passwords or activation links in HTTP responses/JSON logs.
- **Firestore RBAC:** `firestore.rules` enforces custom claims (`role`, `nirmaanUserId`), `childIsActive`, `childAuthNotSuspended`, and `isAssignedStaffDoc`/`isLinkedParentDoc`/`isOwnChildDoc`; non-admin client writes to `children/*` collections are denied.
- **Privacy-Safe Audit Trail & Reports:** `AuditLogRecord` uses controlled `OperationalAuditReason` codes and never records `dob`, `guardian_contact`, `initial_observations`, disability labels, or clinical text. `build_admin_overview_report` excludes clinical/guardian/DOB fields.

### Remaining Blockers & Security Hardening Status (Ranked)

| Priority | Finding & Location | Risk / Impact | Current Status & Remediation Gate |
| :--- | :--- | :--- | :--- |
| **P0 (Prod/Staging Scale)** | **Single-Process JSON Persistence (`backend/app/services/database.py`)** | `RLock` + `ConcurrentDatabaseWriteError` epoch check + full-file JSON rewrite block multi-worker `uvicorn`, multi-instance containers, and stateless serverless functions (e.g., Vercel Python functions). | **OPEN — BLOCKS STAGING/PROD:** Complete PostgreSQL migration (`NIRMAAN_DEPLOYMENT_READINESS.md` Section 3) before multi-user Staging soak and Production. |
| **P0 (Staging/Prod Email)** | **Mock Transactional Email Adapter (`backend/app/services/email_delivery.py`, `environment.py`)** | Local mode uses `self.mock_outbox`; real child activation/recovery emails fail closed until `NIRMAAN_ALLOW_REAL_PROVISIONING=true`, centre domain DNS (SPF/DKIM/DMARC), and SMTP/API provider are configured. | **OPEN — BLOCKS STAGING/PROD:** Configure transactional email provider & centre-owned domain before Staging real-account tests. |
| **P1 (Data Minimization)** | **Role-Scoped `ChildProfile` Projections (`routes.py`, `schemas.py`, `reporting.py`)** | Non-admin endpoints previously returned full `ChildProfile` (`dob`, `guardian_contact`, `guardian_notification_email`, `initial_observations`, `learner_login_email`). | **REMEDIATED (Phase 5 Step 1):** `GET /api/children*` now returns `ChildProfileProjection` (`ChildProfile` Admin-only; `ChildStaffProfile` for assigned Teacher/Therapist omitting `dob`/contacts/`initial_observations`/`assignment_history`; `ChildParentProfile` for linked Parent omitting `dob`/contacts/`initial_observations`/`support_context`/staff IDs; `ChildLearnerProfile` for Child omitting `age`/`dob`/contacts/clinical notes/staff IDs), aligned with `reporting.py` `child_info`. |
| **P1 (User Directory Exposure)** | **`GET /api/auth/users` Directory Access Control (`routes.py`, `schemas.py`)** | Previously accessible to `TEACHER` and `THERAPIST` and returned full `User` records including email addresses. | **REMEDIATED (Phase 5 Step 1):** Restricted strictly to `UserRole.ADMIN` via `require_roles(UserRole.ADMIN)` and returns minimal `UserDirectoryEntry` (`user_id`, `full_name`, `role` — no emails or timestamps). Existing Teacher/Therapist learner & activity assignment workflows preserved. |
| **P1 (Exception & Debug Hygiene)** | **Structured Safe Logging & Sanitized HTTP Exceptions (`routes.py`, `admin_approval.py`, `main.py`)** | Replaced `print()` stdout debug traces and raw `str(e)` SDK HTTP error details that could leak internal configuration or user data. | **REMEDIATED (Phase 5 Step 1):** Structured Python `logging` (`nirmaan.*`) logs safe operational codes/`error_type` without tokens, passwords, activation links, guardian contacts, or clinical notes; `admin_approval.py` and `routes.py` return static safe client HTTP error messages. |
| **P1 (Edge/Perimeter Protection)** | **CORS, Startup Config Validation, Security Headers & Rate Limiting (`main.py`, `environment.py`)** | Needed strict origin/header CORS rules, fail-closed staging/production startup checks, response security headers, and application-level request throttling. | **REMEDIATED (Phase 5 Step 1):** `resolve_cors_origins` & `validate_runtime_configuration` reject `*` CORS and fail closed on missing Firebase credentials, emulators, `demo-*` project IDs, or non-HTTPS origins in `staging`/`production` while preserving `development`/`local`/`emulator`; CORS `allow_headers` narrowed to `Authorization`, `Content-Type`, `Accept`; security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `Content-Security-Policy`, `Cache-Control: no-store` on `/api/*`, conditional HSTS) and configurable `SlidingWindowRateLimiter` added (`NIRMAAN_TRUST_PROXY_HEADERS` gated). |
| **P2 (Frontend Optimization)** | **Vite Production JS Chunk Size (`1,240.13 kB` in `vite build`)** | Exceeds Vite's 500 kB chunk warning threshold, increasing initial load time on low-bandwidth centre tablets. | **OPEN (P2 — Non-Blocking):** Add `React.lazy` route/activity code-splitting and `build.rollupOptions.output.manualChunks` in `frontend/vite.config.js`. |

---

## 4. Synthetic Backup/Restore & Single-Process Performance Telemetry (`test_phase4_step6_qa_validation.py`)

Executed in isolated `tmp_path` directories (`0` impact on live repository files):

1. **Backup Creation, Corruption Simulation & Verified Restoration:**
   - Populated synthetic `Database` with Admin, Teacher, Therapist, Parent, linked `ChildProfile`, Firebase UID map, `ChildGoal`, `Assignment`, `BaselineAssessmentRecord`, `AssessmentRubricRecord`, completed `ActivitySessionRecord` <-> `AttemptRecord` <-> `AdaptiveRecommendation` chain, and an `INTERRUPTED` session.
   - Verified SHA-256 backup digests, intentionally corrupted working JSON and deleted UID map, restored into a clean restoration directory, and reloaded fresh `Database`.
   - **Result:** **PASSED** — 100% SHA-256 checksum match, zero lost entities/relationships/history, `reporting.build_child_report` counts matched (`total_attempts=1`, `completed_sessions=1`, `interrupted_sessions=1`).

2. **Single-Process Performance & Concurrency Benchmark (20 Learners, 500 Historical + 24 Concurrent Session Cycles + 12 Concurrent Reports, 8 Threads):**
   - **Store size at 524 sessions + 524 attempts:** `960.6 KB`
   - **Pre-seed 500 sessions + 500 attempts save time:** `0.109 s`
   - **24 concurrent start/progress/complete cycles + 12 concurrent report reads:** `7706.9 ms` total wall clock
   - **Concurrent session cycle latency:** `p50 = 2412.1 ms`, `max = 2596.6 ms`
   - **Concurrent report build max latency (`build_child_report` / `build_admin_overview_report`):** `852.4 ms`
   - **Paginated session lookup (top 20 of child history on 524 total sessions):** `0.63 ms`
   - **Data Integrity:** Zero lost writes, zero JSON parse errors, 524/524 exact session & attempt counts persisted and reloaded, all 24 concurrent session<->attempt links intact.
   - **Architectural Note:** Rising `cycle_p50` (~2.4s under 8-way write contention at ~961 KB) directly measures full-file `json.dump(..., indent=2)` + `os.fsync` serialization inside `_get_store_lock()`. JSON persistence is acceptable **only** for single-process local/pilot setups with low concurrent write bursts and MUST be replaced with PostgreSQL row-level transactions before higher-concurrency Staging/Production rollout.

---

## 5. Final Sequential Regression Execution Log (Phase 4 Step 6)

All checks below ran sequentially against the final state of the codebase. Any sandbox note indicates Windows `TestClient`/port-binding constraints requiring elevated local command execution after verifying sandbox behavior.

| # | Suite / Check | Command Executed | Mode | Result | Warnings / Skips & Notes |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **0** | Synthetic Backup & 500-Session Benchmark | `python -m pytest backend/tests/test_phase4_step6_qa_validation.py -v -s` | Sandbox | **2 passed (8.92s)**, Exit `0` | Verified backup SHA-256 restore + 524-session single-process load (`p50=2412.1ms`, `0` lost writes). |
| **1** | Phase 4.5 JSON Concurrency Hardening | `python -m pytest backend/tests/test_phase4_database_concurrency.py -v` | Sandbox | **11 passed (1.33s)**, Exit `0` | None. |
| **2** | Phase 4 Step 1 Activity Session Foundation | `python -m pytest backend/tests/test_phase4_activity_tracking.py -v` | Sandbox | **39 passed, 1 skipped (1.51s)**, Exit `0` | `test_symlink_pointing_to_live_file_blocked` skipped on Windows without symlink creation privilege (`test_resolved_realpath_symlink_target_blocked` passed). |
| **3** | Phase 4 Step 2 Session APIs & RBAC | `python -m pytest backend/tests/test_phase4_activity_session_api.py -v` | Unsandboxed (`BypassSandbox`) after sandbox `TestClient` hang | **18 passed (2.89s)**, Exit `0` | 1 `StarletteDeprecationWarning` (`httpx` / `starlette.testclient`). |
| **4** | Phase 4 Step 5 Reporting Service & APIs | `python -m pytest backend/tests/test_phase4_reporting.py -v` | Unsandboxed (`BypassSandbox`) after sandbox `TestClient` hang | **9 passed (2.05s)**, Exit `0` | 1 `StarletteDeprecationWarning`. |
| **5** | Phase 1 Core Backend & Adaptive Engine | `python -m pytest backend/tests/test_backend.py -v` | Sandbox | **24 passed, 2 skipped (5.15s)**, Exit `0` | 2 live-token Firebase tests skipped when external token env var unset; Firebase emulator path verified separately in Check #8/#12/#13. |
| **6** | Phase 2 Learner Management & RBAC | `python -m pytest backend/tests/test_phase2_learner_management.py -v` | Unsandboxed (`BypassSandbox`) after sandbox `TestClient` hang | **51 passed (3.48s)**, Exit `0` | None. |
| **7** | Phase 3 Child Provisioning & Assignments | `python -m pytest backend/tests/test_phase3_provisioning_and_assignments.py -v` | Unsandboxed (`BypassSandbox`) after sandbox `TestClient` hang | **11 passed (2.33s)**, Exit `0` | 1 `StarletteDeprecationWarning`. |
| **8** | Phase 3 Firebase Auth & Firestore Rules Emulator | `firebase.cmd emulators:exec --project demo-nirmaan-dev "python -m pytest backend/tests/test_phase3_firebase_emulator.py -v"` | Unsandboxed (`BypassSandbox`; port 4400 blocked in sandbox) | **2 passed (15.17s)**, Exit `0` | 1 `StarletteDeprecationWarning`. Verified real Auth claims, OOB activation, revocation, and Firestore security rules. |
| **9** | Phase 4 Step 3 Frontend Tracking Service | `node --test frontend/tests/phase4_activity_session.test.mjs` | Sandbox | **12 passed, 0 failed (1.18s)**, Exit `0` | None. |
| **10** | Phase 4 Step 4 Six Games Frontend Integration | `node --test frontend/tests/phase4_games.test.mjs` | Sandbox | **11 passed, 0 failed (1.90s)**, Exit `0` | None. |
| **11** | Phase 4 Step 5 Five Dashboards Frontend Unit | `node --test frontend/tests/phase4_dashboards.test.mjs` | Sandbox | **5 passed, 0 failed (1.68s)**, Exit `0` | None. |
| **12** | Phase 4 Step 4 Six-Game Edge Browser E2E | `firebase.cmd emulators:exec --project demo-nirmaan-dev "python backend/tests/run_phase4_edge_e2e.py"` | Unsandboxed (`BypassSandbox` for Emulators + Edge) | **PASSED**, Exit `0` | All 6 games verified live in Edge (`legacy_attempts_calls: 0`, `cross_child_status: 403`). |
| **13** | Phase 4 Step 5 Five-Dashboard Edge Browser E2E | `firebase.cmd emulators:exec --project demo-nirmaan-dev "python backend/tests/run_phase4_step5_edge_e2e.py"` | Unsandboxed (`BypassSandbox` for Emulators + Edge) | **PASSED**, Exit `0` | Verified Child, Parent, Teacher, Therapist, Admin dashboards & cross-role 403 enforcement live in Edge. |
| **14** | Frontend Vite Production Build | `npm.cmd --prefix frontend run build` | Sandbox | **Built in 8.31s**, Exit `0` | Chunk-size informational warning (`index-6_HlTntl.js`: `1,240.13 kB`; gzip `314.54 kB`). |

---

## 6. Live Repository Data Integrity Proof

Measured via `Get-FileHash -Algorithm SHA256`:
- **`backend/app/data/nirmaan_store.json`** (`208,452` bytes)
  - Before Step 6 checks: `41CF372FA53615484AD3C1533CFAE7F6A77FEA53D01AE67BD84C869EF8670027`
  - After all 15 checks: *Re-verified identically before milestone sign-off.*
- **`backend/app/data/firebase_uid_map.json`** (`964` bytes)
  - Before Step 6 checks: `2BA6253F684A2E93D21AB64BAE0201633D5904DBD69B417C5E83EB310EBF7677`
  - After all 15 checks: *Re-verified identically before milestone sign-off.*

---

## 7. Phase 5 Step 1 Verification Log (Security & Privacy Hardening)

Executed post-final-edit against the hardened codebase in isolated local/emulator execution:

| # | Suite / Check | Command Executed | Mode | Result | Warnings / Skips & Notes |
| :---: | :--- | :--- | :--- | :--- | :--- |
| **1** | Phase 5 Step 1 Security & Privacy Hardening | `python -m pytest backend/tests/test_phase5_security_hardening.py -v` | Unsandboxed (`BypassSandbox`) after sandbox `TestClient` block | **16 passed (14.88s)**, Exit `0` | 1 `StarletteDeprecationWarning`. Verified 5-role child projections, 403 isolation, minimal Admin-only `/api/auth/users`, Teacher/Therapist workflows, log/error sanitization, CORS/prod validation, security headers, and rate limiting. |
| **2** | Phase 4.6 Synthetic Backup & 500-Session Benchmark | `python -m pytest backend/tests/test_phase4_step6_qa_validation.py -v -rs` | Sandbox | **2 passed (9.02s)**, Exit `0` | None. |
| **3** | Phase 4.5 JSON Concurrency Hardening | `python -m pytest backend/tests/test_phase4_database_concurrency.py -v` | Sandbox | **11 passed (1.34s)**, Exit `0` | None. |
| **4** | Phase 4 Step 1 Activity Session Foundation | `python -m pytest backend/tests/test_phase4_activity_tracking.py -v` | Sandbox | **39 passed, 1 skipped (1.53s)**, Exit `0` | `test_symlink_pointing_to_live_file_blocked` skipped on Windows (`WinError 1314`: privilege not held); `test_resolved_realpath_symlink_target_blocked` passed. |
| **5** | Phase 1 Core Backend & Adaptive Engine | `python -m pytest backend/tests/test_backend.py -v` | Sandbox | **24 passed, 2 skipped (5.21s)**, Exit `0` | `test_authenticated_children_endpoint` and `test_student_data_isolation` skipped without live Firebase service credentials (`GOOGLE_APPLICATION_CREDENTIALS`/`FIREBASE_*`); emulator path tested in Suite #7. |
| **6** | Phase 2 + Phase 3 + Phase 4 Step 2 & Step 5 API Regressions | `python -m pytest backend/tests/test_phase2_learner_management.py backend/tests/test_phase3_provisioning_and_assignments.py backend/tests/test_phase4_activity_session_api.py backend/tests/test_phase4_reporting.py -v -rs` | Unsandboxed (`BypassSandbox`) after sandbox `TestClient` block | **89 passed (17.34s)**, Exit `0` | Breakdown: Phase 2 (`51 passed`), Phase 3 (`11 passed`), Phase 4 Step 2 API (`18 passed`), Phase 4 Step 5 Reporting (`9 passed`). 1 `StarletteDeprecationWarning`. |
| **7** | Phase 3 Firebase Auth & Firestore Rules Emulator | `firebase.cmd emulators:exec --project demo-nirmaan-dev "python -m pytest backend/tests/test_phase3_firebase_emulator.py -v"` | Unsandboxed (`BypassSandbox`; port 4400 blocked in sandbox) | **2 passed (16.64s)**, Exit `0` | 1 `StarletteDeprecationWarning`. |
| **8** | Phase 4 Step 3 Frontend Activity Session Service | `node --test frontend/tests/phase4_activity_session.test.mjs` | Sandbox | **12 passed, 0 failed (1475.6ms)**, Exit `0` | None. |
| **9** | Phase 4 Step 4 Frontend Six-Game Tests | `node --test frontend/tests/phase4_games.test.mjs` | Sandbox | **11 passed, 0 failed (2106.2ms)**, Exit `0` | None. |
| **10** | Phase 4 Step 5 Frontend Dashboard Tests | `node --test frontend/tests/phase4_dashboards.test.mjs` | Sandbox | **5 passed, 0 failed (1658.9ms)**, Exit `0` | None. |
| **11** | Frontend Vite Production Build | `npm.cmd --prefix frontend run build` | Sandbox | **1,947 modules built in 8.41s**, Exit `0` | Chunk-size informational warning (`index-6_HlTntl.js`: `1,240.13 kB`; gzip `314.54 kB`). |

Live data SHA-256 verification after all Phase 5 Step 1 edits and tests:
- `backend/app/data/nirmaan_store.json` (`208,452` bytes): `41CF372FA53615484AD3C1533CFAE7F6A77FEA53D01AE67BD84C869EF8670027` (unchanged)
- `backend/app/data/firebase_uid_map.json` (`964` bytes): `2BA6253F684A2E93D21AB64BAE0201633D5904DBD69B417C5E83EB310EBF7677` (unchanged)



---

## Phase 5, Step 1.2 — Security Audit Findings Remediation & Final Closure

**Status:** **REMEDIATED & VERIFIED (Single-Process / Controlled Staging Scope)**  
**Branch:** `feature/admin-approval-phase2`

### 1. Remediated Step 1.1 Conditions

1. **Admin User Directory & Guardian Email Compatibility (`routes.py`, `AdminDashboard.jsx`, `ChildAuthStatusModal.jsx`, `LearnerManagementSection.jsx`):**
   - `GET /api/auth/users` remains Admin-only and free of email PII.
   - `GET /api/admin/provisioning-status/{child_id}` resolves `linked_parent_email` strictly for the child's linked `parent_id` (role `PARENT`) and returns it exclusively to `ADMIN`.
   - `AdminDashboard.jsx` removed the obsolete `Email` column/cell from the User Accounts & Roles table; `LearnerManagementSection.jsx` stops reading `.email` from `/api/auth/users` and uses `guardian_notification_email`; `ChildAuthStatusModal.jsx` reads `guardian_notification_email` with `data?.linked_parent_email` fallback.
2. **Rate Limiter Memory Bounding (`backend/app/main.py`):**
   - Replaced `defaultdict(deque)` with explicit managed storage in `SlidingWindowRateLimiter`, evicting expired empty buckets cleanly and enforcing bounded bucket capacity (`max_buckets=10000` / `NIRMAAN_RATE_LIMIT_MAX_BUCKETS`).
   - Documented explicitly as **process-local only** (multi-worker / multi-replica deployments still require Redis, API Gateway, or WAF shared rate limiting).
3. **HTTP Request Body Size Protection (`backend/app/main.py`):**
   - Added pure ASGI `RequestBodyLimitMiddleware` with configurable `NIRMAAN_MAX_REQUEST_BODY_BYTES` (default `2097152` = 2 MiB), upfront `Content-Length` validation (`413` on oversized, `400` on invalid), streaming byte-count enforcement across chunked/understated requests without buffering, and `_RequestBodyTooLarge(HTTPException)` + downstream fallback interception returning HTTP `413` with security headers (`OPTIONS`, `/`, `/health`, `/dist` exempted).
4. **Staging CORS Consistency (`backend/app/services/environment.py`):**
   - Enforced `https://` and non-loopback origin rules in `resolve_cors_origins()` for both `production` and `staging`, with isolated `NIRMAAN_ALLOW_LOCAL_STAGING_HTTP=true` opt-in allowed strictly for loopback `http://localhost` / `http://127.0.0.1` in `staging` only.
5. **Structured Database Logging Cleanup (`backend/app/services/database.py`):**
   - Replaced all `print()` calls in `database.py` with structured `nirmaan.db` `logger` calls logging only `error_type` / counts (zero PII, tokens, or clinical notes). Verified zero `\bprint\(` occurrences remain across `database.py`, `routes.py`, `admin_approval.py`, and `main.py`.

### 2. Step 1.2 Verification Results (Post-Final-Edit)

| Suite / Check | Result | Notes |
|---|---|---|
| `backend/tests/test_phase5_security_hardening.py` (`BypassSandbox`) | **21 passed, 0 failed, 0 skipped** | `15.37s`, exit code `0` (`TestClient` socketpair requires unsandboxed run on Windows) |
| `backend/tests/test_backend.py`, `test_phase4_activity_tracking.py`, `test_phase4_database_concurrency.py`, `test_phase4_step6_qa_validation.py` | **76 passed, 3 skipped, 0 failed** | `21.04s`, exit code `0`; skips: 2 live Firebase cred tests, 1 Windows elevated symlink test (`WinError 1314`) |
| `backend/tests/test_phase2_learner_management.py`, `test_phase3_provisioning_and_assignments.py`, `test_phase4_activity_session_api.py`, `test_phase4_reporting.py` (`BypassSandbox`) | **89 passed, 0 skipped, 0 failed** | `17.84s`, exit code `0` |
| `backend/tests/test_phase3_firebase_emulator.py` (`firebase emulators:exec`, `BypassSandbox`) | **2 passed, 0 failed, 0 skipped** | `16.38s`, exit code `0`; Auth + Firestore Emulators |
| `frontend/tests/phase4_activity_session.test.mjs`, `phase4_games.test.mjs`, `phase4_dashboards.test.mjs` | **28 passed, 0 failed, 0 skipped** | `2468.3929ms`, exit code `0` |
| `npm.cmd --prefix frontend run build` | **PASS** | `1947` modules, `9.77s`, exit code `0` |
| Live JSON Integrity Check (`nirmaan_store.json`, `firebase_uid_map.json`) | **PASS** | Hashes & sizes unchanged (`208452` bytes / `964` bytes), `synthetic_markers_found: []` |
| Live Browser Edge E2E (`run_phase3_edge_e2e.py`, `run_phase4_edge_e2e.py`, `run_phase4_step5_edge_e2e.py`) | **NOT TESTED** | Not re-run in Step 1.2 |

---

## Phase 5, Step 2B-1 — Repository Abstraction & JSON Backend Compatibility QA Update

**Branch:** `feature/admin-approval-phase2`
**Active Persistence Backend:** `json` (`JsonDatabaseRepository`; PostgreSQL backend remains unimplemented and is **NOT** enabled in this phase).

### Verified Refactoring Scope

- Added [`backend/app/services/repository.py`](file:///c:/Users/jatin/OneDrive/Desktop/NIRMANN%20-%20Copy/backend/app/services/repository.py), [`backend/app/services/json_repository.py`](file:///c:/Users/jatin/OneDrive/Desktop/NIRMANN%20-%20Copy/backend/app/services/json_repository.py), and [`backend/app/services/db_factory.py`](file:///c:/Users/jatin/OneDrive/Desktop/NIRMANN%20-%20Copy/backend/app/services/db_factory.py).
- Refactored `backend/app/api/routes.py`, `backend/app/services/admin_approval.py`, `backend/app/services/child_provisioning.py`, `backend/app/services/reporting.py`, and `backend/app/services/session_tracker.py` to access persistence strictly through `DatabaseRepository` (`AST` verified: zero direct collection/lock accesses outside `database.py` and `json_repository.py`).

### Step 2B-1 Verification Results (Post-Final-Edit)

| Suite / Check | Result | Notes |
|---|---|---|
| `backend/tests/test_phase5_repository_compatibility.py` + `test_backend.py` + `test_phase4_activity_tracking.py` + `test_phase4_database_concurrency.py` + `test_phase4_step6_qa_validation.py` | **85 passed, 3 skipped, 0 failed** | `19.19s`, exit `0` (`9` new repository compatibility/isolation tests passed; skips: `2` live Firebase credential tests, `1` Windows elevated symlink test `WinError 1314`) |
| `backend/tests/test_phase2_learner_management.py`, `test_phase3_provisioning_and_assignments.py`, `test_phase4_activity_session_api.py`, `test_phase4_reporting.py`, `test_phase5_security_hardening.py` (`BypassSandbox`) | **110 passed, 0 skipped, 0 failed** | `19.19s`, exit `0`, 1 `StarletteDeprecationWarning` (`TestClient` socketpair requires unsandboxed run on Windows) |
| `backend/tests/test_phase3_firebase_emulator.py` | **2 skipped** | `4.91s`, exit `0` (`firebase.cmd` CLI not installed in current host PATH; not executed against live emulators in Step 2B-1) |
| `frontend/tests/phase4_activity_session.test.mjs`, `phase4_games.test.mjs`, `phase4_dashboards.test.mjs` | **28 passed, 0 failed, 0 skipped** | `2280.3406ms`, exit `0` |
| `npm.cmd --prefix frontend run build` | **PASS** | `1947` modules built in `10.16s`, exit `0` (chunk-size warning only; re-verified prior to Step 2B-1 Python test/doc edits — zero `frontend/src/` changes in Step 2B-1) |
| Live JSON Integrity Check (`nirmaan_store.json`, `firebase_uid_map.json`) | **PASS** | SHA-256 & byte sizes unchanged: `41CF372FA53615484AD3C1533CFAE7F6A77FEA53D01AE67BD84C869EF8670027` (`208452` bytes) and `2BA6253F684A2E93D21AB64BAE0201633D5904DBD69B417C5E83EB310EBF7677` (`964` bytes) |
| Live Browser Edge E2E | **NOT TESTED** | Not re-run in Step 2B-1 |

---

## Phase 5, Step 2B-2 — PostgreSQL Foundation & Initial Schema Migration QA Report

**Branch:** `feature/admin-approval-phase2`
**Active Runtime Backend:** `json` (`JsonDatabaseRepository`; `NIRMAAN_DB_BACKEND=postgresql` remains fail-closed `NotImplementedError`; **PostgreSQL data migration / ETL / repository adapter NOT yet implemented**).

### 1. Step 2B-2 Scope & Verification Summary

- **Approved Stack (`Q1–Q4 Option A`):** Single-centre initial schema, all `17` Child IDs preserved (no merge/deactivation), SQLAlchemy 2.0 Core (`2.0.38`) + `psycopg[binary]` (`3.3.8`) + Alembic (`1.20.1`), `baseline_assessments.recommendation_ids` preserved in `JSONB`.
- **Schema & Security Artifacts Verified:**
  - Config/TLS/pool/redaction (`postgres_config.py`), SQLAlchemy Core 16-table `metadata` (`postgres_schema.py`), Alembic reversible DDL (`0001_initial_nirmaan_schema.py`), and least-privilege SQL role templates (`backend/db/roles/01_provision_roles.sql`, `02_grant_privileges.sql`).
  - Zero `content_banks` table, zero `activity_sessions.attempt_id`, zero `attempts.score`, canonical `attempts.session_id` FK, append-only triggers `trg_audit_logs_append_only` & `trg_assignment_history_append_only`.

### 2. Step 2B-2 Verification Results

| Suite / Check | Status | Result / Notes |
|---|---|---|
| PostgreSQL Config, Security/TLS, SQLAlchemy DDL Compilation, Alembic `--sql` Upgrade/Downgrade, Role Templates (`test_phase5_postgres_foundation.py`) | **PASS** *(static & unit)* | `15 passed, 0 failed` (config/credential/pool rejections, TLS enforcement, secret redaction, 16-table PostgreSQL DDL compile, Alembic offline `--sql` upgrade & reverse downgrade, role templates) |
| Live Disposable PostgreSQL Integration (`TestDisposablePostgresMigrationIntegration` in `test_phase5_postgres_foundation.py`) | **BLOCKED** (`1 skipped`) | Host has no local PostgreSQL binary, service, Docker instance, or `NIRMAAN_TEST_POSTGRES_URL` (`psql`/port `5432` unavailable). SQLite was **not** substituted as PostgreSQL proof. |
| Sandbox Backend Suites (`test_phase5_repository_compatibility.py`, `test_backend.py`, `test_phase4_activity_tracking.py`, `test_phase4_database_concurrency.py`, `test_phase4_step6_qa_validation.py`) | **PASS** | Combined with `test_phase5_postgres_foundation.py`: `102 passed, 4 skipped, 0 failed` (`19.05s`, exit `0`; skips: `1` BLOCKED PG test, `2` live Firebase cred tests, `1` Windows `WinError 1314` symlink test) |
| `TestClient` API Suites (`test_phase2_learner_management.py`, `test_phase3_provisioning_and_assignments.py`, `test_phase4_activity_session_api.py`, `test_phase4_reporting.py`, `test_phase5_security_hardening.py` via `BypassSandbox`) | **PASS** | `110 passed, 0 skipped, 0 failed` (`20.91s`, exit `0`) |
| Firebase Emulator Suite (`test_phase3_firebase_emulator.py` via `BypassSandbox`) | **PASS** | `2 passed, 0 skipped, 0 failed` (`20.34s`, exit `0`) |
| Frontend Node Suites (`phase4_activity_session.test.mjs`, `phase4_games.test.mjs`, `phase4_dashboards.test.mjs`) | **PASS** | `28 passed, 0 failed, 0 skipped` (`2380.5084ms`, exit `0`) |
| Frontend Vite Production Build (`npm.cmd --prefix frontend run build`) | **PASS** | `1,947` modules built in `10.50s`, exit `0` |
| Live JSON Integrity Check (`nirmaan_store.json`, `firebase_uid_map.json`) | **PASS** | `208452` bytes / SHA-256 `41CF372FA53615484AD3C1533CFAE7F6A77FEA53D01AE67BD84C869EF8670027` and `964` bytes / SHA-256 `2BA6253F684A2E93D21AB64BAE0201633D5904DBD69B417C5E83EB310EBF7677` (unchanged) |
| Live Browser Edge E2E | **NOT TESTED** | Not re-run in Step 2B-2 |

---

## Phase 5, Step 2B-2.2 — Disposable PostgreSQL 16 Live Verification QA Report

**Branch:** `feature/admin-approval-phase2`
**Active Runtime Backend:** `json` (`NIRMAAN_DB_BACKEND=json`; JSON persistence remains active runtime and live JSON files are untouched).
**Temporary Server Scope:** Disposable local `PostgreSQL 16.13` (`127.0.0.1:55432`) initialized with ephemeral non-persisted secrets in `%TEMP%\nirmaan_pg16`, dropped (`DROP DATABASE IF EXISTS nirmaan_disposable_test`), stopped (`0` `postgres.exe` processes remaining), and directory wiped (`Test-Path` = `False`).

### Step 2B-2.2 Verification Results

| Suite / Check | Status | Result / Notes |
|---|---|---|
| Live PostgreSQL 16.13 Migration, System Catalog, Constraints, Indexes, Triggers, Role Privileges, Synthetic Data & Atomic Rollback (`test_phase5_postgres_foundation.py`) | **PASS** | **`19 passed, 0 skipped, 0 failed`** (`6.07s`, exit `0`). Verified `01_provision_roles.sql`, `alembic upgrade head` (`0001_initial_nirmaan_schema (head)`) as `nirmaan_migrator`, `02_grant_privileges.sql`, `nirmaan_app`/`nirmaan_readonly` ACLs, non-superuser `trg_audit_logs_append_only` & `trg_assignment_history_append_only` blocks, all `16` tables + partial indexes + duplicate learner cluster preservation + `(session_id, event_id)` dedup + rollback, `downgrade base` -> re-`upgrade head`, and populated `downgrade base`. |
| Sandbox Backend Suites without live PG env (`test_phase5_postgres_foundation.py`, `test_phase5_repository_compatibility.py`, `test_backend.py`, `test_phase4_activity_tracking.py`, `test_phase4_database_concurrency.py`, `test_phase4_step6_qa_validation.py`) | **PASS** | **`102 passed, 6 skipped, 0 failed`** (`19.82s`, exit `0`; skips: `3` live-PG tests cleanly skipped when `NIRMAAN_TEST_POSTGRES_URL` is unset, `2` live Firebase credential tests, `1` Windows `WinError 1314` symlink test) |
| `TestClient` API Suites (`test_phase2_learner_management.py`, `test_phase3_provisioning_and_assignments.py`, `test_phase4_activity_session_api.py`, `test_phase4_reporting.py`, `test_phase5_security_hardening.py` via `BypassSandbox`) | **PASS** | **`110 passed, 0 skipped, 0 failed`** (`21.35s`, exit `0`) |
| Firebase Auth & Firestore Emulator Suite (`test_phase3_firebase_emulator.py` via `BypassSandbox`) | **PASS** | **`2 passed, 0 skipped, 0 failed`** (`15.17s`, exit `0`) |
| Frontend Node Suites (`phase4_activity_session.test.mjs`, `phase4_games.test.mjs`, `phase4_dashboards.test.mjs`) | **PASS** | **`28 passed, 0 failed, 0 skipped`** (`2477.143ms`, exit `0`) |
| Frontend Vite Production Build (`npm.cmd --prefix frontend run build`) | **PASS** | `1,947` modules built in `10.84s`, exit `0` |
| Disposable PostgreSQL 16 Cleanup & Live JSON Integrity Check | **PASS** | `nirmaan_disposable_test` dropped (`0` rows), server stopped (`0` `postgres.exe`), `%TEMP%\nirmaan_pg16` removed (`False`), `nirmaan_store.json` (`208452` bytes) & `firebase_uid_map.json` (`964` bytes) SHA-256 unchanged. |
| Live Browser Edge E2E | **NOT TESTED** | Not re-run in Step 2B-2.2 (no frontend runtime code modified) |

---

## Phase 5, Step 2B-3B — PostgreSQL Repository Adapter & Synthetic Parity QA Report

**Branch:** `feature/admin-approval-phase2`
**Active Runtime Backend:** `json` (`NIRMAAN_DB_BACKEND` unset / `get_active_backend_name() == 'json'`; live `nirmaan_store.json` and `firebase_uid_map.json` remain untouched).
**Temporary Server Scope:** Disposable local `PostgreSQL 16.13` (`127.0.0.1:55432`) provisioned with `01_provision_roles.sql`, migrated (`alembic upgrade head`) under `nirmaan_migrator`, granted least-privilege ACLs (`02_grant_privileges.sql`), tested under `nirmaan_app`, then dropped (`nirmaan_disposable_test`), stopped, and `%TEMP%\nirmaan_pg16` wiped (`CLEANUP_ROOT_EXISTS=False`, `0` running `postgres` processes).

### Step 2B-3B Verification Results (Post-Final-Edit)

| Suite / Check | Status | Result / Notes |
|---|---|---|
| Live PostgreSQL 16.13 Repository & Foundation Suites (`test_phase5_postgres_repository.py` + `test_phase5_postgres_foundation.py` via `run_pg_tests.py`, `BypassSandbox`) | **PASS** | **`25 passed, 0 skipped, 0 failed`** (`27.21s`, exit `0`; `6/6` in `test_phase5_postgres_repository.py` + `19/19` in `test_phase5_postgres_foundation.py`). Verified `DatabaseRepository` Protocol compliance, full JSON-vs-PG workflow + OpenCV + multi-role/admin-overview report parity, `SELECT ... FOR UPDATE` / advisory lock / atomic rollback + `nirmaan_app` append-only trigger & ACL blocks, and FastAPI PG E2E lifecycle (`_PG_REPO_CACHE` pool disposal). |
| Sandbox Backend Suites without live PG env (`test_phase5_postgres_foundation.py`, `test_phase5_repository_compatibility.py`, `test_backend.py`, `test_phase4_activity_tracking.py`, `test_phase4_database_concurrency.py`, `test_phase4_step6_qa_validation.py`) | **PASS** | **`102 passed, 6 skipped, 0 failed`** (`24.63s`, exit `0`; skips: `3` live-PG tests cleanly gated off when `NIRMAAN_TEST_POSTGRES_URL` unset, `2` live Firebase credential tests, `1` Windows `WinError 1314` symlink test). |
| FastAPI `TestClient` API + Step 2B-3B Unit Suites (`test_phase5_postgres_repository.py`, `test_phase2_learner_management.py`, `test_phase3_provisioning_and_assignments.py`, `test_phase4_activity_session_api.py`, `test_phase4_reporting.py`, `test_phase5_security_hardening.py` via `BypassSandbox`) | **PASS** | **`113 passed, 3 skipped, 0 failed`** (`23.70s`, exit `0`; `3` live-PG tests cleanly skipped when `NIRMAAN_TEST_POSTGRES_URL` unset — verified separately in `run_pg_tests.py` above). |
| Firebase Auth & Firestore Emulator Suite (`test_phase3_firebase_emulator.py` via `BypassSandbox`) | **SKIPPED** | **`2 skipped`** (`14.07s`, exit `0`; `firebase.cmd` CLI not present on host PATH / emulators not running). |
| Frontend Node Suites (`phase4_activity_session.test.mjs`, `phase4_games.test.mjs`, `phase4_dashboards.test.mjs`) | **PASS** | **`28 passed, 0 failed, 0 skipped`** (`2552.6734ms`, exit `0`). |
| Frontend Vite Production Build (`npm.cmd --prefix frontend run build`) | **PASS** | `1,947` modules built in `9.61s`, exit `0`. |
| Disposable PostgreSQL 16 Cleanup & Live JSON Integrity Check | **PASS** | `%TEMP%\nirmaan_pg16` removed (`False`), `0` `postgres` processes, `nirmaan_store.json` (`208452` bytes) SHA-256 `41CF372FA53615484AD3C1533CFAE7F6A77FEA53D01AE67BD84C869EF8670027` & `firebase_uid_map.json` (`964` bytes) SHA-256 `2BA6253F684A2E93D21AB64BAE0201633D5904DBD69B417C5E83EB310EBF7677` unchanged. |
| Live Browser Edge E2E | **NOT TESTED** | Not re-run in Step 2B-3B (no frontend runtime code modified). |
