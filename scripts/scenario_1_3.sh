#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

echo "=== SCENARIO 1.3: Concurrent purchases by one user ==="

python3 scripts/lab6_tests.py 1.3
