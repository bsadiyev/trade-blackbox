"""Releases of the code on the volume /releases (D82). Standard library only.

  release.py name DIR             name the code in DIR: <version>-<hash of its files>, written to DIR/RELEASE,
                                  and the Python it was built for to DIR/PYTHON (at image build)
  release.py install DIR ROOT     copy DIR to ROOT/<name> unless it is there, then make it ROOT/current
                                  (the service `release`, at every `docker compose up`)

The supervisor and each worker run the release named in ROOT/current when they start; a running worker
moves to a new one when its trader has no open position (`blackbox/site/workers.py`).
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows, where only the tests run this
    fcntl = None

NAME = re.compile(r"\d+\.\d+\.\d+[A-Za-z0-9.]*-[0-9a-f]{12}")


def files(top: Path) -> list[Path]:
    out = []
    for root, dirs, names in os.walk(top):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(names):
            path = Path(root, name)
            if path.suffix != ".pyc" and path.relative_to(top).parts[0] not in ("RELEASE", "PYTHON"):
                out.append(path)
    return out


def name(top: Path) -> str:
    digest = hashlib.sha256()
    for path in files(top):
        digest.update(path.relative_to(top).as_posix().encode() + b"\0")
        digest.update(path.read_bytes() + b"\0")
    sys.path.insert(0, str(top))
    from blackbox import __version__

    text = f"{__version__}-{digest.hexdigest()[:12]}"
    (top / "RELEASE").write_text(text + "\n", encoding="ascii")
    (top / "PYTHON").write_text(f"{sys.version_info[0]}.{sys.version_info[1]}\n", encoding="ascii")
    return text


def install(src: Path, root: Path) -> str:
    text = (src / "RELEASE").read_text(encoding="ascii").strip()
    if not NAME.fullmatch(text):
        raise SystemExit(f"not a release: {text!r}")
    # `up` starts one of these, docker/update.sh another
    with alone(root):
        _install(src, root, text)
    return text


@contextmanager
def alone(root: Path) -> Iterator[None]:
    """One at a time in this folder. The system ends the lock with the process, however it ends."""
    if fcntl is None:
        yield
        return
    fd = os.open(root, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _install(src: Path, root: Path, text: str) -> None:
    target = root / text
    work = Path(tempfile.mkdtemp(prefix=".install-", suffix=".tmp", dir=root))
    try:
        if not whole(src, target):
            shutil.copytree(src, work / "code", symlinks=True)
            os.chmod(work / "code", 0o755)
            if target.is_dir():  # cut short by a crash or a full disk
                os.replace(target, work / "broken")
            os.replace(work / "code", target)
        pointer = work / "current"
        pointer.write_text(text + "\n", encoding="ascii")
        os.chmod(pointer, 0o644)
        os.replace(pointer, root / "current")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    for old in root.glob(".*.tmp"):  # left by one that was killed
        if old.is_dir() and time.time() - old.stat().st_mtime > 3600:
            shutil.rmtree(old, ignore_errors=True)


def whole(src: Path, target: Path) -> bool:
    """Whether every file of the release is there with its size."""
    try:
        return all(
            (target / path.relative_to(src)).stat().st_size == path.stat().st_size
            for path in [*files(src), src / "RELEASE", src / "PYTHON"]
        )
    except OSError:
        return False


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "name":
        print(f"release {name(Path(sys.argv[2]))}")
    elif len(sys.argv) == 4 and sys.argv[1] == "install":
        print(f"release {install(Path(sys.argv[2]), Path(sys.argv[3]))} is current")
    else:
        raise SystemExit(__doc__)
