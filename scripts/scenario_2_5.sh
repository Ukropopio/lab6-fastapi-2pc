#!/usr/bin/env bash
set -euo pipefail
cd /opt/lab6/repo

echo "=== SCENARIO 2.5: prepare initial state ==="
python3 scripts/lab6_tests.py 2.5-prep

echo
echo "=== Starting u10 request in background ==="
python3 scripts/lab6_tests.py 2.5-u10 --user u10 --no-reset --skip-state \
  > /tmp/scenario_2_5_u10.log 2>&1 &
U10_PID=$!

# u10 має встигнути виконати PREPARE і зарезервувати останній товар.
sleep 3

echo
echo "=== u11 attempts to buy the reserved item ==="
set +e
python3 scripts/lab6_tests.py 2.5-u11 --user u11 --no-reset \
  > /tmp/scenario_2_5_u11.log 2>&1
U11_EXIT=$?

wait "$U10_PID"
U10_EXIT=$?
set -e

echo
echo "=== u10 result ==="
cat /tmp/scenario_2_5_u10.log

echo
echo "=== u11 result ==="
cat /tmp/scenario_2_5_u11.log

echo
echo "=== Final state ==="
python3 scripts/lab6_tests.py state

echo
echo "u10 exit code: $U10_EXIT"
echo "u11 exit code: $U11_EXIT"
