"""Which account is which (D114): the environment and the firm's number of every account in a log.

A day's log can hold two environments: a sandbox key in the morning, a live key later. They are two
separate days for the rules, the screens and the reports. The environment comes from the recorder's
`start` record, the account numbers from the snapshots and from `GET /v1/accounts`.

A screen names an account by its environment and the last digits of its number, "Live ··4821". The
whole number and the account id never leave this module's callers. With `hide_accounts` in
`display.json`, or while the number is unknown, it is "Account 1", counted within its environment.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

from .logfiles import log_file

META = "accounts"  # repeated by the recorder at the top of each new day's file
ENV_NAMES = {"sandbox": "Sandbox", "live": "Live"}
TAIL = 4  # digits shown; more when two accounts of one environment end alike
HIDDEN = 2  # digits that are never shown, however alike the numbers are
DISPLAY_FILE = "display.json"  # the trader's screen settings, in the data folder
MAX_DAYS_BACK = 14
_MENTION = re.compile(r"\baccount (\d+)\b")
_LABEL = re.compile(r"\w+ ··\d+")


class AccountNo(int):
    """An account's number in the day, 1, 2, ..., that knows how the screens call the account. It
    is an int everywhere else: as a key, in a comparison and in JSON. So the id, by which the day
    report finds the account in the days before (D150), is in no page and no file."""

    label: str | None  # "Live ··4821"
    env_name: str
    tail: str
    nth: int  # its place among the accounts of its environment
    account_id: str

    def __new__(
        cls, no: int, nth: int, env_name: str = "", tail: str = "", account_id: str = ""
    ) -> AccountNo:
        self = super().__new__(cls, no)
        self.nth, self.env_name, self.tail, self.account_id = nth, env_name, tail, account_id
        self.label = f"{env_name or 'Account'} ··{tail}" if tail else None
        return self

    def __getnewargs__(self):
        return int(self), self.nth, self.env_name, self.tail, self.account_id

    def text(self, capital: bool = True) -> str:
        return self.label or f"{'A' if capital else 'a'}ccount {self.nth}"


def account_text(no: int, capital: bool = True) -> str:
    if isinstance(no, AccountNo):
        return no.text(capital)
    return f"{'A' if capital else 'a'}ccount {no}"


def with_names(text: Any, names: dict[int, AccountNo]) -> Any:
    """An alert's message with "account 2" as the screens call that account."""
    if not isinstance(text, str):
        return text
    return _MENTION.sub(
        lambda m: names[int(m[1])].text(False) if int(m[1]) in names else m[0], text
    )


class Accounts:
    """What a log says about its accounts. Fed with every record; prices cost nothing."""

    def __init__(self) -> None:
        self.env = ""  # of the key in use now; "" = not known
        self.envs: dict[str, str] = {}  # by account id
        self.numbers: dict[str, str] = {}  # by account id: the firm's account number
        self.starts: list[tuple[int, str]] = []  # (PC time, environment) of every start
        self.traded: list[str] = []  # account ids by first trade, set by `alerts.replay`

    def feed(self, rec: dict) -> None:
        src, frame = rec.get("src"), rec.get("frame")
        if src == "market" or not isinstance(frame, dict):
            return
        if src == "account":
            self._seen(frame.get("account_id"))
            self._learn(frame.get("account"))
        elif src == "rest":
            body = frame.get("body")
            if str(frame.get("path")).startswith("/v1/accounts") and isinstance(body, dict):
                data = body.get("data")
                for item in data if isinstance(data, list) else [data]:
                    self._learn(item)
        elif src == "meta" and frame.get("type") in ("start", META):
            env = frame.get("env")
            if not isinstance(env, str) or not env:
                return
            self.env = env
            recv = rec.get("recv_ms")
            if isinstance(recv, int):
                self.starts.append((recv, env))
            numbers = frame.get("numbers")
            for account_id, number in (numbers if isinstance(numbers, dict) else {}).items():
                self._learn({"id": account_id, "account_number": number})

    def _seen(self, account_id: Any) -> None:
        if isinstance(account_id, str) and (self.env or account_id not in self.envs):
            self.envs[account_id] = self.env

    def _learn(self, account: Any) -> None:
        if not isinstance(account, dict) or not isinstance(account.get("id"), str):
            return
        self._seen(account["id"])
        number = account.get("account_number")
        if isinstance(number, str) and number:
            self.numbers[account["id"]] = number

    def kept(self) -> dict[str, Any] | None:
        """What a new day's file repeats: the environment and the numbers of its accounts."""
        if not self.env:
            return None
        numbers = {i: n for i, n in self.numbers.items() if self.envs.get(i) == self.env}
        return {"env": self.env, "numbers": numbers}

    # ---- environments

    def env_of(self, account_id: str) -> str:
        return self.envs.get(account_id) or self.env

    def env_at(self, recv_ms: float) -> str:
        """The environment recorded at a PC time: a press belongs to it."""
        env = self.starts[0][1] if self.starts else self.env
        for at, name in self.starts:
            if at > recv_ms:
                break
            env = name
        return env

    def presses(self, rows: list[dict] | None, env: str) -> list[dict] | None:
        """The presses made while `env` was recorded."""
        if rows is None:
            return None
        return [p for p in rows if self.press_env(p) == env]

    def press_env(self, press: dict) -> str:
        return press.get("env") or self.env_at(press["recv_ms"])

    # ---- names

    def names(self, account_ids: Iterable[str], hide: bool = False) -> dict[str, AccountNo]:
        """The accounts of a day in the order of their first trade, by account id."""
        out: dict[str, AccountNo] = {}
        counts: dict[str, int] = {}
        for account_id in account_ids:
            if account_id in out:
                continue
            env = self.env_of(account_id)
            counts[env] = counts.get(env, 0) + 1
            tail = "" if hide else self._tail(account_id, env)
            env_name = ENV_NAMES.get(env, env.capitalize())
            out[account_id] = AccountNo(len(out) + 1, counts[env], env_name, tail, account_id)
        return out

    def _tail(self, account_id: str, env: str) -> str:
        """The last digits of the number, enough to tell it from the others of its environment;
        "" when that would show nearly all of it."""
        mine = _digits(self.numbers.get(account_id))
        others = [
            _digits(n)
            for i, n in self.numbers.items()
            if i != account_id and self.env_of(i) == env and n != self.numbers.get(account_id)
        ]
        for size in range(TAIL, len(mine) - HIDDEN + 1):
            if all(o[-size:] != mine[-size:] for o in others):
                return mine[-size:]
        return ""


def _digits(number: str | None) -> str:
    return re.sub(r"\D", "", number or "")


# --------------------------------------------------------------------------- from the files


def _lines(path: Path) -> Iterable[dict]:
    from .rebuild import read_log

    return read_log(path, market=False)


def read_accounts(log_path: Path) -> Accounts:
    """The accounts of one day's log, with what the day before knew when it goes on from it."""
    found = accounts_before(log_path)
    if log_path.is_file():
        for rec in _lines(log_path):
            found.feed(rec)
    return found


def accounts_before(log_path: Path) -> Accounts:
    """What was known when the day of `log_path` began. A file opened at midnight has no `start`:
    its own first lines say it, and for one written before they did, the day before."""
    chain: list[Path] = []
    path = log_path
    while path.is_file() and len(chain) < MAX_DAYS_BACK:
        before = _goes_on_from(path)
        if before is None:
            break
        chain.append(before)
        path = before
    found = Accounts()
    for path in reversed(chain):
        if path.is_file():
            for rec in _lines(path):
                found.feed(rec)
    return found


def _goes_on_from(path: Path) -> Path | None:
    """The day before a log that needs it to know its environment, else None."""
    before = None
    for rec in _lines(path):
        frame = rec["frame"]
        if rec.get("src") != "meta" or not isinstance(frame, dict):
            break
        if frame.get("type") in ("start", META):
            return None
        if frame.get("type") == "rotate" and before is None:
            try:
                before = log_file(path.parent, date.fromisoformat(str(frame.get("from_day"))))
            except ValueError:
                return None
            if before.name >= path.name:  # the clock was set back, or this line ends the file
                return None
    return before


def accounts_hidden(data_dir: Path) -> bool:
    """The trader's "Hide account numbers" (`display.json` in the data folder), off by default."""
    try:
        saved = json.loads((Path(data_dir) / DISPLAY_FILE).read_text("utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(saved, dict) and saved.get("hide_accounts") is True


def set_display(data_dir: Path, key: str, on: bool) -> None:
    """Write one of the trader's screen settings to `display.json`; the others stay."""
    path = Path(data_dir) / DISPLAY_FILE
    try:
        saved = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        saved = {}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({**(saved if isinstance(saved, dict) else {}), key: on}), "utf-8")
    tmp.replace(path)


def without_digits(lines: Iterable[str]) -> list[str]:
    """Text for somebody else than the trader: "Live ··4821" becomes "account 1"."""
    seen: dict[str, str] = {}
    return [
        _LABEL.sub(lambda m: seen.setdefault(m[0], f"account {len(seen) + 1}"), line)
        for line in lines
    ]
