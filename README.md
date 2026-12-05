# PracticeVision AI

**PracticeVision AI** is a modular Windows desktop and FastAPI backend application that assists users with authorized mock tests, practice assessments, educational exercises, and screenshot-based question analysis.

> **Responsible Use & Scope:** PracticeVision AI operates exclusively on user-selected screenshots or explicitly authorized practice materials. It does **not** include stealth functionality, hidden screen capture, proctoring circumvention, assessment credential collection, or interaction with protected assessment systems.

---

## Folder Structure

```text
PracticeVision-AI/
  practicevision/
    core/             # Settings, redacted structured logging, typed exceptions
    desktop/          # PySide6 MVVM desktop client (views, viewmodels, widgets, services)
    adapters/         # Assessment layout adapters (Hitbullseye, AMCAT, CoCubes, Generic)
    vision/           # Image validation, OpenCV preprocessing, text detection, OCR, confidence
    question_engine/  # Question classification, parsing, Pydantic schemas, validators
    ai/               # Provider abstraction (OpenAI, Gemini, Hugging Face), prompts, verification
    database/         # SQLAlchemy 2.x models, session pooling, repositories, Alembic migrations
    backend/          # FastAPI v1 routers, JWT/bcrypt auth, Redis/memory rate limiter, Celery tasks
  packaging/          # PyInstaller spec, icon generator, version info, Windows build script
  deployment/         # Dockerfile, docker-compose.yml (Postgres/Redis/API/Worker), prod env template
  scripts/            # Environment validation and diagnostic scripts
  tests/              # Unit, integration, fixture, E2E, and performance tests
  docs/               # Deployment and operations documentation
```

---

## Quick Start (Local Development — Windows / Python 3.12+)

### 1. Create virtual environment & install dependencies

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[backend,dev]"
```

Optional runtime extras:
- **PaddleOCR:** `pip install paddleocr paddlepaddle`
- **Tesseract fallback:** Install Tesseract OCR for Windows + `pip install pytesseract`
- **Local Hugging Face inference:** `pip install transformers torch`

### 2. Configure environment

```powershell
Copy-Item .env.example .env
```

See [`.env.example`](.env.example) for all configuration keys, including `DATABASE_URL`, `REDIS_URL`, `RATE_LIMIT_BACKEND`, `NVIDIA_API_KEY`, `OPENAI_API_KEY`, `HUGGINGFACE_API_KEY`, `HUGGINGFACE_MODE`, and `JWT_SECRET_KEY`.

### 3. Run Database Migrations

```powershell
alembic upgrade head
```

### 4. Start Backend & Desktop Client

```powershell
# Backend API (port 8000, OpenAPI at /docs)
uvicorn practicevision.backend.main:app --host 127.0.0.1 --port 8000

# Desktop GUI (works standalone in local prototype mode or connected to backend)
python -m practicevision.desktop.app
```

---

## Production Deployment & Windows Packaging

- **Docker Compose (PostgreSQL + Redis + FastAPI + Celery Worker):** See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) and `deployment/docker-compose.yml`.
- **Windows Desktop & Web Executables:**
  ```powershell
  python packaging\build_windows.py --target all
  .\dist\PracticeVisionAI\PracticeVisionAI.exe --check
  .\dist\PracticeVisionWeb\PracticeVisionWeb.exe
  ```

---

## User Activation Guide

1. Start the PracticeVision backend (`PracticeVisionWeb.exe` or `uvicorn practicevision.backend.main:app --host 127.0.0.1 --port 8000`).
2. Launch `PracticeVisionAI.exe` from Windows File Explorer.
3. On first launch, enter your administrator-issued activation key (`PV-XXXXXX-XXXXXX-XXXXXX`).
4. The client validates the key with `/api/v1/activation/activate`, binds your privacy-preserving SHA-256 device identifier, and protects the session locally using Windows DPAPI.
5. Subsequent launches restore and re-validate the DPAPI session automatically; if expired or revoked, the activation dialog prompts cleanly. Use **API Status → Deactivate Device** to unbind a workstation slot.

## Administrator Activation Guide

1. Create an administrator account:
   ```powershell
   python scripts\create_dev_user.py --username admin_user --email admin@example.com --role admin
   ```
2. Sign in to the Web Dashboard (`http://127.0.0.1:8000/`) as an admin to issue, renew, or revoke licenses, or issue a license from the CLI:
   ```powershell
   python scripts\create_activation_license.py --label "Lab Cohort A" --max-devices 2 --days 90
   ```
3. Programmatic Admin Endpoints (`/api/v1/admin/activations/*`): require Bearer JWT with `role == "admin"`.

## Keyboard Shortcuts & Visible State Indicators

All shortcuts are **window-scoped** (`WindowShortcut`) inside the visible PracticeVision AI windows (no stealth or global keyboard hooks):

| Shortcut | Scope | Action |
|---|---|---|
| `F8` / `Alt+S` | Main Window | Capture visible screen into screenshot queue |
| `F9` | Main Window / Overlay | Show or hide the transparent answer overlay |
| `F10` | Main Window / Overlay | Pause or resume screenshot & AI processing |
| `Esc` | Overlay Window | Close the answer overlay |
| `Ctrl+Shift+C` | Main Window / Overlay | Copy displayed code or MCQ answer to clipboard |
| `Alt+1` | Main Window | Solve current/queued question as MCQ |
| `Alt+2` | Main Window | Stitch queued screenshots & solve coding question |

**Visible State Indicators:** `IDLE`, `ACTIVATED`, `CAPTURE_READY`, `CAPTURING`, `OCR_PROCESSING`, `AI_PROCESSING`, `RESULT_READY`, `PAUSED`, `ERROR`.

## Troubleshooting

- **Backend Offline:** Start `PracticeVisionWeb.exe` or `uvicorn`, then click **Retry Saved Session** in the activation dialog.
- **Activation Expired / Revoked:** Contact your administrator to run `POST /api/v1/admin/activations/{id}/renew` or issue a new license key.
- **Device Limit Reached:** Deactivate an unused workstation (`API Status → Deactivate Device`) or ask an admin to raise `max_devices` via `PATCH /api/v1/admin/activations/{id}/device-limit`.
- **OCR Engines Unavailable:** Ensure `paddleocr`+`paddlepaddle` or Windows Tesseract (`TESSERACT_CMD` in `.env`) is installed, or paste text directly into the OCR editor / web workbench.

---

## Security & Privacy Documentation

See [docs/SECURITY.md](docs/SECURITY.md) for the security architecture, activation threat model, and screenshot retention policy, and [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for server deployment.

## Quality, Security & Testing

```powershell
ruff check practicevision tests
mypy practicevision
pytest -v
pip-audit
```
