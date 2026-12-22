#!/usr/bin/env bash
# The checks of a pull request, all of them, with a list of what failed at the end. The test files run
# side by side, up to four processes at a time.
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
# Every test file, also in subfolders, three to a process: a free process takes the next three.
# It prints the whole output of a process that failed and one line of each other one.
tests() {
  jobs=$(( $(nproc 2>/dev/null || echo 4) / 2 ))
  if [ "$jobs" -gt 4 ]; then jobs=4; elif [ "$jobs" -lt 1 ]; then jobs=1; fi
  find tests -name 'test_*.py' -o -name '*_test.py' | sort | xargs -P "$jobs" -n 3 bash -c '
    out=$("$0" -m pytest -p no:cacheprovider "$@" 2>&1); code=$?
    if [ "$code" -eq 0 ]; then printf "%s\n" "${out##*$'"'\n'"'}"; else printf "%s\n" "$out"; fi
    exit "$code"' "$py"
}
cd python || exit 1
run "ruff check" "$py" -m ruff check .
run "ruff format" "$py" -m ruff format --check .
run "pytest" tests
cd .. || exit 1
run "pull request rules" "$py" scripts/check_pr.py

if [ -n "$failed" ]; then echo "FAILED:$failed" >&2; exit 1; fi
echo "All checks passed."
