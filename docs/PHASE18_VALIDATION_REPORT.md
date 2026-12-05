# PracticeVision AI — Phase 18 Validation & Release Evidence Report

- **Timestamp (UTC)**: `2026-12-05T21:11:56Z` (Local: `2026-12-06T02:42+05:30`)
- **Workstation / OS**: `Microsoft Windows NT 10.0.26300.0` (user: `mohit\mohit kumar`)
- **Python Environment**: `Python 3.12.5` (`.venv-clean`)
- **SCM Status**: Workspace is not a Git repository (`git rev-parse HEAD` -> `fatal: not a git repository`).
- **Release Classification**: **`Controlled Beta`**

---

## 1. Workstream 1 — Baseline & Environment Audit

| Check | Status | Observed Evidence / Command |
|---|---|---|
| OS & Python runtime verification | **PASS** | `[System.Environment]::OSVersion.VersionString` -> `Microsoft Windows NT 10.0.26300.0`; `.\.venv-clean\Scripts\python.exe --version` -> `Python 3.12.5` |
| Dependency inventory audit | **PASS** | Key pinned versions observed via `pip list --format=freeze`: `fastapi==0.165.1`, `uvicorn==0.55.0`, `SQLAlchemy==2.1.9`, `alembic==1.20.1`, `pydantic==2.14.4`, `PyJWT==2.15.1`, `bcrypt==5.1.0`, `cryptography==51.0.1`, `redis==8.2.0`, `psycopg==3.3.9`, `PySide6==6.12.1`, `pyinstaller==6.22.3`, `pytest==9.2.0`, `ruff==0.17.6`, `mypy==2.4.1` |
| Git commit lookup | **NOT APPLICABLE** | `git rev-parse HEAD` returned `fatal: not a git repository` |
| Codebase `TODO`/`FIXME`/`XXX` scan | **PASS** | `Select-String` across `practicevision\`, `scripts\`, `packaging\`, `deployment\` returned `0` matches |

---

## 2. Workstreams 2–7 — Live Infrastructure & External Gates

| Workstream | Gate | Status | Evidence / Blocker Detail |
|---|---|---|---|
| WS 2 (PostgreSQL) | Live staging PostgreSQL migration & locking | **NOT EXECUTED** | `psql`/`pg_dump` not installed, `127.0.0.1:5432` unreachable (`False`), Docker Desktop Linux daemon not running (`open //./pipe/dockerDesktopLinuxEngine` failed). Alembic upgrade/downgrade/re-upgrade (`0001 -> 0002 -> 0003`) verified locally on temporary SQLite DB in `tests/integration/test_phase18_proxy_and_migrations.py`. |
| WS 3 (Backup & DR) | Live encrypted backup/restore & RPO/RTO test | **NOT EXECUTED** | Blocked by absence of running PostgreSQL server / `pg_dump` / `psql`. Fixed script defects in `scripts/backup_postgres.sh` (added `EXIT` trap for `RAW_DUMP`) and `scripts/restore_postgres.sh` (preserved URL query parameters when constructing `TARGET_URL`). No theoretical RPO/RTO claimed as measured. |
| WS 4 (Live Redis & Multi-Worker) | Live multi-worker Redis restart & replay test | **NOT EXECUTED** | `redis-server` not installed, `127.0.0.1:6379` unreachable (`False`), Docker daemon not running. Fail-closed HTTP `503` JTI replay logic and recovery behavior verified against deterministic in-memory fakes in `tests/unit/test_phase17_hardening.py` and `tests/unit/test_postgres_redis_config.py`. |
| WS 5 (HTTPS / Reverse Proxy) | Live domain ACME TLS & HTTPS desktop connectivity | **BLOCKED** | No public domain, DNS, Caddy (`NOT FOUND`), Nginx (`NOT FOUND`), or external staging host available. |
| WS 5 (Trusted Proxy Logic) | Spoofed `X-Forwarded-For` rejection & CIDR trust | **PASS** | Fixed middleware + rate-limiter CIDR bypass; verified via `httpx.ASGITransport` in `tests/integration/test_phase18_proxy_and_migrations.py`. |
| WS 6 (Windows 11 Clean Profile QA) | Clean VM / second-user DPAPI & GUI QA | **BLOCKED** | No clean Windows VM or separate user session available (`whoami` -> `mohit\mohit kumar`). Local `--check`, `--version`, and web launcher localhost runs passed. |
| WS 7 (Authenticode Signing) | SHA-256 timestamped Authenticode signing | **BLOCKED** | `signtool` `NOT FOUND` and `Cert:\CurrentUser\My -CodeSigningCert` returned empty. Binaries remain honestly marked `authenticode_signed: false`. |

### Exact Reproducible Commands When External Infrastructure Is Provisioned

```powershell
# Workstream 2 & 3 (Linux Staging Host with Docker Compose + Postgres + Redis)
docker compose --env-file deployment/.env.production -f deployment/docker-compose.yml --profile tls up -d --build
docker compose -f deployment/docker-compose.yml exec backend alembic upgrade head
docker compose -f deployment/docker-compose.yml exec backend python scripts/bootstrap_admin.py --username admin --email ops@your-domain.com
BACKUP_ENCRYPTION_KEY="<strong-passphrase>" DATABASE_URL="<pg-url>" ./scripts/backup_postgres.sh
BACKUP_ENCRYPTION_KEY="<strong-passphrase>" PGADMIN_URL="<pg-admin-url>" TARGET_DB="practicevision_restore_verify" ./scripts/restore_postgres.sh ./backups/postgres/<archive>.dump.enc

# Workstream 4 (Multi-worker Gunicorn/Uvicorn + Redis Outage Drill)
uvicorn practicevision.backend.main:app --host 127.0.0.1 --port 8000 --workers 2
docker compose -f deployment/docker-compose.yml stop redis   # Verify /api/v1/auth/refresh returns 503 SERVICE_UNAVAILABLE
docker compose -f deployment/docker-compose.yml start redis  # Verify /api/v1/ready recovers cleanly
```

---

## 3. Defects Found & Fixed During Phase 18

1. **Trusted-Proxy `X-Forwarded-For` Validation Gap** (`practicevision/core/config.py`, `practicevision/backend/middleware/request_context.py`, `practicevision/backend/dependencies.py`, `practicevision/backend/routers/activation.py`, `practicevision/backend/main.py`):
   - `RequestContextMiddleware` previously trusted `X-Forwarded-For` whenever `trusted_proxy_headers=True` without checking peer IP membership in `trusted_proxy_cidrs`, while rate-limiting dependencies read raw `request.client.host`.
   - Unified IP resolution behind `resolve_client_ip()` honoring `X-Forwarded-For` **only** when `trusted_proxy_headers=True` **and** `request.client.host` falls within `trusted_proxy_cidrs` (`127.0.0.1/32,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16` by default) and contains a syntactically valid IP address.
2. **Unencrypted Temp Dump Cleanup on Backup Failure** (`scripts/backup_postgres.sh`):
   - Added `trap 'rm -f "${RAW_DUMP}"' EXIT` so aborted runs never leave unencrypted `RAW_DUMP` files behind.
3. **PostgreSQL Query-Parameter Preservation on Restore** (`scripts/restore_postgres.sh`):
   - Preserved `?sslmode=...` query parameters when rewriting `PGADMIN_URL` to `TARGET_DB`.

---

## 4. Workstream 8 — Final Regression & Artifact Integrity (`PASS`)

All source checks and builds ran cleanly after the final code edit:

- **Ruff Format (`ruff format --check practicevision tests packaging scripts\bootstrap_admin.py`)**: `PASS` (`123 files already formatted`, exit `0`).
- **Ruff Lint (`ruff check practicevision tests packaging scripts\bootstrap_admin.py`)**: `PASS` (`All checks passed!`, exit `0`).
- **Mypy (`mypy practicevision`)**: `PASS` (`Success: no issues found in 91 source files`, exit `0`).
- **Complete Pytest (`.\.venv-clean\Scripts\pytest.exe -v`)**: `PASS` (`83 passed, 1 warning in 67.69s`, exit `0`).
- **Windows Rebuild (`.\.venv-clean\Scripts\python.exe packaging\build_windows.py --target all`)**: `PASS` (`exit 0`).
- **Bundle Secret Scan & Manifest Verification (`packaging\build_windows.py --verify-only`)**: `PASS` (`exit 0`, zero secrets/`.env`/`.db`/`.dpapi`/`.log` in `dist/`).
- **Executable Smoke Tests**:
  - `.\dist\PracticeVisionAI\PracticeVisionAI.exe --check` -> `PracticeVision AI v0.1.0 ready | OCR engines=[] | backend=http://127.0.0.1:8000/api/v1` (`exit 0`; note local desktop OCR engines are empty because `PracticeVisionAI.spec` excludes Torch/PaddleOCR and Tesseract is not on host `PATH`).
  - `.\dist\PracticeVisionWeb\PracticeVisionWeb.exe --version` -> `PracticeVision AI Web Launcher v0.1.0` (`exit 0`).
  - Live `PracticeVisionWeb.exe --no-browser` `/api/v1/health` -> `200 OK` (`configured_providers=["nvidia","gemini"]`).
- **Release Hashes (`dist/SHA256SUMS.txt` / `dist/release-manifest.json`, unsigned)**:
  - `PracticeVisionAI/PracticeVisionAI.exe` (`10,300,979` bytes): `d2178f94949c086428fc2613e138dc858a02d3ad38cb24219a82e59b44b83774`
  - `PracticeVisionWeb/PracticeVisionWeb.exe` (`17,756,175` bytes): `dae6527412cd00c1fa16380534d2cb598b97011b609bfe3c3414a07ccee960d3`

---

## 5. Workstream 10 — Release Decision

**Decision: `Controlled Beta`**

Safe for internal QA and tightly controlled opt-in pilot workstations where the operator manually verifies SHA-256 checksums and acknowledges SmartScreen prompts on unsigned binaries. Not approved for **Release Candidate — Restricted External Beta** or **Production Ready** until clean Windows 11 VM QA, live PostgreSQL/Redis multi-worker tests, live encrypted backup/restore verification, and public HTTPS staging validation pass.
