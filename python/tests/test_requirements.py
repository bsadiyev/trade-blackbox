"""The locked versions (D106): complete, matching pyproject.toml, and used by every install."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

PYTHON = Path(__file__).resolve().parent.parent
ROOT = PYTHON.parent
LOCKS = ("dev", "server", "windows", "setup", "bootloader")


def locked(name: str) -> dict[str, Requirement]:
    text = (PYTHON / "requirements" / f"{name}.txt").read_text(encoding="utf-8")
    out = {}
    for block in re.split(r"\n(?=[a-zA-Z0-9])", re.sub(r"^\s*#.*\n", "", text, flags=re.M)):
        first, *hashes = [x.strip() for x in block.replace("\\\n", "\n").splitlines() if x.strip()]
        req = Requirement(first)
        assert re.fullmatch(r"==[^*,]+", str(req.specifier)), first
        assert hashes and all(re.fullmatch(r"--hash=sha256:[0-9a-f]{64}", h) for h in hashes), first
        out[canonicalize_name(req.name)] = req
    return out


def wanted(name: str) -> list[str]:
    toml = tomllib.loads((PYTHON / "pyproject.toml").read_text(encoding="utf-8"))
    project = toml["project"]
    extras = project["optional-dependencies"]
    build = (PYTHON / "packaging" / "requirements-build.txt").read_text(encoding="utf-8")
    return {
        "dev": project["dependencies"] + extras["server"] + extras["dev"],
        "server": project["dependencies"] + extras["server"],
        "windows": project["dependencies"]
        + [x for x in build.splitlines() if x and not x.startswith("#")],
        "setup": toml["build-system"]["requires"],
        "bootloader": ["hatchling"],
    }[name]


@pytest.mark.parametrize("name", LOCKS)
def test_a_lock_matches_the_declared_dependencies(name):
    # on a failure: python scripts/lock.py
    lock = locked(name)
    for text in wanted(name):
        req = Requirement(text)
        (pin,) = locked(name)[canonicalize_name(req.name)].specifier
        assert req.specifier.contains(pin.version), f"{text}: {pin.version} in {name}.txt"
    assert lock


def test_the_locks_agree_on_every_version():
    seen: dict[str, str] = {}
    for name in LOCKS:
        for package, req in locked(name).items():
            assert seen.setdefault(package, str(req.specifier)) == str(req.specifier), package


def test_every_install_checks_the_hashes():
    files = [
        ROOT / ".github" / "workflows" / "ci.yml",
        ROOT / ".github" / "workflows" / "release.yml",
        ROOT / "server" / "install.sh",
        ROOT / "docker" / "Dockerfile",
        ROOT / "scripts" / "check.sh",
    ]
    for path in files:
        text = re.sub(r"\\\n\s*", "", path.read_text(encoding="utf-8"))
        installs = re.findall(r"(?:pip\"?|-m pip) install[^\n]*", text)
        assert installs, path.name
        for line in installs:
            for part in line.split("&&"):
                if " install " in part:
                    own = "--no-deps --no-build-isolation" in part
                    assert own or "--require-hashes -r " in part, f"{path.name}: {part}"


def test_actions_are_pinned_to_a_commit():
    for path in (ROOT / ".github" / "workflows").glob("*.yml"):
        for line in re.findall(r"uses: .*", path.read_text(encoding="utf-8")):
            assert re.fullmatch(r"uses: [\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+", line), line
