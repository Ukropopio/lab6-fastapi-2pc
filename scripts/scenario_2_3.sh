#!/usr/bin/env bash
set -euo pipefail
python3 "$(dirname "$0")/lab6_tests.py" 2.3 --user "${1:-u1}"
