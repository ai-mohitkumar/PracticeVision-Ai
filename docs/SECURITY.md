# PracticeVision AI — Security, Privacy & Retention Policy

## 1. Responsible Use & Scope Boundaries

PracticeVision AI is built strictly for authorized mock tests, practice assessments, accessibility assistance, and studying in user-designated local environments:

- **No Stealth or Anti-Detection:** The desktop client and overlay (`AnswerOverlayWindow`) use standard visible OS windows only. Capture exclusion (`SetWindowDisplayAffinity`), hidden processes, covert overlays, and stealth global keyboard hooks are intentionally excluded.
- **No Unattended Capture:** Screenshots are captured or imported only via explicit user action (`F8`, `Alt+S`, drag-and-drop, or file dialog).
- **No Auto-Execution or Exam Submission:** Generated coding solutions are reviewed in an editor panel and inserted into a user-selected local source file **only** after explicit user confirmation (`EditorInsertionService`). Code is never executed automatically or typed into third-party exam windows.

## 2. Activation Security Model

- **Key Storage:** Activation keys (`PV-XXXXXX-XXXXXX-XXXXXX`) are generated with CSPRNG entropy, returned once at issuance, and stored server-side exclusively as salted **PBKDF2-HMAC-SHA256** digests (`200,000` iterations) alongside a non-secret 8-character `key_prefix`.
- **Client Session Protection:** Desktop activation and user tokens are encrypted at rest using **Windows DPAPI** (`CryptProtectData`, current-user scope) via `ActivationSessionStore` and `DesktopSessionStore`. Plaintext fallback is never written to disk.
- **Privacy-Preserving Device ID:** Workstations bind using a non-reversible SHA-256 digest (`get_device_identity()`), avoiding raw hardware serials or PII leakage.
- **Admin Authorization & Auditability:** All `/api/v1/admin/*` and `/api/v1/admin/activations/*` endpoints require an authenticated user with `role == "admin"` (`require_admin_user`; non-admin attempts emit `admin_auth_denied` events and return HTTP `403`). Issuance, validation failures, admin logins, device bindings, limit changes, suspensions, restorations, renewals, expirations, and revocations are recorded in `activation_audit_events`.
- **Log Redaction & CORS:** `core/logging.py` redacts API keys (`nvapi-`, `sk-`, `AIza`, `hf_`), Bearer JWTs, database passwords, and `PV-...` activation keys. CORS allows only explicit trusted `CORS_ORIGINS` (no wildcards).
- **Tamper Resistance Note:** Client-side checks improve workflow governance and revocation UX; authoritative access control for AI inference, usage tracking, and license validity always lives on the backend API over TLS.

## 3. Privacy & Screenshot Retention Policy

- **Backend (`/api/v1/ocr`):** Uploaded images are validated (`validate_image_path` size/pixel decompression-bomb checks), streamed to an ephemeral temporary file, processed in memory, and unlinked in a `finally` block (`screenshot_retained: false`).
- **Desktop Client:** Screen captures initiated via `F8` / `Alt+S` are written to user temp storage (`%TEMP%/practicevision_captures`) only for active queue OCR and omitted from saved session metadata unless `STORE_SCREENSHOTS_BY_DEFAULT=true`.
- **Retention & Deletion:** Practice sessions honor `RECORD_RETENTION_DAYS` (default `30` days) and support per-session deletion (`DELETE /api/v1/sessions/{id}`) or full user erasure (`DELETE /api/v1/sessions`).
