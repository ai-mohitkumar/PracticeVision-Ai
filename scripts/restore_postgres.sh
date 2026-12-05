#!/usr/bin/env bash
# Verified PostgreSQL restore and row-count integrity script (safe separate-DB validation).
# Usage:
#   BACKUP_ENCRYPTION_KEY="..." PGADMIN_URL="postgresql://postgres@host:5432/postgres" \
#   TARGET_DB="practicevision_restore_verify" ./scripts/restore_postgres.sh path/to/backup.dump.enc

set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "Usage: $0 <encrypted_backup.dump.enc>" >&2
  exit 1
fi

ENC_DUMP="$1"
CHECKSUM_FILE="${ENC_DUMP}.sha256"
: "${BACKUP_ENCRYPTION_KEY:?BACKUP_ENCRYPTION_KEY must be set}"
: "${PGADMIN_URL:?PGADMIN_URL must point to postgres maintenance database}"
TARGET_DB="${TARGET_DB:-practicevision_restore_verify}"

if [ ! -f "${ENC_DUMP}" ] || [ ! -f "${CHECKSUM_FILE}" ]; then
  echo "[restore] Missing encrypted archive or checksum file: ${ENC_DUMP}" >&2
  exit 1
fi

echo "[restore] Verifying SHA-256 checksum..."
(cd "$(dirname "${ENC_DUMP}")" && sha256sum -c "$(basename "${CHECKSUM_FILE}")")

TMP_DUMP="$(mktemp /tmp/pv_restore_XXXXXX.dump)"
trap 'rm -f "${TMP_DUMP}"' EXIT

openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 \
  -in "${ENC_DUMP}" -out "${TMP_DUMP}" -pass env:BACKUP_ENCRYPTION_KEY

echo "[restore] Recreating isolated verification database '${TARGET_DB}'..."
psql "${PGADMIN_URL}" -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS \"${TARGET_DB}\";"
psql "${PGADMIN_URL}" -v ON_ERROR_STOP=1 -c "CREATE DATABASE \"${TARGET_DB}\";"

BASE_NO_QUERY="${PGADMIN_URL%%\?*}"
QUERY_PART=""
if [ "${PGADMIN_URL}" != "${BASE_NO_QUERY}" ]; then
  QUERY_PART="?${PGADMIN_URL#*\?}"
fi
TARGET_URL="${BASE_NO_QUERY%/*}/${TARGET_DB}${QUERY_PART}"
pg_restore --dbname="${TARGET_URL}" --no-owner --no-acl --exit-on-error "${TMP_DUMP}"

echo "[restore] Verifying core table row counts in '${TARGET_DB}'..."
psql "${TARGET_URL}" -v ON_ERROR_STOP=1 -c "
SELECT 'users' AS table_name, COUNT(*) AS rows FROM users
UNION ALL SELECT 'activation_licenses', COUNT(*) FROM activation_licenses
UNION ALL SELECT 'activation_devices', COUNT(*) FROM activation_devices
UNION ALL SELECT 'usage_records', COUNT(*) FROM usage_records
UNION ALL SELECT 'activation_audit_events', COUNT(*) FROM activation_audit_events;
"

echo "[restore] Verification succeeded cleanly into '${TARGET_DB}'."
