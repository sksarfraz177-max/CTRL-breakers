# HackFusion 4.0 — Complete Technical Audit & Engineering Handbook

> **Audit Scope & Integrity Notice**
> - **Project Root:** `C:\Users\GUTS\Desktop\hackfusion4\finalproject1\audit_extract`
> - **Audit Type:** Read-only knowledge extraction (no source-code or database files modified).
> - **Verification Basis:** Direct inspection of backend Python modules, SQLAlchemy models, Alembic migrations, FastAPI routers, React 19 TypeScript frontend, Vitest/pytest suites, and read-only (`mode=ro`) SQLite schema probes.
> - **Secret Protection:** Zero passwords, API keys, tokens, `.secret_key` contents, or `.env` values are included anywhere in this document.
> - **Latest Verified Test Baseline (recorded during this session):**
>   - Backend `pytest`: **397 passed, 1 skipped, 2 pre-existing Pydantic warnings** (41 test files; `test_comprehensive_classification.py` + `test_location_false_positives.py` + all prior phases).
>   - Frontend `Vitest`: **9 test files passed (9), 33 tests passed (33)**.
>   - TypeScript (`tsc -p tsconfig.app.json --noEmit --incremental false`): **0 errors**.
>   - ESLint (`npx eslint .`): **0 errors, 0 warnings**.
>   - Production build (`npm run build`): **passed** (`frontend/dist`, main chunk `380.55 kB` / `112.84 kB` gzip).

---

## Table of Contents
1. [Project Overview](#1-project-overview)
2. [System Architecture](#2-system-architecture)
3. [Four Role-Isolated Portals](#3-four-role-isolated-portals)
4. [AI System — Detailed Technical Explanation](#4-ai-system--detailed-technical-explanation)
5. [Voice Complaint System & Automatic Analysis](#5-voice-complaint-system--automatic-analysis)
6. [Database — Complete Audit & ER Diagram](#6-database--complete-audit--er-diagram)
7. [Backend API Documentation (All Endpoints)](#7-backend-api-documentation-all-endpoints)
8. [Frontend Code Structure](#8-frontend-code-structure)
9. [Security & Accountability Audit](#9-security--accountability-audit)
10. [Policy Intelligence & Versioned Policies](#10-policy-intelligence--versioned-policies)
11. [Multi-Department Coordination & Loop Detection](#11-multi-department-coordination--loop-detection)
12. [Proactive AI Follow-up Agent](#12-proactive-ai-follow-up-agent)
13. [Complete Complaint Lifecycle Trace](#13-complete-complaint-lifecycle-trace)
14. [Testing & Quality Assurance](#14-testing--quality-assurance)
15. [Setup, Execution & Troubleshooting](#15-setup-execution--troubleshooting)
16. [Confirmed Limitations, Unverified Areas & Future Scope](#16-confirmed-limitations-unverified-areas--future-scope)
17. [Technical Viva — 55 Judge Questions & Answers](#17-technical-viva--55-judge-questions--answers)
18. [Beginner-Friendly Team Learning Guide](#18-beginner-friendly-team-learning-guide)
19. [Final Implementation Status Matrix](#19-final-implementation-status-matrix)

---

## 1. Project Overview

### Problem Statement
Traditional municipal grievance portals suffer from:
- **Account friction:** Citizens are forced to create accounts and fill rigid English-only forms.
- **Misrouting & weak multilingual support:** Hinglish, Marathi, Romanized Marathi, voice typos, and multi-issue complaints are frequently misrouted or dropped.
- **Lack of accountability:** The same officer who handles a complaint may also close it, and photo evidence can be reused or manipulated.
- **Policy rigidity:** SLA rules and department mappings are hardcoded in source code without version history, conflict checks, or snapshots for older complaints.
- **Single-department silos:** Real civic failures (e.g., water main burst damaging a road and causing sanitation hazards) span multiple departments with no dependency tracking or loop detection.
- **Silent stagnation:** Delayed complaints receive no proactive, truthful follow-up.

### Objective & Solution
**HackFusion 4.0** is a zero-budget, **offline-first**, multilingual, agentic civic grievance redressal system with:
- **No citizen accounts required** (single-use purpose-bound OTP + reusable tracking code).
- **Four strictly isolated portals:** Citizen, Resolving Officer, Independent Verification Officer, and Main Admin.
- **7-node LangGraph AI workflow** (`intake → language → classify → safety → understanding → duplicate → routing`) with bounded Damerau-Levenshtein fuzzy matching, morphological stemming, Devanagari oblique normalization, and optional Gemini enrichment.
- **Civic Memory & Recurrence Engine** separating active duplicates, post-resolution recurrences, and reopened originals.
- **Resolution Truth Engine** providing pure, deterministic, advisory-only contradiction checks and separation-of-duties enforcement.
- **Policy Intelligence** (draft → review → published → superseded lifecycle, conflict detection, diff/impact analysis, immutable complaint snapshots).
- **Multi-Department Coordination** (DAG dependencies, loop/bottleneck detection, SLA monitoring, escalation recommendations).
- **Proactive AI Follow-up Agent** (deterministic EN/HI/MR templates, human approval, strictly truthful delivery statuses).

### Complete Feature List (Implemented)
| Area | Feature | Status |
|---|---|---|
| Intake | Zero-account complaint filing with voice + text + optional GPS + optional photo | **Fully implemented** |
| Intake | 1.5s debounced automatic AI analysis + immediate voice-triggered analysis (`AbortController`) | **Fully implemented** |
| AI / NLP | 7-node LangGraph pipeline with EN/HI/MR/Hinglish/Romanized Marathi/typo tolerance | **Fully implemented** |
| AI / Safety | Prompt-injection hardening, strict LLM JSON validation, sensitive-case fail-closed review | **Fully implemented** |
| Memory | Duplicate vs recurrence vs reopened linking + hotspot aggregation (`civic_patterns`) | **Fully implemented** |
| Truth | Advisory Resolution Truth Engine with immutable `truth_assessments` snapshots | **Fully implemented** |
| Evidence | SHA-256 deduplication (`evidence_claims`), server IST watermark, GPS/clock flags, `.orig` archival | **Fully implemented** |
| Policies | Versioned policies, conflict detector, diff + SQL impact analyzer, future scheduling, rollback | **Fully implemented** |
| Coordination | Multi-department tasks, DAG dependency cycle prevention, loop detection, SLA alerts | **Fully implemented** |
| Follow-up | Observe → Recommend → Draft → Human Review → Record Action (EN/HI/MR, truthful delivery) | **Fully implemented** |
| Portals | 4 role-isolated portals with EN/HI/MR switching (`858` keys per language) + dark mode | **Fully implemented** |
| Migrations | Alembic revisions `0001`–`0005` + read-only production schema guard | **Fully implemented** |
| External SMS/Email/WhatsApp | Optional `SMS_WEBHOOK_URL`; **no** follow-up delivery channel active | **Configured (SMS) / Not implemented (follow-up channel)** |
| External AI / Maps | Optional `GEMINI_API_KEY`, `GOOGLE_MAPS_API_KEY`, optional `faster-whisper` | **Configured (optional), offline fallbacks active** |

---

## 2. System Architecture

### Technology Stack (Verified)
- **Backend (`backend/requirements.txt`):**
  - `fastapi==0.168.4`, `uvicorn[standard]==0.58.0`
  - `sqlalchemy==2.1.10`, `alembic==1.20.1`
  - `pydantic==2.14.4`, `python-multipart==0.0.37`
  - `pillow==13.0.0`, `httpx==0.29.0`, `langgraph==1.3.6`, `pytest==9.2.0`
  - Optional: `faster-whisper` (commented out in `requirements.txt`; detected dynamically via `importlib.util.find_spec`)
- **Frontend (`frontend/package.json`):**
  - `react==^19.3.1`, `react-dom==^19.3.1`, `lucide-react==^1.95.0`
  - `vite==^8.4.3`, `typescript==~6.0.3`
  - `vitest==^5.1.2`, `@testing-library/react==^16.3.3`, `@testing-library/user-event==^14.6.15`, `@testing-library/jest-dom==^8.0.0`, `jsdom==^31.3.0`
  - `eslint==^10.17.0`, `eslint-plugin-react-hooks==^7.1.1`, `typescript-eslint==^8.75.0`
- **Database:** SQLite (default local/demo; `PRAGMA foreign_keys=ON` enforced on connect) with SQLAlchemy/PostgreSQL compatibility branches in `database.py`, `policy_service.py`, and `routers/complaints.py`.

### High-Level Architecture Diagram

```mermaid
flowchart LR
    subgraph Client["Frontend (React 19 + Vite 8 + TypeScript)"]
        UI["4 Portals: Citizen / Officer / Verifier / Admin"]
        I18N["Lazy i18n (en / hi / mr — 858 keys each)"]
        API_TS["api.ts (fetch + AbortSignal + ApiError)"]
        UI --> API_TS
        UI --> I18N
    end

    subgraph Server["Backend (FastAPI — backend/main.py)"]
        MW["Security Headers Middleware + CORS + Safe 422 Handler"]
        R["6 Routers: complaints, staff, admin, policies, coordination, followups"]
        SEC["security.py (HMAC Tokens, scrypt, Single-use OTP, Rate Limit, Audit)"]
        AI["LangGraph 7-Node Pipeline (agents.py + classifier_nlp.py + understanding.py)"]
        SVC["Services: civic_memory, truth_engine/service, evidence, policy_*, coordination*, followup_agent, performance, assistant"]
        MW --> R
        R --> SEC
        R --> AI
        R --> SVC
    end

    subgraph Data["Persistence & Files"]
        DB[("SQLite / PostgreSQL (22 Tables via Alembic 0001–0005)")]
        FS[("Evidence Upload Dir (.orig / .jpg / .public.jpg)")]
    end

    subgraph Optional["Optional External Integrations (Offline Fallback Built-In)"]
        GEM["Gemini REST API (GEMINI_API_KEY)"]
        MAPS["Google Geocoding API (GOOGLE_MAPS_API_KEY)"]
        SMS["SMS Webhook (SMS_WEBHOOK_URL)"]
    end

    API_TS -- "/api/* JSON / FormData" --> MW
    SVC --> DB
    SVC --> FS
    AI -. "optional" .-> GEM
    SVC -. "optional" .-> MAPS
    R -. "optional" .-> SMS
```

### Complete Request-Response Lifecycle
1. Browser calls `api(method, path, body, opts)` in `frontend/src/api.ts` (adds `Authorization: Bearer <token>` if staff signed in, `Content-Type: application/json` for non-FormData, forwards optional `AbortSignal`).
2. In dev (`frontend/vite.config.ts`), Vite proxies `/api` to `http://127.0.0.1:8000`. In production/single-server mode (`backend/main.py`), FastAPI serves both `/api/*` and mounted static files from `frontend/dist`.
3. `security_headers` middleware attaches `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, strict `Content-Security-Policy`, and conditional `Strict-Transport-Security` (only on HTTPS or `TRUST_PROXY_HEADERS=1` behind nearest trusted proxy).
4. Pydantic v2 schemas (`backend/schemas.py`) validate payloads; `safe_validation_error` converts non-finite floats (`NaN`/`Infinity`) cleanly to HTTP `422`.
5. Router executes rate limiting (`security.limit()`), authentication/RBAC (`security.current_user` / `security.role()`), service logic, atomic DB writes, and privacy-safe `audit_log` entries.
6. `api.ts` returns parsed JSON or raises `ApiError(code, status, detail)` (preserving structured HTTP `409` conflict payloads) or rethrows `AbortError` silently.

### Startup Safety Guard (`backend/main.py` & `backend/database.py`)
- `main.py` runs `load_env()` → `validate_runtime_config()` → `startup_db()`.
- **Fail-closed production detection (`config.is_production()`):** Treats any environment *not* explicitly in `{"dev", "development", "local", "test"}` — or any hosting marker (`RENDER`, `RAILWAY_ENVIRONMENT`, `FLY_APP_NAME`, `DYNO`, `K_SERVICE`), conflicting `ENV`/`APP_ENV`, or non-localhost `CORS_ORIGINS` — as **production**.
- **In production:** `verify_production_schema()` performs a **strictly read-only** check of `alembic_version`, expected head revision, all ORM tables, and all ORM columns. Raises `RuntimeError` with remediation steps if unmigrated or outdated. Never auto-creates, alters, stamps, or upgrades.
- **In dev/test:** `init_db()` calls `Base.metadata.create_all()`, adds missing columns safely, and backfills legacy status/visibility/evidence claims.

---

## 3. Four Role-Isolated Portals

### 3.1 Citizen Portal (`frontend/src/Citizen.tsx`, `frontend/src/App.tsx`)
- **Purpose:** Frictionless civic filing, tracking, transparency feed, and citizen assistant with zero account registration.
- **Pages/Views:** Home (`/`), Register (`#/register`), Track (`#/track`), Public Feed (`#/public`), Assistant (`#/assistant`).
- **Features:**
  - Voice input (`Voice` component) with auto-stop + manual fallback.
  - 1.5s debounced automatic AI analysis (`POST /api/ai/understand`) + immediate voice-triggered analysis + manual **Analyse with AI** fallback button.
  - Missing-information clarification loop (at most one localized question at a time).
  - Duplicate warning preview (refs + scores only; zero other-citizen text leaked).
  - Optional GPS capture and optional photo upload (up to 3 citizen photos per complaint; retryable without re-filing).
  - Tracking via reusable `tracking_code` OR single-use `track` OTP token.
  - Feedback (1–5 rating, once per Resolved complaint) and dispute/reopen (`status == "Resolved"` only).
  - Citizen-safe multi-department progress timeline (`coordination.citizen_progress`) and approved public follow-ups (`followup_agent.citizen_followups`).
- **Data Visibility & Restrictions:** Public feed (`/api/public/complaints`) exposes only `visible=True`, non-`Disputed`, non-`false_report`, non-unreviewed-sensitive cases, omitting `phone`, `address`, `street`, `landmark`, `ward`, `ai_trace`, and GPS. Public photos serve `.public.jpg` (GPS stripped).

### 3.2 Resolving Officer Portal (`frontend/src/Staff.tsx`, `Coordination.tsx`, `FollowUps.tsx`)
- **Purpose:** Execute assigned complaint work and departmental tasks with photo/GPS evidence submission.
- **Tabs:** `complaints`, `tasks`, `followups`, `memory`, `performance`, `assistant`, `account`.
- **Permissions & Restrictions:**
  - Sees **only** complaints where `officer_id == user.id` (and excludes unreviewed sensitive complaints with HTTP `404`).
  - Sees **only** departmental tasks where `assigned_officer_id == user.id`; cannot complete another department's task or bypass dependencies.
  - Can start (`Assigned`/`Reopened` → `In Progress`), post progress reports, upload `before`/`after` evidence (only while `In Progress`; SHA-256 deduplicated globally via `evidence_claims`), and submit resolution (requires a **fresh** `after` photo received after last assignment/reopen/review cycle).
  - Cannot inspect/approve own resolutions, cannot approve/dismiss admin follow-ups, cannot modify policies, cannot toggle public visibility, and sees **only** individual own score + department aggregates on `/api/staff/leaderboard` (single-officer peer departments hidden).
  - Officer follow-up responses strip `review_note` (admin internal note stays private).

### 3.3 Independent Verification Officer Portal (`frontend/src/Staff.tsx`)
- **Purpose:** Separate-duties inspection before assignment and independent verification after work completion.
- **Tabs:** `complaints`, `assistant`, `account`.
- **Permissions & Restrictions:**
  - Can upload `inspection` photos, inspect `Pending Verification` complaints (`genuine`, `not_found`, `false_report`, `disputed`), and review `Resolution Under Verification` complaints (`approve: true/false`, `quality: 1-5`).
  - **Fail-closed sensitive review:** Cannot inspect, photograph, or review unreviewed sensitive complaints (`require_human_review()` → HTTP `409 review_required`).
  - **Separation of duties:** `review()` rejects HTTP `403 forbidden` if the verifier is the current `officer_id` OR any historical assignee / before/after/progress actor (`truth_service.is_officer_side_user()`).
  - **Coordination gate:** Cannot mark a complaint `Resolved` while required department tasks remain incomplete (`coordination.require_tasks_complete()`).
  - Single `not_found` inspection never marks a complaint as false — logs `further_investigation` and notifies Admin.
  - Cannot alter departmental task ownership, manage users, edit policies, or change public visibility.

### 3.4 Main Admin Portal (`frontend/src/Staff.tsx`, `PolicyManager.tsx`, `Coordination.tsx`, `CoordinationIntel.tsx`, `FollowUps.tsx`)
- **Purpose:** Governance, human safety review, officer assignment, visibility control, policy lifecycle, multi-department coordination, intelligence monitoring, follow-up approvals, rewards, and audit.
- **Tabs (12):** `complaints`, `coordination`, `followups`, `analytics`, `memory`, `performance`, `users`, `policies`, `settings`, `audit`, `assistant`, `account`.
- **Permissions & Controls:**
  - Human review (`review_ok`) unlocks sensitive complaints for downstream inspection/assignment/visibility.
  - Assign/reassign active officers, decide disputes (`accept`, `uphold_false`, `reinspect`).
  - Individual/bulk public visibility control (`POST /api/admin/visibility`), strictly blocked for unreviewed sensitive, `Disputed`, or `false_report` cases.
  - Full Policy Manager (draft, edit, conflict check, diff + impact stats, submit review, return, publish/schedule, archive, rollback).
  - Full Multi-Department Coordination (create/update tasks, dependencies, view history) + Coordination Intelligence (loops, overdue, at-risk, blocked, audited decisions).
  - Proactive Follow-up Agent (recommendations, draft, edit, approve, dismiss, truthful delivery status).
  - User management (create `officer`/`verifier` only — **no API endpoint can create another `admin`**; activate/deactivate; reset password incrementing `token_version`).
  - Rewards approval, legacy SLA fallback settings (blocked `409 policy_managed_sla` when a versioned policy is active), analytics, Civic Memory rebuild, Truth summary, and audit log (latest 300 entries).

---

## 4. AI System — Detailed Technical Explanation

> **Core Reality Check:** HackFusion 4.0 is **offline-first deterministic AI + optional validated LLM enrichment**. Every workflow node runs locally with zero paid APIs and zero required API keys. External Gemini calls are strictly optional (`GEMINI_API_KEY`) and guarded against hallucination, prompt injection, and unexpected JSON keys.

### 4.1 Configured Category Master (`backend/catalog.py`)
| Category | Department | Default SLA | Subcategories |
|---|---|---|---|
| `water` | Water Supply | 48 h | `leakage`, `no_supply`, `contaminated` |
| `roads` | Public Works | 168 h | `pothole`, `damaged` |
| `sanitation` | Sanitation | 48 h | `garbage`, `drainage` |
| `electricity` | Electricity | 24 h | `streetlight`, `outage`, `hazard` |
| `health` | Health | 72 h | `mosquito`, `facility` |
| `other` | General Administration | 120 h | `general` |

### 4.2 LangGraph 7-Node Pipeline (`backend/services/agents.py`)
Compiled via `langgraph.graph.StateGraph(State)` with sequential edges:
1. **`intake_agent` (`intake`):** Normalizes whitespace on citizen complaint text.
2. **`language_agent` (`language`):** Detects Devanagari script; distinguishes Marathi (`mr`) via markers `(आहे|नाही|आमच्या|आमच|झाल|पासून|ळ|रस्त्यात|खड्डे|पथदिवे|गल्लीत|तुंब|साच|पाणी|वीज)` vs Hindi (`hi`); falls back to `language_hint` or `en`.
3. **`classify_agent` (`classify`):**
   - Calls `_offline_classify(cls_text, policy_doc=policy_doc)` (respects active versioned policy taxonomy & escaped literal custom keywords — never compiles user keywords as regex!).
   - Masks explicit negations (`NEGATED_TERM_PATTERNS`, e.g., `"no garbage"`, `"not a pothole"`) *only* for category matching (never for `is_sensitive()`).
   - Evaluates **linear-time `CONTEXT_RULES`** (drainage vs dirty drinking water, drainage pipe burst, garbage blocking pipe, street lamp vs outage, transformer outage, electrical safety hazard priority, mosquito stagnant breeding, highway hole/pothole).
   - Evaluates **compositional non-adjacent intents** from `backend/services/classifier_nlp.py` (`evaluate_compositional_intents`), gated strictly by `enabled_pairs`, and blended with directional `max`/`min` (never double-stacking).
   - Applies **bounded Damerau-Levenshtein fuzzy token matching** (`max_dist=1` for len 5–7, `max_dist=2` for len ≥ 8, transposition cost `1`) guarded by first-character compatibility, `_FUZZY_BLOCKLIST`, and a cap of 250 unique ASCII tokens for O(N) performance.
   - Applies **vowel folding** (`fold_roman_vowels`), **light stemming** (`light_stem`), and **Devanagari oblique normalization** (`normalize_deva_oblique`: `ी→ि`, `ू→ु`).
   - Suppresses misleading generic tokens (`SUPPRESSED_GENERIC_PATTERNS`: `"clean water"`, `"dirty water"`, `"road light"`, `"street light"`).
   - Consumes matched phrase spans longest-first so phrases do not triple-count constituent words.
   - Explicitly tags `confidence_type = "heuristic_uncalibrated"`; flags `ambiguous_tie`, `category_only_no_subcategory_match`, `multiple_issues_ambiguous`, and `multiple_issues_review_recommended`.
   - Prioritizes active electrical safety hazards (`electricity/hazard`) over co-occurring non-safety issues while preserving secondary issues.
   - When `ai.enabled()` is true, invokes `ai.classify()` with `responseMimeType: "application/json"`, `temperature: 0`, strict `responseSchema`, and validates returned `category`, `subcategory`, `sensitive` against allowed taxonomy. On failure, sets `llm_failed=True`, `source="offline_fallback"`.
4. **`safety_agent` (`safety`):**
   - Runs `catalog.is_sensitive()` (Unicode NFKC, zero-width stripping, de-obfuscation separator removal, leetspeak translation across EN/HI/MR/Romanized terms + `SENSITIVE_PATTERNS`) plus any active policy `extra_sensitive_keywords` (compiled literally).
   - **Never** treats Gemini failure, classification uncertainty, or missing location as `sensitive=True`.
   - Sets `urgency="high"` if sensitive or matching `URGENT` / policy `urgent_keywords`; otherwise `"medium"`.
   - Builds initial `title` (truncated 80 chars) and Task-1 `missing` list.
5. **`understanding_agent` (`understanding_step`):**
   - Skips external `ai.understand()` for **sensitive complaints** AND skips redundant second HTTP call when `classify` already failed (`llm_failed=True`).
   - Calls `understanding.build_understanding()` (`backend/services/understanding.py`):
     - Extracts `location` (`area`, `street`, `landmark`, `ward`, `exact_address`), `duration`, `affected_asset`, `symptoms`, `urgency_indicators`.
     - **False-positive location protection:** Field-specific cleaners (`_clean_area`, `_clean_street`, `_clean_landmark`) strip leading possessives/noise/postposition clauses and reject `_NON_LOCATION_WORDS` (civic nouns, time/weather words, pronouns, generic place types) across EN/HI/MR/Romanized — applied to **both** offline regex matches and optional Gemini output.
     - **Grounding anti-hallucination:** `_is_grounded_in_text()` checks word-boundary presence (e.g., rejects `"Ward 1"` inside `"Ward 12"` and `"in"` as duration).
     - Records `disagreements` against the **original offline baseline** when Gemini differs.
     - Renders `main_problem` and `summary` in `display_lang` (`en`/`hi`/`mr`) without altering `original_text`.
     - Asks **at most one** localized clarification question (`location`, `details`, `multiple_issues`, or `category_confirmation`).
     - Sets `human_review_required = bool(final_sensitive)` strictly.
6. **`duplicate_agent` (`duplicate`):**
   - Computes character 3-gram cosine similarity (`similarity()`) + area match boost (`+0.15`) + recency boost (`+0.10` ≤ 7d, `+0.05` ≤ 30d).
   - Note: In `routers/complaints.py`, live preview & submission pass `history=[]` to `agents.analyze()` and instead delegate authoritative duplicate/recurrence linking to **`civic_memory.find_related_complaints()`** so preview, submission, and analytics use one consistent engine (Phase 0 fix).
7. **`routing_agent` (`routing`):** Assigns `sla_hours` from `effective_sla_map` (active policy SLA → legacy override → catalog default).

### 4.3 Civic Memory & Recurrence Engine (`backend/services/civic_memory.py`)
- **Offline, zero extra dependencies.**
- Normalizes location abbreviations (`rd→road`, `st→street`, `marg→road`, `prabhag→ward`, `ward no→ward`) and computes `haversine_metres()` (150 m GPS proximity).
- **Anti-false-merge rule:** Never links complaints based solely on `area` or `ward` — requires street, landmark, or close GPS.
- **Typed links (`complaint_links`):** Distinguishes `duplicate` (active complaint within `ACTIVE_DUPLICATE_WINDOW_DAYS = 14`), `recurrence` (new complaint after prior resolution), and `reopened` (original reopened complaint).
- **Pattern aggregation (`civic_patterns`):** Key-based upsert per `(location_key, category, subcategory)` (preserves stable IDs), tracks open/resolved/recurred/reopen/SLA-breach counts, nullable `avg_quality` / `avg_feedback` (never fabricated), `risk_level`, `risk_score`, `estimate_type="historical_heuristic"`, and recommended action key.
- Strictly excludes unreviewed sensitive complaints and enforces `officer_id == user.id` isolation.

### 4.4 Resolution Truth Engine (`backend/services/truth_engine.py` + `truth_service.py`)
- **Pure core (`truth_engine.py`):** Zero SQLAlchemy, zero network, zero mutation of `Complaint`.
- **Advisory-only (`auto_action_taken=False`):** Separates `verified_facts`, `reported_claims`, `inferences`, and `missing_evidence`.
- **Domain scope & injection checks:** Multilingual `_DOMAIN_TERMS` check complaint-vs-resolution alignment, flags generic non-descriptive notes (`"done"`, `"fixed"`, `"झाले"`, `"हो गया"`), and ignores prompt-injection phrases (`_INJECTION_PATTERNS`).
- **Cycle-aware:** Historical reopens surface as medium context, not automatic high contradiction on a fresh cycle.
- **Separation of duties:** Checks current officer, historical assignees, and all `before`/`after`/`progress` actors; unknown reviewer fails closed.
- **Short-circuit privacy:** Unreviewed sensitive complaints return `blocked_human_review` with no internal signal exposure. Snapshots in `truth_assessments` contain zero PII, raw text, private address, GPS, file paths, or SHA-256 hashes.

### 4.5 Role-Aware Assistant (`backend/services/assistant.py`)
- Queries strictly within `assistant.scope(db, user)`:
  - Citizen (`user=None`): public eligible complaints only (or own complaint if verified by `tracking_code`).
  - Officer: own `officer_id == user.id`, excluding unreviewed sensitive cases.
  - Verifier/Admin: all complaints in view.
- Deterministic templates in EN/HI/MR for status, summary, SLA, similar cases, draft report, and performance.
- Optional LLM reply polishing is validated by `_validate_polished_answer()` (rejects code fences, prompt-leak tokens, invented `GRV-*` refs outside `allowed_refs`, missing target ref, or unsafe claims like auto-approval/deletion/public visibility change).

### 4.6 Classifier Benchmark & Classification Reality
- **Deterministic vs LLM vs Agentic:**
  - `agents.py` / `classifier_nlp.py` / `understanding.py`: deterministic rules + morphological/fuzzy NLP + LangGraph state orchestration.
  - `ai.py`: optional Gemini 2.5 Flash (`GEMINI_MODEL` env default `gemini-2.5-flash`) external LLM refinement/understanding/STT.
  - `civic_memory.py`, `truth_engine.py`, `policy_conflicts.py`, `policy_diff.py`, `coordination*.py`, `followup_agent.py`: 100% deterministic.
- **Measured accuracy (verified in session):**
  - 53-case multilingual/typo/STT probe: **30/53 (56.6%) before → 53/53 (100.0%) after**.
  - 75-case `test_comprehensive_classification.py`: **75/75 (100.0%)** across all 13 `(category, subcategory)` pairs.
  - 12-case unseen indirect/OOD phrasing probe: **3/12 passed, 9 missed** (shows honest boundary of rule/fuzzy NLP vs semantic embeddings/LLMs — e.g., `"tripped on broken slab"` falsely hit electrical `"tripping"`).

---

## 5. Voice Complaint System & Automatic Analysis

Implemented in `Voice` and `Register` inside `frontend/src/Citizen.tsx` and `/api/ai/transcribe` in `backend/routers/complaints.py` + `backend/services/ai.py`.

### 5.1 Dual Capture Modes
1. **Browser SpeechRecognition mode** (default when `meta.server_stt` is falsy):
   - Uses `window.SpeechRecognition || window.webkitSpeechRecognition`.
   - Sets `lang = "${lang}-IN"`, `continuous = false`, `interimResults = true`, `maxAlternatives = 1`.
   - Stops immediately when a final utterance arrives (`finals.length > 0`), flushes pending interim text on `onend`.
   - Timeouts: `SILENCE_AUTO_STOP_MS = 2800` (after interim speech), `NO_SPEECH_TIMEOUT_MS = 10000`, `MAX_RECORDING_MS = 60000`.
2. **Server STT mode** (when `meta.server_stt` is true — Gemini enabled or `faster_whisper` installed):
   - Uses `navigator.mediaDevices.getUserMedia({ audio: true })` + `MediaRecorder`.
   - Optional Web Audio `AudioContext` + `AnalyserNode` RMS voice-activity detection (`rms > 0.025`, `SERVER_SILENCE_MS = 2500`).
   - Uploads blob to `POST /api/ai/transcribe` (max `10 MB`; strict MIME allowlist + real binary container validation in `ai.py`: WebM EBML, Ogg BOS/codecs, WAV RIFF, FLAC, MP4/M4A ftyp, MP3 ID3/MPEG-L3, AAC ADTS).
   - Backend tries Gemini audio transcription first, then optional local `faster_whisper` (`WHISPER_MODEL`, default `small`, `compute_type="int8"`).

### 5.2 Lifecycle, Safety & Errors
- States: `'idle' | 'starting' | 'listening' | 'processing'`.
- Duplicate session prevention + monotonic `sessionIdRef` ignores stale async `getUserMedia()` resolutions and callbacks.
- Unmount cleanup calls `stop(true)`, stopping all microphone tracks and closing `AudioContext`.
- Distinguishes `unsupported` (`voiceUnsupported`), `no-speech` (`voiceNoSpeech`), and mic/STT errors (`noMic`), while ignoring harmless `'aborted'` on manual stop.
- Manual start/stop button (`aria-pressed={isListening}`, disabled while `starting`/`processing`).

### 5.3 Automatic AI Analysis Integration (`Register`)
- **Typing debounce:** Calls `POST /api/ai/understand` `1500ms` (`AUTO_ANALYZE_DEBOUNCE_MS`) after typing stops (never per keystroke, ignored for `< 10` chars).
- **Voice trigger:** Calls `/api/ai/understand` **immediately** when voice transcription completes (if total text `>= 10` chars).
- **Cancellation & dedup:** `AbortController` + monotonic `reqIdRef` cancel outdated requests and drop stale responses; `lastDoneSigRef` / `inFlightSigRef` prevent duplicate requests.
- **Loading & errors:** Live-region `role="status"` indicator (`AI is analyzing...`, localized EN/HI/MR); separate `aiError` state preserves form submit errors; `AbortError` ignored silently.
- **Manual field protection:** Never overwrites manually edited location fields, `title`, or `category`/`subcategory`. Clears only AI-auto-filled locations (`autoLocRef`) when complaint text changes.
- **Manual fallback & safety:** **Analyse with AI** button remains active as immediate trigger/retry; complaints are **never** auto-submitted.

### 5.4 Limitations
- Browser `SpeechRecognition` depends on Chrome/Edge Web Speech API and network speech service when `server_stt` is disabled.
- Vitest tests use `FakeSpeechRecognition` in jsdom; physical microphone accuracy and `MediaRecorder` + RMS VAD have not been verified on live audio hardware.
- `faster-whisper` is optional and not installed in `backend/requirements.txt` by default.

---

## 6. Database — Complete Audit & ER Diagram

### 6.1 All 22 Tables (`backend/models.py` + `alembic_version`)
| # | Table | Purpose | Key Columns / Constraints / Indexes |
|---|---|---|---|
| 1 | `complaints` | Core grievance record (preserves original `description` verbatim) | PK `id`; FKs `officer_id→users`, `duplicate_of→complaints`, `recurrence_of→complaints`, `policy_version_id→policy_versions`; JSON `ai_trace`, `policy_snapshot`; indexed `category`, `department`, `status`, `phone`, `visible` |
| 2 | `users` | Staff accounts (`officer`, `verifier`, `admin`) | PK `id`; unique `login_id`; `password_hash` (scrypt), `token_version` (revocation), `active`, `reset_requested` |
| 3 | `otp_codes` | Hashed 6-digit OTP challenges | PK `id`; indexed `phone`; `code_hash` (HMAC), `attempts`, `used`, `created_at` |
| 4 | `otp_tokens` | Single-use purpose-bound OTP tokens | PK `id`; unique indexed `jti_hash`; indexed `phone`; `purpose`, `expires_at`, `consumed`, `consumed_at` |
| 5 | `status_history` | Append-only complaint status transitions | PK `id`; FK `complaint_id→complaints` (indexed); `previous`, `new`, `actor`, `reason`, `at` |
| 6 | `reports` | Inspection, progress, review, reopen, decision notes | PK `id`; FKs `complaint_id→complaints`, `user_id→users`; `kind`, `result`, `text`, `at` |
| 7 | `evidence` | Photo metadata (rows & files append-only) | PK `id`; FKs `complaint_id→complaints`, `user_id→users`; indexed `sha256`; `kind`, `path`, `latitude`, `longitude`, `accuracy`, `captured_at`, `received_at`, `flags` (JSON) |
| 8 | `evidence_claims` | Cross-worker unique SHA-256 deduplication claims | PK `sha256` (`String(64)`); `created_at` |
| 9 | `feedback` | Citizen post-resolution rating (1 per complaint) | PK `id`; unique FK `complaint_id→complaints`; `rating`, `comment`, `at` |
| 10 | `audit_log` | Immutable-style action audit trail | PK `id`; indexed `action`; `actor`, `target`, `detail` (JSON), `at` |
| 11 | `notifications` | In-app translated staff notifications | PK `id`; FK `user_id→users` (indexed); `key`, `ref`, `read`, `at` |
| 12 | `settings` | Key-value JSON config (`category_sla`, reward weights/milestones) | PK `key`; `value` (JSON) |
| 13 | `rewards` | Monthly officer reward snapshot | PK `id`; unique `month` (`YYYY-MM`); FK `officer_id→users`; `amount`, `snapshot` (JSON) |
| 14 | `civic_patterns` | Aggregated hotspot & recurrence intelligence | PK `id`; unique `(location_key, category, subcategory)`; counts, nullable `avg_quality`/`avg_feedback`, `risk_level`, `risk_score`, `estimate_type`, `evidence_refs` |
| 15 | `complaint_links` | Typed complaint relations (`duplicate`/`recurrence`/`reopened`) | PK `id`; unique `(complaint_id, related_complaint_id, link_type)`; FKs `complaint_id`, `related_complaint_id` → `complaints` |
| 16 | `truth_assessments` | Append-only Resolution Truth Engine snapshots (no PII/GPS) | PK `id`; FK `complaint_id→complaints`; `cycle_number`, `trigger`, `assessment_status`, `basis_level`, `contradiction_codes`, `snapshot` (JSON) |
| 17 | `policy_versions` | Versioned civic policies (ORM guards immutability on `published`/`superseded`) | PK `id`; unique indexed `version_number`; CheckConstraint `status`; `policy_document` (JSON), `effective_from`, `created_by`, `reviewed_by`, `published_at`, `rollback_reason` |
| 18 | `department_tasks` | Multi-department tasks per complaint | PK `id`; unique `(complaint_id, department)`; CheckConstraints `role`, `status`; FKs `complaint_id→complaints`, `assigned_officer_id→users`; `notes` (private), `sla_due`, timestamps |
| 19 | `department_task_dependencies` | DAG edges (`task_id` depends on `depends_on_task_id`) | PK `id`; unique `(task_id, depends_on_task_id)`; CheckConstraint `task_id != depends_on_task_id` |
| 20 | `department_task_history` | Append-only task mutation history | PK `id`; FKs `task_id`, `complaint_id`, `previous_officer_id`, `new_officer_id`; `action`, statuses, `actor`, `reason`, `at` |
| 21 | `followup_actions` | Proactive follow-up workflow records | PK `id`; unique indexed `dedup_key`; FKs `complaint_id`, `task_id`; CheckConstraints `audience`, `language`, `status`, `delivery_status`; `message_text`, `officer_response`, `review_note` (private) |
| 22 | `alembic_version` | Tracks applied Alembic revision (present in migrated DBs) | `version_num` |

### 6.2 Entity-Relationship Diagram (Actual Schema)

```mermaid
erDiagram
    users ||--o{ complaints : "officer_id"
    users ||--o{ reports : "user_id"
    users ||--o{ evidence : "user_id"
    users ||--o{ notifications : "user_id"
    users ||--o{ rewards : "officer_id"
    users ||--o{ department_tasks : "assigned_officer_id"

    policy_versions ||--o{ complaints : "policy_version_id"

    complaints ||--o{ complaints : "duplicate_of / recurrence_of"
    complaints ||--o{ status_history : "complaint_id"
    complaints ||--o{ reports : "complaint_id"
    complaints ||--o{ evidence : "complaint_id"
    complaints ||--o| feedback : "complaint_id"
    complaints ||--o{ complaint_links : "complaint_id / related_complaint_id"
    complaints ||--o{ truth_assessments : "complaint_id"
    complaints ||--o{ department_tasks : "complaint_id"
    complaints ||--o{ department_task_history : "complaint_id"
    complaints ||--o{ followup_actions : "complaint_id"

    department_tasks ||--o{ department_task_dependencies : "task_id / depends_on_task_id"
    department_tasks ||--o{ department_task_history : "task_id"
    department_tasks ||--o{ followup_actions : "task_id"
```

Standalone tables (no FK constraints): `otp_codes`, `otp_tokens`, `evidence_claims`, `audit_log`, `settings`, `civic_patterns`, `alembic_version`.

### 6.3 Alembic Migration History (`backend/migrations/versions/`)
1. `0001_baseline` (`down_revision=None`): Baseline 16-table HackFusion schema.
2. `0002_complaint_self_fks_and_indexes` (`down_revision=0001_baseline`): Adds self-referencing FKs and indexes for `complaints.duplicate_of` and `complaints.recurrence_of` (with orphan preflight check + SQLite batch safety).
3. `0003_policy_versions_and_snapshots` (`down_revision=0002_...`): Adds `policy_versions` table and nullable `policy_version_id` / `policy_snapshot` on `complaints`.
4. `0004_department_coordination` (`down_revision=0003_...`): Adds `department_tasks`, `department_task_dependencies`, `department_task_history`.
5. `0005_followup_actions` (`down_revision=0004_...`): Adds `followup_actions`.

### 6.4 Comparison of Database Files (Verified Read-Only)
| File | Size | Tables | Alembic Rev | Complaints | Users (No Passwords) | Purpose |
|---|---|---|---|---|---|---|
| `backend/hackfusion.db` | 229,376 B | 16 | Unstamped (`None`) | 0 | `ADMIN`, `OFF001` (Water), `OFF002` (Public Works), `VER001`, `OFF003` (Health) | Original untouched pre-Alembic DB |
| `backend/demo.db` | 278,528 B | 16 | Unstamped (`None`) | 11 | `ADMIN`, `VER001`, `OFF001`, `OFF002` | Original untouched seeded demo DB (has legacy absolute evidence paths) |
| `backend/demo_presentation.db` | 430,080 B | 22 | `0005_followup_actions` | 11 | `ADMIN`, `VER001`, `OFF001` (Water), `OFF002` (Public Works), `OFF003` (Sanitation), `OFF004` (Electricity) | Dedicated migrated presentation copy (paired with `demo_uploads_presentation/`) |

---

## 7. Backend API Documentation (All Endpoints)

All router routes are mounted under prefix **`/api`** in `backend/main.py` (`GET /api/health` is registered directly on `app`).

### 7.1 Health & Citizen / Public (`routers/complaints.py`)
| Method | Endpoint | Purpose | Auth / Role | Request / Query | Response Summary |
|---|---|---|---|---|---|
| GET | `/api/health` | Liveness check | Public | — | `{"status": "ok"}` |
| GET | `/api/meta` | Active policy taxonomy, `server_stt`, `gemini` flags | Public | — | `categories`, `server_stt`, `gemini` |
| POST | `/api/otp/send` | Issue 6-digit OTP (`dev_code` only if `DEV_OTP=1` non-prod) | Public (rate-limited) | `OtpSend` (`phone`) | `{"sent": true, ...}` |
| POST | `/api/otp/verify` | Verify OTP → single-use purpose-bound token | Public (rate-limited) | `OtpVerify` (`phone`, `code`, `purpose`) | `{"otp_token": "..."}` |
| POST | `/api/ai/analyze` | Quick preview classification & duplicates | Public (rate-limited) | `Analyze` (`text`, `language`, `area`) | Classification fields + `duplicates` refs/scores |
| POST | `/api/ai/understand` | Full structured complaint understanding & Civic Memory preview | Public (rate-limited) | `UnderstandRequest` | Full `understanding` dict + `duplicates` + `recurrences` |
| POST | `/api/ai/transcribe` | Audio STT (Gemini or local Whisper) | Public (rate-limited) | Multipart `audio` (≤ 10 MB) | `{"text": "..."}` |
| POST | `/api/complaints/` | Submit new complaint + policy snapshot + Civic Memory links | `submit` OTP token | `ComplaintCreate` | `ref`, `tracking_code`, `category`, `department` |
| POST | `/api/complaints/{complaint_ref}/photo` | Upload citizen photo (max 3) | `tracking_code` | Form `tracking_code`, `photo` | `{"ok": true}` |
| POST | `/api/complaints/track` | Track complaint + citizen progress + approved follow-ups | `tracking_code` or `track` OTP | `Track` | Complaint summary, `history`, `feedback`, `coordination`, `followups` |
| POST | `/api/complaints/feedback` | Rate Resolved complaint (once) | `tracking_code` or `feedback` OTP | `FeedbackIn` | `{"ok": true}` |
| POST | `/api/complaints/reopen` | Reopen Resolved complaint + pre/post Truth snapshots | `tracking_code` or `reopen` OTP | `Reopen` | `{"ok": true}` |
| GET | `/api/public/complaints` | Filterable public transparency feed | Public | `q`, `category`, `area`, `status`, `date_from`, `date_to`, `order`, `limit`, `offset` | List of sanitized public complaint objects |
| GET | `/api/public/stats` | Public complaint counts | Public | — | `total`, `resolved`, `in_progress`, `pending` |
| GET | `/api/public/photos/{evidence_id}` | Serve `.public.jpg` (GPS stripped) for eligible Resolved cases | Public | — | `image/jpeg` (`no-store`) |
| POST | `/api/ai/citizen` | Citizen role-scoped AI assistant | Public (optional `tracking_code`) | `Ask` | `{"answer": "..."}` |

### 7.2 Auth, Shared Staff, Officer & Verifier (`routers/staff.py`)
| Method | Endpoint | Purpose | Auth / Role | Request / Query | Response Summary |
|---|---|---|---|---|---|
| POST | `/api/auth/login` | Staff login → 8h HMAC Bearer token | Public (rate-limited) | `Login` | `token`, `user` |
| POST | `/api/auth/forgot` | Flag `reset_requested=True` (constant response) | Public (rate-limited) | `Forgot` | `{"ok": true}` |
| POST | `/api/auth/logout` | Increment `token_version` (revoke token) | Any staff | — | `{"ok": true}` |
| POST | `/api/auth/password` | Change password + rotate token | Any staff | `Password` | `{"token": "..."}` |
| PUT | `/api/auth/language/{lang}` | Save staff language (`en`/`hi`/`mr`) | Any staff | Path `lang` | `{"ok": true}` |
| GET | `/api/staff/complaints` | Role-scoped complaint queue | Any staff | — | List of `staff_view` dicts |
| GET | `/api/staff/complaints/{complaint_ref}` | Complaint detail + history, reports, evidence, feedback | Any staff (isolated) | — | Full detail dict |
| GET | `/api/staff/photos/{evidence_id}` | Serve staff `.jpg` photo (`.orig` never served) | Any staff (isolated) | — | `image/jpeg` (`private, no-store`) |
| GET | `/api/staff/notifications` | Latest 30 notifications | Any staff | — | List of notification dicts |
| POST | `/api/staff/notifications/read` | Mark all notifications read | Any staff | — | `{"ok": true}` |
| POST | `/api/ai/staff` | Role-scoped staff assistant | Any staff | `Ask` | `{"answer": "..."}` |
| GET | `/api/staff/leaderboard` | Performance metrics (officers see self + dept aggregates) | `officer`, `admin` | `period` (`month`/`quarter`/`year`) | Scoped object or full list |
| GET | `/api/staff/memory/summary` | Civic Memory hotspots | `officer`, `admin` | `days`, `category`, `risk_level` | Aggregated patterns |
| GET | `/api/staff/memory/patterns/{pattern_id}` | Single Civic Memory pattern detail | `officer`, `admin` | — | Pattern detail |
| GET | `/api/staff/complaints/{complaint_ref}/memory` | Complaint-specific memory links | Any staff (isolated) | — | Related cases |
| GET | `/api/staff/complaints/{complaint_ref}/truth` | Live Truth assessment + snapshot history | Any staff (isolated) | — | Advisory assessment + `snapshots` |
| POST | `/api/staff/complaints/{complaint_ref}/truth/assess` | Record manual Truth snapshot | `admin`, `verifier` | — | Snapshot + history |
| POST | `/api/officer/{complaint_ref}/start` | Transition `Assigned`/`Reopened` → `In Progress` | `officer` (owner) | — | `{"ok": true}` |
| POST | `/api/officer/{complaint_ref}/progress` | Add progress report | `officer` (owner) | `Note` | `{"ok": true}` |
| POST | `/api/officer/{complaint_ref}/evidence` | Upload `before`/`after` photo + SHA-256 claim | `officer` (owner) | Form `kind`, `latitude`, `longitude`, `accuracy`, `captured_at`, `photo` | `{"ok": true, "flags": [...]}` |
| POST | `/api/officer/{complaint_ref}/submit` | Submit resolution (requires fresh `after` photo) | `officer` (owner) | `Note` | `{"ok": true}` |
| POST | `/api/verifier/{complaint_ref}/photo` | Upload `inspection` photo | `verifier` | Form coords, `captured_at`, `photo` | `{"ok": true}` |
| POST | `/api/verifier/{complaint_ref}/inspect` | Inspect `Pending Verification` complaint | `verifier` | `Inspection` | `{"ok": true}` |
| POST | `/api/verifier/{complaint_ref}/review` | Approve/reject resolution (SoD + task gate) | `verifier` (non-officer-side) | `Review` | `{"ok": true}` |

### 7.3 Main Admin (`routers/admin.py`, prefix `/api/admin`)
| Method | Endpoint | Purpose | Role | Request / Response |
|---|---|---|---|---|
| GET | `/api/admin/users` | List staff users (no password hashes) | `admin` | List of users |
| POST | `/api/admin/users` | Create `officer` or `verifier` | `admin` | `NewUser` → `{"ok": true}` |
| PATCH | `/api/admin/users/{user_id}` | Activate/deactivate/reset password (bumps `token_version`) | `admin` | `UserPatch` → `{"ok": true}` |
| POST | `/api/admin/complaints/{complaint_ref}/assign` | Assign active officer | `admin` | `Assign` → `{"ok": true}` |
| POST | `/api/admin/complaints/{complaint_ref}/decide` | Human review / dispute decision (`review_ok`, `accept`, `reinspect`, `uphold_false`) | `admin` | `Decision` → `{"ok": true}` |
| POST | `/api/admin/visibility` | Toggle public visibility/photos/note | `admin` | `Visibility` → `{"ok": true}` |
| GET | `/api/admin/analytics` | Department totals, recurrence, alerts, at-risk | `admin` | Analytics JSON |
| GET | `/api/admin/audit` | Latest 300 audit log entries | `admin` | List of audit records |
| GET | `/api/admin/categories` | Baseline categories + legacy SLA overrides | `admin` | List of category configs |
| PUT | `/api/admin/categories/sla` | Update legacy SLA fallback (**409 `policy_managed_sla`** if policy active) | `admin` | `SlaPolicyIn` → `overrides` |
| GET | `/api/admin/settings` | Get reward weights/milestones | `admin` | Settings JSON |
| PUT | `/api/admin/settings` | Update reward weights/milestones | `admin` | `SettingsIn` → `{"ok": true}` |
| GET | `/api/admin/rewards` | List approved monthly rewards | `admin` | List of rewards |
| POST | `/api/admin/rewards/approve` | Approve monthly reward snapshot | `admin` | `Approve` → `{"ok": true}` |
| POST | `/api/admin/memory/rebuild` | Rebuild `civic_patterns` table | `admin` | `{"ok": true, "patterns": N}` |
| GET | `/api/admin/truth/summary` | Admin Resolution Truth summary | `admin` | Summary JSON |

### 7.4 Policy Management (`routers/policies.py`, prefix `/api/admin/policies`, all `admin`)
| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/admin/policies` | List all versions + active ID/version |
| GET | `/api/admin/policies/active` | Resolve currently effective policy (or baseline fallback) |
| GET | `/api/admin/policies/{policy_id}` | Full policy version including `policy_document` |
| POST | `/api/admin/policies` | Create new draft (`PolicyCreateIn`) |
| PUT | `/api/admin/policies/{policy_id}` | Update draft (`PolicyUpdateIn`; immutable rejected) |
| POST | `/api/admin/policies/{policy_id}/submit-review` | Transition `draft → in_review` |
| POST | `/api/admin/policies/{policy_id}/return` | Transition `in_review → draft` (`PolicyReturnIn`) |
| GET | `/api/admin/policies/{policy_id}/conflicts` | Deterministic conflict detector report |
| GET | `/api/admin/policies/{policy_id}/diff` | Diff + SQL-backed impact analysis (`?against=ID`) |
| POST | `/api/admin/policies/{policy_id}/publish` | Gate conflicts + publish immediately or schedule future (`PolicyPublishIn`; `409` on critical/unacked high) |
| POST | `/api/admin/policies/{policy_id}/rollback` | Create NEW published version from earlier version (`PolicyRollbackIn`) |
| POST | `/api/admin/policies/{policy_id}/archive` | Archive draft (`PolicyArchiveIn`) |

### 7.5 Multi-Department Coordination (`routers/coordination.py`)
| Method | Endpoint | Purpose | Role |
|---|---|---|---|
| GET | `/api/admin/coordination/departments` | Valid departments & shortest SLA from active policy | `admin` |
| GET | `/api/admin/complaints/{complaint_ref}/tasks` | List tasks, suggestions, dependencies, history | `admin` |
| POST | `/api/admin/complaints/{complaint_ref}/tasks` | Create departmental task (`DepartmentTaskCreateIn`) | `admin` |
| PATCH | `/api/admin/complaints/{complaint_ref}/tasks/{task_id}` | Update/reassign task (`DepartmentTaskUpdateIn`) | `admin` |
| POST | `/api/admin/complaints/{complaint_ref}/tasks/{task_id}/dependencies` | Add acyclic dependency edge | `admin` |
| DELETE | `/api/admin/complaints/{complaint_ref}/tasks/{task_id}/dependencies/{depends_on_task_id}` | Remove dependency edge | `admin` |
| GET | `/api/staff/complaints/{complaint_ref}/tasks` | View complaint tasks (isolated for officer) | Any staff |
| GET | `/api/officer/tasks` | Officer's assigned tasks (excludes unreviewed sensitive) | `officer` |
| PATCH | `/api/officer/tasks/{task_id}` | Update own assigned task (`OfficerTaskUpdateIn`) | `officer` |
| GET | `/api/admin/coordination/intelligence` | Global loops, overdue, at-risk, blocked, recommendations | `admin` |
| GET | `/api/admin/complaints/{complaint_ref}/intelligence` | Single-complaint coordination intelligence | `admin` |
| POST | `/api/admin/coordination/intelligence/decision` | Record audited admin intervention decision | `admin` |
| GET | `/api/officer/tasks/{task_id}/alerts` | Scoped alert for officer's assigned task | `officer` |

### 7.6 Proactive AI Follow-up Agent (`routers/followups.py`)
| Method | Endpoint | Purpose | Role |
|---|---|---|---|
| GET | `/api/admin/followups/recommendations` | Observe & recommend proactive follow-ups | `admin` |
| GET | `/api/admin/followups` | List follow-up history (`status`, `complaint_ref` filters) | `admin` |
| POST | `/api/admin/followups/drafts` | Create deterministic or custom draft (`FollowUpDraftIn`) | `admin` |
| PATCH | `/api/admin/followups/{followup_id}` | Edit draft / mark `in_review` (`FollowUpUpdateIn`) | `admin` |
| POST | `/api/admin/followups/{followup_id}/approve` | Approve draft (truthful delivery status) | `admin` |
| POST | `/api/admin/followups/{followup_id}/dismiss` | Dismiss recommendation/draft (`FollowUpDismissIn`) | `admin` |
| POST | `/api/admin/followups/{followup_id}/confirm-delivery` | Fails closed with **HTTP `409 delivery_channel_unconfigured`** | `admin` |
| GET | `/api/officer/followups` | Assigned officer/dept follow-ups (`review_note` stripped) | `officer` |
| POST | `/api/officer/followups/{followup_id}/respond` | Record factual officer response | `officer` |

---

## 8. Frontend Code Structure

- **Entry & Shell:** `frontend/src/main.tsx`, `frontend/src/App.tsx` (hash routing `#/register`, `#/track`, `#/public`, `#/assistant`, `#/staff`; keeps `Staff` mounted via `hidden` so logins survive page switches; dark/light theme stored in `store.ts`).
- **Portals & Lazy-Loaded Modules (`Staff.tsx` uses `React.lazy()`):**
  - `Citizen.tsx` (45 kB): `Voice`, `Otp`, `Register`, `TrackPage`, `PublicCards`, `PublicPage`.
  - `Staff.tsx` (73 kB): Auth shell + role-based sidebar + Complaints, Analytics, Memory, Performance, Users, Settings, Audit, Account.
  - `PolicyManager.tsx` (52 kB, lazy chunk `32.15 kB`): Overview, Editor, Change Visualizer, Conflict Detector, Review/Publish/Schedule/Rollback, History.
  - `Coordination.tsx` (21 kB, lazy chunk `13.23 kB`): `CoordinationPanel` (Admin) + `OfficerTasksView`.
  - `CoordinationIntel.tsx` (11 kB, lazy chunk `8.38 kB`): Loop/bottleneck/SLA intelligence dashboard.
  - `FollowUps.tsx` (11 kB, lazy chunk `7.75 kB`): `AdminFollowUpsPanel` + `OfficerFollowUpsPanel`.
- **Shared Modules:**
  - `api.ts`: `api()`, `ApiError`, `photoUrl()`, `setToken()`, `DEMO` toggle (`VITE_DEMO=1`).
  - `ui.tsx`: `Badge`, `Chat`, `CopyButton`, `EmptyState`, `Err`, `Field`, `Photo`, `Skeleton`, `Stat`, `locate()`, `useAction()`, `useLoad()`.
  - `i18n.tsx` + `i18n/{en,hi,mr}.json`: **858 keys per language**; `en.json` bundled eagerly, `hi.json` and `mr.json` lazy-loaded (`~87 kB` each) to keep main bundle compact (`380.55 kB` / `112.84 kB` gzip).
  - `mock.ts`: Standalone client-side demo mock (`VITE_DEMO=1`, used for `npm run build:demo` → `demo.html`).
  - `App.css` (41 kB): Responsive layout (navbar collapses cleanly below `1120px`), light/dark CSS variables.
- **Test Setup:** `vitest.config.ts` (`jsdom`, `setupFiles: ['./src/test/setup.ts']`, `restoreMocks: true`, `clearMocks: true`) + 9 test files in `frontend/src/test/`.

---

## 9. Security & Accountability Audit

| Control | Implementation | File |
|---|---|---|
| **Password Hashing** | `scrypt` (`n=2^14, r=8, p=1`, random 16-byte salt), constant-time `hmac.compare_digest` | `backend/security.py` |
| **Token Signing & Revocation** | Base64 JSON + HMAC-SHA256 using `SECRET_KEY` (≥ 32 chars in prod); `token_version` bumped on logout, password change, user update | `backend/security.py`, `routers/staff.py`, `routers/admin.py` |
| **Single-Use OTP Tokens** | `otp_tokens` stores `jti_hash`, `phone`, `purpose` (`submit`/`track`/`feedback`/`reopen`), `consumed` flag updated atomically; 5-attempt cap on `otp_codes` | `backend/security.py`, `routers/complaints.py` |
| **RBAC & Isolation** | `role()` dependency + `visible_to()` + `assistant.scope()` enforce officer-only own complaints/tasks; no endpoint can create another `admin` | `security.py`, `routers/*.py`, `assistant.py` |
| **Sensitive Case Guard** | `require_human_review()` fails closed (`409 review_required`) across inspection, assignment, officer actions, review, visibility, truth, and public feed | `workflow.py`, `routers/*.py` |
| **Separation of Duties** | `truth_service.is_officer_side_user()` blocks verifier review (`403`) if user was current/historical officer or evidence/progress actor | `routers/staff.py`, `truth_service.py` |
| **Evidence Integrity** | Strict Pillow decode (JPEG/PNG/WEBP, ≤ 8 MB, ≤ 40 MP, ≤ 10,000 px), untouched `.orig` (never served), staff `.jpg` + GPS-stripped `.public.jpg`, server-IST watermark, `O_EXCL`/`O_NOFOLLOW` symlink-proof writes, `evidence_claims` global SHA-256 dedup | `services/evidence.py`, `routers/staff.py` |
| **Path Traversal Protection** | `resolve_evidence_file()` allows only `.jpg`/`.public.jpg`, checks `is_relative_to(ROOT)`, rejects null bytes & symlinked parents | `services/evidence.py` |
| **Audio Upload Validation** | Strict MIME allowlist + binary magic/structure validators for WebM, Ogg, WAV, FLAC, MP4/M4A, MP3, AAC | `services/ai.py` |
| **Rate Limiting** | Thread-safe, memory-bounded (`10,000` keys max) in-memory limiter with per-prefix TTL sweeps | `backend/security.py` |
| **Security Headers** | `nosniff`, `DENY`, `no-referrer`, strict CSP, conditional HSTS | `backend/main.py` |
| **Audit Logging** | Privacy-safe `audit_log` entries (no raw complaint text, phone, OTP, or auth tokens) | `security.py`, `routers/*.py` |

**Identified Security Limitations / Risks:**
- In-memory rate limiter (`_hits`) is **single-process only** — multi-worker deployments need Redis/shared store.
- Custom HMAC bearer tokens (not standard JWT) work cleanly for one monolith but lack external IdP/JWKS interoperability.
- `device GPS` and `captured_at` from officer phones are **explicitly unverified client metadata** (only flagged via `gps_mismatch` > 200 m and `clock_mismatch` > 600 s).
- `staff_view()` stores `ai_trace` and `public_note` on DB; any future external LLM integration must keep sensitive complaints excluded (currently enforced in `understanding_step`).
- Staff token in frontend is kept in memory/store (`api.ts`); cookie-based `HttpOnly` sessions would further reduce XSS blast radius.

---

## 10. Policy Intelligence & Versioned Policies

- **Files:** `models.py` (`PolicyVersion`), `services/policy_conflicts.py`, `services/policy_diff.py`, `services/policy_service.py`, `routers/policies.py`, `frontend/src/PolicyManager.tsx`.
- **Lifecycle:** `draft → in_review → published → superseded`, plus `in_review → draft` (return), `draft → archived`, and **rollback by creating a NEW version** copied from an earlier version.
- **Immutability:** SQLAlchemy `before_update` and `before_delete` listeners on `PolicyVersion` reject any edit/delete to `published`/`superseded` versions (except `published → superseded` status transition).
- **Conflict Detector (`policy_conflicts.py`):** Deterministic, zero AI, literal normalized comparisons (`critical`, `high`, `medium`, `warning`).
  - `critical` conflicts **always block** publishing/rollback (`HTTP 409`).
  - `high` conflicts block unless explicitly acknowledged with server-stamped `admin_id`, `reason` (≥ 5 chars), and UTC timestamp stored in `audit_log`.
- **Change Visualizer & Impact (`policy_diff.py`):** Pure deterministic diff (`added`/`removed`/`modified`) with localized `explanation_key` + `explanation_params`, plus SQL aggregate impact counts scoped to changed categories (excluding unreviewed sensitive complaints and exposing zero PII).
- **Scheduling & Snapshots:** `get_active_policy(db, at)` selects the latest `published` version where `coalesce(effective_from, published_at) <= ref_dt`. Future-scheduled policies never activate early or supersede the current policy. Concurrent publishing is serialized via `_PUBLISH_LOCK` (+ `FOR UPDATE` on non-SQLite).
- **Historical Preservation:** Every new complaint stores immutable `policy_version_id` and `policy_snapshot`; existing complaints retain their original department, category, and SLA. Legacy `PUT /api/admin/categories/sla` returns **`409 policy_managed_sla`** once a versioned policy is active.

---

## 11. Multi-Department Coordination & Loop Detection

- **Files:** `models.py` (`DepartmentTask`, `DepartmentTaskDependency`, `DepartmentTaskHistory`), `services/coordination.py`, `services/coordination_intelligence.py`, `routers/coordination.py`, `frontend/src/Coordination.tsx`, `frontend/src/CoordinationIntel.tsx`.
- **Task Model:** Unique `(complaint_id, department)`, `role` (`lead` | `supporting`), `status` (`pending`, `assigned`, `in_progress`, `blocked`, `completed`, `cancelled`), optional `assigned_officer_id`, private `notes`, `sla_due`.
- **Advisory Suggestions:** Derived deterministically from the complaint's `classify` trace (`detected_issues` / `secondary_issues`) and valid active-policy departments; never auto-created without admin approval.
- **DAG Dependencies:** Directed edges (`task_id` depends on `depends_on_task_id`); self-edges blocked by DB CheckConstraint, multi-hop cycles blocked by cycle detection in `coordination.py`, and completion blocked while dependencies remain incomplete.
- **Resolution Gate:** `coordination.require_tasks_complete()` prevents verifier from marking a complaint `Resolved` until required departmental tasks finish.
- **Loop & Bottleneck Detection (`coordination_intelligence.py`):**
  - `_has_ping_pong()` detects `A → B → A` department oscillation from `DepartmentTaskHistory`.
  - Tracks repeated reassignments, blocked tasks, stalled tasks (`STALLED_MAX_HOURS = 24.0`), approaching SLA (`SLA_WARNING_PCT = 0.75`), and overdue tasks.
  - Deduplicated via `dedup_key`.
  - Strictly advisory: **zero automatic reassignment, zero automatic closure**. Admin intervention decisions are audited via `POST /api/admin/coordination/intelligence/decision` (`coord_intel_decision`).

---

## 12. Proactive AI Follow-up Agent

- **Files:** `models.py` (`FollowUpAction`), `services/followup_agent.py`, `routers/followups.py`, `frontend/src/FollowUps.tsx`.
- **Controlled Workflow:** `Observe → Analyze → Recommend → Draft → Human Review → Record Action`.
- **6 Trigger Types:** `approaching_sla`, `overdue_sla`, `task_no_progress`, `blocked_task`, `missing_citizen_info`, `repeated_delay`.
- **Deduplication:** DB-unique `dedup_key` prevents duplicate follow-ups for the same condition.
- **Factual Multilingual Templates (EN / HI / MR):** Localized category names, department names, statuses, and SLA notes — never invents repair dates, progress, or commitments.
- **Truthful Delivery Status:** Allowed values are `not_sent`, `pending_channel`, `sent_confirmed`, `delivered_confirmed`. Because no SMS/WhatsApp/email delivery channel is integrated for follow-ups, `POST /api/admin/followups/{id}/confirm-delivery` **always fails closed with HTTP `409 delivery_channel_unconfigured`**.
- **Visibility Isolation:** Citizens see only approved public follow-ups inside `/api/complaints/track`. Officers see only assigned officer/department follow-ups with `review_note` stripped. Unreviewed sensitive complaints are excluded from proactive scanning.

---

## 13. Complete Complaint Lifecycle Trace

1. **Draft & Auto-Analyze:** Citizen speaks/types in `Citizen.tsx` (`Voice` / `Register`). After 1.5s pause (or immediately after voice), `api.ts` sends `POST /api/ai/understand` → `routers/complaints.py:understand()` → `agents.understand_complaint()`.
2. **OTP Verification:** Citizen calls `POST /api/otp/send` → `POST /api/otp/verify` (`purpose="submit"`), receiving a single-use HMAC-signed token tracked in `otp_tokens`.
3. **Submission & Snapshot:** `POST /api/complaints/` (`create_complaint`) validates `ComplaintCreate` against effective policy taxonomy, runs `agents.analyze()` + `civic_memory.find_related_complaints()`, consumes OTP token atomically, captures immutable `policy_snapshot`, writes `Complaint` + `complaint_links` + `status_history` (`Submitted` → `Pending Verification`) + `audit_log` (`ai_classified`), notifies `verifier` (and `admin` if sensitive/duplicate/recurrence), and refreshes `civic_patterns`.
4. **Optional Citizen Photo:** `POST /api/complaints/{ref}/photo` saves `.orig`, `.jpg`, `.public.jpg` via `evidence.save()`.
5. **Sensitive Review (if flagged):** Admin calls `POST /api/admin/complaints/{ref}/decide` (`action="review_ok"`), unlocking downstream workflows.
6. **Independent Verification (Pre-Work):** Verifier calls `POST /api/verifier/{ref}/photo` + `POST /api/verifier/{ref}/inspect`. `genuine` → `Verified` (notifies Admin); `false_report`/`disputed` → `Disputed`.
7. **Assignment & Optional Multi-Dept Tasks:** Admin calls `POST /api/admin/complaints/{ref}/assign` (`Verified` → `Assigned`, notifies Officer) and optionally creates `department_tasks` + dependencies.
8. **Execution & Evidence:** Officer calls `/officer/{ref}/start` (`In Progress`), `/progress`, `/evidence` (`before`/`after` with SHA-256 dedup), and `/submit` (`Resolution Submitted` → `Resolution Under Verification`, records Truth snapshot).
9. **Independent Resolution Review:** Verifier calls `POST /api/verifier/{ref}/review` (checks SoD + `coordination.require_tasks_complete()`). `approve=true` → `Resolved`, records `resolved_at`/`quality`, refreshes `civic_patterns`, records Truth snapshot, checks milestone notifications.
10. **Public Visibility & Citizen Closure:** Admin optionally calls `POST /api/admin/visibility`. Citizen tracks via `/api/complaints/track` (sees history, department progress, approved follow-ups), submits `/feedback` or `/reopen` (captures `pre_reopen` + `reopen` Truth snapshots, increments `reopen_count`, clears `resolved_at`/`quality`/`feedback`).

---

## 14. Testing & Quality

- **Backend Tests:** `41` files in `backend/tests/` (covering security, OTP concurrency, evidence security/timestamps, public feed privacy, sensitive review, Civic Memory, Resolution Truth Engine, offline classifier, comprehensive 75-case classification suite, 32 location false-positive checks, Alembic migrations `0001`–`0005`, startup safety, policy lifecycle/conflicts/diff, multi-department coordination, intelligence/loop detection, follow-up agent, Phase 3E demo fixes).
- **Latest Verified Backend Run:** **`397 passed, 1 skipped, 2 warnings` in `196.38s` (`0:03:16`)**.
  - Warnings: pre-existing Pydantic `UnsupportedFieldAttributeWarning` for `alias='authorization'` in `test_otp_single_use.py`.
- **Frontend Tests:** `9` files in `frontend/src/test/` (`citizen`, `staff`, `policy`, `coordination`, `coordinationIntel`, `followups`, `i18n`, `voice`, `autoAnalyze`).
- **Latest Verified Frontend Run:**
  - `npm run test`: **`9 test files passed (9), 33 tests passed (33)` in `11.55s`**.
  - `npx tsc -p tsconfig.app.json --noEmit --incremental false`: **`0 errors`**.
  - `npx eslint .`: **`0 errors, 0 warnings`**.
  - `npm run build`: **Passed in `802ms`** (`index-*.js` `380.55 kB` / `112.84 kB` gzip; lazy chunks: `PolicyManager` `32.15 kB`, `Coordination` `13.23 kB`, `CoordinationIntel` `8.38 kB`, `FollowUps` `7.75 kB`, `hi` `86.72 kB`, `mr` `86.99 kB`).
- **Code Coverage %:** Not verified (neither `pytest-cov` nor `@vitest/coverage-v8` is configured in `requirements.txt` / `package.json`).

---

## 15. Setup, Execution & Troubleshooting

### Required Software
- Python **3.12+** (backend venv lives at `backend/.venv`)
- Node.js + npm (Vite 8 / Vitest 5 / React 19)
- Modern Chromium-based browser (for Web Speech API voice input)

### Environment Variable Names (Values Never Shown)
From `backend/.env.example` and code inspection:
- `ENV` / `APP_ENV` (`development`, `dev`, `local`, `test` for local; anything else fails closed to production)
- `DEV_OTP` (`1` allowed **only** outside production)
- `SMS_WEBHOOK_URL` (optional outbound OTP webhook)
- `FOLLOWUP_DELIVERY_WEBHOOK_URL` (checked by `confirm-delivery`; fails closed `409` because no sender is wired)
- `SECRET_KEY` (required ≥ 32 chars in production; local dev generates `backend/.secret_key`)
- `GEMINI_API_KEY`, `GEMINI_MODEL` (optional; default `gemini-2.5-flash`)
- `GOOGLE_MAPS_API_KEY` (optional geocoding)
- `WHISPER_MODEL` (optional local Whisper size; default `small`)
- `CORS_ORIGINS` (default `http://localhost:5173`)
- `ENABLE_DOCS` (`1`/`true`/`0`/`false`; defaults to non-prod only)
- `TRUST_PROXY_HEADERS` (`1` only behind trusted reverse proxy)
- `DATABASE_URL` (defaults to `sqlite:///backend/hackfusion.db`)
- `UPLOAD_DIR` (defaults to `backend/uploads`)
- Frontend: `VITE_API_URL`, `VITE_DEMO` (`1` builds standalone mock `dist-demo/artifact.html`)

### Local Startup (PowerShell, Using Dedicated Migrated Demo DB)
```powershell
# Backend (uses migrated demo_presentation.db — keeps originals untouched)
$env:ENV="development"
$env:DEV_OTP="1"
$env:DATABASE_URL="sqlite:///C:/Users/GUTS/Desktop/hackfusion4/finalproject1/audit_extract/backend/demo_presentation.db"
$env:UPLOAD_DIR="C:/Users/GUTS/Desktop/hackfusion4/finalproject1/audit_extract/backend/demo_uploads_presentation"
Set-Location "C:\Users\GUTS\Desktop\hackfusion4\finalproject1\audit_extract\backend"
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000 --reload

# Frontend dev server (separate terminal)
Set-Location "C:\Users\GUTS\Desktop\hackfusion4\finalproject1\audit_extract\frontend"
npm run dev
```
> Production startup requires running `alembic upgrade head` first (see `backend/MIGRATION_PROCEDURE.md`), or `startup_db()` will refuse to boot with an actionable `RuntimeError`.

### Demo Accounts by Role (No Passwords Included)
- `demo_presentation.db`:
  - **Main Admin:** `ADMIN`
  - **Independent Verification Officer:** `VER001`
  - **Resolving Officers:** `OFF001` (Water Supply), `OFF002` (Public Works), `OFF003` (Sanitation), `OFF004` (Electricity)
  *(Demo credentials are intentionally omitted from this handbook; refer to `backend/seed_demo_scenario.py` / local team setup outside source control.)*

### Common Troubleshooting
- **Startup `RuntimeError: Production database schema check failed`:** `ENV` is missing or not in `{dev,development,local,test}`, OR running against an unstamped DB (`hackfusion.db`/`demo.db`). Set `ENV=development` for local dev or point `DATABASE_URL` to `demo_presentation.db` (or run `alembic upgrade head` on a backup copy in prod).
- **`409 policy_managed_sla` on legacy SLA endpoint:** Expected once a versioned policy is published; update SLA via the Policy Manager instead.
- **`409 delivery_channel_unconfigured` on follow-up confirm-delivery:** Expected because external follow-up messaging is not integrated.
- **Voice button shows unsupported warning:** Use Chrome/Edge (or enable server STT with `GEMINI_API_KEY` / `faster-whisper`).
- **Stale UI changes on port `8018`:** Rebuild `npm run build` and restart backend if serving `frontend/dist` without `--reload`.

---

## 16. Confirmed Limitations, Unverified Areas & Future Scope

- **Confirmed Limitations:**
  - Single-process in-memory rate limiter (`security._hits`).
  - No live SMS/WhatsApp/email channel for proactive follow-up delivery.
  - Offline NLP misses indirect/metaphorical complaints lacking civic entity/symptom keywords (3/12 on unseen OOD probe) and homonyms like walking `"tripped"` vs electrical tripping.
  - Device GPS & `captured_at` metadata are unverified client inputs (no cryptographic EXIF/attestation).
  - No visual computer-vision verification of before/after photos offline (hashes + receipt metadata only).
  - No automated code-coverage percentage configured.
- **Unverified Functionality:**
  - Live physical microphone capture & `MediaRecorder` RMS VAD across noisy real-world environments.
  - Multi-worker PostgreSQL deployment under concurrent load (code branches exist; verified primarily on SQLite).
  - Live Gemini API / Google Maps API / `SMS_WEBHOOK_URL` / `faster-whisper` calls with real credentials (tested with mocks/offline fallback).
- **Suggested Future Improvements (NOT Implemented):**
  - Redis-backed distributed rate limiting & session store.
  - Real SMS/WhatsApp/email delivery adapter wired to `FOLLOWUP_DELIVERY_WEBHOOK_URL` with signed delivery webhooks.
  - Optional lightweight local multilingual sentence embeddings (e.g., ONNX) for indirect/OOD semantic matching.
  - Offline PWA queue (IndexedDB + Background Sync) for zero-connectivity filing.
  - Optional CV-based before/after image similarity verification.
  - `pytest-cov` and `@vitest/coverage-v8` CI gates.

---

## 17. Technical Viva — 55 Judge Questions & Answers

### Architecture & Design
1. **Why FastAPI + React 19 + SQLite instead of a microservice stack?** Fast iteration, single-server deployment (`frontend/dist` mounted directly on FastAPI), zero infrastructure cost, and clean SQLAlchemy abstraction so switching to PostgreSQL only changes `DATABASE_URL`.
2. **How does the app work without any paid APIs?** Every AI, memory, truth, policy, coordination, and follow-up module has a deterministic offline implementation; `GEMINI_API_KEY`, `GOOGLE_MAPS_API_KEY`, and `SMS_WEBHOOK_URL` are strictly optional.
3. **Why keep `Staff` mounted with `hidden` in `App.tsx`?** So a signed-in staff user's in-memory session and active tab survive temporarily switching to Public/Home/Track views.
4. **How do you prevent accidental unmigrated DB mutation in production?** `startup_db()` in `database.py` detects production via `config.is_production()` (fail-closed) and runs read-only `verify_production_schema()` instead of `init_db()`.
5. **Why is the main JS bundle relatively small despite 3 languages?** `hi.json`, `mr.json`, `PolicyManager`, `Coordination`, `CoordinationIntel`, and `FollowUps` are all lazy-loaded via dynamic `import()` / `React.lazy()`.
6. **How does dev-mode CORS and API proxying work?** `vite.config.ts` proxies `/api` to `http://127.0.0.1:8000`; backend `CORS_ORIGINS` defaults strictly to `http://localhost:5173`.
7. **What happens if someone submits `NaN` or `Infinity` in JSON?** `safe_validation_error` in `main.py` sanitizes non-finite floats before encoding and returns HTTP `422`.
8. **How is the single-file offline demo built?** `npm run build:demo` sets `VITE_DEMO=1`, bundles with `frontend/scripts/single-file.mjs` into `dist-demo/artifact.html` backed by `src/mock.ts`.

### AI, LangGraph & NLP
9. **What are the 7 nodes in the LangGraph workflow?** `intake`, `language`, `classify`, `safety`, `understanding`, `duplicate`, and `routing`.
10. **Is LangGraph actually doing autonomous agent loops here?** No — it runs a deterministic directed acyclic graph (DAG) of 7 specialized nodes so execution is predictable, auditable, fast (~25–88 ms), and safe for civic governance.
11. **How does typo tolerance work without external libraries?** Bounded Damerau-Levenshtein distance (`max_dist=1` for len 5–7, `2` for len ≥ 8, transposition cost `1`) in `classifier_nlp.py`, restricted by first-character compatibility and `_FUZZY_BLOCKLIST`.
12. **Why not fuzzy-match 3–4 letter words?** Short words collide heavily (`wire/fire`, `leak/peak`, `road/load`, `bin/pin`). Exact matching avoids false positives.
13. **How do you prevent ReDoS/slowdowns on 4000-character complaints?** Zero `.*` backtracking lookaheads in `CONTEXT_RULES`, and fuzzy lookup caps unique ASCII tokens at 250 bucketed by first letter.
14. **How do Hindi and Marathi Devanagari inflections match?** `normalize_deva_oblique()` normalizes long→short matras (`ी→ि`, `ू→ु`) on both input and intent patterns, matching e.g. `नाली` with `नालियों`.
15. **How are Hinglish and Romanized Marathi handled?** Vowel folding (`paani→pani`), conservative Romanized suffix stripping (`gatarachya→gatar`, `kachre→kachra`), expanded `catalog.py` phrases, and non-adjacent compositional intents.
16. **How do you avoid guessing a subcategory on vague complaints?** Category-only matches return `subcategory="general"`, `uncertain=True`, `reason="category_only_no_subcategory_match"`, and `confidence <= 0.35`.
17. **Why does confidence say `heuristic_uncalibrated`?** To stay intellectually honest with users/judges — rule-based margin scores are not statistically calibrated probabilities.
18. **How does the engine stop false-positive locations like `"pipe madhye leakage"` → `area="pipe"`?** `_clean_area`, `_clean_street`, and `_clean_landmark` reject `_NON_LOCATION_WORDS` across EN/HI/MR/Romanized and apply the same filter to optional Gemini output.
19. **How does it handle prompt injection inside complaints?** External LLM calls wrap citizen text as untrusted JSON with system instructions, strict schema validation, key stripping, and `_UNSAFE_ASSISTANT_PATTERNS` validation; sensitive cases are never sent to `ai.understand()`.
20. **What if Gemini goes down mid-submission?** `classify` falls back to offline rules (`source="offline_fallback"`, `llm_failed=True`), skips a redundant `ai.understand()` call, and never marks ordinary complaints as sensitive.
21. **How does automatic AI analysis avoid API spam and race conditions?** 1.5s debounce timer, `AbortController`, monotonic `reqIdRef`, and payload signature deduplication in `Citizen.tsx`.
22. **Why did `"tripped on broken slab"` fail in the unseen OOD test?** Homonym collision: `"tripped"` matched the electrical outage tripping rule because the offline engine lacks contextual word embeddings.

### Database & Migrations
23. **How many tables are in the migrated schema?** 22 (`21` SQLAlchemy ORM tables + `alembic_version`).
24. **Why keep `init_db()` alongside Alembic?** For zero-friction local dev/test initialization while Alembic remains the sole authoritative migration mechanism for production and `demo_presentation.db`.
25. **Why are `duplicate_of` and `recurrence_of` self-referencing FKs?** So a complaint points directly to its canonical active duplicate or latest prior resolved complaint with referential integrity enforced by SQLite `PRAGMA foreign_keys=ON`.
26. **How are `policy_versions` rows kept immutable?** SQLAlchemy `before_update`/`before_delete` event listeners reject field edits or deletions once `status` is `published` or `superseded`.
27. **Why separate `evidence_claims` from `evidence`?** So cross-worker duplicate SHA-256 checks happen via a tiny PK insert *before* writing image bytes to disk, preventing orphan files and SQLite upgrade deadlocks.
28. **Why store UTC timestamps without timezone suffix?** Consistent naive-UTC storage (`models.now()`) avoids SQLite string-comparison pitfalls; frontend `i18n.tsx:when()` appends `Z` for local display.
29. **What is the difference between `demo.db` and `demo_presentation.db`?** `demo.db` is the untouched 16-table pre-Alembic original (with stale absolute upload paths); `demo_presentation.db` is the migrated 22-table copy at revision `0005_followup_actions` with portable relative paths.

### Security & Privacy
30. **Why no citizen accounts?** Zero friction increases accessibility; reusable `tracking_code` (HMAC-hashed in DB) and single-use purpose-bound OTP tokens provide scoped ownership.
31. **How do you prevent OTP replay or cross-purpose reuse?** `otp_tokens` stores `jti_hash`, `phone`, `purpose`, and `consumed`; `consume_otp_token()` executes an atomic conditional `UPDATE ... WHERE consumed=False`.
32. **How are staff tokens invalidated on logout or password change?** Every `User` has `token_version`; tokens embed `v`, and `current_user()` rejects any mismatch.
33. **Can an Admin create a second Admin account via the API?** No — `NewUser.role` in `schemas.py` only permits `^(officer|verifier)$`.
34. **How do you prevent ID/account probing on password reset?** `/api/auth/forgot` always returns `{"ok": true}` whether or not the `login_id` exists.
35. **How are citizen phone numbers protected from staff?** `staff_view()` masks phone as `******XXXX` for every staff role, and public endpoints omit `phone`/`address`/`street`/`landmark`/`ward`/GPS entirely.
36. **How do you stop a resolving officer from verifying their own work?** `review()` checks both `c.officer_id == user.id` and `truth_service.is_officer_side_user()` (all historical assignees and `before`/`after`/`progress` actors) and returns `403`.
37. **How is evidence tampering mitigated?** Untouched `.orig` preserved (never served), SHA-256 deduplicated globally, watermarks stamped solely from server receipt time (IST), GPS/clock mismatches flagged, symlinks blocked, and `no-store` headers set.
38. **Can citizens see another citizen's text via duplicate warnings?** No — `/api/ai/analyze` and `/api/ai/understand` return only `{ref, score}` for matches.
39. **How are unreviewed sensitive complaints isolated?** `require_human_review()` fails closed with `409 review_required` (and `404` on officer detail/photo routes), excluding them from public feed, Civic Memory, Truth history, coordination alerts, and follow-up scans.

### Policy, Coordination & Follow-up
40. **How does a future-scheduled policy avoid activating early?** `get_active_policy()` filters `coalesce(effective_from, published_at) <= now()`, and scheduling does not supersede the active immediate version.
41. **Can an admin bypass a `critical` policy conflict?** No — `critical` conflicts always block publication with HTTP `409`; only `high` conflicts accept explicit server-stamped acknowledgement.
42. **What happens to existing complaints when a policy changes?** Nothing — each complaint stores immutable `policy_version_id` and `policy_snapshot` captured at submission.
43. **How do you prevent circular task dependencies?** `DepartmentTaskDependency` blocks self-edges via CheckConstraint, and `coordination.py` validates acyclicity (DAG) before inserting any edge.
44. **Can a lead department closing its task auto-resolve the complaint?** No — `coordination.require_tasks_complete()` blocks verifier resolution approval until required tasks are completed.
45. **How does loop detection avoid false positives?** `_has_ping_pong()` compresses consecutive duplicates and flags only true oscillation (`A → B → A`) — single linear hand-offs do not trigger loops.
46. **Does the Follow-up Agent ever claim an SMS was sent when it wasn't?** Never — `delivery_status` stays `not_sent`/`pending_channel`, and `/confirm-delivery` returns HTTP `409 delivery_channel_unconfigured`.

### Testing, Voice & Scalability
47. **How do you test SQLite migrations safely without touching live data?** `test_alembic_migrations.py` operates strictly on isolated temporary copies, checking orphan preflight aborts, FK integrity (`PRAGMA foreign_key_check`), and downgrade/upgrade round trips.
48. **How do you test concurrent OTP single-use safety?** `test_otp_single_use.py` fires concurrent requests confirming a token cannot be consumed twice.
49. **Why did `Voice` previously fail to auto-stop?** `SpeechRecognition.continuous` was `true` with no silence/no-speech/max timers, no unmount cleanup, and no session guard.
50. **How do you prevent auto-analysis from overwriting a citizen's typed area or category?** `autoLocRef` distinguishes AI-filled vs user-typed locations, while `titleEdited` and `catEdited` lock manual title/category edits.
51. **How does the system handle `10,000+` complaints?** Key indexes on `category`, `department`, `status`, `phone`, `visible`, `officer_id`, `location_key`; paginated `/api/public/complaints` (`limit <= 200`); chunked IN-queries in `civic_memory.py` and `truth_service.py`; bounded rate limiter.
52. **What breaks first in a multi-worker deployment?** The in-memory `_hits` rate limiter in `security.py` (needs Redis) and SQLite write-lock contention (switch `DATABASE_URL` to PostgreSQL; `FOR UPDATE` branches are already implemented).
53. **Can you prove a photo was genuinely taken at the complaint site?** No — offline apps cannot cryptographically attest device GPS/EXIF; HackFusion honestly labels them unverified client metadata and relies on independent human verification.
54. **What distinguishes Civic Memory from simple duplicate detection?** It cleanly separates active duplicates (`≤14d`), post-resolution recurrences (new complaint after fix), and reopened originals, aggregating chronic hotspots without ever fabricating missing ratings.
55. **What makes this project different from a standard grievance portal?** Zero-account OTP intake, offline multilingual/fuzzy LangGraph understanding, truthful separation-of-duties Resolution Truth Engine, immutable versioned policies with conflict/impact analysis, DAG multi-department coordination with loop detection, and audited proactive follow-ups that never invent delivery confirmations.

---

## 18. Beginner-Friendly Team Learning Guide

Think of **HackFusion 4.0** like a **smart digital municipal office** with four separate doors:
1. **Citizen Door (No Login Needed):** Speak or type your problem in English, Hindi, Marathi, or Hinglish (`"ghar mein pani nahi aa raha"`). As soon as you stop typing for 1.5 seconds (or finish speaking), the AI quietly figures out *what* went wrong, *which department* should handle it, and *what detail is missing* — without ever guessing your address. You verify with a one-time mobile OTP and get a tracking code.
2. **Resolving Officer Door:** Only sees the complaints and department tasks assigned specifically to them. They upload before/after photos (the server checks SHA-256 fingerprints so old photos can't be reused and stamps the real server receipt time).
3. **Independent Verification Officer Door:** Acts like an impartial referee. Checks if the complaint is real *before* work starts, and confirms the work is genuinely done *after* the officer submits it. They can never inspect their own past work, and they can't close a multi-department issue until all departments finish.
4. **Main Admin Door:** Runs the office — unlocks sensitive cases (like bribery/threats) after human review, assigns officers, manages **Policy Versions** (like SLA hours and categories, checking conflicts before publishing), monitors **Multi-Department Tasks** for bottlenecks or ping-pong loops, approves **Follow-up Messages**, and chooses what appears on the public transparency feed.

**Why each technology was chosen (in one line each):**
- **React 19 + TypeScript + Vite 8:** Fast, type-safe UI with instant language switching and lazy-loaded admin tabs.
- **FastAPI + Pydantic v2:** Clean, high-speed Python APIs that automatically validate every input before it touches the database.
- **SQLAlchemy + Alembic:** Lets Python talk cleanly to SQLite locally or PostgreSQL in production, with safe versioned database upgrades.
- **LangGraph:** Organizes the AI pipeline into 7 clear, inspectable steps whose trace is saved on every complaint.
- **Pillow + HMAC + scrypt:** Secures passwords, tokens, OTPs, and photo watermarks using battle-tested primitives with zero paid dependencies.

---

## 19. Final Implementation Status Matrix

| Subsystem | Status | Notes / Primary Files |
|---|---|---|
| Citizen Portal & Public Feed | **Fully implemented** | `frontend/src/Citizen.tsx`, `backend/routers/complaints.py` |
| Automatic AI Analysis (1.5s debounce + voice trigger) | **Fully implemented** | `frontend/src/Citizen.tsx`, `frontend/src/api.ts`, `test/autoAnalyze.test.tsx` |
| Voice Assistant (Auto-stop + lifecycle) | **Fully implemented** | `frontend/src/Citizen.tsx`, `test/voice.test.tsx` (hardware mic test not verified) |
| Offline 7-Node LangGraph AI + Fuzzy/NLP | **Fully implemented** | `backend/services/agents.py`, `classifier_nlp.py`, `understanding.py`, `catalog.py` |
| Optional Gemini / Maps / Whisper | **Configured, optional** | `backend/services/ai.py`, `evidence.py` (live keys not verified here) |
| Officer Portal & Evidence Integrity | **Fully implemented** | `frontend/src/Staff.tsx`, `routers/staff.py`, `services/evidence.py` |
| Independent Verification & SoD | **Fully implemented** | `routers/staff.py`, `services/truth_service.py`, `services/truth_engine.py` |
| Civic Memory & Recurrence Engine | **Fully implemented** | `backend/services/civic_memory.py` |
| Resolution Truth Engine | **Fully implemented** | `backend/services/truth_engine.py`, `truth_service.py` |
| Policy Versioning, Conflicts, Diff & Impact | **Fully implemented** | `PolicyManager.tsx`, `policy_service.py`, `policy_conflicts.py`, `policy_diff.py` |
| Multi-Department Coordination & DAG | **Fully implemented** | `Coordination.tsx`, `services/coordination.py`, `routers/coordination.py` |
| Loop Detection & SLA Intelligence | **Fully implemented** | `CoordinationIntel.tsx`, `services/coordination_intelligence.py` |
| Proactive AI Follow-up Agent | **Fully implemented** | `FollowUps.tsx`, `services/followup_agent.py`, `routers/followups.py` |
| External Follow-up SMS/WhatsApp/Email | **Not implemented** | Fails closed with `409 delivery_channel_unconfigured` (truthful status) |
| External OTP SMS Webhook | **Configured (optional)** | Uses `SMS_WEBHOOK_URL`; local dev uses `DEV_OTP=1` |
| Alembic Migrations (`0001`–`0005`) | **Fully implemented** | Applied on `demo_presentation.db`; originals remain unstamped |
| Production Read-Only Startup Guard | **Fully implemented** | `database.py:verify_production_schema()`, `startup_db()` |
| Multilingual EN/HI/MR UI (`858` keys each) | **Fully implemented** | `frontend/src/i18n.tsx`, `frontend/src/i18n/{en,hi,mr}.json` |
| Automated Backend & Frontend Suites | **Fully implemented** | 397 backend passed (1 skipped); 33 frontend passed; coverage % not configured |
| Distributed Rate Limiting / PWA Offline Queue | **Planned / Future scope** | Not implemented (single-process in-memory limiter active) |
