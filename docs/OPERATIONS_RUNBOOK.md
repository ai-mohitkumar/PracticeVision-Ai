# PracticeVision AI — Production Operations Runbook & Threat Model

## 1. Staging Deployment & HTTPS Verification Checklist
- Provision Linux VM with Docker + Docker Compose, ports `80/443` open and DB/Redis ports closed to public traffic.
- Configure `deployment/.env.production` from `deployment/.env.production.example`:
  - `JWT_SECRET_KEY`: 64+ random characters.
  - `CORS_ORIGINS`: exact HTTPS origin (`https://staging.example.com`).
  - `RATE_LIMIT_BACKEND=redis`, `REDIS_FAIL_CLOSED_REPLAY=true`, `TRUSTED_PROXY_HEADERS=true`.
  - `AI_ALLOWED_MODELS` and `USER_DAILY_AI_REQUEST_LIMIT` / `USER_MONTHLY_BUDGET_USD` configured.
- Start stack with `--profile tls`:
  `docker compose --env-file deployment/.env.production -f deployment/docker-compose.yml --profile tls up -d --build`
- Verify certificate chain, HTTP->HTTPS 308 redirect, `/api/v1/health`, `/api/v1/ready`, and desktop client activation against `https://staging.example.com/api/v1`.

## 2. Fail-Open / Fail-Closed Matrix (PostgreSQL & Redis)
| Component | Mode / Config | Failure Behavior | Rationale |
|---|---|---|---|
| Refresh Token JTI Replay | `RATE_LIMIT_BACKEND=redis` + `REDIS_FAIL_CLOSED_REPLAY=true` | **Fail Closed (`503 SERVICE_UNAVAILABLE`)** | Prevents multi-instance refresh replay bypass during Redis outage |
| Rate Limiter | `RATE_LIMIT_BACKEND=redis` (`require_redis=True`) | **Fail Closed (`429 RATE_LIMITED`)** | Prevents brute-force activation/login bypass during Redis outage |
| Rate Limiter | `RATE_LIMIT_BACKEND=auto` (dev/single-node) | Degraded local fallback (`memory-fallback`) + auto-recovery | Preserves single-node dev availability |
| PostgreSQL Activation Lock | `ActivationRepository.find_by_prefix(..., for_update=True)` | Row lock (`SELECT ... FOR UPDATE`) in PostgreSQL; serialized write lock locally | Prevents concurrent redemption from exceeding `max_devices` |
| Readiness Probe (`/api/v1/ready`) | Staging/Production or `RATE_LIMIT_BACKEND=redis` | **Returns `503`** if DB or required Redis fails | Prevents load balancer / proxy routing to degraded nodes |
| Readiness Probe (`/api/v1/ready`) | Development `RATE_LIMIT_BACKEND=auto` | Returns `200` with `redis="degraded-fallback"` and `rate_limiter_backend="memory-fallback"` | Accurately distinguishes local fallback from active Redis |

## 3. PostgreSQL Backup, Restore, AEAD Upgrade Path & Migration Rollback
- **Encrypted Backup (`scripts/backup_postgres.sh`)**: Runs `pg_dump --format=custom`, encrypts with AES-256-CBC PBKDF2 (`EXIT` trap deletes temporary plaintext dump), generates `.sha256`, and prunes archives older than `BACKUP_RETENTION_DAYS`.
- **Encryption Design Review (Phase 19)**: Current `openssl enc -aes-256-cbc` relies on an external `.sha256` sidecar for integrity verification rather than authenticated encryption (AEAD). Keep the format stable while maintaining backward compatibility for existing restores, and plan a versioned migration (`.v2.age` via `age` or `gpg --cipher-algo AES256 --s2k-mode 3` with built-in MDC integrity protection) paired with multi-format restore support.
- **Verified Restore (`scripts/restore_postgres.sh`)**: Verifies `.sha256`, decrypts to secure temp file, restores into an isolated database (`TARGET_DB`, preserving `?sslmode=...` query params), and verifies row counts on `users`, `activation_licenses`, `activation_devices`, `usage_records`, and `activation_audit_events`.
- **Target Policy (Unverified Live)**: Hourly backups -> target RPO <= 1h; restore target RTO <= 15m *(empirical values require live staging measurement; never treat target as measured)*.
- **Schema Rollback**: Take encrypted pre-migration backup -> `alembic downgrade -1` (never run destructive migrations without verified backup).

## 3A. Desktop OCR Distribution Strategy (Workstream G)
- **Selected Strategy**: **Hybrid External Local OCR (`Tesseract`) + Opt-in Authenticated Backend `/api/v1/ocr` Fallback** (`OCR_ENABLE_BACKEND_FALLBACK=true`):
  - *Option A (Bundled Torch/PaddleOCR)* was rejected for the Windows desktop EXE due to ~1.5–2.5 GB installer bloat, CUDA/MSVC DLL fragility, and heavy CVE maintenance surface.
  - *Option B (External Tesseract OCR)* keeps offline local screenshot extraction fast and zero-upload when installed on Windows.
  - *Option C (Authenticated Backend `/api/v1/ocr`)* automatically delegates OCR over HTTPS when local engines are unavailable (`available_ocr_engines() == []`) **only if** the user has authenticated with the backend (preserving explicit user control over network transmission; unauthenticated sessions receive clear setup guidance).

## 4. Administrator Bootstrap & Recovery SOP
- **Initial Bootstrap (one-time)**: `python scripts/bootstrap_admin.py --username <admin> --email <ops@domain>`
  - Refuses execution if any `admin` user already exists.
- **Audited Admin Recovery / Unlock**:
  `python scripts/bootstrap_admin.py --recover --confirm-recovery --username <admin>`
  - Prompts securely for a new >=12-char password (`PV_ADMIN_PASSWORD` or stdin), restores `is_active=True`, and records an immutable `admin_recovered` event in `activation_audit_events`.
- **Self-Suspension Guard**: `POST /api/v1/admin/users/{id}/suspend` rejects self-suspension (`409 CONFLICT`).

## 5. Clean Windows Machine & DPAPI Validation Matrix
1. Copy `dist/PracticeVisionAI`, `dist/PracticeVisionWeb`, `dist/SHA256SUMS.txt`, and `dist/release-manifest.json` to a clean Windows 11 VM without Python/dev dependencies.
2. Verify SHA-256 checksums (`Get-FileHash`) and confirm SmartScreen warning status (unsigned binary until OV/EV Authenticode certificate is applied).
3. Launch `PracticeVisionAI.exe` from File Explorer -> confirm writable user directory under `%LOCALAPPDATA%\PracticeVisionAI` (or `%TEMP%\PracticeVisionAI` fallback).
4. Test activation states: valid key, invalid key, expired key, revoked key, suspended key, `DEVICE_LIMIT_REACHED`, offline backend retry, `/deactivate`, and reactivation.
5. Test DPAPI edge cases: restart persistence, same-user restore, corrupted `.dpapi` file recovery, different-Windows-user decryption rejection, and logout cleanup.
6. Test full desktop workflow: `F8`/`Alt+S` queue capture -> OCR preview -> correction -> AI explain -> verify -> transparent visible overlay -> pause/resume -> clipboard -> user-confirmed file insertion.

## 6. Structured Monitoring & Alert Log Signals
All backend logs redact secrets (`nvapi-`, `sk-`, `AIza`, `hf_`, `PV-...`, Bearer JWTs, DB credentials) and include `request_id` and `client_ip`:
- `ALERT_BACKEND_5XX`: HTTP >= 500 backend errors.
- `ALERT_RATE_LIMIT`: HTTP `429` rate-limit triggers.
- `ALERT_ACTIVATION_AUTH_FAILURE` / `ALERT_AUTH_FAILURE`: `401`/`403` authentication/activation failures.
- `ALERT_USER_DAILY_QUOTA` / `ALERT_USER_BUDGET_QUOTA`: User quota breaches.
- `ALERT_BUDGET_THRESHOLD`: Platform daily estimated provider spend alert (estimated metric; reconcile with provider billing console).

## 7. Threat Model Summary (Phase 14)
| Threat Area | Mitigation Implemented | Severity | Residual Risk |
|---|---|---|---|
| Public Privilege Escalation | `/auth/register` hardcodes `role="user"`; `/admin/*` protected by `require_admin_user` | Low (Mitigated) | Compromised admin password requires CLI recovery + audit review |
| Refresh Token JTI Replay | Atomic Redis `SET NX EX`; fails closed (`503`) on Redis outage in `redis` backend | Low (Mitigated) | Single-node `memory` mode does not share JTIs across processes |
| Concurrent Device Limit Abuse | PostgreSQL `SELECT ... FOR UPDATE` + local `_ACTIVATION_WRITE_LOCK` + unique `(license_id, device_id)` | Low (Mitigated) | Shared secret keys copied onto cloned VMs could spoof `device_id` until revoked |
| Provider Cost / Model Abuse | Allowlist `AI_ALLOWED_MODELS`, disabled provider list, daily request & monthly budget quotas, bounded retries | Medium (Controlled) | Estimated cost assumes configured pricing table; validate provider portal caps |
| Unsigned Windows Executables | SHA-256 checksums, secret-free `dist/` audit, documented unsigned state | Medium (Open until signed) | Windows Defender SmartScreen prompts until signed with OV/EV Authenticode cert |
| Local Credential Extraction | Windows DPAPI (`CryptProtectData`, current-user scope) without plaintext fallback | Low (Mitigated) | Malware running under the same Windows user session can invoke OS DPAPI |
