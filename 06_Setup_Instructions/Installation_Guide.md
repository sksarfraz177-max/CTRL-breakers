# LokSphere — Windows Installation & Startup Guide

## Prerequisites
- **Python 3.11+** (tested on **Python 3.12.10**)
- **Node.js 22+** and **npm**
- **PowerShell 5.1+** (Windows 10/11)

---

## 1. Backend Setup (`01_Source_Code/Backend/`)

```powershell
cd C:\Users\GUTS\Desktop\hackfusion4\finalproject1\CTRL_BREAKERS\01_Source_Code\Backend

# Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install Python dependencies
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

# Copy safe environment template
Copy-Item .env.example .env
```

### Initialize a Fresh Local Database (Alembic)

Never commit or distribute real citizen databases. Create a fresh local SQLite database using Alembic:

```powershell
.\.venv\Scripts\python.exe -m alembic -x "db_url=sqlite:///./local_app.db" upgrade head
.\.venv\Scripts\python.exe -m alembic -x "db_url=sqlite:///./local_app.db" current
```

### Start the Backend Server

```powershell
$env:ENV = "development"
$env:DEV_OTP = "1"
$env:DATABASE_URL = "sqlite:///./local_app.db"
$env:UPLOAD_DIR = ".\local_uploads"
$env:ESCALATION_SCHEDULER_ENABLED = "1"
$env:CORS_ORIGINS = "http://localhost:5173"

.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Verify backend health:
- `http://127.0.0.1:8000/api/health` → `{"status":"ok"}`
- `http://127.0.0.1:8000/api/health/ready` → `{"status":"ready","checks":{"database":"ok","schema":"ok","redis":"in_memory_fallback","escalation_scheduler":"ok"}}`
- Interactive OpenAPI docs (development mode): `http://127.0.0.1:8000/docs`

*(Optional: Seed synthetic demo data into an isolated non-production DB with `.\.venv\Scripts\python.exe seed_demo_scenario.py --demo --reset`.)*

---

## 2. Frontend Setup (`01_Source_Code/Frontend/`)

Open a **second** PowerShell window:

```powershell
cd C:\Users\GUTS\Desktop\hackfusion4\finalproject1\CTRL_BREAKERS\01_Source_Code\Frontend

# Install dependencies
npm ci

# Start Vite development server (proxies /api -> http://127.0.0.1:8000)
npm run dev -- --port 5173
```

Open **`http://localhost:5173/`** in your browser.
- **Citizen Login / My Complaints:** `http://localhost:5173/#/citizen`
- **Register Complaint (Auth-gated):** `http://localhost:5173/#/register`
- **Public Dashboard:** `http://localhost:5173/#/public`
- **Staff Login (Officer / Verifier / Supervisor / Senior Officer / Admin):** `http://localhost:5173/#/staff`

---

## 3. Running Verification Tests

```powershell
# Backend tests (isolated temp DBs)
cd ..\Backend
.\.venv\Scripts\python.exe -m pytest -q

# Frontend tests, lint, TypeScript, and production build
cd ..\Frontend
npm run test
npx eslint .
npx tsc -b
npm run build
```

*(Production build outputs to `01_Source_Code/Frontend/dist/`. When present, FastAPI serves both the website and `/api` from port `8000`.)*
