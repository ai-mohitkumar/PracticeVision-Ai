# PracticeVision AI — Release Candidate Gate Checklist

| Gate ID | Gate Description | Status | Required For Production? | Notes / Owner Action |
|---|---|---|---|---|
| `REL-01` | Code formatting (`ruff format --check`) & lint (`ruff check`) | **PASS** | Yes | Passed on `practicevision`, `tests`, `packaging`, `scripts/bootstrap_admin.py` |
| `REL-02` | Static type checking (`mypy practicevision`) | **PASS** | Yes | 91 source files checked, 0 errors |
| `REL-03` | Full automated regression suite (`pytest -v`) | **PASS** | Yes | 83/83 tests passed after final code edit |
| `REL-04` | HS256 JWT, RBAC, replay & activation concurrency unit/integration coverage | **PASS** | Yes | Covered in `test_phase17_hardening.py` & `test_phase17_concurrency_replay.py` |
| `REL-05` | Trusted proxy CIDR & spoofed `X-Forwarded-For` rejection | **PASS** | Yes | Verified via `httpx.ASGITransport` in `test_phase18_proxy_and_migrations.py` |
| `REL-06` | Alembic upgrade / downgrade / re-upgrade roundtrip (`0001 -> 0003`) | **PASS** | Yes | Verified on SQLite; live PostgreSQL execution pending |
| `REL-07` | PyInstaller bundle rebuild, SHA-256 manifest & secret hygiene scan | **PASS** | Yes | Rebuilt `0.1.0` EXEs; `audit_bundle_for_secrets` returned 0 findings |
| `REL-08` | Live PostgreSQL migration, `FOR UPDATE` locking & connection pooling | **NOT EXECUTED** | Yes | Run staging Docker Compose / PostgreSQL server |
| `REL-09` | Live encrypted PostgreSQL backup (`pg_dump`) & separate-DB restore | **NOT EXECUTED** | Yes | Execute `backup_postgres.sh` & `restore_postgres.sh` on staging DB |
| `REL-10` | Live Redis outage fail-closed `503` & multi-worker consistency | **NOT EXECUTED** | Yes | Run 2+ Uvicorn workers with live Redis stop/start test |
| `REL-11` | Live HTTPS / ACME TLS certificate & HTTP redirect validation | **BLOCKED** | Yes | Deploy `deployment/Caddyfile` behind staging domain |
| `REL-12` | Clean Windows 11 VM / separate-user DPAPI & GUI QA | **BLOCKED** | Yes | Execute manual checklist on clean Windows 11 VM |
| `REL-13` | Timestamped SHA-256 Authenticode code signing | **BLOCKED** | External Beta / GA | Acquire OV/EV certificate & sign via `signtool` |
