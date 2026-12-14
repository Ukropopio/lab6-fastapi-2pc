#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

echo "=== SCENARIO 1.2: 20 concurrent purchases ==="

python3 scripts/lab6_tests.py 1.2
