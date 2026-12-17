#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
ENV_FILE="/etc/lab6-shop.env"

cd "$REPO_DIR"
sudo test -f "$ENV_FILE" || { echo "ERROR: missing $ENV_FILE" >&2; exit 1; }

# The environment file is root-only (mode 600), so read only this non-secret URL
# through sudo instead of sourcing the file as ec2-user.
BANK_URL="$(sudo sed -n 's/^BANK_URL=//p' "$ENV_FILE" | tail -n 1)"
: "${BANK_URL:?BANK_URL is missing from /etc/lab6-shop.env}"

# run_lab6.ps1 resets the data, stops Bank, and starts Bank again after ABORT.
# The Python runner verifies Bank is down before POST /orders, then waits for
# run_lab6.ps1 to restore Bank before checking the final state.
python3 "$SCRIPT_DIR/lab6_tests.py" 2.2 \
  --user "${1:-u1}" \
  --bank-url "$BANK_URL" \
  --no-reset
