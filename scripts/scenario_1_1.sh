#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

echo "=== SCENARIO 1.1: Single purchase ==="

python3 scripts/lab6_tests.py reset
python3 scripts/lab6_tests.py 1.1
python3 scripts/lab6_tests.py state
