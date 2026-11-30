# NIRMAAN

**Adaptive Educational & Rehabilitation Web Platform for Children with Developmental and Learning Disabilities**

> **Authoritative Specification:** `gemini.md` and `brandguidelines.md`  
> **Brand Status:** Visual Palette & Assets marked as **PENDING BRAND APPROVAL** (Section 35 compliant)

---

## 🌟 Core Workflow
$$\text{Assess} \longrightarrow \text{Personalize} \longrightarrow \text{Practice} \longrightarrow \text{Measure} \longrightarrow \text{Adapt} \longrightarrow \text{Report}$$

---

## 🛡️ Critical Compliance & Claim Control
1. **Non-Diagnostic:** Nirmaan is **not** a medical diagnostic tool, clinical assessment, or curative medical system.
2. **Transparent Rule-Based Adaptation:** Adaptation operates strictly via transparent, explainable rule-based logic (approved thresholds: $\ge 80\%$ mastery $\to$ advance, $60\% - 79\%$ $\to$ maintain with variance, $< 60\%$ on 2 consecutive attempts $\to$ branch to easier sub-level). It does **not** use trained machine learning models or black-box predictive AI.
3. **OpenCV Computer Vision:** Fine-motor path tracing uses OpenCV geometric distance-transform and contour analysis to calculate path accuracy and pixel deviation. It is pure geometry, **not** machine learning.
4. **Human-in-the-Loop:** Educators and therapists retain professional judgment and have the authority to Approve, Modify, or Reject all system recommendations.
5. **Accessibility-First:** Complies with WCAG 2.1 AAA contrast ($\ge 7:1$), $\ge 56\times 56\text{px}$ touch targets for child interaction, high-contrast toggle, speech synthesis for read-aloud prompts, and digital wellbeing session limits (15–20 minutes).

---

## 👥 Stakeholder Portals

| Role | Target Experience | Core Features |
| :--- | :--- | :--- |
| **Child / Learner** | Tablet-First, Low Cognitive Load | Large touch cards, friendly spoken instructions, animal/vehicle themes, immediate encouraging feedback, digital wellbeing timer. |
| **Special Educator** | Desktop / Tablet Workspace | Student roster, active goal tracking, activity assignment, adaptive recommendation review (Approve/Modify/Reject), qualitative 1–5 rubric scoring. |
| **Therapist (OT/PT)** | Rehabilitation-Focused | OpenCV path accuracy trends, visual tracking hit rates, intervention observation logs. |
| **Parent / Family** | Non-Technical, Warm Summary | Practice history, milestone badges, home reinforcement ideas, educator notes. |
| **Administrator** | System & Account Audit | Scoped strictly to user provisioning, content bank audits, and engine health monitoring (Section 12 compliant). |

---

## 🎮 Interactive Activities Implemented (MVP)

1. **Mathematics — Animal Counting:** One-to-one touch correspondence with sound feedback.
2. **Mathematics — Market Store & Money:** Indian Rupee coin/note recognition, price calculation, and exact change arithmetic.
3. **Language & Literacy — Phonics Explorer:** Spoken phoneme sound recognition, letter association, and picture matching.
4. **Fine-Motor — Finger Path Tracing:** HTML5 touch canvas sending stroke points to OpenCV backend for real-time contour distance-transform analysis.
5. **Supportive Visual-Motor — Fish Tapping (Amblyopia Support):** Adaptive swimming speed, target size, and distractor bubbles under therapist supervision.
6. **Cognitive / Memory — Animal & Vehicle Card Match:** Turn-based card flipping stimulating working memory.

---

## 🚀 Running the Application

### Option A: One-Click Launcher (Recommended for Windows)
Simply double-click **`start_nirmaan.bat`** in this project folder.
It automatically launches the FastAPI backend, the Vite frontend, and opens `http://localhost:5173/` in your browser.

To stop the servers, double-click **`stop_nirmaan.bat`**.

---

### Option B: Manual Startup via Terminal

#### 1. Python FastAPI Backend
```powershell
# From the project root
$env:PYTHONPATH="backend"
python backend/run.py
```
- API Docs: `http://127.0.0.1:8000/docs`
- Health Check: `http://127.0.0.1:8000/health`

### 2. React + Vite Frontend
```powershell
cd frontend
npm install
npm run dev
```
- Web Application: `http://localhost:5173/` (or `http://127.0.0.1:5173/`)

### 3. Running Automated Tests
```powershell
# From project root
$env:PYTHONPATH="backend"
python -m pytest backend/tests/test_backend.py -v
```
All 7 automated tests verify:
- Rule-based remediation threshold ($<60\%$ on 2 attempts)
- Rule-based advance threshold ($\ge 80\%$ on 3 attempts)
- Rule-based maintain threshold ($60\% - 79\%$)
- OpenCV contour distance transform accuracy calculation
- Child profile and REST endpoints
- Objective attempt submission and recommendation queuing
- Human-in-the-loop review and assignment updating
