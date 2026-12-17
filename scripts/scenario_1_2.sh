#!/usr/bin/env bash
set -euo pipefail
LABEL="${1:-atomic}"
python3 "$(dirname "$0")/lab6_tests.py" 1.2 "$LABEL"
