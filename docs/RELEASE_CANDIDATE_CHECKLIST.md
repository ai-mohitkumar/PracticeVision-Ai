# PracticeVision AI — Release Candidate Gate Checklist

| Gate ID | Gate Description | Status | Required For Production? | Notes / Owner Action |
|---|---|---|---|---|
| `REL-01` | Code formatting (`ruff format --check`) & lint (`ruff check`) | **PASS** | Yes | Passed across `practicevision`, `tests`, `packaging`, `scripts/bootstrap_admin.py` (124 files formatted) |
| `REL-02` | Static type checking (`mypy practicevision`) | **PASS** | Yes | 91 source files checked, 0 errors |
| `REL-03` | Full automated regression suite (`pytest -v`) | **PASS** | Yes | 86/86 tests passed after final code commit `7fa8ffb3f1e743fc1142159b45829bd295467649` |
| `REL-04` | HS256 JWT, RBAC, replay & activation concurrency coverage | **PASS** | Yes | Covered in `test_phase17_hardening.py` & `test_phase17_concurrency_replay.py` |
| `REL-05` | Trusted proxy CIDR & spoofed `X-Forwarded-For` rejection | **PASS** | Yes | Verified via `httpx.ASGITransport` in `test_phase18_proxy_and_migrations.py` |
| `REL-06` | Readiness semantics (`/api/v1/ready`) & hybrid OCR fallback | **PASS** | Yes | Verified in `test_phase19_readiness_ocr.py` and live `127.0.0.1:8000` probe |
| `REL-07` | Dependency CVE scan (`pip-audit -r requirements-lock.txt --no-deps`) | **PASS** | Yes | `No known vulnerabilities found` (PyPI OSV live lookup) |
| `REL-08` | Git provenance, hardened `.gitignore`, reproducibility manifest & bundle secret audit | **PASS** | Yes | Baseline `7fa8ffb` tagged `v0.1.0-phase19`; `packaging/build_windows.py --verify-only` exited `0` |
| `REL-09` | Live PostgreSQL migration, `FOR UPDATE` locking & connection pooling | **BLOCKED** | Yes | Run staging Docker Compose / PostgreSQL server |
| `REL-10` | Live encrypted PostgreSQL backup (`pg_dump`) & separate-DB restore | **NOT EXECUTED** | Yes | Execute `backup_postgres.sh` & `restore_postgres.sh` on staging DB; migrate to AEAD format |
| `REL-11` | Live Redis outage fail-closed `503` & multi-worker consistency | **NOT EXECUTED** | Yes | Run 2+ Uvicorn workers with live Redis stop/start test |
| `REL-12` | Live HTTPS / ACME TLS certificate & HTTP redirect validation | **BLOCKED** | Yes | Deploy `deployment/Caddyfile` behind staging domain |
| `REL-13` | Clean Windows 11 VM / separate-user DPAPI, OCR & GUI QA | **BLOCKED** | Yes | Execute manual checklist on clean Windows 11 VM |
| `REL-14` | Timestamped SHA-256 Authenticode code signing | **BLOCKED** | External Beta / GA | Acquire OV/EV certificate & sign via `signtool` |
