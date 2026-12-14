#!/usr/bin/env bash
set -Eeuo pipefail

cd /opt/lab6/repo

SHOP="http://127.0.0.1:8080"
ENV_FILE="/etc/lab6-shop.env"
ORDER_LOG="/tmp/scenario_2_4_order.log"

restore_shop() {
    echo
    echo "Restoring DECISION_DELAY=0..."
    sudo sed -i 's/^DECISION_DELAY=.*/DECISION_DELAY=0/' "$ENV_FILE"
    sudo systemctl restart shop
}
trap restore_shop EXIT

echo "=== SCENARIO 2.4: coordinator COMMIT recovery ==="

echo "[1/6] Starting Bank and resetting the system..."
curl -fsS -X POST "$SHOP/admin/reset"
echo

echo "[2/6] Setting DECISION_DELAY=120..."
sudo sed -i 's/^DECISION_DELAY=.*/DECISION_DELAY=120/' "$ENV_FILE"
sudo systemctl restart shop

echo "Waiting for Shop API after restart..."
READY=0
for i in $(seq 1 30); do
    if curl -fsS "$SHOP/health" >/dev/null 2>&1; then
        READY=1
        break
    fi
    sleep 1
done

if [ "$READY" -ne 1 ]; then
    echo "ERROR: Shop API did not become ready."
    sudo systemctl status shop --no-pager -l
    exit 1
fi

echo "Shop API is ready."

echo "[3/6] Starting purchase in background..."
python3 scripts/lab6_tests.py 2.4 --user u1 --no-reset \
    > "$ORDER_LOG" 2>&1 &
ORDER_PID=$!

echo "Waiting for BOTH participants to vote PREPARED..."

PREPARED=0
for i in $(seq 1 90); do
    DATA="$(curl -fsS "$SHOP/admin/participants" 2>/dev/null || true)"

    if printf '%s' "$DATA" | python3 -c '
import json,sys
d=json.load(sys.stdin)
w=d.get("warehouse")
b=d.get("bank")
sys.exit(0 if isinstance(w,list) and w and isinstance(b,list) and b else 1)
' 2>/dev/null; then
        echo "$DATA" | python3 -m json.tool
        PREPARED=1
        break
    fi
    sleep 1
done

if [ "$PREPARED" -ne 1 ]; then
    echo "ERROR: both participants did not reach PREPARED."
    cat "$ORDER_LOG"
    exit 1
fi

echo
echo "Both participants are PREPARED."
echo ">>> Switch to the BANK server terminal and run:"
echo "    sudo systemctl stop bank"
echo
read -r -p "After stopping Bank, press ENTER here..."

echo
echo "[4/6] Waiting for durable COMMIT and Warehouse ACK,"
echo "      while Bank remains stopped..."

COMMIT_READY=0
for i in $(seq 1 200); do
    DATA="$(curl -fsS "$SHOP/admin/tx-log" 2>/dev/null || true)"

    if printf '%s' "$DATA" | python3 -c '
import json,sys
d=json.load(sys.stdin)
if not d:
    sys.exit(1)
x=d[0]
def flag(v):
    return str(v).lower() in ("1","true","yes")
sys.exit(0 if x.get("decision")=="COMMIT"
         and flag(x.get("warehouse_acked"))
         and not flag(x.get("bank_acked")) else 1)
' 2>/dev/null; then
        echo "$DATA" | python3 -m json.tool
        COMMIT_READY=1
        break
    fi
    sleep 1
done

if [ "$COMMIT_READY" -ne 1 ]; then
    echo "ERROR: did not observe COMMIT with Warehouse ACK and Bank unacknowledged."
    echo "Current transaction log:"
    curl -fsS "$SHOP/admin/tx-log" | python3 -m json.tool || true
    echo "Make sure Bank is restarted manually!"
    exit 1
fi

echo
echo "SUCCESS: Shop committed, Warehouse ACKed, Bank has not ACKed."
echo ">>> Switch to the BANK server terminal and run:"
echo "    sudo systemctl start bank"
echo
read -r -p "After starting Bank, press ENTER here..."

echo
echo "[5/6] Waiting for Bank to ACK the COMMIT..."

RECOVERED=0
for i in $(seq 1 90); do
    DATA="$(curl -fsS "$SHOP/admin/tx-log" 2>/dev/null || true)"

    if printf '%s' "$DATA" | python3 -c '
import json,sys
d=json.load(sys.stdin)
if not d:
    sys.exit(1)
x=d[0]
def flag(v):
    return str(v).lower() in ("1","true","yes")
sys.exit(0 if x.get("decision")=="COMMIT"
         and flag(x.get("warehouse_acked"))
         and flag(x.get("bank_acked")) else 1)
' 2>/dev/null; then
        echo "$DATA" | python3 -m json.tool
        RECOVERED=1
        break
    fi
    sleep 1
done

if [ "$RECOVERED" -ne 1 ]; then
    echo "ERROR: Bank did not ACK the COMMIT in time."
    echo "Check Bank service: sudo systemctl status bank"
    exit 1
fi

echo
echo "[6/6] Waiting for purchase test to finish..."
wait "$ORDER_PID" || {
    echo "Purchase test returned an error:"
    cat "$ORDER_LOG"
    exit 1
}

cat "$ORDER_LOG"

echo
echo "=== FINAL SHOP STATE ==="
curl -fsS "$SHOP/state" | python3 -m json.tool

echo
echo "=== SCENARIO 2.4 PASSED ==="
