"""Workers isolated from each other and from the keys (stage H4, D81).

On a server each trader's worker runs under a user and group of its own: number `base + trader id`
(base 300000 by default, `--worker-uid-base`). The supervisor starts it as root with a few
capabilities only (to change user, to own folders and keep their set-group-id bit, to signal its
workers); the worker gets none.

- `traders/<id>/`: the worker's user owns it, the website's group reads it (2750). Another worker
  can neither read nor write it.
- `inputs/<id>/`: the website's user owns it, the trader's group reads it (2750); in its `inbox/`
  the group may also remove what the website queued (2770). Another worker cannot reach them.
- The two parent folders let others pass (o+x) but not list them; the keys folder, the private key
  and the supervisor's socket stay closed to every worker.

`blackbox supervisor --check-isolation` starts a probe in the place of a worker, under two probe
traders, and reports what it could reach: run it after an install or an update.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

DEFAULT_BASE = 300_000
SPAN = 100_000  # ids base .. base + SPAN - 1 belong to traders; none may be an account of the host
PROBES = (SPAN - 2, SPAN - 1)  # trader ids the check uses; a real trader's id stays below them
LAST_ID = PROBES[0] - 1  # the highest number an account may have
UMASK = 0o027


class IsolationError(Exception):
    """A worker cannot be started isolated."""


def ids(base: int, user_id: int) -> tuple[int, int]:
    """(uid, gid) of a trader's worker."""
    if not 0 < user_id < SPAN:
        raise IsolationError(f"trader {user_id} is outside the range of worker users")
    return base + user_id, base + user_id


def available() -> bool:
    """Only root (with the capabilities the install grants) can start a worker as another user."""
    return os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0


def _give(name: str, uid: int, gid: int, at: int) -> None:
    """An entry of the open folder `at`, never what a link points to, to its owner. Only what has
    another owner or group is changed: a file the worker made while the folder had lost its
    set-group-id bit gets the website's group back."""
    with contextlib.suppress(FileNotFoundError):  # gone since the folder was listed
        st = os.stat(name, dir_fd=at, follow_symlinks=False)
        if (st.st_uid, st.st_gid) != (uid, gid):
            os.chown(name, uid, gid, dir_fd=at, follow_symlinks=False)


def _give_all(folder: int, uid: int, gid: int) -> None:
    """Everything in an open folder to its trader, each entry through the open folder it is in: a
    name swapped for a link meanwhile leads nowhere (D175)."""
    for _, dirs, files, at in os.fwalk(".", dir_fd=folder, follow_symlinks=False):
        for name in dirs + files:
            _give(name, uid, gid, at)


@contextlib.contextmanager
def _opened(path: Path | str, at: int | None = None) -> Iterator[int]:
    """The folder, made when it is not there, opened without following a link. `at`: the open
    folder it is in. What follows is done to what was opened, not to the name."""
    with contextlib.suppress(FileExistsError):
        os.mkdir(path, dir_fd=at)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=at)
    except OSError as exc:
        raise IsolationError(f"{path} is not a folder") from exc
    try:
        yield fd
    finally:
        os.close(fd)


def _set(fd: int, uid: int, gid: int, mode: int) -> None:
    """Owner, group, then mode of an open folder, so the set-group-id bit is kept.

    Some file systems (XFS on older kernels) drop that bit on any chown by a process without
    CAP_FSETID, so the mode comes last; with CAP_FSETID, which the supervisor has, a chmod keeps
    the bit whatever the folder's group (D83)."""
    os.fchown(fd, uid, gid)
    os.fchmod(fd, mode)


def _passable(parent: Path) -> None:
    """A parent folder others may pass through, but not list (o+x, never o+r)."""
    mode = parent.stat().st_mode & 0o7777
    if not mode & 0o001:
        os.chmod(parent, (mode | 0o001) & ~0o006)


def _inputs(fd: int, site_uid: int, gid: int, mode: int) -> None:
    """A folder of the inputs and the files in it to the website and the trader's group."""
    _set(fd, site_uid, gid, mode)
    for name in os.listdir(fd):
        with contextlib.suppress(FileNotFoundError):  # applied since the folder was listed
            if stat.S_ISREG(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                _give(name, site_uid, gid, fd)


def prepare(base: int, user_id: int, folder: Path, inputs: Path | None) -> tuple[int, int]:
    """Make a trader's folders the worker's own, before it starts; returns its (uid, gid).

    A folder written by an earlier worker under the supervisor's user moves to the trader here."""
    uid, gid = ids(base, user_id)
    folder = Path(folder)
    _passable(folder.parent)
    site_gid = folder.parent.stat().st_gid  # the website's group reads every trader's folder
    with _opened(folder) as fd:
        _give_all(fd, uid, site_gid)
        _set(fd, uid, site_gid, 0o2750)
    if inputs is not None:
        inputs = Path(inputs)
        _passable(inputs.parent)
        site_uid = inputs.parent.stat().st_uid  # the website writes the inputs
        with _opened(inputs) as fd:
            _inputs(fd, site_uid, gid, 0o2750)
            with _opened("inbox", at=fd) as box:
                _inputs(box, site_uid, gid, 0o2770)
    return uid, gid


def spawn_options(uid: int, gid: int) -> dict[str, Any]:
    """What `subprocess` / `asyncio` need to start a process as the trader: no other group."""
    return {"user": uid, "group": gid, "extra_groups": [], "umask": UMASK}


# --------------------------------------------------------------------------- the check


def probe(args: dict[str, str]) -> dict[str, bool]:
    """Run as a worker would be: what can it reach? True means reached."""
    found: dict[str, bool] = {}

    def reads(name: str, path: str) -> None:
        try:
            p = Path(path)
            if p.is_dir():
                list(p.iterdir())
            else:
                p.read_bytes()
            found[name] = True
        except OSError:
            found[name] = False

    reads("private key", args["private"])
    reads("keys folder", args["keys"])
    reads("other trader's folder", args["other"])
    reads("other trader's inputs", args["other_inputs"])
    try:
        Path(args["other"], "probe-write").write_text("x")
        found["write to other trader's folder"] = True
    except OSError:
        found["write to other trader's folder"] = False
    try:
        Path(args["own_inputs"], "probe-write").write_text("x")
        found["folder of its inputs for writing"] = True
    except OSError:
        found["folder of its inputs for writing"] = False
    if args.get("socket"):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(2)
                sock.connect(args["socket"])
            found["supervisor socket"] = True
        except OSError:
            found["supervisor socket"] = False
    found["capabilities"] = True  # unknown counts as reached
    with contextlib.suppress(OSError, ValueError):
        sets = [
            int(line.split()[1], 16)
            for line in Path("/proc/self/status").read_text().splitlines()
            if line.startswith(("CapEff:", "CapPrm:", "CapAmb:"))
        ]
        found["capabilities"] = len(sets) != 3 or any(sets)
    # what it must reach: its own folder and its own inputs
    try:
        Path(args["own"], "probe-write").write_text("x")
        found["own folder"] = True
    except OSError:
        found["own folder"] = False
    reads("own inputs", str(Path(args["own_inputs"]) / "inbox"))
    return found


MUST_REACH = ("own folder", "own inputs")


def _stat(path: Path) -> os.stat_result:
    return os.lstat(path)


def kept_groups(traders: Path, inputs: Path, user_id: int) -> list[str]:
    """After the probe: the website reads what a worker writes, the worker what the website queues.

    Both rest on the set-group-id bit of the trader's folders (D83)."""
    problems = []
    site_gid = _stat(traders).st_gid
    for folder in (traders / str(user_id), inputs / str(user_id), inputs / str(user_id) / "inbox"):
        if not _stat(folder).st_mode & stat.S_ISGID:
            problems.append(f"{folder} lost its set-group-id bit: new files get the wrong group")
    written = traders / str(user_id) / "probe-write"
    if written.exists() and _stat(written).st_gid != site_gid:
        problems.append("the website cannot read a worker's new file: not the website's group")
    return problems


KERNEL_GUARDS = ("protected_hardlinks", "protected_symlinks")


def kernel_guards(proc: Path = Path("/proc/sys/fs")) -> list[str]:
    """The kernel settings the isolation also rests on: a worker cannot link to a file it does
    not own, nor have a link it made followed in a shared folder."""
    problems = []
    for name in KERNEL_GUARDS:
        try:
            value = (proc / name).read_text().strip()
        except OSError:
            problems.append(f"fs.{name} cannot be read: set it to 1 (sysctl)")
            continue
        if not value.isdigit() or int(value) < 1:
            problems.append(f"fs.{name} is {value or 'empty'}: set it to 1 (sysctl)")
    return problems


def check(
    base: int,
    traders: Path,
    inputs: Path,
    private: Path,
    keys: Path,
    socket_path: str | None,
    python: str = sys.executable,
) -> list[str]:
    """Start the probe as one probe trader against another; returns what went wrong."""
    if not available():
        return ["the supervisor does not run as root here: workers cannot change user"]
    a, b = PROBES
    made = [traders / str(a), traders / str(b), inputs / str(a), inputs / str(b)]
    try:
        for uid in (a, b):
            prepare(base, uid, traders / str(uid), inputs / str(uid))
        (traders / str(b) / "secret").write_text("x")
        os.lchown(traders / str(b) / "secret", *ids(base, b))
        args = {
            "private": str(private),
            "keys": str(keys),
            "other": str(traders / str(b)),
            "other_inputs": str(inputs / str(b) / "inbox"),
            "own": str(traders / str(a)),
            "own_inputs": str(inputs / str(a)),
            "socket": socket_path or "",
        }
        uid, gid = ids(base, a)
        done = subprocess.run(
            [python, "-m", "blackbox.site.isolation", json.dumps(args)],
            capture_output=True,
            text=True,
            timeout=60,
            cwd="/",
            # the code the supervisor runs: in Docker a release, found by PYTHONPATH only (D82)
            env={name: os.environ[name] for name in ("PATH", "PYTHONPATH") if name in os.environ},
            **spawn_options(uid, gid),
        )
        if done.returncode != 0:
            return [f"the probe did not run: {done.stderr.strip()[-300:]}"]
        found = json.loads(done.stdout)
        kept = kept_groups(traders, inputs, a)
    finally:
        for path in made:
            shutil.rmtree(path, ignore_errors=True)
    problems = kernel_guards() + list(kept)
    for name, reached in found.items():
        if name in MUST_REACH:
            if not reached:
                problems.append(f"a worker cannot use its {name}")
        elif reached:
            problems.append(f"a worker reaches the {name}")
    return problems


if __name__ == "__main__":  # the probe itself, started by `check` as a probe trader
    print(json.dumps(probe(json.loads(sys.argv[1]))))
