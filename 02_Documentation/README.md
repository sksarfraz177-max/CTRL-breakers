# 1. LokSphere

> *Connecting Citizens. Resolving Grievances.*

## 2. Hackathon — HackFusion 4.0

**Team:** **CTRL BREAKERS**  
**Theme:** Smart Governance / Digital Public Services  
**Languages Supported:** English (`en`), Hindi (`hi`), Marathi (`mr`) — plus Hinglish / code-mixed voice & text intake

---

## 3. Problem Statement

Municipal grievance portals are often language-locked, slow to route, vulnerable to duplicate visits and premature closures, and opaque to the citizens who file complaints. Citizens speaking Hindi, Marathi, or mixed colloquial speech struggle with rigid forms; departments bounce cross-cutting issues back and forth; overdue complaints stall past SLA deadlines; and sensitive complaints (harassment, threats, bribery) risk unsafe exposure without independent review.

## 4. Project Overview

**LokSphere** is an offline-first, multilingual, AI-assisted civic grievance redressal platform built with **React 19 + TypeScript + Vite 8** and **FastAPI + SQLAlchemy + Alembic (`0001`–`0015`)**. It connects citizens, field officers, independent verifiers, escalation supervisors/senior officers, and municipal administrators through strictly separated, role-based portals.

Core principle: **AI assists, humans decide.** Automated classification, speech transcription, deduplication, evidence comparison, root-cause hypotheses, and prompt-injection warnings remain strictly **advisory**. AI never auto-closes complaints, never grants permissions, and never overrides the **Main Admin's** final resolution approval or public-visibility authority.

## 5. Our Solution

A citizen registers and signs in with OTP verification and password auth, files a complaint by **voice or text** with mandatory high-accuracy GPS, reviews AI-extracted details (plus any active policy custom fields), and tracks everything inside **My Complaints** (status timeline, feedback, reopen, and clarification replies). Non-sensitive complaints flow through AI-first intake and Resolution Truth Engine checks before Main Admin approval; **sensitive and Admin-escalated complaints always require an Independent Verification Officer**. Related complaints are consolidated into coordinated officer work items (`CG-*`) without erasing individual citizen records or exposing another citizen's PII.

## 6. Key Features

- **Unified Citizen Dashboard (`My Complaints`):** OTP-verified Sign Up, Login ID + `scrypt` password login, Forgot Password via OTP, persistent history, category/department/priority summary, status timeline, **Feedback** (duplicate-blocked), **Reopen** (new SLA cycle), and **Clarification Replies**.
- **Automatic Multilingual Voice Engine:** Local offline **`faster-whisper` (`tiny`, `int8`, CPU)** auto-detects English, Hindi, Marathi, and Hinglish without forcing a manual language selector, with browser `SpeechRecognition` fallback.
- **Consolidated Community Grievances (`CG-*`):** Groups similar same-location reports for coordinated repair by one officer while preserving every individual complaint ID, audit history, and citizen privacy.
- **AI-First Verification + Sensitive Human Gate:** Non-sensitive cases get automated intake validation and advisory resolution truth checks; sensitive cases and Admin-escalated cases strictly require independent human verification.
- **Sole Admin Control of Public Visibility:** Citizens only see resolved or active public complaints explicitly approved and published by Main Admin; public photo copies strip GPS metadata.
- **Full EN / HI / MR Parity:** `1,455` synchronized translation keys across English, Hindi, and Marathi with light/dark accessible themes and mobile-responsive layouts.

---

## 7. The 7 Official Extensions

| # | Official Extension | Status | How It Works (Actual Code) | Key Evidence / Limitations |
|---|---|---|---|---|
| **1** | **Live Policy / Schema Updates (V2–V4)** | **Partially Implemented** | Versioned `draft → in_review → published → superseded / archived` lifecycle in `policies.py`, `policy_service.py`, `policy_conflicts.py`, `policy_diff.py`. Blocks critical conflicts, requires audited ack for high conflicts, supports scheduling (`effective_from`), immutable rollback, complaint snapshots, and **JSON-defined dynamic `custom_fields`** validated before consuming citizen OTPs and rendered live in `Citizen.tsx`. | **Limitation:** `custom_fields` are authored via policy JSON/API; no dedicated visual field-builder modal inside `PolicyManager.tsx` yet. |
| **2** | **Prompt Injection & Adversarial Input Protection** | **Implemented** *(offline-verified)* | Deterministic EN/HI/MR Devanagari & Romanized detector (`injection_guard.py`) handles obfuscation, logs privacy-safe `prompt_injection_suspected` audit records (zero raw text/PII), preserves genuine complaints, and strips directives only from heuristic comparison copies. LLM calls (`ai.py`, `assistant.py`) use hardened `system_instruction` and JSON-delimited payloads. | **Limitation:** Live red-team evaluation against a real Gemini API key requires `GEMINI_API_KEY`. |
| **3** | **Department Dependencies, Handoffs & Ping-Pong Loop Detection** | **Implemented** | Dedicated `department_tasks`, `department_task_dependencies`, and `department_task_history` tables (`coordination.py`, `coordination_intelligence.py`). Enforces DAG cycle prevention (`409 circular_dependency`), resolution gating (`require_tasks_complete`), SLA warning (`75%`), stalled detection (`24h`), and `A → B → A` ping-pong loop alerts. | Privacy-safe citizen progress hides internal notes and officer identities. |
| **4** | **Field Verification & Anti-Spoofing** | **Partially Implemented** | Strict Pillow decoding (`evidence.py`: 8 MB / 40M px cap), EXIF inspection before transpose, untouched `.orig` archival (never served), dual watermarked `.jpg`/`.public.jpg` copies, SHA-256 exact-dup rejection, **bounded 64-bit `dHash` near-dup screening** (`500`-row / 180-day window), append-only **Evidence Dispositions**, and local advisory **before/after visual delta check** (`matched` / `suspicious` / `uncertain` / `insufficient`). | **Limitation:** Deterministic pixel/metadata checks only (no deep CV semantic repair model); device GPS and timestamps remain unverified client metadata. |
| **5** | **Silent Citizens & Poor Connectivity** | **Partially Implemented** | IndexedDB offline draft queue (`offlineQueue.ts`) with `idempotencyKey`, PII stripping, and server-side idempotency replay (`complaints.py`). Service Worker (`sw.js`, cache `loksphere-shell-v3`) caches static app shell only (never API/auth) and emits `SYNC_RETRY_PENDING` on Background Sync. Proactive follow-up drafts (`followups.py`) + Admin-only **Simulated SMS Intake Preview** (`simulated_local`). | **Limitation:** Reconnect notifies citizens to retry manually with active auth + fresh OTP (intentional security rule). Follow-up SMS/WhatsApp delivery requires external gateway integration. |
| **6** | **Hotspots & Root Cause Analysis** | **Partially Implemented** | SQL-backed clustering (`root_cause.py`), temporal single-incident vs recurring classification, EN/HI/MR deterministic root-cause rules integrated with Truth Engine contradictions, and audited Admin preventive-action decisions (`preventive_actions`). Offline `HotspotMap.tsx` renders **Ward Grid**, **Spatial Clusters** (coarse ~110m centroids for authorized staff when zone has `≥2` cases only), and accessible **Table** views. | **Limitation:** Uses offline zero-paid-API SVG plots rather than external GIS/street map tiles; rules are historical heuristics, not engineering causal models. |
| **7** | **Reopening & Missed-SLA Escalation** | **Implemented** | Reopening preserves original `created_at` and `sla_due`, captures a `pre_reopen` Truth snapshot, creates a separate `sla_cycles` record, and never auto-closes cases. **4-tier hierarchy** (`officer → supervisor → senior_officer → admin`) supported in `NewUser.role`, RBAC, and `escalations.py`. Background FastAPI lifespan **`EscalationScheduler`** (`scheduler.py`) uses DB lease locking, unique `dedup_key`, exponential backoff, and `/api/health/ready` reporting. | **Note:** Scheduler is automatically disabled during `pytest` (`TESTING=1`). |

---

## 8. What Makes LokSphere Different

- **Zero mandatory paid APIs:** Speech-to-text, classification, deduplication, policies, coordination, evidence forensics, hotspots, and SLA escalation run fully offline on local CPU + SQLite.
- **Honest AI & Anti-Spoofing Guardrails:** Explicitly separates `verified_facts`, `reported_claims`, `inferences`, and `missing_evidence`; never fabricates GPS accuracy, SMS delivery, or conclusive repair proof.
- **True Separation of Duties:** Citizens cannot spoof other accounts, officers cannot verify or publish their own work, supervisors/senior officers cannot perform admin final approval, and unreviewed sensitive complaints stay strictly shielded.

---

## 9. User Roles and Portals

| Role | Portal Access | Permissions Summary |
|---|---|---|
| **Citizen** (`typ='citizen'`) | `/#/citizen`, `/#/register`, `/#/public` | Register/Login (OTP + password), file voice/text complaints with GPS, view **My Complaints**, submit feedback, reopen resolved cases, reply to clarifications, read public feed. |
| **Resolving Officer** (`officer`) | `/#/staff` | View assigned complaints & consolidated `CG-*` work items, start/update progress, upload before/after evidence, respond to follow-ups, view department tasks & personal performance. |
| **Independent Verification Officer** (`verifier`) | `/#/staff` | Human verification strictly for **sensitive** complaints and **Admin-escalated** cases; inspect evidence, upload inspection photos, record append-only dispositions. Cannot verify own work or approve final resolution. |
| **Supervisor** (`supervisor`) | `/#/staff` | Tier-2 SLA escalation oversight queue (`/api/staff/escalations`), acknowledge `officer`/`supervisor` events, read-only non-sensitive complaint/memory/hotspot oversight. |
| **Senior Officer** (`senior_officer`) | `/#/staff` | Tier-3 SLA escalation oversight queue, acknowledge `officer`/`supervisor`/`senior_officer` events, scheduler health telemetry. Cannot run admin config or final approval. |
| **Main Admin** (`admin`) | `/#/staff` | Manage staff accounts, assign tasks, confirm/reject Community Voice groups, escalate cases to human verifier, **final resolution approval**, **sole public visibility authority**, Policy Manager, Severity overrides, Audit logs. |

---

## 10. Technology Stack

- **Frontend:** React `19.3.1`, TypeScript `6.0.3`, Vite `8.4.3`, `lucide-react`, IndexedDB, Service Worker, Vitest `5.1.2`, ESLint `10.17.0`
- **Backend:** Python `3.12`, FastAPI `0.168.4`, Uvicorn `0.58.0`, Pydantic `2.14.4`, SQLAlchemy `2.1.10`, Alembic `1.20.1`, LangGraph `1.3.6`, Pillow `13.0.0`, `httpx`, `pytest` `9.2.0`
- **Local Speech-to-Text:** `faster-whisper` `1.2.1` (`tiny`, `int8`, CPU)
- **Database:** SQLite (`PRAGMA foreign_keys=ON`) for dev/demo; PostgreSQL (`psycopg`) & Redis (`redis`) ready for production via `requirements-prod.txt`

---

## 11. System Architecture

![LokSphere System Architecture](./Architecture_Diagram.png)

- **Detailed Overview PDF:** [Project_Overview.pdf](./Project_Overview.pdf)
- **Presentation Deck (6 slides):** [Project_Presentation.pptx](../05_Presentation/Project_Presentation.pptx)
- **Architecture Reference:** [ARCHITECTURE.md](../01_Source_Code/Other_Files/ARCHITECTURE.md) *(marked as historical pre-upgrade baseline; live auth requires mandatory citizen Login ID, password, and OTP)*
- **Deployment Guide:** [DEPLOYMENT.md](../01_Source_Code/Other_Files/DEPLOYMENT.md)

---

## 12. Project Folder Structure

```text
CTRL_BREAKERS/
├── 01_Source_Code/
│   ├── Frontend/               # React 19 + TS + Vite app, i18n (EN/HI/MR), PWA & 20 Vitest suites
│   ├── Backend/                # FastAPI app (10 routers, 25 services, Alembic 0001–0015, pytest suites)
│   ├── Database/               # Safe schema references, alembic.ini & migration docs (NO .db files)
│   └── Other_Files/            # .gitignore, DEPLOYMENT.md, PROJECT_MASTER.md, handbook
├── 02_Documentation/
│   ├── README.md               # This document
│   ├── Project_Overview.pdf    # Problem, solution, innovation, stack & limitations
│   └── Architecture_Diagram.png# Actual implemented architecture diagram
├── 03_Demo/
│   └── Screenshots/            # Genuine captured browser screenshots
├── 04_Test_Cases/
│   ├── Test_Cases.pdf          # 18 verified test cases with steps & results
│   └── Sample_Test_Data/       # Fictional JSON sample complaints & V2 policy schema
├── 05_Presentation/
│   └── Project_Presentation.pptx   # Final 6-slide HackFusion presentation deck
└── 06_Setup_Instructions/
    ├── Installation_Guide.md   # Full Windows setup guide
    ├── Requirements.txt        # Consolidated backend & frontend dependencies
    └── Environment_Configuration.md  # Safe env var reference
```

---

## 13. Installation and Setup

See the complete step-by-step guide in [Installation_Guide.md](../06_Setup_Instructions/Installation_Guide.md) and dependency summary in [Requirements.txt](../06_Setup_Instructions/Requirements.txt).

- **Prerequisites:** Python **3.11+** (tested on `3.12.10`), Node.js **22+**, npm, PowerShell 5.1+.
- **Backend dependencies:** `01_Source_Code/Backend/requirements.txt` (optional prod extras: `requirements-prod.txt`).
- **Frontend dependencies:** `01_Source_Code/Frontend/package.json` & `package-lock.json`.

---

## 14. Environment Variables

Copy `01_Source_Code/Backend/.env.example` to `01_Source_Code/Backend/.env` locally (**never commit `.env` or `.secret_key`**). Key variables (full list in [Environment_Configuration.md](../06_Setup_Instructions/Environment_Configuration.md)):

| Variable | Local Safe Default | Notes |
|---|---|---|
| `ENV` | `development` | Fails closed to `production` if unset/unknown. |
| `DEV_OTP` | `1` (local test only) | Returns dev OTP without SMS gateway; forbidden in production. |
| `SECRET_KEY` | *(auto-generated locally)* | Must be `≥32` chars in production. |
| `DATABASE_URL` | `sqlite:///./local_app.db` | SQLite locally or PostgreSQL URL in production. |
| `UPLOAD_DIR` | `.\local_uploads` | Protected storage for `.orig`, `.jpg`, `.public.jpg`. |
| `ESCALATION_SCHEDULER_ENABLED` | `1` (`0` in pytest) | Controls background SLA escalation loop. |
| `WHISPER_MODEL` / `WHISPER_COMPUTE_TYPE` | `tiny` / `int8` | Offline CPU speech-to-text configuration. |
| `SMS_WEBHOOK_URL` / `GEMINI_API_KEY` / `GOOGLE_MAPS_API_KEY` / `REDIS_URL` | *(empty — optional)* | Cloud/production enhancements; core features work offline. |

---

## 15. Running Frontend and Backend

**Backend (PowerShell — Terminal 1):**
```powershell
cd 01_Source_Code\Backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m alembic -x "db_url=sqlite:///./local_app.db" upgrade head
$env:ENV="development"; $env:DEV_OTP="1"; $env:DATABASE_URL="sqlite:///./local_app.db"
$env:UPLOAD_DIR=".\local_uploads"; $env:ESCALATION_SCHEDULER_ENABLED="1"
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

**Frontend (PowerShell — Terminal 2):**
```powershell
cd 01_Source_Code\Frontend
npm ci
npm run dev -- --port 5173
```

Open **`http://localhost:5173/`** · Backend health: `http://127.0.0.1:8000/api/health/ready`

---

## 16. Testing and Verification

Verified results executed against isolated temporary SQLite databases (full details in [Test_Cases.pdf](../04_Test_Cases/Test_Cases.pdf)):

- **Backend (`pytest`):** Full suite previously passed `527` tests (`1` skipped). Re-verified inside `CTRL_BREAKERS/01_Source_Code/Backend/` (`test_citizen_lifecycle.py`, `test_master_extensions.py`, `test_ai_first_verification.py`, `test_phase6_production.py`): **`16 passed, 0 failed`**.
- **Frontend (`vitest run`):** Verified directly inside `CTRL_BREAKERS/01_Source_Code/Frontend/`: **`20/20` test files, `75/75` tests passed**.
- **TypeScript (`tsc -b`), ESLint & Vite Production Build:** **`0` errors** (`vite build` succeeded in `2.17s`).
- **i18n Parity (`en.json`, `hi.json`, `mr.json`):** **`1,455` / `1,455` / `1,455` keys (`0` missing)**.

*(Live physical hardware microphone/GPS testing and live Gemini/SMS/PostgreSQL/Redis verification require dedicated hardware/external credentials and are not represented as automated test results.)*

---

## 17. Sample Test Data

Fictional, PII-free JSON fixtures are located in `04_Test_Cases/Sample_Test_Data/`:
- [sample_complaints.json](../04_Test_Cases/Sample_Test_Data/sample_complaints.json) — English, Hindi, Marathi, sensitive harassment/bribery, and prompt-injection samples.
- [sample_policy_v2.json](../04_Test_Cases/Sample_Test_Data/sample_policy_v2.json) — Sample V2 dynamic `custom_fields` schema with conditional `show_when` rule and 4-tier escalation config.

---

## 18. External Services and Credentials

None are required to run core LokSphere workflows offline. For real-world municipal deployment, configure:
- **`SMS_WEBHOOK_URL`** — Live citizen OTP & follow-up SMS delivery.
- **`GEMINI_API_KEY`** — Optional cloud LLM refinement (deterministic offline pipeline works without it).
- **`GOOGLE_MAPS_API_KEY`** — Optional reverse geocoding from GPS coordinates.
- **`REDIS_URL` + PostgreSQL `DATABASE_URL`** — Shared multi-worker rate limiting, locks, and concurrent storage.

---

## 19. Known Limitations / Incomplete Features

- No visual modal builder yet for editing `custom_fields` inside `PolicyManager.tsx` (currently configured via policy JSON/API).
- Automated image/metadata checks (EXIF, `dHash`, Pillow visual delta) are advisory only — no deep CV semantic repair classifier.
- Offline retry intentionally requires foreground reconnect + valid session/OTP instead of silent zero-auth background submission.
- Hotspots use offline SVG grids & coarse rounded centroid plots rather than street-level basemap tiles.
- Real-device microphone & GPS hardware accuracy testing remains recommended on a GPS-enabled smartphone.
- `01_Source_Code/Backend/.venv/` exists locally inside the folder — excluded by root `.gitignore` (`CTRL_BREAKERS/.gitignore`) so it must not be committed or zipped.

---

## 20. Demo Screenshots

Genuine screenshots captured from the running LokSphere preview:

| Portal View | Preview |
|---|---|
| **Home / Landing Portal** | ![Home Landing Portal](../03_Demo/Screenshots/01_Home_Landing_Portal.png) |
| **Citizen Dashboard — My Complaints** | ![Citizen Dashboard My Complaints](../03_Demo/Screenshots/02_Citizen_Dashboard_My_Complaints.png) |

*(Additional screenshots recommended before final judging: Voice/Text Submission, Officer Consolidated Work Items, Verifier Sensitive Queue, Supervisor/Senior Officer Escalations, Admin Approval & Visibility, Policy Manager, and Hotspots Spatial Clusters.)*

---

## 21. Future Improvements

- Visual form-builder UI for V2–V4 `custom_fields` inside `PolicyManager.tsx`.
- Optional local/edge computer-vision before-vs-after repair verification model (remaining advisory).
- Live SMS/WhatsApp/email adapters for OTP and citizen follow-up delivery.
- Street-level GeoJSON/OSM ward boundary overlays in `HotspotMap.tsx`.
- Managed PostgreSQL + Redis + Gunicorn deployment pipeline with automated live red-team evaluations.

---

## 22. Team Information

- **Team Name:** **CTRL BREAKERS**
- **Project:** **LokSphere** (*HackFusion 4.0*)
- **Repository Hygiene:** Zero private `.db` files, `.env` secrets, `.secret_key`, or real citizen uploads are included in this submission package.
