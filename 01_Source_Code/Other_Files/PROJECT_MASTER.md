# LokSphere — Master Project Requirements

> [!NOTE]
> **HISTORICAL PRE-UPGRADE BASELINE DOCUMENT:** This file preserves the original early HackFusion 4.0 specification. In the **current implemented LokSphere system**, citizen registration and login require **mandatory Login ID + `scrypt` password + mobile OTP verification** (passwordless submission is no longer allowed), **Supervisor** and **Senior Officer** roles handle tiered SLA escalation oversight alongside the automatic background scheduler, and the Alembic schema head is **`0015_consolidated_work_items`**. See [../../02_Documentation/README.md](../../02_Documentation/README.md) for current implemented behavior.

> *Originally created for HackFusion 4.0.*

## Project
Multilingual Agentic Grievance Redressal System

Team: CTRL BREAKERS

Theme: Smart Governance / Digital Public Services

## 1. Objective
Build a multilingual AI-powered grievance management platform that simplifies complaint registration, classification, routing, verification, resolution and tracking.

## 2. Four Portals

### Citizen Portal
- No password required.
- Phone OTP verification only during complaint submission.
- Marathi, Hindi and English.
- Voice and text complaint registration.
- AI transcription and complaint classification.
- AI extracts category, department, location and complaint details.
- Citizen confirms details before submission.
- Complaint reference number and status tracking.
- Public complaint feed showing dates and statuses.
- Resolved complaints visible only when Main Admin publishes them.
- Citizens can request reopening of unresolved complaints.

### Officer Portal
- Secure individual officer login.
- Assigned complaint management.
- Complaint status updates.
- Resolution evidence photo submission.
- Complaint milestones and performance dashboard.
- Rewards based on verified performance.
- Officers cannot control public complaint visibility.

### Independent Verification Portal
- Separate verifier accounts.
- Verify whether submitted complaints genuinely exist.
- Inspect resolution evidence.
- Reject false or insufficient evidence.
- Maintain independent verification records.
- Verifiers cannot approve their own complaints or resolutions.

### Main Admin Portal
- Secure main administrator authentication.
- Sole authority for public complaint visibility.
- Publish or hide individual complaints.
- Control which resolved complaints appear publicly.
- Manage officer and verifier accounts.
- Approve reward eligibility.
- Monitor complaints, departments, SLAs and audit records.
- Manage complaint categories and policies.

## 3. AI Capabilities
- Multilingual speech-to-text.
- Marathi, Hindi and English understanding.
- Automatic complaint categorization.
- Department identification.
- Location and information extraction.
- Duplicate complaint detection.
- Missing-information detection.
- AI-assisted complaint routing.
- SLA breach prediction.
- Sensitive complaint detection.
- Human review for sensitive cases.
- AI assistance in all four portals.

AI decisions must remain explainable and auditable.

## 4. Evidence and Verification
- Officers must submit resolution photographs.
- Capture date, time and GPS location where available and permission is granted.
- Store server-side submission timestamps.
- Preserve original evidence and metadata.
- Detect suspicious or reused evidence where possible.
- Independent verifier approval is required.
- Unverified resolutions must not receive rewards.

## 5. Officer Performance and Rewards
- Track officer milestones.
- Record assignment and resolution history.
- Measure verified resolutions, quality and SLA performance.
- Detect suspicious activity and duplicate credit.
- Monthly performance evaluation.
- Rewards require admin approval.
- Ranking must not encourage fake or unnecessary complaints.

## 6. Global Language System
- Marathi, Hindi and English.
- Language selector available throughout the application.
- Changing language updates the entire interface.
- Translate navigation, buttons, forms, messages and notifications.
- Maintain consistent language across all portals.

## 7. Design Requirements
- Professional government-tech appearance.
- Human-designed, clean and approachable interface.
- Easy navigation for non-technical citizens.
- Responsive desktop and mobile design.
- Light and dark themes.
- Accessible typography and contrast.
- Consistent reusable components.

## 8. Security
- Role-based access control.
- Secure password authentication for officers, verifiers and administrators.
- No password for citizens.
- OTP verification for complaint submission.
- Protect personal information.
- Restrict sensitive complaint information.
- Server-side authorization.
- Audit logs for important actions.

## 9. Proposed Technology
Frontend: React + TypeScript + Vite
Backend: Python + FastAPI
Database: SQLite initially
AI orchestration: LangGraph
Speech recognition: Whisper-compatible local implementation
Vector database: ChromaDB if hardware permits
Multilingual embeddings: BGE-M3 if hardware permits
Observability: Langfuse, subject to free-tier availability

## 10. Development Rules
- Use modular architecture.
- Keep frontend and backend separate.
- Maintain shared API contracts.
- Never hardcode secrets.
- Never use fake success responses.
- Test every important workflow.
- Document unfinished features.
- Use lightweight solutions compatible with an 8 GB RAM laptop.
- No paid service must be mandatory for local demonstration.

## 11. Final Goal
Deliver a functional, secure, multilingual, AI-assisted grievance redressal platform suitable for a live HackFusion 4.0 demonstration.