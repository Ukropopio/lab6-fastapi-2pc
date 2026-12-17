#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_DIR"

# Scenario 2.1 is fully local to Shop: reset, successful COMMIT, then ABORT.
python3 "$SCRIPT_DIR/lab6_tests.py" 2.1
