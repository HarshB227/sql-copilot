#!/usr/bin/env bash
set -euo pipefail
source .venv/Scripts/activate
REQUIRE_DB=1 pytest -q
python -m eval.validate_reference
python -m eval.run_crosscheck
# scripts/check.sh is excluded so the pattern line below does not match itself
if git grep -nE "AQ\.[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{20,}" -- . ':!.env' ':!scripts/check.sh'; then
  echo "secret-like string found in tracked files" >&2; exit 1
fi
echo "all gates passed"
