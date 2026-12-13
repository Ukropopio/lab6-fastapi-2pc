#!/usr/bin/env bash
set -euo pipefail

# Optional: load the Shop environment on the Shop EC2 instance.
if [[ -z "${S3_BUCKET:-}" && -f /etc/lab6-shop.env ]]; then
  set -a
  # shellcheck disable=SC1091
  source /etc/lab6-shop.env
  set +a
fi

if [[ -z "${S3_BUCKET:-}" ]]; then
  echo "ERROR: S3_BUCKET is not set. Set it or run this on Shop EC2 with /etc/lab6-shop.env."
  exit 1
fi

if ! command -v aws >/dev/null 2>&1; then
  echo "ERROR: AWS CLI is not installed."
  exit 1
fi

echo "Receipts in s3://${S3_BUCKET}/receipts/"
aws s3 ls "s3://${S3_BUCKET}/receipts/"
