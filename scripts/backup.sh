#!/usr/bin/env bash
set -euo pipefail
: "${DB_HOST:?DB_HOST is required}"
: "${DB_USER:?DB_USER is required}"
: "${DB_PASSWORD:?DB_PASSWORD is required}"
: "${S3_BUCKET:?S3_BUCKET is required}"
export MYSQL_PWD="$DB_PASSWORD"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="/tmp/db-backup-${STAMP}"
mkdir -p "$OUT"
for DB in shop warehouse bank; do
  mysqldump --host="$DB_HOST" --port="${DB_PORT:-3306}" --user="$DB_USER" \
  --single-transaction --no-tablespaces --routines --triggers "$DB" \
  | gzip > "$OUT/${DB}.sql.gz"
done
aws s3 cp "$OUT/" "s3://${S3_BUCKET}/backups/${STAMP}/" --recursive
rm -rf "$OUT"
echo "Backup uploaded to s3://${S3_BUCKET}/backups/${STAMP}/"
