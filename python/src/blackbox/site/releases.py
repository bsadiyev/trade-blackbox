"""Releases of the code in Docker (D82): what the supervisor and the workers run.

`docker/release.py` installs each image's code into the volume, `/releases/<version>-<hash>`, and
names it in `/releases/current`. The supervisor and every worker it starts run the current
release; on an update the supervisor replaces its own code in place (`exec`) and moves each running
worker when its trader has no open position, all of them by the next midnight in New York.
"""

from __future__ import annotations

import re
import shutil
import sys
from datetime import timedelta
from pathlib import Path

from ..days import trading_day, trading_day_start_ms

NAME = re.compile(r"\d+\.\d+\.\d+[A-Za-z0-9.]*-[0-9a-f]{12}")
HANDOFF_ENV = "BLACKBOX_HANDOFF"  # the running workers, passed to the supervisor's new code


def current(root: Path) -> str | None:
    try:
        text = (Path(root) / "current").read_text(encoding="ascii").strip()
    except OSError:
        return None
    return text if NAME.fullmatch(text) and (Path(root) / text).is_dir() else None


def of_path(root: Path | None, pythonpath: str | None) -> str | None:
    """The release this process runs, from its PYTHONPATH."""
    if root is None or not pythonpath:
        return None
    path = Path(pythonpath)
    return path.name if path.parent == Path(root) and NAME.fullmatch(path.name) else None


def fits(root: Path, name: str) -> bool:
    """A release built for this Python (major.minor): the keeper's image runs it."""
    try:
        built = (Path(root) / name / "PYTHON").read_text(encoding="ascii").strip()
    except OSError:
        return False
    return built == f"{sys.version_info[0]}.{sys.version_info[1]}"


def next_midnight_ms(now_ms: int) -> int:
    """The start of the next trading day: the latest a worker waits for its trader to be flat."""
    return trading_day_start_ms(trading_day(now_ms) + timedelta(days=1))


def prune(root: Path, keep: set[str | None]) -> list[str]:
    """Remove releases nothing runs, but the newest of them, kept for going back."""
    root = Path(root)
    unused = sorted(
        (p for p in root.iterdir() if p.is_dir() and NAME.fullmatch(p.name) and p.name not in keep),
        key=lambda p: p.stat().st_mtime,
    )
    removed = []
    for path in unused[:-1]:
        shutil.rmtree(path, ignore_errors=True)
        removed.append(path.name)
    return removed
