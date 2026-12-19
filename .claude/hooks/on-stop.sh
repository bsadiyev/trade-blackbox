#!/usr/bin/env bash
# Cloud sessions only: Claude cannot end a turn with failing checks. On the owner's PC the checks run
# before a commit and in CI, so a question is not held up by 90 s of tests.
[ "$CLAUDE_CODE_REMOTE" = "true" ] || exit 0
cd "$CLAUDE_PROJECT_DIR" || exit 2

# Nothing changed against main: nothing to check
if git diff --quiet origin/main 2>/dev/null && [ -z "$(git status --porcelain)" ]; then exit 0; fi

log=/tmp/blackbox-check.log
tries=/tmp/blackbox-check.tries
if bash scripts/check.sh > "$log" 2>&1 < /dev/null; then rm -f "$tries"; exit 0; fi

# Still failing after three tries: let Claude stop and say so; CI still fails
echo try >> "$tries"
if [ "$(wc -l < "$tries")" -gt 3 ]; then
  rm -f "$tries"
  echo '{"systemMessage": "scripts/check.sh is still failing after three tries"}'
  exit 0
fi
{
  echo "scripts/check.sh failed:"
  tail -n 80 "$log" | tail -c 8000
  echo "If a check is wrong or something is out of reach, say what blocks you; do not work around it."
} >&2
echo "Checks failed"
exit 2
