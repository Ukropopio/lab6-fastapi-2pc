#!/usr/bin/env bash
set -euo pipefail
LABEL="${1:-2pc}"
python3 "$(dirname "$0")/lab6_tests.py" 2.6 "$LABEL"
