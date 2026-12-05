#!/usr/bin/env bash
# Encrypted PostgreSQL backup script with SHA-256 verification and retention pruning.
# Usage:
#   BACKUP_ENCRYPTION_KEY="strong-passphrase" DATABASE_URL="postgresql://..." ./scripts/backup_postgres.sh

set -euo pipefail

: "${DATABASE_URL:?DATABASE_URL must be set}"
: "${BACKUP_ENCRYPTION_KEY:?BACKUP_ENCRYPTION_KEY must be set}"

BACKUP_DIR="${BACKUP_DIR:-./backups/postgres}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BASE_NAME="practicevision_${TIMESTAMP}"
RAW_DUMP="${BACKUP_DIR}/${BASE_NAME}.dump"
ENC_DUMP="${BACKUP_DIR}/${BASE_NAME}.dump.enc"
CHECKSUM_FILE="${ENC_DUMP}.sha256"

mkdir -p "${BACKUP_DIR}"
umask 077
trap 'rm -f "${RAW_DUMP}"' EXIT

echo "[backup] Running pg_dump to encrypted archive..."
pg_dump "${DATABASE_URL}" --format=custom --no-owner --no-acl --file="${RAW_DUMP}"
openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt \
  -in "${RAW_DUMP}" -out "${ENC_DUMP}" -pass env:BACKUP_ENCRYPTION_KEY
rm -f "${RAW_DUMP}"

(cd "${BACKUP_DIR}" && sha256sum "$(basename "${ENC_DUMP}")" > "$(basename "${CHECKSUM_FILE}")")
(cd "${BACKUP_DIR}" && sha256sum -c "$(basename "${CHECKSUM_FILE}")")

echo "[backup] Pruning encrypted backups older than ${RETENTION_DAYS} days..."
find "${BACKUP_DIR}" -type f \( -name "*.dump.enc" -o -name "*.dump.enc.sha256" \) -mtime "+${RETENTION_DAYS}" -delete

echo "[backup] Completed: ${ENC_DUMP}"
