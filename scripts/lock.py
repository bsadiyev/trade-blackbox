"""Write the locked versions of `python/requirements/` (D106).

    python scripts/lock.py             # after a change of the dependencies in pyproject.toml
    python scripts/lock.py --upgrade   # before a release: the newest versions the ranges allow

Needs `uv` (https://docs.astral.sh/uv/) on the developer's PC only: `UV=<path>` or on the PATH.
The files are plain pip requirements: CI, the Windows build and the servers need pip alone.
A version is taken only after it has been public for a week.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

PYTHON = Path(__file__).resolve().parent.parent / "python"
AGE = "7 days"
# dev comes first: the others take the versions it chose
LOCKS = {
    "dev": ["pyproject.toml", "--extra", "server", "--extra", "dev"],
    "server": ["pyproject.toml", "--extra", "server"],
    "windows": ["pyproject.toml", "packaging/requirements-build.txt"],
    "setup": ["requirements/setup.in"],
    "bootloader": ["requirements/bootloader.in"],
}


def main(argv: list[str]) -> int:
    if argv not in ([], ["--upgrade"]):
        print(__doc__, file=sys.stderr)
        return 2
    uv = os.environ.get("UV") or shutil.which("uv")
    if not uv:
        print("lock.py: uv is not installed; name it with UV=<path>", file=sys.stderr)
        return 1
    for name, sources in LOCKS.items():
        cmd = [uv, "pip", "compile", *sources, "-o", f"requirements/{name}.txt", *argv]
        cmd += ["--universal", "--python-version", "3.12", "--generate-hashes", "--quiet"]
        cmd += ["--exclude-newer", AGE, "--custom-compile-command", "python scripts/lock.py"]
        if name != "dev":
            cmd += ["--constraint", "requirements/dev.txt"]
        print(f"requirements/{name}.txt", flush=True)
        subprocess.run(cmd, cwd=PYTHON, check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
