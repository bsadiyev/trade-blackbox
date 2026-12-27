"""Writing a small file whole, and reading the files of a trader's folder.

Written whole are the settings, the day view and the market list: the text goes into a file of its
own name beside the old one, which it then replaces. A reader sees the old text or the new one,
never half of it, and two writers at the same moment do not write into one temporary file: the later
one stays.
"""

from __future__ import annotations

import contextlib
import errno
import io
import os
import secrets
import stat
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO


def write_whole(path: Path, text: str, mode: int = 0o666) -> None:
    """`mode`: the rights of a new file, less the umask."""
    path = Path(path)
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp, flags, mode)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(text.encode("utf-8"))
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


# --------------------------------------------------------------------------- reading (D175)
#
# On the website's server the folders of the traders are written by one process and read by another.
# Below a folder named with `guard` only plain files are read: every part of the path under it is
# opened without following a link, and what was opened is looked at, not the name. Everything else
# there counts as a file that does not exist. Folders not named so, all of them on a PC, are read as
# the system opens them.
#
# What is read whole has at most `WHOLE_MAX` bytes there, and a line of a log, which is read line by
# line and may be of any size, at most `LINE_MAX`: one trader's file never takes the memory of the
# process that serves all of them.

Report = Callable[[str], None]
_NO_FOLLOW = getattr(os, "O_NOFOLLOW", 0)
_FOLDER = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | _NO_FOLLOW
_FILE = os.O_RDONLY | _NO_FOLLOW | getattr(os, "O_NONBLOCK", 0)  # a pipe does not wait
_BY_FOLDER = bool(_NO_FOLLOW) and os.open in os.supports_dir_fd and os.stat in os.supports_dir_fd
_REPORTED_MAX = 1000
WHOLE_MAX = 16 * 1024 * 1024  # over a hundred times a day's report
LINE_MAX = 32 * 1024 * 1024  # twice the largest message the recorder takes
_guarded: dict[Path, Report | None] = {}
_reported: set[Path] = set()


class NotPlain(FileNotFoundError):
    """Under a guarded folder: a link, a folder or a pipe where a file should be, or a file too
    large to be read whole."""


def guard(root: Path, report: Report | None = None) -> None:
    """Read only plain files below `root` from now on. `report`: told once of each other entry."""
    _guarded[Path(root)] = report


def _guard_of(path: Path) -> tuple[Path, tuple[str, ...]] | None:
    """The guarded folder a path is in and the parts of the path below it."""
    if not _BY_FOLDER:  # Windows
        return None
    for root in _guarded:
        n = len(root.parts)
        if path.parts[:n] == root.parts and len(path.parts) > n:
            return root, path.parts[n:]
    return None


def _refused(root: Path, path: Path, why: str = "is not a plain file: not read") -> NotPlain:
    report = _guarded.get(root)
    if report is not None and path not in _reported and len(_reported) < _REPORTED_MAX:
        _reported.add(path)
        report(f"{str(path.relative_to(root))!r} {why}")
    return NotPlain(errno.ENOENT, why, str(path))


@contextlib.contextmanager
def _in_folder(root: Path, parts: tuple[str, ...], path: Path) -> Iterator[int]:
    """The folder that holds the file, opened part by part from the guarded one."""
    if ".." in parts:
        raise _refused(root, path)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)  # the operator's own: it may be a link
    try:
        for part in parts[:-1]:
            try:
                below = os.open(part, _FOLDER, dir_fd=fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise _refused(root, path) from None
                raise
            os.close(fd)
            fd = below
        yield fd
    finally:
        os.close(fd)


def open_file(path: Path, whole: bool = True) -> IO[bytes]:
    """Open a file to read. Raises FileNotFoundError also for what `guard` does not allow.
    `whole=False`: a log, of any size; read its lines with `lines_of`."""
    path = Path(path)
    found = _guard_of(path)
    if found is None:
        return open(path, "rb")
    root, parts = found
    with _in_folder(root, parts, path) as folder:
        try:
            fd = os.open(parts[-1], _FILE, dir_fd=folder)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENXIO):  # a link, a socket
                raise _refused(root, path) from None
            raise
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise _refused(root, path)
    fh = os.fdopen(fd, "rb")
    if not whole:
        return fh
    with fh:  # read here: the file may grow after a look at its size
        data = fh.read(WHOLE_MAX + 1)
    if len(data) > WHOLE_MAX:
        raise _refused(root, path, "is too large: not read")
    return io.BytesIO(data)


def lines_of(fh: IO[bytes], path: Path) -> Iterator[bytes]:
    """The lines of a log opened from `path`. Under a guarded folder it ends before a line longer
    than `LINE_MAX`, as a log that was cut there."""
    found = _guard_of(Path(path))
    if found is None:
        yield from fh
        return
    while line := fh.readline(LINE_MAX + 1):
        if len(line) > LINE_MAX:
            _refused(found[0], Path(path), "has a line that is too long: read up to it")
            return
        yield line


def open_text(path: Path, errors: str = "strict", newline: str | None = None) -> IO[str]:
    return io.TextIOWrapper(open_file(path), encoding="utf-8", errors=errors, newline=newline)


def read_text(path: Path) -> str:
    with open_text(path) as fh:
        return fh.read()


def stat_file(path: Path) -> os.stat_result:
    """`stat` of a file, with the same refusals as `open_file`."""
    path = Path(path)
    found = _guard_of(path)
    if found is None:
        return path.stat()
    root, parts = found
    with _in_folder(root, parts, path) as folder:
        st = os.stat(parts[-1], dir_fd=folder, follow_symlinks=False)
    if not stat.S_ISREG(st.st_mode):
        raise _refused(root, path)
    return st


def is_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(stat_file(path).st_mode)
    except (OSError, ValueError):
        return False
