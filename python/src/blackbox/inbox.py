"""Inputs of the hosted version (stage H4 part C1, D75): what the website hands to a worker.

The website reads a trader's folder (`traders/<id>/`) but may not write into it: only the worker
writes there, so nothing on the website can change the raw log. What the trader does on the pages
goes instead into a folder of its own, `inputs/<id>/`:

- `inbox/`: one JSON file per input, named by the time of the trader's action. The worker applies
  each to its folder within half a second, with the same functions the PC uses, and deletes the
  file. An input written while the worker is down waits there and keeps its time;
- `watching`: a file the website touches while a page of the trader is open. Only then does the
  worker keep the day view (`view.json`) up to date.

The worker runs as another user in the same group and deletes what it has applied, so `inbox/` is
made group-writable (2770 on Linux) whatever the website's umask. The folder itself is not (2750):
what the website opens there is what the website made (D159).

Kinds: `press` (`press`, `server_ms`), `plan` (`plan`), `no_session`, `checkout` (`day`,
`answers`), `rules` (`toml`: the rules file as the website wrote it), `first_rules` (`answers`: the
trader has chosen the first rules, D140), `display` (`process_mode`, `day_plan`: either or both),
`session` (`markets`: "Start session" with up to three markets, stage H4 part C3, D76).
Every input carries `recv_ms`, the time of the action. An input the worker cannot apply is
reported in its output and deleted; none can name a path.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .accounts import DISPLAY_FILE, read_accounts
from .days import trading_day
from .files import is_file, open_file, write_whole
from .logfiles import log_file
from .presses import KINDS as PRESS_KINDS
from .presses import day_close, press_path, read_presses, record_press

INBOX = "inbox"
WATCHING = "watching"
VIEW_FILE = "view.json"
# the screen settings kept in it: process mode (stage 10a), the day plan first (D79), account
# numbers hidden (D114)
DISPLAY_KEYS = ("process_mode", "day_plan", "hide_accounts")
RULES_FILE = "alerts.toml"
WATCH_SEC = 10.0  # a page asks every 2 s; a closed page stops the view after this long
ITEM_MAX = 65_536
KINDS = (
    "press", "plan", "no_session", "checkout", "rules", "display", "session", "sounds", "mute",
    "first_rules",
)  # fmt: skip
DAY = re.compile(r"\d{4}-\d\d-\d\d")
NAME = re.compile(r"\d{13,}-[0-9a-f]{8}\.json")
NO_LINK = getattr(os, "O_NOFOLLOW", 0)  # 0 on Windows
BINARY = getattr(os, "O_BINARY", 0)  # Windows only


Mute = Callable[[str, bool], None]  # the cause, muted or not


class InputError(ValueError):
    """An input that cannot be applied."""


# --------------------------------------------------------------------------- the website's side


def put(inputs_dir: Path, item: dict[str, Any]) -> Path:
    """Queue one input for the worker; returns its file (gone once applied)."""
    if item.get("kind") not in KINDS:
        raise InputError("unknown input")
    recv = item.get("recv_ms")
    if not isinstance(recv, int) or isinstance(recv, bool):
        raise InputError("an input needs its time")
    data = json.dumps(item, ensure_ascii=False).encode("utf-8")
    if len(data) > ITEM_MAX:
        raise InputError("input too large")
    box = _folder(Path(inputs_dir) / INBOX)
    name = f"{recv:013d}-{secrets.token_hex(4)}.json"
    tmp = box / f".{name}.tmp"
    # a new file of the website's own, never one that is there already or a link
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | NO_LINK | BINARY, 0o666)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, box / name)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    return box / name


def wait_applied(path: Path, timeout: float, sleep: Callable[[float], Any] = time.sleep) -> bool:
    """True once the worker has applied the input (its file is gone)."""
    deadline = time.monotonic() + timeout
    while path.exists():
        if time.monotonic() >= deadline:
            return False
        sleep(0.05)
    return True


def watch(inputs_dir: Path) -> None:
    """A page of the trader is open: the worker keeps the day view up to date."""
    path = _folder(Path(inputs_dir)) / WATCHING
    if not NO_LINK:  # Windows
        path.touch()
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | NO_LINK, 0o666)
    try:
        os.utime(fd)
    finally:
        os.close(fd)


def _folder(path: Path) -> Path:
    """The trader's inputs folder or its inbox, shared with the worker's user by the group."""
    for part in (path.parent, path) if path.name == INBOX else (path,):
        if not part.is_dir():
            part.mkdir(parents=True, exist_ok=True)
            if os.name == "posix":
                os.chmod(part, 0o2770 if part.name == INBOX else 0o2750)
    return path


# --------------------------------------------------------------------------- the worker's side


def watched(inputs_dir: Path, now: float | None = None) -> bool:
    try:
        seen = (Path(inputs_dir) / WATCHING).stat().st_mtime
    except OSError:
        return False
    return (time.time() if now is None else now) - seen <= WATCH_SEC


def pending(inputs_dir: Path) -> list[Path]:
    """The waiting inputs, oldest first: plain files of the queue's names only."""
    box = Path(inputs_dir) / INBOX
    try:
        if box.is_symlink():
            return []
        names = sorted(
            p.name
            for p in box.iterdir()
            if NAME.fullmatch(p.name) and not p.is_symlink() and is_file(p)
        )
    except OSError:
        return []
    return [box / n for n in names]


def _read(path: Path) -> Any:
    with open_file(path) as fh:
        data = fh.read(ITEM_MAX + 1)
    if len(data) > ITEM_MAX:
        raise InputError("input too large")
    return json.loads(data)


def waits(inputs_dir: Path, kind: str) -> bool:
    """Whether an input of this kind is still in the queue."""
    for path in pending(inputs_dir):
        try:
            item = _read(path)
        except (OSError, ValueError):
            continue  # applied just now
        if isinstance(item, dict) and item.get("kind") == kind:
            return True
    return False


def _int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def apply(data_dir: Path, item: Any, *, today: str, mute: Mute | None = None) -> str:
    """Apply one input to the trader's folder; returns its kind. Raises InputError when the
    input cannot be applied. `mute`: takes a press on "Mute" (D134), which is of the moment."""
    from .alerts import plan as plans
    from .checkout import check as check_answers
    from .checkout import save as save_checkout

    if not isinstance(item, dict) or item.get("kind") not in KINDS or not _int(item.get("recv_ms")):
        raise InputError("not an input")
    kind, recv = item["kind"], item["recv_ms"]
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    if kind == "press":
        press = item.get("press")
        server = item.get("server_ms")
        if press not in PRESS_KINDS:
            raise InputError("unknown press")
        if server is not None and (
            isinstance(server, bool) or not isinstance(server, (int, float))
        ):
            raise InputError("bad server time")
        day = trading_day(recv).isoformat()
        known = read_accounts(log_file(data_dir, day))
        env = known.env_at(recv)
        if press == "close":
            if day_close(known.presses(read_presses(press_path(data_dir, day)), env)):
                return kind  # the first close stays, as on the PC
        record_press(data_dir, press, recv, server, env=env)
        return kind
    if kind == "plan":
        plan = item.get("plan")
        if (
            not isinstance(plan, dict)
            or not isinstance(plan.get("rules"), dict)
            or not isinstance(plan.get("state"), dict)
            or not isinstance(plan.get("start"), (str, type(None)))
        ):
            raise InputError("bad plan")
        plans.save(data_dir, plan, recv)
        return kind
    if kind == "no_session":
        state, errors = plans.check_state(item.get("state"))
        if errors:
            raise InputError("bad state")
        plans.save_no_session(data_dir, recv, state)
        return kind
    if kind == "checkout":
        day = item.get("day")
        if not isinstance(day, str) or not DAY.fullmatch(day) or day > today:
            raise InputError("bad day")
        answers, errors = check_answers(item.get("answers"))
        if errors:
            raise InputError("bad answers")
        save_checkout(data_dir, day, answers, recv)
        return kind
    if kind == "session":
        from .session_markets import check_markets, record_start

        try:
            markets = check_markets(item.get("markets"))
        except ValueError as exc:
            raise InputError("bad markets") from exc
        record_start(data_dir, markets, recv)
        return kind
    if kind == "display":
        given = {k: item[k] for k in DISPLAY_KEYS if k in item}
        if not given or not all(isinstance(v, bool) for v in given.values()):
            raise InputError("bad display")
        try:
            saved = json.loads((data_dir / DISPLAY_FILE).read_text("utf-8"))
        except (OSError, ValueError):
            saved = {}
        saved = saved if isinstance(saved, dict) else {}
        kept = {k: v for k, v in saved.items() if k in DISPLAY_KEYS}
        write_whole(data_dir / DISPLAY_FILE, json.dumps({**kept, **given}))
        return kind
    if kind == "mute":
        from .dashboard import mute_body

        given = mute_body(item)
        if given is None or mute is None:
            raise InputError("bad mute")
        mute(*given)
        return kind
    from .alerts import first
    from .alerts.editor import current, with_sound, write
    from .alerts.params import SettingsError
    from .alerts.settings import parse

    if kind == "first_rules":
        try:
            first.save(data_dir, first.check(item.get("answers")), recv)
        except SettingsError as exc:
            raise InputError("bad first rules") from exc
        return kind
    saved_rules, broken = current(data_dir / RULES_FILE)
    if kind == "sounds":  # no rule: nothing is replayed, the alerts read the file again
        if broken is not None:
            raise InputError("rules that do not read")
        try:
            settings = with_sound(saved_rules, item.get("values"), files=False)
            write(settings, data_dir / RULES_FILE, today)
        except SettingsError as exc:
            raise InputError("bad sounds") from exc
        return kind
    # rules: the file as the website wrote it, read back before it replaces the old one
    text = item.get("toml")
    if not isinstance(text, str):
        raise InputError("bad rules")
    try:
        settings = parse(tomllib.loads(text), "rules")
        settings.sound = saved_rules.sound  # the card "Sounds" saves them, maybe since then
        write(settings, data_dir / RULES_FILE, today)
    except (tomllib.TOMLDecodeError, SettingsError) as exc:
        raise InputError("rules that do not read") from exc
    return kind


def drain(
    inputs_dir: Path,
    data_dir: Path,
    *,
    today: str,
    status: Callable[[str], None],
    mute: Mute | None = None,
) -> set[str]:
    """Apply every waiting input, oldest first; returns the kinds applied."""
    changed: set[str] = set()
    for path in pending(inputs_dir):
        try:
            item = _read(path)
            changed.add(apply(data_dir, item, today=today, mute=mute))
        except (OSError, ValueError) as exc:  # InputError and JSON errors are ValueErrors
            reason = str(exc) if isinstance(exc, InputError) else type(exc).__name__
            status(f"an input from the website was skipped ({reason})")
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            status(f"an input from the website could not be removed ({type(exc).__name__})")
            break  # stop here rather than apply it again and again
    return changed


def write_view(data_dir: Path, view: dict[str, Any]) -> None:
    """The day view for the website, replaced whole so a reader never sees half of it."""
    write_whole(Path(data_dir) / VIEW_FILE, json.dumps(view, allow_nan=False))
