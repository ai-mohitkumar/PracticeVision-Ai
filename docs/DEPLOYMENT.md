# PracticeVision AI — Deployment & Operations Guide

## 1. Backend Deployment (Docker Compose)

1. Copy the production template and set strong secrets:
   ```powershell
   Copy-Item deployment\.env.production.example deployment\.env.production
   ```
   Set `POSTGRES_PASSWORD`, `JWT_SECRET_KEY` (64+ random characters), `CORS_ORIGINS`, and at least one AI provider key (`NVIDIA_API_KEY`, `OPENAI_API_KEY`, or `HUGGINGFACE_API_KEY`).

2. Build and start PostgreSQL, Redis, FastAPI backend, Celery worker, and optional Caddy HTTPS proxy:
   ```powershell
   docker compose --env-file deployment\.env.production -f deployment\docker-compose.yml --profile tls up -d --build
   ```

3. Bootstrap the initial administrator account (one-time only; refuses duplicate bootstrap):
   ```powershell
   docker compose -f deployment\docker-compose.yml exec backend python scripts/bootstrap_admin.py --username admin --email admin@your-domain.com
   ```

4. Verify readiness:
   ```powershell
   curl https://your-domain.com/api/v1/health
   curl https://your-domain.com/api/v1/ready
   ```

## 2. TLS / HTTPS Termination

`deployment/docker-compose.yml` binds the FastAPI backend to `127.0.0.1:8000` and provides a `tls` profile powered by `deployment/Caddyfile` (`caddy:2-alpine`), terminating TLS with automatic ACME certificates, HTTP-to-HTTPS redirect, strict security headers, 15 MB request body ceiling, and explicit `X-Forwarded-For` propagation (`TRUSTED_PROXY_HEADERS=true`). Do not expose Postgres or Redis ports externally.

## 3. Database Migrations, Backup & Verified Restore

Run Alembic migrations and verify rollback paths in staging before production rollout:
```powershell
alembic upgrade head
```

Encrypted PostgreSQL backup and separate-DB restore verification scripts live in `scripts/backup_postgres.sh` and `scripts/restore_postgres.sh`. See [OPERATIONS_RUNBOOK.md](file:///c:/Desktop%20new/PracticeVision-AI/docs/OPERATIONS_RUNBOOK.md) for clean-VM QA, Redis fail-closed behavior, administrator recovery, release checksum verification, and threat-model documentation.

## 4. Windows Packaging (PyInstaller)

Build both the Windows Desktop GUI executable and the Web App launcher executable:
```powershell
.\.venv\Scripts\python.exe packaging\build_windows.py --target all
```

Generated bundles:
- `dist\PracticeVisionAI\PracticeVisionAI.exe` — Desktop GUI (validates backend device activation on startup, displays visible transparent overlay, and includes safe local editor insertion).
- `dist\PracticeVisionWeb\PracticeVisionWeb.exe` — Local FastAPI server + Web Dashboard (`http://127.0.0.1:8000/`) with user usage analytics and Admin Activation management (`role=admin`).

Configure `BACKEND_API_URL` in `.env` (using `https://...` in production behind TLS termination) or via the Desktop **Settings** screen before connecting.

## 5. Authentication & Activation Architecture

PracticeVision AI preserves internal **HS256 JWT** access, refresh, and device-bound activation tokens issued by `AuthService` (`/api/v1/auth/*` and `/api/v1/activation/*`), backed by bcrypt-hashed users and salted PBKDF2-HMAC-SHA256 activation licenses (`alembic` revision `0002_activation_licensing`). Keep `JWT_SECRET_KEY` stable across backend restarts in `.env` / `.env.production` (and do not send external IdP/provider tokens directly as backend Bearer credentials).

On Windows, both saved user sessions and device activation sessions are encrypted at rest with Windows DPAPI (`CryptProtectData`); signing out, deactivating the device, or receiving a `401`/`403` revocation/expiration clears saved credentials immediately.
