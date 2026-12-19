"""The pull request rules of `scripts/check_pr.py`."""

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_pr.py"
spec = importlib.util.spec_from_file_location("check_pr", SCRIPT)
check_pr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_pr)

OLD = "## [Unreleased]\n\n## [0.1.0] — 2026-12-01\n\n### 2026-12-01 — First\n- a\n"
NEW = OLD.replace("## [Unreleased]\n", "## [Unreleased]\n\n### 2026-12-19 — Second\n- b\n")


def test_a_dated_entry_passes():
    assert check_pr.problems(OLD, NEW, {"2026-12-19"}) == []


def test_a_release_moves_entries_and_keeps_their_dates():
    released = NEW.replace("## [Unreleased]\n", "## [Unreleased]\n\n## [0.2.0] — 2026-12-20\n")
    assert check_pr.problems(NEW, released, {"2026-12-20"}) == []


def test_no_entry_a_wrong_date_and_a_changed_date_are_named():
    assert check_pr.problems(OLD, OLD, {"2026-12-19"}) == [
        "CHANGELOG.md: no entry under [Unreleased]"
    ]
    [wrong] = check_pr.problems(OLD, NEW, {"2026-12-18"})
    assert "'Second' is dated 2026-12-19" in wrong
    [redated] = check_pr.problems(OLD, OLD.replace("### 2026-12-01", "### 2026-12-19"), set())
    assert "'First' was dated 2026-12-01, now 2026-12-19" in redated
    [release] = check_pr.problems(OLD, OLD.replace("] — 2026-12-01", "] — 2026-12-19"), set())
    assert "release 0.1.0 was dated 2026-12-01" in release


def test_dependencies_with_the_extras():
    toml = '[project]\ndependencies = ["a>=1"]\n[project.optional-dependencies]\ndev = ["b"]\n'
    assert check_pr.dependencies(toml) == {"a>=1", "dev: b"}
