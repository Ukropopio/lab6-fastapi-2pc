#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
LABEL="${1:-atomic}"
COUNT="${2:-20}"
python3 scripts/lab6_tests.py scenario-1-2 --label "$LABEL" --count "$COUNT"
