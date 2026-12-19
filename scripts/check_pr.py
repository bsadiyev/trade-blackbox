"""The rules of a pull request that a tool can check (CLAUDE.md, "Done means").

    python scripts/check_pr.py [base] [head]      # default: origin/main HEAD

- `CHANGELOG.md` is changed, and a new dated entry carries the date of one of the branch's commits;
- no older entry or release got another date;
- a changed dependency in `pyproject.toml` comes with a change in `docs/decisions.md`.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib

ENTRY = re.compile(r"^### (\d{4}-\d\d-\d\d) — (.+)$", re.M)
RELEASE = re.compile(r"^## \[(\d[^\]]*)\] — (\d{4}-\d\d-\d\d)$", re.M)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, check=True, encoding="utf-8").stdout


def entries(text: str) -> set[tuple[str, str]]:
    return {(title.strip(), day) for day, title in ENTRY.findall(text)}


def dependencies(text: str) -> set[str]:
    project = tomllib.loads(text)["project"]
    extras = project.get("optional-dependencies", {})
    return {f"{x}" for x in project.get("dependencies", [])} | {
        f"{name}: {x}" for name, items in extras.items() for x in items
    }


def problems(old_log: str, new_log: str, days: set[str]) -> list[str]:
    """What is wrong with the changelog: `days` are the dates of the branch's commits."""
    out = []
    if old_log == new_log:
        return ["CHANGELOG.md: no entry under [Unreleased]"]
    old, new = entries(old_log), entries(new_log)
    added = new - old
    for title, day in sorted(old - new):
        for other in sorted(d for t, d in added if t == title):
            out.append(f"CHANGELOG.md: '{title}' was dated {day}, now {other}")
    redated = {t for t, _ in old - new}
    for title, day in sorted(added):
        if title not in redated and day not in days:
            out.append(f"CHANGELOG.md: '{title}' is dated {day}, the commits {sorted(days)}")
    then, now = dict(RELEASE.findall(old_log)), dict(RELEASE.findall(new_log))
    for version, day in then.items():
        if now.get(version) != day:
            out.append(f"CHANGELOG.md: release {version} was dated {day}, now {now.get(version)}")
    return out


def main(argv: list[str]) -> int:
    base, head = (argv + ["origin/main", "HEAD"][len(argv) :])[:2]
    base = git("merge-base", base, head).strip()
    changed = git("diff", "--name-only", base, head).split()
    if not changed:
        print("no commits ahead of the base: nothing to check")
        return 0
    log = "CHANGELOG.md"
    days = set(git("log", "--format=%ad", "--date=short", f"{base}..{head}").split())
    found = problems(git("show", f"{base}:{log}"), git("show", f"{head}:{log}"), days)
    toml = "python/pyproject.toml"
    if toml in changed and "docs/decisions.md" not in changed:
        before, after = (dependencies(git("show", f"{c}:{toml}")) for c in (base, head))
        if before != after:
            found.append(f"{toml}: dependencies changed without a row in docs/decisions.md")
    for line in found:
        print(line, file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
