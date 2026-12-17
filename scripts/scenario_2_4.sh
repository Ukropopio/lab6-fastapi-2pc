#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
ENV_FILE="/etc/lab6-shop.env"
SHOP_URL="http://127.0.0.1:8080"

cd "$REPO_DIR"
[[ -f "$ENV_FILE" ]] || { echo "ERROR: missing $ENV_FILE" >&2; exit 1; }

ORIGINAL_DELAY_LINE="$(sudo grep -m1 '^DECISION_DELAY=' "$ENV_FILE" || true)"

set_delay() {
  local value="$1"
  sudo sed -i '/^DECISION_DELAY=/d' "$ENV_FILE"
  printf 'DECISION_DELAY=%s\n' "$value" | sudo tee -a "$ENV_FILE" >/dev/null
}

wait_shop() {
  for _ in $(seq 1 60); do
    if curl -fsS "$SHOP_URL/health" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  sudo systemctl status shop --no-pager -l || true
  return 1
}

restore_shop() {
  local exit_code=$?
  trap - EXIT INT TERM
  set +e
  sudo sed -i '/^DECISION_DELAY=/d' "$ENV_FILE"
  if [[ -n "$ORIGINAL_DELAY_LINE" ]]; then
    printf '%s\n' "$ORIGINAL_DELAY_LINE" | sudo tee -a "$ENV_FILE" >/dev/null
  fi
  echo "Restoring original DECISION_DELAY and restarting Shop..."
  sudo systemctl restart shop
  wait_shop || echo "WARNING: Shop did not become healthy while restoring configuration." >&2
  exit "$exit_code"
}
trap restore_shop EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# The Windows PowerShell orchestrator stops Bank after PREPARED and starts it
# again after observing durable COMMIT with only Warehouse ACKed.
# The environment file is root-only (mode 600); read only the internal URL.
BANK_URL="$(sudo sed -n 's/^BANK_URL=//p' "$ENV_FILE" | tail -n 1)"
: "${BANK_URL:?BANK_URL is missing from /etc/lab6-shop.env}"

set_delay 120
sudo systemctl restart shop
wait_shop

# Timeout must exceed DECISION_DELAY plus participant/network processing time.
python3 "$SCRIPT_DIR/lab6_tests.py" 2.4 \
  --user "${1:-u1}" \
  --bank-url "$BANK_URL" \
  --timeout 240
