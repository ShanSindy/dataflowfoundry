#!/bin/sh
# Every quality gate. Run inside the dev container:
#   docker compose run --rm dev sh scripts/verify.sh
set -eu
export RUFF_CACHE_DIR=/tmp/ruff
echo "== ruff";        ruff check .
echo "== format";      ruff format --check .
echo "== mypy";        mypy --cache-dir /tmp/mypy
echo "== tests";       pytest -p no:cacheprovider --cov=dataflowfoundry --cov-report=term --cov-fail-under=85
echo "== pip check";   pip check
echo "== pip-audit";   pip-audit --require-hashes --disable-pip -r requirements/runtime.txt
echo "== ALL GATES PASSED"
