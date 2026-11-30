# NIRMAAN — Controlled Deployment Readiness & PostgreSQL Architecture Plan (Phase 4, Step 6)

**Status:** Pre-Staging Preparation (NO public/staging/production deployment executed in Phase 4 Step 6).  
**Control Source:** Aligned with Project Nirmaan authoritative specifications (`backend/app/models/schemas.py`, `backend/app/services/database.py`, `backend/app/services/environment.py`, `firestore.rules`).

---

## 1. Environment Matrix: Development vs. Staging vs. Production

| Dimension | Local / Development (Current) | Controlled Staging (Planned) | Centre Production (Blocked Until Approved) |
| :--- | :--- | :--- | :--- |
| **Status** | **READY / VERIFIED** | **PRE-REQUISITE ITEMS PENDING** | **NO-GO (BLOCKED)** |
| **Firebase Project** | `demo-nirmaan-dev` via Firebase Auth (`:9099`) & Firestore (`:8080`) Emulators (`firebase.json`). | Isolated dedicated staging Firebase project (separate from production, never using `demo-*`). | Dedicated production Firebase project managed by the rehabilitation centre. |
| **Persistence Engine** | Single-process JSON (`nirmaan_store.json`, `firebase_uid_map.json`) with `RLock` + atomic temp-file replacement (`database.py`). | **Target:** Managed PostgreSQL 15+ (can start synthetic soak against JSON only in single-worker mode, **must** migrate to PostgreSQL before multi-user staging concurrency). | **Mandatory:** Managed PostgreSQL 15+ (primary/standby HA, encrypted at rest, automated PITR snapshots). |
| **Worker Topology** | Single `uvicorn` process (`127.0.0.1:8000`) + Vite dev server (`127.0.0.1:5173`). | Multi-worker container/VM (`uvicorn --workers >= 2` behind TLS proxy) **only after** PostgreSQL migration. | Multi-replica container service behind HTTPS WAF/Load Balancer (autoscaling only with PostgreSQL). |
| **Provisioning & Email** | Mock `EmailDeliveryAdapter.mock_outbox`; `NIRMAAN_ALLOW_REAL_PROVISIONING` disabled. | Centre-owned staging subdomain (`@staging.<centre-domain>`) + verified transactional email provider + `NIRMAAN_ALLOW_REAL_PROVISIONING=true`. | Centre-owned domain with verified SPF, DKIM, DMARC + transactional email provider + secret manager credentials. |
| **Data Policy** | Synthetic learner/staff data only (`@nirmaan.local` blocked for real provisioning). | Synthetic staging test data **only** (never copy live children into staging). | Real centre learner/staff profiles under strict RBAC, encryption, and consent/retention policies. |

---

## 2. Hosting, Runtime, Network, Domain, Secrets & Observability Requirements

### A. Frontend & Backend Hosting Architecture
- **Frontend (`frontend/dist`):** Static React/Vite bundle deployed on Vercel (or equivalent CDN) with strict `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Strict-Transport-Security`.
- **Backend (`backend/app/main.py`):** **Do NOT deploy `database.py` JSON mode on serverless functions (e.g., Vercel Python serverless) or multi-worker containers.** Host FastAPI on an always-on container/VM service (`uvicorn` / `gunicorn`) connected over private TLS networking to Managed PostgreSQL.
- **CORS (`ALLOWED_ORIGINS` — Implemented in `environment.py` / `main.py`):** `resolve_cors_origins()` and `validate_runtime_configuration()` reject `*` wildcard CORS in all environments, restrict `allow_headers` to `["Authorization", "Content-Type", "Accept"]`, and in `staging`/`production` fail closed unless explicit non-localhost HTTPS origin(s) are configured.

### B. Domain, DNS & Email Verification Prerequisites
Before `NIRMAAN_ALLOW_REAL_PROVISIONING=true` is enabled (`backend/app/services/environment.py`):
1. Register centre-owned domain (e.g., `nirmaan.centrename.org`).
2. Configure **SPF**, **DKIM**, and **DMARC** (`p=quarantine` -> `p=reject`) DNS records for transactional activation/recovery email sender.
3. Configure HTTPS/TLS 1.2+ certificates for frontend (`app.<domain>`) and API (`api.<domain>`).
4. Set `NIRMAAN_LEARNER_EMAIL_DOMAIN`, transactional provider credentials (`SMTP` / API provider), and `NIRMAAN_ALLOW_REAL_PROVISIONING=true` exclusively in staging/production environment secrets.

### C. Secrets & Credentials Handling
- Never commit `backend/service-account.json`, `.env`, private keys, or real centre user backups to Git.
- Store Firebase Admin service account JSON/credentials, PostgreSQL DSN, and transactional email API keys in a managed Secret Manager (GCP Secret Manager / cloud KMS env injection) with least-privilege IAM roles and rotation schedules.
- **Implemented (Phase 5 Step 1):** `validate_runtime_configuration()` (`backend/app/services/environment.py`) distinguishes `development`/`local`/`emulator` from `staging`/`production` and fails closed on startup if Firebase Admin credentials are missing, Firebase emulators are enabled, or `demo-*` project IDs are configured in `staging`/`production`.

### D. Monitoring, Rate Limiting & Audit Retention
- **Implemented (Phase 5 Step 1):** FastAPI middleware in `backend/app/main.py` applies response security headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, `Content-Security-Policy`, `Cache-Control: no-store` on `/api/*`, HSTS in staging/production/HTTPS) and configurable `SlidingWindowRateLimiter` (preserving dev/emulator traffic; ignores `X-Forwarded-For` unless `NIRMAAN_TRUST_PROXY_HEADERS=true`). Edge WAF/load-balancer rate limits and request body size limits remain required before production.
- **Implemented (Phase 5 Step 1):** `routes.py`, `admin_approval.py`, and `main.py` use structured Python `logging` (`nirmaan.*`) without child names, DOB, guardian contacts, clinical notes, passwords, activation links, or raw tokens, and sanitize client HTTP exception details.
- Alert on: HTTP `5xx` spikes, `401/403` bursts, `ConcurrentDatabaseWriteError`, PostgreSQL connection saturation, disk/DB quota > 75%, and `email_delivery` failures.
- **Audit Retention:** Preserve `audit_logs` (`AuditLogRecord` with `OperationalAuditReason` codes) and longitudinal `activity_sessions` / `attempts` / `assessments` in append-only tables with documented centre retention/anonymization/deletion workflows.

---

## 3. PostgreSQL Migration Design (Required Before Production / Multi-Worker Staging)

Mapped directly from the current persisted entities in `backend/app/services/database.py` (`_save_to_disk`) and `backend/app/models/schemas.py`.

### A. Conceptual Entity-Relationship Diagram

```mermaid
erDiagram
    USERS ||--o{ FIREBASE_UID_MAP : maps
    USERS ||--o{ CHILD_PROFILES : "assigned as teacher/therapist/parent"
    CHILD_PROFILES ||--o{ CHILD_GOALS : has
    CHILD_PROFILES ||--o{ CHILD_ASSIGNMENTS : receives
    CHILD_PROFILES ||--o{ ASSIGNMENT_HISTORY : records
    CHILD_GOALS ||--o{ CHILD_ASSIGNMENTS : "optionally linked"
    CHILD_PROFILES ||--o{ ACTIVITY_SESSIONS : performs
    CHILD_ASSIGNMENTS ||--o{ ACTIVITY_SESSIONS : tracks
    ACTIVITY_SESSIONS ||--o| ATTEMPTS : "produces on COMPLETED"
    CHILD_PROFILES ||--o{ ATTEMPTS : accumulates
    ATTEMPTS ||--o{ ADAPTIVE_RECOMMENDATIONS : triggers
    CHILD_PROFILES ||--o{ ADAPTIVE_RECOMMENDATIONS : receives
    CHILD_PROFILES ||--o{ ASSESSMENTS : receives
    ATTEMPTS ||--o{ ASSESSMENTS : "optional attempt ref"
    CHILD_PROFILES ||--o{ BASELINE_ASSESSMENTS : starts_with
    CHILD_PROFILES ||--o{ PROVISIONING_OPERATIONS : journals
    AUDIT_LOGS }o--|| USERS : "acted by"
```

### B. Target Relational Tables, Primary/Foreign Keys & Indexes

1. **`users`** (from `User` / `registered_users`)
   - `user_id TEXT PRIMARY KEY`, `full_name TEXT NOT NULL`, `email TEXT NOT NULL`, `role TEXT NOT NULL CHECK (role IN ('child','teacher','therapist','parent','admin'))`, `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`.
   - Index: `UNIQUE INDEX idx_users_email ON users (lower(email))`.

2. **`firebase_uid_map`** (from `firebase_uid_map.json`)
   - `firebase_uid TEXT PRIMARY KEY`, `nirmaan_user_id TEXT NOT NULL UNIQUE REFERENCES users(user_id) ON DELETE RESTRICT`, `bound_at TIMESTAMPTZ NOT NULL DEFAULT now()`.

3. **`child_profiles`** (from `ChildProfile`)
   - `child_id TEXT PRIMARY KEY`, `name TEXT NOT NULL`, `normalized_name TEXT NOT NULL`, `age INTEGER NOT NULL`, `dob DATE`, `support_context JSONB NOT NULL DEFAULT '[]'`, `strengths JSONB NOT NULL DEFAULT '[]'`, `difficulties JSONB NOT NULL DEFAULT '[]'`, `interests JSONB NOT NULL DEFAULT '[]'`, `teacher_id TEXT REFERENCES users(user_id)`, `therapist_id TEXT REFERENCES users(user_id)`, `parent_id TEXT REFERENCES users(user_id)`, `guardian_contact TEXT`, `guardian_notification_email TEXT`, `learner_login_email TEXT`, `initial_observations TEXT`, `baseline_status TEXT NOT NULL DEFAULT 'PENDING'`, `is_active BOOLEAN NOT NULL DEFAULT true`, `auth_provisioning_state TEXT NOT NULL DEFAULT 'NOT_PROVISIONED'`, `auth_suspended BOOLEAN NOT NULL DEFAULT false`, `auth_suspended_at TIMESTAMPTZ`, `auth_suspended_by TEXT`, `auth_sync_pending_reason TEXT`, `created_by TEXT`, `created_at TIMESTAMPTZ`, `updated_by TEXT`, `updated_at TIMESTAMPTZ`, `deactivated_by TEXT`, `deactivated_at TIMESTAMPTZ`.
   - Indexes:
     - `UNIQUE INDEX uq_child_identity ON child_profiles (normalized_name, dob) WHERE dob IS NOT NULL`
     - `INDEX idx_child_staff ON child_profiles (teacher_id, therapist_id, parent_id, is_active)`

4. **`child_goals`** (normalized from `ChildProfile.goals: List[ChildGoal]`)
   - `goal_id TEXT PRIMARY KEY`, `child_id TEXT NOT NULL REFERENCES child_profiles(child_id) ON DELETE CASCADE`, `title TEXT NOT NULL`, `category TEXT NOT NULL`, `target_date DATE NOT NULL`, `status TEXT NOT NULL CHECK (status IN ('IN_PROGRESS','ACHIEVED','ON_HOLD'))`, `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`.
   - Index: `INDEX idx_goals_child ON child_goals (child_id, status)`.

5. **`child_assignments`** & **`assignment_history`** (normalized from `ChildProfile.active_assignments` & `ChildProfile.assignment_history`)
   - `child_assignments`: `assignment_id TEXT PRIMARY KEY`, `child_id TEXT NOT NULL REFERENCES child_profiles(child_id) ON DELETE CASCADE`, `activity_id TEXT NOT NULL`, `level TEXT NOT NULL`, `sub_level TEXT`, `goal_id TEXT REFERENCES child_goals(goal_id) ON DELETE SET NULL`, `status TEXT NOT NULL CHECK (status IN ('ACTIVE','PAUSED','COMPLETED','REMOVED'))`, `source TEXT NOT NULL`, `source_recommendation_id TEXT`, `updated_by TEXT`, `updated_at TIMESTAMPTZ NOT NULL`.
   - `UNIQUE INDEX uq_active_child_activity ON child_assignments (child_id, activity_id)` (preserves current per-activity assignment upsert semantics while history rows preserve every past change).
   - `assignment_history` (append-only): `history_id TEXT PRIMARY KEY`, `child_id TEXT NOT NULL REFERENCES child_profiles(child_id) ON DELETE CASCADE`, `assignment_id TEXT NOT NULL`, `activity_id TEXT NOT NULL`, `action TEXT NOT NULL`, `previous_state JSONB`, `new_state JSONB`, `changed_by TEXT`, `changed_at TIMESTAMPTZ NOT NULL`.

6. **`activity_sessions`** (from `ActivitySessionRecord`)
   - `session_id TEXT PRIMARY KEY`, `child_id TEXT NOT NULL REFERENCES child_profiles(child_id) ON DELETE RESTRICT`, `assignment_id TEXT`, `activity_id TEXT NOT NULL`, `level TEXT NOT NULL`, `sub_level TEXT`, `status TEXT NOT NULL CHECK (status IN ('STARTED','IN_PROGRESS','COMPLETED','ABANDONED','INTERRUPTED'))`, `started_at TIMESTAMPTZ NOT NULL`, `last_activity_at TIMESTAMPTZ NOT NULL`, `last_heartbeat_at TIMESTAMPTZ`, `completed_at TIMESTAMPTZ`, `duration_seconds DOUBLE PRECISION NOT NULL DEFAULT 0`, `elapsed_seconds DOUBLE PRECISION NOT NULL DEFAULT 0`, `steps_total INTEGER NOT NULL DEFAULT 0`, `steps_completed INTEGER NOT NULL DEFAULT 0`, `completion_percentage DOUBLE PRECISION NOT NULL DEFAULT 0`, `items_attempted INTEGER NOT NULL DEFAULT 0`, `items_correct INTEGER NOT NULL DEFAULT 0`, `items_incorrect INTEGER NOT NULL DEFAULT 0`, `retry_count INTEGER NOT NULL DEFAULT 0`, `score DOUBLE PRECISION`, `max_score DOUBLE PRECISION`, `accuracy DOUBLE PRECISION`, `error_patterns JSONB NOT NULL DEFAULT '[]'`, `interruption_reason TEXT`, `attempt_id TEXT`, `recommendation_id TEXT`, `activity_metrics JSONB NOT NULL DEFAULT '{}'`, `idempotency_key TEXT`, `created_at TIMESTAMPTZ NOT NULL`, `updated_at TIMESTAMPTZ NOT NULL`.
   - `session_processed_events` (dedup child table replacing unbounded `processed_event_ids` JSON array growth): `session_id TEXT REFERENCES activity_sessions(session_id) ON DELETE CASCADE`, `event_id TEXT NOT NULL`, `PRIMARY KEY (session_id, event_id)`.
   - Indexes:
     - `UNIQUE INDEX uq_session_idempotency ON activity_sessions (idempotency_key) WHERE idempotency_key IS NOT NULL`
     - `INDEX idx_sessions_child_started ON activity_sessions (child_id, started_at DESC)`
     - `INDEX idx_sessions_status_started ON activity_sessions (status, started_at DESC)`

7. **`attempts`** (from `AttemptRecord`)
   - `attempt_id TEXT PRIMARY KEY`, `child_id TEXT NOT NULL REFERENCES child_profiles(child_id) ON DELETE RESTRICT`, `session_id TEXT UNIQUE REFERENCES activity_sessions(session_id) ON DELETE RESTRICT`, `assignment_id TEXT`, `activity_id TEXT NOT NULL`, `skill TEXT NOT NULL`, `level TEXT NOT NULL`, `sub_level TEXT`, `accuracy DOUBLE PRECISION NOT NULL`, `time_spent_seconds DOUBLE PRECISION NOT NULL`, `attempts_count INTEGER NOT NULL`, `error_patterns JSONB NOT NULL DEFAULT '[]'`, `path_points JSONB`, `path_accuracy DOUBLE PRECISION`, `deviation_score DOUBLE PRECISION`, `notes TEXT`, `timestamp TIMESTAMPTZ NOT NULL`.
   - Indexes: `INDEX idx_attempts_child_ts ON attempts (child_id, timestamp DESC)`, `INDEX idx_attempts_child_skill ON attempts (child_id, skill, timestamp DESC)`.

8. **`adaptive_recommendations`** (from `AdaptiveRecommendation`)
   - `recommendation_id TEXT PRIMARY KEY`, `child_id TEXT NOT NULL REFERENCES child_profiles(child_id) ON DELETE RESTRICT`, `activity_id TEXT NOT NULL`, `skill TEXT NOT NULL`, `current_level TEXT NOT NULL`, `current_sub_level TEXT`, `recommended_action TEXT NOT NULL`, `target_level TEXT NOT NULL`, `target_sub_level TEXT`, `reason TEXT NOT NULL`, `metrics_summary JSONB NOT NULL`, `status TEXT NOT NULL CHECK (status IN ('PENDING_REVIEW','APPROVED','MODIFIED','REJECTED'))`, `reviewed_by TEXT REFERENCES users(user_id)`, `created_at TIMESTAMPTZ NOT NULL`, `reviewed_at TIMESTAMPTZ`.
   - Index: `INDEX idx_recs_child_status ON adaptive_recommendations (child_id, status, created_at DESC)`.

9. **`assessments`** (`AssessmentRubricRecord`) & **`baseline_assessments`** (`BaselineAssessmentRecord`)
   - Indexed by `(child_id, timestamp DESC)`, referencing `child_profiles(child_id)` and `users(user_id)` (plus nullable `attempt_id REFERENCES attempts(attempt_id)` on `assessments`).

10. **`provisioning_operations`** (`ProvisioningOperationRecord`)
    - `operation_id TEXT PRIMARY KEY`, `child_id TEXT NOT NULL REFERENCES child_profiles(child_id)`, `learner_login_email TEXT NOT NULL`, `firebase_uid TEXT`, `state TEXT NOT NULL`, `last_completed_step TEXT NOT NULL`, `idempotency_key TEXT NOT NULL`, `actor_user_id TEXT NOT NULL`, `attempt_count INTEGER NOT NULL DEFAULT 1`, `last_error_code TEXT`, `sync_pending_reason TEXT`, `created_at TIMESTAMPTZ NOT NULL`, `updated_at TIMESTAMPTZ NOT NULL`.

11. **`audit_logs`** (`AuditLogRecord`)
    - Append-only (`INSERT` only; revoke `UPDATE`/`DELETE` from app DB role): `audit_id TEXT PRIMARY KEY`, `timestamp TIMESTAMPTZ NOT NULL`, `actor_user_id TEXT NOT NULL`, `actor_role TEXT NOT NULL`, `action TEXT NOT NULL`, `target_type TEXT NOT NULL`, `target_id TEXT NOT NULL`, `changed_fields JSONB NOT NULL DEFAULT '[]'`, `assignment_changes JSONB`, `reason TEXT`.
    - Index: `INDEX idx_audit_ts ON audit_logs (timestamp DESC)`, `INDEX idx_audit_target ON audit_logs (target_id, timestamp DESC)`.

### C. Required Transaction Boundaries (Matching Current Atomic Semantics)
- **Session Start:** `BEGIN ... SELECT BY idempotency_key ... INSERT activity_sessions ON CONFLICT DO NOTHING ... COMMIT`.
- **Session Progress/Heartbeat:** `BEGIN ... SELECT session FOR UPDATE ... INSERT session_processed_events ON CONFLICT DO NOTHING` -> only apply counter/duration increments if `ROWCOUNT == 1` -> `UPDATE activity_sessions ... COMMIT`.
- **Atomic Session Completion:** `BEGIN ... SELECT session FOR UPDATE` (reject non-owner / already-terminal) -> compute OpenCV/adaptive metrics -> `INSERT attempts` -> `INSERT adaptive_recommendations` (if emitted) -> `UPDATE activity_sessions SET status='COMPLETED', attempt_id=..., recommendation_id=... ... COMMIT`. On any exception, full SQL `ROLLBACK` leaves zero orphaned attempt or recommendation.
- **Recommendation Approval Sync:** `BEGIN ... SELECT rec FOR UPDATE ... UPDATE adaptive_recommendations ... UPSERT child_assignments + INSERT assignment_history ... COMMIT`.

### D. JSON-to-PostgreSQL Migration, Parity Validation & Rollback Plan
1. **Freeze Writes:** Place existing JSON backend in maintenance read-only mode; take SHA-256 verified backup of `nirmaan_store.json` and `firebase_uid_map.json`.
2. **Idempotent ETL Script (Dry-Run + Live Load):** Transform JSON entities into normalized PostgreSQL schema inside a single transaction (preserving exact IDs, timestamps, `assignment_history`, `session_id <-> attempt_id` links, and `firebase_uid_map`).
3. **Dual Verification Gate:** Compare PostgreSQL vs. JSON counts per table, verify SHA-256 canonical exports, verify every `ActivitySessionRecord.attempt_id` and `ChildProfile` teacher/therapist/parent FK resolves cleanly, and run `build_child_report` & `build_admin_overview_report` parity diffs on every child (`0` metric delta).
4. **Cutover & Rollback:** Keep the pre-cutover SHA-256 verified JSON snapshot intact during staging/pilot burn-in. If parity/startup checks fail prior to new writes, repoint app service to read-only recovery / restored JSON snapshot; once live writes occur in PostgreSQL, rollback uses PostgreSQL point-in-time recovery (PITR) + verified pre-release backup.

---

## 4. Phased Controlled Rollout Checklist (Owner Approval Required Before Each Gate)

- [x] **Gate 0 — Local Development Verification (Completed):** All Phase 4.6 checks and Phase 5 Step 1 verification suites pass with zero live JSON mutation.
- [x] **Gate 1A — P1 Security & Privacy Hardening Patch (Completed — Phase 5 Step 1):** Role-scoped `/api/children*` projections (`ChildProfileProjection`), Admin-only minimal `/api/auth/users` (`UserDirectoryEntry`), structured safe logging & exception sanitization, strict CORS & fail-closed staging/production validation, security headers, and sliding-window rate limiting implemented and verified (`test_phase5_security_hardening.py`: 16 passed).
- [ ] **Gate 1B — PostgreSQL Migration (Pending Approval):** Implement and verify PostgreSQL backend parity tests (`NIRMAAN_DEPLOYMENT_READINESS.md` Section 3) before multi-worker Staging soak or Production deployment.
- [ ] **Gate 2 — Staging Provisioning & Email Prerequisites:** Stand up isolated staging Firebase project (non-demo), centre subdomain DNS (`SPF/DKIM/DMARC`), transactional email provider, and synthetic staging smoke test (`NIRMAAN_ALLOW_REAL_PROVISIONING=true` strictly on synthetic non-real test recipients).
- [ ] **Gate 3 — Staging Soak & Load Test:** Run multi-worker load test, Edge E2E against Staging URLs, backup/restore drill against Staging DB, and security header/TLS verification.
- [ ] **Gate 4 — Centre Pilot / Controlled Production Go-Live:** Explicit written approval from Project Owner and Rehabilitation Centre administrators before enrolling real learners or staff.


---

## Phase 5, Step 1.2 — Security Remediation Deployment Readiness Update

**Controlled Single-Process / Pilot Readiness:** **APPROVED FOR CONTROLLED SINGLE-WORKER STAGING** (subject to operational prerequisites below).

### Changes Verified in Step 1.2

- **Admin Compatibility Preserved Without Directory Email Exposure:** `GET /api/admin/provisioning-status/{child_id}` supplies `linked_parent_email` strictly to `ADMIN`, `GET /api/auth/users` remains email-free, and Admin frontend tables/modals no longer expect `.email` from the user directory.
- **Process-Local Bounded Rate Limiting:** `SlidingWindowRateLimiter` now evicts expired buckets and enforces `NIRMAAN_RATE_LIMIT_MAX_BUCKETS` (default `10000`) to prevent unbounded memory growth.
- **Streaming HTTP Request Body Size Limit:** `RequestBodyLimitMiddleware` enforces `NIRMAAN_MAX_REQUEST_BODY_BYTES` (default `2097152` = 2 MiB) across declared `Content-Length` headers and chunked/understated ASGI streams (`413` rejection without buffering oversized payloads).
- **Staging CORS Hardening:** `resolve_cors_origins()` now rejects non-HTTPS and loopback origins in both `staging` and `production` unless `NIRMAAN_ALLOW_LOCAL_STAGING_HTTP=true` is explicitly enabled in `staging` only.
- **Structured Persistence Logging:** `nirmaan.db` structured logging replaces raw `print()` output in `backend/app/services/database.py`.

### Remaining Blockers Before Multi-Worker / General Production Rollout

1. **Database Scalability (Deferred):** Single-process JSON file persistence (`nirmaan_store.json`) remains unsuitable for multi-worker WSGI/ASGI scaling without migration to PostgreSQL / managed transactional storage.
2. **Distributed Rate Limiting (Deferred):** `SlidingWindowRateLimiter` is process-local only; deploy shared Redis / API Gateway / WAF rate limiting before enabling multiple backend workers or replicas.
3. **Live Browser Edge E2E Post-Step 1.2:** Unit/API (`188` passed pytest cases across emulator + API + concurrency + security suites, `3` host/credential skips), Node (`28` passed), and Vite build succeeded after Step 1.2 edits; re-run live Edge E2E in staging pre-flight before opening controlled pilot access.
4. **Live Environment Configuration:** Populate real Firebase Admin SDK credentials, `ALLOWED_ORIGINS` (`https://...`), `NIRMAAN_ENV=staging|production`, and SMTP/provisioning secrets in the target environment (never in repository JSON files).

### Step 1.2 Rollback Reference

- All Step 1.2 changes are scoped cleanly to `backend/app/services/environment.py`, `backend/app/services/database.py`, `backend/app/api/routes.py`, `backend/app/main.py`, `frontend/src/components/admin/{AdminDashboard,ChildAuthStatusModal,LearnerManagementSection}.jsx`, and `backend/tests/test_phase5_security_hardening.py` with live JSON files untouched (`nirmaan_store.json` SHA-256 `41CF372FA53615484AD3C1533CFAE7F6A77FEA53D01AE67BD84C869EF8670027`, `firebase_uid_map.json` SHA-256 `2BA6253F684A2E93D21AB64BAE0201633D5904DBD69B417C5E83EB310EBF7677`).

---

## Phase 5, Step 2B-1 — Repository Abstraction Readiness Status

- **Backend Persistence Architecture:** Routes (`backend/app/api/routes.py`) and core services (`admin_approval.py`, `child_provisioning.py`, `reporting.py`, `session_tracker.py`) now depend on the `DatabaseRepository` Protocol (`backend/app/services/repository.py`) resolved via `db_factory.get_repository()`.
- **Active Storage Engine:** `JsonDatabaseRepository` (`backend/app/services/json_repository.py`) wrapping `Database` (`NIRMAAN_DB_BACKEND=json` default). **PostgreSQL persistence, SQLAlchemy models, and Alembic migrations are NOT yet implemented** (`NIRMAAN_DB_BACKEND=postgresql` explicitly raises `NotImplementedError`).
- **Deployment Gate Impact:** Controlled single-process JSON staging remains unchanged (`Gate 1B — PostgreSQL Migration` stays open until Step 2B-2 implements the SQLAlchemy/PostgreSQL repository adapter, Alembic migrations, ETL, and dual-backend parity verification).
- **Verified Regression Baseline (Step 2B-1):** `85` passed / `3` skipped across sandbox backend suites (`test_phase5_repository_compatibility.py` + Phase 1/4 suites), `110` passed (`BypassSandbox`) across Phase 2/3/4/5.1 `TestClient` API suites, `28` passed across frontend Node suites, Vite build succeeded (`10.16s`), and live JSON SHA-256 checksums remained byte-identical (`test_phase3_firebase_emulator.py` skipped because `firebase.cmd` CLI is not present in host PATH).

---

## Phase 5, Step 2B-2 — PostgreSQL Infrastructure & Alembic Migration Readiness Status

- **Gate 1B Status:** Still **OPEN / IN PROGRESS (NOT COMPLETE)** — Step 2B-2 adds dependencies, configuration, SQLAlchemy 2.0 Core schema metadata, initial Alembic migration, and SQL role templates only. **PostgreSQL runtime selection remains fail-closed (`NotImplementedError`), `PostgresDatabaseRepository` is not yet implemented, and JSON-to-PostgreSQL ETL has NOT been executed.**
- **Approved Stack & Dependencies (`backend/requirements.txt`):** `sqlalchemy>=2.0.30,<2.1.0` (`2.0.38`), `psycopg[binary]>=3.2.0,<4.0.0` (`3.3.8`), `alembic>=1.13.0,<2.0.0` (`1.20.1`).
- **Configuration & Connection Security (`backend/app/services/postgres_config.py`):** Requires `DATABASE_URL` / `POSTGRES_DSN` only for PostgreSQL/Alembic online runs (local JSON startup stays completely independent of `DATABASE_URL`), redacts DSNs/passwords everywhere (`sanitize_postgres_url`, `hide_parameters=True`), enforces TLS `sslmode` (`require`/`verify-ca`/`verify-full`) for production and remote staging, rejects placeholder passwords, and validates pool/timeout bounds.
- **Schema & Role Hardening (`postgres_schema.py`, `alembic/versions/0001_initial_nirmaan_schema.py`, `backend/db/roles/`):** Defines all `16` Step 2A.2 tables with append-only DB triggers (`trg_audit_logs_append_only`, `trg_assignment_history_append_only`) and least-privilege SQL role templates (`nirmaan_migrator`, `nirmaan_app`, `nirmaan_readonly`) provisioned via secret-injected `psql` variables.
- **Verification & Blockers:** `15` static/config/DDL/Alembic `--sql` tests + `87` JSON/unit tests + `110` `TestClient` API tests + `2` Firebase Emulator tests + `28` Frontend Node tests + Vite build passed with live JSON hashes unchanged. Live disposable PostgreSQL execution (`TestDisposablePostgresMigrationIntegration`) is **BLOCKED** pending access to an isolated local PostgreSQL 15+ instance (`NIRMAAN_TEST_POSTGRES_URL`) before Step 2B-3.
- **Rollback Procedure:** `python -m alembic -c backend/alembic.ini downgrade 0001_initial_nirmaan_schema:base` reverses the initial PostgreSQL schema cleanly; JSON runtime persistence requires zero changes (`NIRMAAN_DB_BACKEND=json`).

---

## Phase 5, Step 2B-2.2 — PostgreSQL 16 Live Schema & Security Verification Update

- **Gate 1B Status:** Still **OPEN** (schema DDL, migrations, least-privilege roles, triggers, and constraints are now **LIVE-VERIFIED on PostgreSQL 16.13**; **`PostgresDatabaseRepository`, JSON-to-PostgreSQL ETL, dual-backend parity verification, and `NIRMAAN_DB_BACKEND=postgresql` activation remain unimplemented and pending Step 2B-3 approval**).
- **Step 2B-2.2 Unblocking Verification:** Temporary disposable `PostgreSQL 16.13` (`127.0.0.1:55432`) verified `01_provision_roles.sql`, non-superuser `nirmaan_migrator` `alembic upgrade head` (`0001_initial_nirmaan_schema`), `02_grant_privileges.sql`, role ACL isolation (`nirmaan_app`, `nirmaan_readonly`, `nirmaan_migrator`), direct append-only trigger enforcement (`trg_audit_logs_append_only`, `trg_assignment_history_append_only`), all `16` tables, constraints, partial unique indexes, duplicate profile index preservation, atomic rollback, and clean `downgrade base` -> re-`upgrade head` (**`19/19 passed`**, `0 skipped`, `0 failed` in `test_phase5_postgres_foundation.py`).
- **Full Application Regression & Cleanup Confirmed:** `102 passed / 6 skipped` sandbox backend tests (when `NIRMAAN_TEST_POSTGRES_URL` unset), `110 passed` `TestClient` API tests, `2 passed` Firebase Emulator tests, `28 passed` frontend Node tests, Vite build (`10.84s`), live JSON SHA-256 unchanged, disposable PostgreSQL DB dropped and `%TEMP%\nirmaan_pg16` removed (`0` remaining `postgres.exe` processes).
- **Step 2B-3 Readiness:** Step 2B-2 PostgreSQL schema & migration foundation blocker is **CLEARED**; Step 2B-3 (`PostgresDatabaseRepository` + dry-run/live JSON-to-PostgreSQL ETL + dual-backend parity verification) is ready to proceed upon explicit Project Owner approval.

---

## Phase 5, Step 2B-3B — PostgreSQL Repository Adapter Readiness Update

- **Gate 1B Status:** **IN PROGRESS — STEP 2B-3B COMPLETE (ETL & RUNTIME SWITCH PENDING STEP 2B-3C APPROVAL).**
- **Active Storage Engine:** `JsonDatabaseRepository` (`NIRMAAN_DB_BACKEND=json` default; live JSON files untouched).
- **Implemented & Verified Adapter Layer:**
  - `backend/app/services/catalog.py`: Decoupled static activity catalog and content banks from JSON `Database`.
  - `backend/app/services/postgres_repository.py`: Implemented `PostgresDatabaseRepository` across all `42` `DatabaseRepository` Protocol methods using SQLAlchemy 2.0 Core + `psycopg3` (`SELECT ... FOR UPDATE`, deterministic `pg_advisory_xact_lock`, `REPEATABLE READ` reporting snapshots, UTC timestamp normalization, `sql_null()` for nullable `JSONB` columns, and zero runtime DDL).
  - `backend/app/services/database.py`, `db_factory.py`, `main.py`: Added singleton JSON disk-I/O deferral under PostgreSQL mode, thread-safe `_PG_REPO_CACHE` + `dispose_repository_resources()`, and FastAPI `_lifespan` startup fail-closed validation / shutdown pool disposal.
- **Verified Step 2B-3B Regression Snapshot:** `25 passed` live PostgreSQL 16.13 tests (`6` in `test_phase5_postgres_repository.py`, `19` in `test_phase5_postgres_foundation.py`), `102 passed / 6 skipped` sandbox backend tests, `113 passed / 3 live-PG skips` `TestClient` API + Step 2B-3B unit tests, `28 passed` frontend Node tests, Vite production build (`9.61s`), live JSON SHA-256 unchanged, and disposable PG cluster removed (`0` `postgres` processes). `test_phase3_firebase_emulator.py` skipped (`2 skipped`; `firebase.cmd` CLI not on host PATH).
- **Remaining Limitations Before Production / Step 2B-3C:**
  1. JSON-to-PostgreSQL ETL (`nirmaan_store.json` + `firebase_uid_map.json`), dry-run duplicate cluster reporting (`17` Child IDs), and `5` unresolved `baseline_assessments.recommendation_ids` reporting are **not yet implemented** (pending Step 2B-3C approval).
  2. `NIRMAAN_DB_BACKEND=postgresql` remains inactive in default runtime (`json` stays authoritative).
  3. `child_goals` in the frozen 16-table schema has no `created_at` column, so PostgreSQL orders goals deterministically by `(target_date, goal_id)` whereas JSON preserves append order.
  4. `create_registered_user` duplicate-email and `register_firebase_uid` 1:1 conflicts enforce strict `CONFLICT:` errors on PostgreSQL (whereas legacy JSON overwrites by ID).
