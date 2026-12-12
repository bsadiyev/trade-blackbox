"""Raw log files on disk: one day as `events_<day>.jsonl`, or compressed as `events_<day>.jsonl.gz`.

A finished day may be compressed (about 17 to 1); the lines inside stay byte for byte the same, and
every reader opens both forms (stage H2, D62). The day being recorded is never compressed.
"""

from __future__ import annotations

import gzip
import os
import shutil
from datetime import date
from pathlib import Path

CHUNK = 1 << 20


class CompressError(Exception):
    """The log stays as it was; the text says why."""


def log_file(data_dir: Path, day: date | str) -> Path:
    """The raw log of a day: the plain file, or the compressed one when only that exists.
    With neither, the plain name (the caller checks `is_file`)."""
    plain = Path(data_dir) / f"events_{day}.jsonl"
    packed = packed_path(plain)
    return packed if not plain.is_file() and packed.is_file() else plain


def packed_path(plain: Path) -> Path:
    return plain.with_name(plain.name + ".gz")


def _same(plain: Path, packed: Path) -> bool:
    """Whether the compressed file holds exactly the bytes of the plain one."""
    try:
        with open(plain, "rb") as a, gzip.open(packed, "rb") as b:
            while True:
                x, y = a.read(CHUNK), b.read(CHUNK)
                if x != y:
                    return False
                if not x:
                    return True
    except (OSError, EOFError):
        return False


def compress_log(plain: Path) -> Path:
    """Replace `events_<day>.jsonl` by its `.gz`. The plain file is deleted only after the
    compressed one was written out, read back and found equal. Raises `CompressError`."""
    plain = Path(plain)
    packed = packed_path(plain)
    if packed.is_file():
        # an earlier run stopped before the delete, or the day was recorded again: never overwrite
        if not _same(plain, packed):
            raise CompressError(f"{packed.name} exists and differs from {plain.name}")
    else:
        temp = packed.with_name(packed.name + ".tmp")
        try:
            with open(plain, "rb") as src, open(temp, "wb") as raw:
                with gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=6) as dst:
                    shutil.copyfileobj(src, dst, CHUNK)
                raw.flush()
                os.fsync(raw.fileno())
            if not _same(plain, temp):
                raise CompressError(f"{plain.name}: the compressed copy differs, nothing changed")
            os.replace(temp, packed)
        except OSError as exc:
            raise CompressError(f"{plain.name}: {type(exc).__name__}, nothing changed") from exc
        finally:
            temp.unlink(missing_ok=True)
    try:
        plain.unlink()
    except OSError as exc:  # Windows: another program still reads it. Both hold the same lines
        raise CompressError(
            f"{plain.name} is in use and stays beside {packed.name}; compress again later"
        ) from exc
    return packed
