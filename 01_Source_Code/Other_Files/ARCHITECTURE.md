# LokSphere — System Architecture

> [!NOTE]
> **HISTORICAL PRE-UPGRADE BASELINE DOCUMENT:** This file preserves the initial architecture notes. In the **current implemented LokSphere system**, citizens authenticate with **mandatory Login ID + `scrypt` password + OTP** (both at registration and before submitting complaints), **Supervisor** and **Senior Officer** roles enforce 4-tier escalation oversight with a background DB-leased scheduler, non-sensitive cases follow AI-first verification while sensitive/escalated cases require an Independent Verification Officer, and the Alembic head is **`0015_consolidated_work_items`**. See [../../02_Documentation/Architecture_Diagram.png](../../02_Documentation/Architecture_Diagram.png) and [../../02_Documentation/README.md](../../02_Documentation/README.md) for the current system.

> *Originally created for HackFusion 4.0.*

## 1. Architecture Overview

The platform follows a modular client-server architecture.

Frontend communicates with backend through REST APIs.

Backend manages authentication, business logic, database operations, AI services and authorization.

## 2. Technology Stack

### Frontend
- React
- TypeScript
- Vite
- React Router
- Lucide React

### Backend
- Python
- FastAPI
- Pydantic
- SQLAlchemy

### Database
- SQLite for initial development.
- Database design should support migration to PostgreSQL.

### AI Layer
- Speech-to-text service.
- Multilingual complaint classification.
- Duplicate detection.
- AI-assisted department routing.
- SLA prediction.
- Human verification workflow.

AI providers must be replaceable without changing core business logic.

## 3. Application Modules

### A. Citizen Module
Responsibilities:
- Register complaints.
- Submit voice or text.
- Verify phone number using OTP.
- Track complaints.
- View admin-published public complaints.
- View resolved complaints published by admin.
- Submit feedback.

### B. Officer Module
Responsibilities:
- Secure login.
- View assigned complaints.
- Update complaint progress.
- Submit resolution evidence.
- View milestones and performance.

### C. Verification Module
Responsibilities:
- Verify complaint existence.
- Review submitted evidence.
- Approve or reject verification.
- Record verification decisions.

### D. Main Admin Module
Responsibilities:
- Manage all portal accounts.
- Control public visibility.
- Publish or hide complaints.
- Approve verified resolutions.
- Manage rewards and milestones.
- Review audit logs.

Only the Main Admin can control public complaint visibility.

## 4. Complaint Lifecycle

1. Citizen submits a complaint.
2. OTP verification is completed.
3. AI processes voice or text.
4. AI suggests category and department.
5. Citizen confirms extracted information.
6. Complaint is saved in the database.
7. Independent verifier checks complaint authenticity.
8. Admin reviews and approves routing.
9. Assigned officer works on the complaint.
10. Officer submits resolution evidence.
11. Independent verification checks resolution.
12. Admin approves final status and reward eligibility.
13. Admin decides whether the complaint appears publicly.

## 5. Complaint Visibility Rules

- Complaints are private by default.
- Main Admin controls publication.
- Officers cannot publish or hide complaints.
- Citizens can see only publicly approved complaint details.
- Sensitive personal information must never appear in public feeds.
- Resolved complaints appear publicly only after admin approval.

## 6. Evidence Verification

- Capture photographs using the device camera.
- Request location permission where appropriate.
- Record submission date and time on the server.
- Preserve original uploaded files and available metadata.
- Treat GPS and device metadata as untrusted until verified.
- Maintain evidence history.
- Do not mark a resolution as verified before independent review.

## 7. Authentication and Authorization

Citizen:
- No account password.
- OTP verification during complaint submission.

Officer:
- Individual secure login.

Verifier:
- Individual secure login.

Main Admin:
- Secure administrator login with stronger authentication.

All role permissions must be enforced by the backend, not just frontend navigation.

## 8. Shared API Contract

Base URL: /api/v1

### Authentication
POST /auth/officer/login
POST /auth/verifier/login
POST /auth/admin/login
POST /auth/citizen/send-otp
POST /auth/citizen/verify-otp

### Complaints
POST /complaints
GET /complaints/{complaint_id}
GET /complaints/public
GET /complaints/my
PATCH /complaints/{complaint_id}/status

### Verification
GET /verification/pending
POST /verification/{complaint_id}/decision

### Evidence
POST /complaints/{complaint_id}/evidence

### Administration
GET /admin/dashboard
PATCH /admin/complaints/{complaint_id}/visibility
POST /admin/rewards/approve

API access must be protected by role-based permissions.

## 9. Suggested Backend Structure

backend/
- app/
  - main.py
  - core/
  - api/
  - models/
  - schemas/
  - services/
  - agents/
  - database/
  - security/
  - verification/
- tests/
- requirements.txt

## 10. Suggested Frontend Structure

frontend/
- src/
  - components/
  - pages/
  - layouts/
  - services/
  - hooks/
  - contexts/
  - i18n/
  - types/
  - assets/
  - App.tsx
  - main.tsx

## 11. Development Rules

- Frontend and backend must remain independent.
- All modules must follow shared API contracts.
- Use reusable components.
- Keep business logic out of UI components.
- Validate all inputs on the backend.
- Never expose API keys.
- Maintain audit logs.
- Write tests for critical workflows.
- Document API changes before integration.
- Use Git branches for independent modules.

## 12. Integration Strategy

Each developer or AI tool must work on an assigned module.

Before integration:
1. Review the module structure.
2. Check API compatibility.
3. Run tests.
4. Resolve dependencies.
5. Merge changes through Git.

The main project must always remain runnable.