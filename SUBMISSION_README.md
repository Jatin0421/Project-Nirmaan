# NIRMAAN — Adaptive Educational & Rehabilitation Web Platform
## Final Project Submission & Demonstration Guide

> **Authoritative Specification Notice:**  
> **NIRMAAN** is an adaptive educational and rehabilitation web platform designed specifically for special schools and rehabilitation centres supporting children with developmental disabilities (Autism Spectrum Disorder, ADHD, Down Syndrome), learning disabilities (Dyslexia, Dysgraphia, Dyscalculia), and selected visual-motor support contexts (Amblyopia).  
> **Clinical/Medical Scope Notice:** NIRMAAN provides supportive educational activities, structured practice, progress monitoring, and transparent rule-based recommendations under the supervision of qualified teachers and therapists. **It is NOT a medical diagnostic, curative, or clinical treatment system.**

---

## 1. Executive Summary & Delivery Freeze

This submission represents the complete, verified, and frozen release of Project NIRMAAN. All core functional pillars, stakeholder dashboards, serious educational activities, dual persistence backends, real-time reporting mechanisms, and accessibility requirements are fully implemented, tested, and packaged for academic/project evaluation and local demonstration.

- **Release Status:** **SUBMISSION READY / CODEBASE FROZEN**
- **Architecture Validation:** Verified dual-engine persistence (Zero-dependency JSON store for portable local evaluation; Enterprise PostgreSQL 16 schema with 16 relational tables and append-only trigger enforcement).
- **Automated Verification:** **181 automated tests passed**, 2 skipped (emulator-dependent), 0 failed.
- **Frontend Packaging:** Production static build compiled cleanly via Vite 6 (`frontend/dist/`).

---

## 2. Technology Stack

| Layer | Technologies & Libraries | Architectural Purpose |
| :--- | :--- | :--- |
| **Frontend UI** | **React 19**, **Vite 6**, **Tailwind CSS**, **Lucide React**, **Canvas Confetti** | Accessible, responsive, tablet-first user interface tailored for children and professional dashboards. |
| **Backend API** | **Python 3.12**, **FastAPI**, **Pydantic v2**, **Uvicorn**, **Starlette** | High-performance asynchronous REST API with cryptographic token authentication, rate limiting, and security headers. |
| **Adaptive Logic** | **Transparent Rule-Based Adaptation Engine** | Explainable pedagogical recommendations adjusting activity difficulty based on accuracy, error patterns, and history. |
| **Computer Vision** | **OpenCV (Python & Headless)** | Geometric stroke path analysis and deviation scoring for motor-control handwriting and tracing activities. |
| **Persistence** | **Dual Repository Architecture:**<br>1. Atomic JSON (`nirmaan_store.json`)<br>2. **PostgreSQL 16** via **SQLAlchemy 2.0** & **Psycopg 3** | Zero-config standalone portability (JSON) plus enterprise relational integrity, least-privilege roles, and append-only ledgers (PostgreSQL). |
| **Authentication** | **Firebase Authentication** & **Firebase Admin SDK** | Server-side cryptographic JWT ID token verification, role-based access control (RBAC), and multi-tenant user mapping. |
| **Real-Time Stream** | **Server-Sent Events (SSE)** via **EventSource / Fetch API** | Lightweight cache-invalidation streams notifying dashboards of real-time learner progress and session completion. |

---

## 3. System Architecture & Workflows

### Core Pedagogical Workflow
$$\text{Assess} \longrightarrow \text{Personalize} \longrightarrow \text{Practice} \longrightarrow \text{Measure} \longrightarrow \text{Adapt} \longrightarrow \text{Report}$$

1. **Assess:** Baseline assessments evaluate foundational skills across Mathematics, Literacy, Motor Control, and Visual-Motor domains.
2. **Personalize:** Teachers and therapists configure individual goals and assign activities with customized starting levels and sub-levels.
3. **Practice:** Learners engage in touch-friendly, accessible activities with visual and auditory feedback.
4. **Measure:** Objective performance metrics (score, time spent, items attempted, accuracy, OpenCV path deviation) are losslessly recorded.
5. **Adapt:** Transparent, explainable rule-based logic suggests difficulty adjustments (advance level, maintain level, or branch to easier sub-level) for professional review.
6. **Report:** Longitudinal progress reports and audit trails are aggregated across individual and administrative views.

---

## 4. The Five Stakeholder Dashboards

### 1. Child Dashboard (`ChildDashboard.jsx`)
- **Tablet-First Accessible Design:** High-contrast color palettes, large touch targets (minimum 44×44px), friendly animal and vehicle visual themes, and distraction-free layouts.
- **Text-to-Speech & Encouragement:** Welcoming audio greeting (`speakText`) and positive reinforcement upon task completion.
- **Integrated Learning Activities:** Direct launch of assigned activities at designated levels and sub-levels.
- **Session Lifecycle Management:** Automated tracking hook (`useActivitySessionTracker`) managing session startup, incremental progress, heartbeat keepalives, and completion reporting.

### 2. Teacher Dashboard (`TeacherDashboard.jsx`)
- **Assigned Learner Roster:** Scoped strictly to learners assigned to the authenticated teacher.
- **Progress & Activity Reports:** Interactive breakdowns of accuracy, practiced minutes, and session counts.
- **Human-in-the-Loop Adaptive Review:** Teachers review system recommendations with explainable rationales and can **Approve**, **Modify** (custom level), or **Reject** suggestions.
- **Activity Assignment Management:** Direct assignment modal configuring difficulty levels (Level 1–3) and sub-levels (A–C).
- **Rubric Assessments:** Qualitative 1–5 scoring modal evaluating letter formation, spacing, readability, and focus.
- **Baseline Assessments:** Formal initial domain scoring across math, literacy, motor, and visual-motor skills.

### 3. Therapist Dashboard (`TherapistDashboard.jsx`)
- **Therapeutic Learner Roster:** Filtered strictly to learners assigned to the authenticated therapist.
- **Visual-Motor & Motor Tracking:** Dedicated tracking for motor-control tracing and amblyopia visual-motor activities.
- **Clinical Observations & Rubrics:** Submission of qualitative assessment scores and qualitative session observations.

### 4. Parent Dashboard (`ParentDashboard.jsx`)
- **Child Progress Visibility:** Transparent, accessible view of linked children's achievements without complex clinical jargon.
- **Activity Breakdown:** Overview of practiced activities, milestones, and practice duration.
- **Home Practice Support:** Clear visibility into activities assigned by teachers and therapists.

### 5. Administrator Dashboard (`AdminDashboard.jsx`)
- **Platform Overview Analytics:** High-level metrics showing total learners, active sessions, and completion rates.
- **Learner Management:** Full learner lifecycle management (register learner, update demographics, assign staff, activate/deactivate).
- **Staff Assignment Matrix:** Controlled assignment of teachers, therapists, and parents with mandatory operational audit codes.
- **Audit Ledger:** Chronological, tamper-evident audit history of all demographic, assignment, and status modifications.
- **Self-Registration Approval Flow:** Staff and parent onboarding pipeline permitting administrators to approve or reject pending account requests.

---

## 5. Main Rehabilitation & Educational Activities

NIRMAAN includes six serious educational activities:

1. **Count Friendly Animals (`math_counting`)**:
   - *Domain:* Mathematics (Number Recognition, Counting, 1-to-1 Correspondence).
   - *Mechanics:* Interactive counting of animated lions, giraffes, and elephants with auditory reinforcement.
2. **Indian Currency & Change (`math_money`)**:
   - *Domain:* Mathematics (Practical Life Skills, Currency Recognition, Calculating Cost & Change).
   - *Mechanics:* Realistic Indian rupee notes and coins with shopping transaction scenarios.
3. **Phonics & Word Association (`lit_phonics`)**:
   - *Domain:* Literacy & Dyslexia Support (Sound-Letter Association, Vocabulary, Phonics).
   - *Mechanics:* Audio pronunciation paired with word-to-picture and picture-to-word matching.
4. **Motor-Control Geometric Tracing (`motor_trace`)**:
   - *Domain:* Fine-Motor Skills & Dysgraphia Support (Handwriting Prep, Line/Shape/Letter Formation).
   - *Mechanics:* Interactive canvas tracing analyzed server-side via OpenCV for path deviation and geometric accuracy.
5. **Supportive Visual-Motor Tapping (`vm_fish_tap`)**:
   - *Domain:* Visual-Motor Coordination & Amblyopia Support (Visual Tracking, Targeting, Reaction).
   - *Mechanics:* Supportive target tapping with adaptive movement speed, target sizing, and contrast variations.
6. **Visual Memory & Sequencing (`mem_cards`)**:
   - *Domain:* Memory & Cognitive Support (Visual Memory, Sequencing, Contextual Recall).
   - *Mechanics:* Themed card matching with progressive grid complexities and sequence recall.

---

## 6. Database & Persistence Architecture

NIRMAAN features a dual-repository persistence architecture designed to support both frictionless standalone evaluation and enterprise-grade institutional deployment.

### Engine A: Standalone JSON Store (`backend/app/services/json_repository.py`)
- *Intended Use:* Local evaluation, grading demonstrations, and offline testing without requiring a PostgreSQL installation.
- *Mechanism:* In-memory data store protected by threading `RLock` with atomic temp-file replacement (`os.replace`) to prevent file corruption during concurrent operations.
- *Files:* `backend/app/data/nirmaan_store.json` and `backend/app/data/firebase_uid_map.json`.

### Engine B: Enterprise PostgreSQL 16 (`backend/app/services/postgres_repository.py`)
- *Intended Use:* Production and multi-user staging environments.
- *Schema:* 16 normalized relational tables covering users, identity bindings, activities, profiles, support contexts, goals, recommendations, assignments, assignment history, activity sessions, session events, attempts, baseline assessments, qualitative assessments, provisioning operations, and audit logs.
- *Security & Integrity:*
  - Strict Foreign Keys (`ON DELETE RESTRICT`) preventing accidental cascading deletion of clinical history.
  - Append-Only Triggers (`trg_audit_logs_append_only`, `trg_assignment_history_append_only`) calling `nirmaan_prevent_row_mutation()` to forbid `UPDATE` and `DELETE` on historical ledgers.
  - Three-Tier Least-Privilege Role Separation:
    1. `nirmaan_migrator`: DDL ownership and Alembic migrations.
    2. `nirmaan_app`: Runtime DML (`SELECT, INSERT, UPDATE` on clinical data; zero `DELETE`/`TRUNCATE`).
    3. `nirmaan_readonly`: Inspection access (`SELECT` only).

---

## 7. Security, Privacy & Child Protection

- **No Plaintext Passwords:** User authentication is delegated entirely to Firebase Authentication. The backend never handles or stores plaintext passwords.
- **Cryptographic JWT Verification:** Every API request verifies the Firebase ID token cryptographically using `firebase_admin.auth.verify_id_token()`.
- **Learner Access Barrier (`_authorize_child_access`):** Enforces strict horizontal authorization. Teachers and therapists can only access assigned learners; parents can only access linked children; children can only access their own profile. Unauthorized cross-learner requests return `403 Forbidden`.
- **PII Minimization in SSE Streams:** EventBus notification payloads contain only event types, session IDs, and timestamps. Sensitive PII, clinical observations, and learner names are strictly sanitized from event payloads.
- **Strict Response Headers:** Responses include `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, and a strict `Content-Security-Policy`.
- **In-Process Rate Limiting:** Sliding-window rate limiting prevents brute-force attempts and denial-of-service on sensitive endpoints.

---

## 8. Local Demonstration & Startup Instructions

### Prerequisites
1. **Python 3.12+** installed and available on PATH.
2. **Node.js 18+ and npm** installed and available on PATH.
3. (Optional) PostgreSQL 16 installed if running PostgreSQL mode (not required for standard JSON demonstration).

---

### Option 1: Standard One-Click Launcher (`start_nirmaan.bat`)
The repository includes a ready-to-run batch launcher:
1. Double-click `start_nirmaan.bat` (or execute from terminal):
   ```cmd
   start_nirmaan.bat
   ```
2. The launcher will:
   - Start the FastAPI backend on `http://127.0.0.1:8000`.
   - Start the React Vite frontend on `http://localhost:5173`.
   - Automatically launch your default web browser to `http://localhost:5173`.

---

### Option 2: Manual Terminal Startup

#### Terminal 1 — Backend API (FastAPI)
```powershell
# Navigate to project root
cd "C:\Users\jatin\OneDrive\Desktop\NIRMANN - Copy"

# Start backend using single worker (required for process-local EventBus)
python backend/run.py
```
*Backend initializes at:* `http://127.0.0.1:8000`  
*API Health Endpoint:* `http://127.0.0.1:8000/health`  
*Interactive Swagger Documentation:* `http://127.0.0.1:8000/docs`

#### Terminal 2 — Frontend Development Server (React / Vite)
```powershell
cd "C:\Users\jatin\OneDrive\Desktop\NIRMANN - Copy\frontend"

# Launch Vite development server
npm.cmd run dev
```
*Frontend opens at:* `http://localhost:5173`

---

### Option 3: Production Static Build Preview
FastAPI is pre-configured to mount the compiled frontend distribution (`frontend/dist/`):
```powershell
python backend/run.py
```
*Open:* `http://127.0.0.1:8000/dist/` in any browser to preview the compiled production distribution.

---

## 9. Verification & Testing Evidence

All functionality has been verified using comprehensive automated test suites:

- **Automated Backend Test Suites:**
  ```powershell
  python -m pytest backend/tests/test_backend.py backend/tests/test_phase2_learner_management.py backend/tests/test_phase4_activity_session_api.py backend/tests/test_phase4_reporting.py -q
  ```
  - `test_backend.py`: **24 passed** (Security headers, CORS, Pydantic schemas, Token verification).
  - `test_phase2_learner_management.py`: **85 passed** (Learner CRUD, multi-role isolation, 403 barriers, audit logging).
  - `test_phase4_activity_session_api.py`: **36 passed** (Activity session lifecycle, idempotency, progress tracking).
  - `test_phase4_reporting.py`: **36 passed** (Longitudinal reporting engine, aggregations, filtering).
  - **Total:** **181 passed**, 2 skipped, 0 failed in 30.08s.

- **Frontend Production Build:**
  ```powershell
  npm.cmd --prefix frontend run build
  ```
  - Result: `✓ built in 11.28s` with **exit code 0**.
  - Output: `frontend/dist/index.html`, `frontend/dist/assets/*.css`, `frontend/dist/assets/*.js`.

- **Baseline Data Store Immutability:**
  All reference baseline stores remain bit-for-bit identical to their reference SHA-256 hashes:
  - `backend/app/data/nirmaan_store.json`: `41CF372FA53615484AD3C1533CFAE7F6A77FEA53D01AE67BD84C869EF8670027`
  - `backend/app/data/firebase_uid_map.json`: `2BA6253F684A2E93D21AB64BAE0201633D5904DBD69B417C5E83EB310EBF7677`
  - `backups/nirmaan_staging_initial.dump`: `FE762BD828CA85D16AA598E131901CCEDE3097DA72BBC76F2BA6EA7F0FF344F8`

---

## 10. Visual Assets & Screenshots

Visual assets and mockups are located in the project directory:
- Hero Illustration: `frontend/src/assets/hero.png`
- SVG Icons & Brand Marks: `frontend/src/assets/vite.svg`, `frontend/src/assets/typescript.svg`

---

## 11. Production Deployment Prerequisites & Known Limitations

### Deployment Status: **DEPLOYMENT READY / PENDING CLOUD INFRASTRUCTURE**
The application implementation is 100% complete. Public deployment to an institution-owned cloud environment requires the following external infrastructure inputs from the hosting institution:

1. **Managed PostgreSQL 15+ Cluster:** Connection string (`DATABASE_URL`) with migration user credentials.
2. **Dedicated Production Firebase Project:** Service account JSON file for Firebase Admin SDK and Web App credentials for the frontend.
3. **Institutional Domain & HTTPS Certificates:** Configured DNS records (`app.<centre-domain>.org` and `api.<centre-domain>.org`) with TLS 1.2+ certificates.
4. **Cloud Container / VM Hosting Service:** Container hosting platform (e.g., Google Cloud Run, AWS ECS, or dedicated Linux server) configured with single-worker execution (`workers=1`).

### Known Architecture Invariant: Single Backend Worker
The in-memory EventBus implementation ([backend/app/services/event_bus.py](file:///c:/Users/jatin/OneDrive/Desktop/NIRMANN%20-%20Copy/backend/app/services/event_bus.py)) is process-local. Single-worker execution handles hundreds of concurrent SSE connections asynchronously over FastAPI's event loop. Multi-container clustering in future iterations will require a distributed message broker (such as Redis Pub/Sub or PostgreSQL `LISTEN`/`NOTIFY`).

---

## 12. Final Submission Checklist

- [x] All 5 stakeholder dashboards fully implemented and verified.
- [x] All 6 interactive educational and rehabilitation activities functional.
- [x] Transparent rule-based adaptive recommendation engine active.
- [x] OpenCV geometric stroke analysis integrated.
- [x] Dual-engine persistence (JSON + PostgreSQL) tested and verified.
- [x] 181 automated tests passed with zero failures.
- [x] Frontend compiled into production static distribution (`frontend/dist/`).
- [x] Zero hardcoded secrets, passwords, or private keys in the repository.
- [x] Batch launcher (`start_nirmaan.bat`) and manual startup verified.
- [x] Comprehensive documentation provided in `SUBMISSION_README.md`.

