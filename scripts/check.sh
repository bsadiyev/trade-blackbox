#!/usr/bin/env bash
# The checks of a pull request, all of them, with a list of what failed at the end. About 90 s.
# Left to CI: other Python versions, the server and Docker installs, the Windows build, gitleaks.
cd "$(dirname "$0")/.." || exit 1
root=$PWD
py=
for p in "$root/.venv/Scripts/python.exe" "$root/.venv/bin/python" "$PYTHON" \
  "$(command -v python3)" "$(command -v python)" "$(command -v py)"; do
  if [ -n "$p" ] && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then py=$p; break; fi
done
if [ -z "$py" ]; then echo "check.sh: no Python 3.12 or newer; name one with PYTHON=<path>" >&2; exit 1; fi
if ! "$py" -c 'import httpx, websockets, starlette, nacl, argon2, segno, pytest, ruff' 2>/dev/null; then
  "$py" -m venv .venv || exit 1
  if [ -x .venv/bin/python ]; then py=$root/.venv/bin/python; else py=$root/.venv/Scripts/python.exe; fi
  "$py" -m pip install -q --require-hashes -r python/requirements/setup.txt -r python/requirements/dev.txt || exit 1
  "$py" -m pip install -q --no-deps --no-build-isolation -e python || exit 1
fi

failed=
run() {
  name=$1; shift
  echo "== $name"
  "$@" || failed="$failed
  $name"
}
cd python || exit 1
run "ruff check" "$py" -m ruff check .
run "ruff format" "$py" -m ruff format --check .
run "pytest" "$py" -m pytest
cd .. || exit 1
run "pull request rules" "$py" scripts/check_pr.py

if [ -n "$failed" ]; then echo "FAILED:$failed" >&2; exit 1; fi
echo "All checks passed."
