"""Anonymize a sandbox raw log into a test fixture (policy: docs/testing.md).

Replaces text inside each line, so every other byte (number spelling, key order) stays as recorded:
- account, order (= fill), position and stream ids -> `acc_N`, `ord_N`, `pos_N`, `str_N`,
  numbered by first appearance; one id gets one fake everywhere (also inside REST paths);
- account `name` / `display_name` -> `Account N`, `account_number` -> `000000N`
  (from snapshots, `GET /v1/accounts` items and `GET /v1/accounts/{id}`);
- every number inside `costs` and `payouts_received` -> `0`.
Then it checks that nothing original is left and writes gzip. Live logs never become fixtures.
"""

from __future__ import annotations

import gzip
import json
import re
from collections.abc import Iterable
from pathlib import Path

from .accounts import META as ACCOUNTS_META
from .logfiles import day_lines, one_file

ORDER_KEYS = {"order_id", "parent_order_id", "stop_loss_order_id", "take_profit_order_id"}
ID_KIND_BY_PARENT = {
    "account": "acc",
    "order": "ord",
    "fill": "ord",
    "latest_fill": "ord",
    "position": "pos",
}
_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
_ID_LIKE = re.compile(r"\b[a-z0-9]{32}\b")


class AnonymizeError(Exception):
    pass


class _Ids:
    def __init__(self) -> None:
        self.fakes: dict[str, str] = {}
        self.counts = {"acc": 0, "ord": 0, "pos": 0, "str": 0}
        self.texts: dict[str, str] = {}  # quoted names and numbers

    def add(self, value, kind: str) -> None:
        if isinstance(value, str) and value and value not in self.fakes:
            self.counts[kind] += 1
            self.fakes[value] = f"{kind}_{self.counts[kind]}"

    def account(self, obj: dict) -> None:
        self.add(obj.get("id"), "acc")
        n = int(self.fakes[obj["id"]].split("_")[1])
        for key in ("name", "display_name"):
            if isinstance(obj.get(key), str):
                self.texts[obj[key]] = f"Account {n}"
        if isinstance(obj.get("account_number"), str):
            self.texts[obj["account_number"]] = f"{n:07d}"

    def walk(self, x, parent_kind: str | None = None) -> None:
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "account_id":
                    self.add(v, "acc")
                elif k in ORDER_KEYS:
                    self.add(v, "ord")
                elif k == "stream_id":
                    self.add(v, "str")
                elif k == "id" and parent_kind:
                    self.add(v, parent_kind)
                self.walk(v, ID_KIND_BY_PARENT.get(k))
        elif isinstance(x, list):
            for v in x:
                self.walk(v, parent_kind)


def _collect(records: list[dict]) -> _Ids:
    ids = _Ids()
    for rec in records:
        src, frame = rec["src"], rec["frame"]
        if not isinstance(frame, dict):
            continue
        if src == "account":
            ids.walk(frame)
            if isinstance(frame.get("account"), dict):
                ids.account(frame["account"])
        elif src == "rest" and isinstance(frame.get("body"), dict):
            data = frame["body"].get("data")
            if isinstance(data, dict):  # GET /v1/accounts/{id}: one account object (D25)
                if isinstance(data.get("id"), str):
                    ids.account(data)
                continue
            for item in data or []:
                if not isinstance(item, dict):
                    continue
                if "account_number" in item:  # GET /v1/accounts item
                    ids.account(item)
                else:  # GET /v1/fills item: an Order object
                    ids.walk(item)
                    ids.add(item.get("id"), "ord")
        elif src == "meta" and frame.get("type") == ACCOUNTS_META:
            for account_id, number in (frame.get("numbers") or {}).items():
                ids.account({"id": account_id, "account_number": number})
        elif src == "meta" and frame.get("type") == "resume":
            ids.add(frame.get("resume"), "str")
    return ids


def _zero_object(text: str, key: str) -> str:
    out, pos = [], 0
    for m in re.finditer(rf'"{key}":\s*(?=\{{)', text):  # null and the like have nothing to hide
        if m.end() < pos:
            continue  # inside the object before
        _, end = json.JSONDecoder().raw_decode(text, m.end())
        out += [text[pos : m.end()], _NUM.sub("0", text[m.end() : end])]
        pos = end
    out.append(text[pos:])
    return "".join(out)


def _environments(records: list[dict]) -> set[str]:
    """What the log says of itself: `env` of the recorder's lines, `environment` of each stream."""
    found = set()
    for rec in records:
        frame = rec["frame"]
        if not isinstance(frame, dict):
            continue
        if rec["src"] == "meta" and "env" in frame:
            found.add(str(frame["env"]))
        elif rec["src"] == "account" and frame.get("type") == "hello" and "environment" in frame:
            found.add(str(frame["environment"]))
    return found


def anonymize_lines(lines: Iterable[str]) -> tuple[list[str], dict[str, int]]:
    """Return the anonymized lines and the count of fakes per kind. Raises if anything is left."""
    lines = [ln for ln in lines if ln.strip()]
    records = [json.loads(ln) for ln in lines]
    seen = _environments(records)
    if seen - {"sandbox", "test"}:
        raise AnonymizeError("live-account logs never become fixtures")
    if not seen:
        raise AnonymizeError("the log does not say that it is from the sandbox")
    ids = _collect(records)
    pairs = list(ids.fakes.items()) + [(f'"{k}"', f'"{v}"') for k, v in ids.texts.items()]
    pairs.sort(key=lambda kv: -len(kv[0]))
    out = []
    for line in lines:
        for old, new in pairs:
            if old in line:
                line = line.replace(old, new)
        if '"costs"' in line or '"payouts_received"' in line:
            line = _zero_object(_zero_object(line, "costs"), "payouts_received")
        out.append(line)
    text = "\n".join(out)
    left = [k for k in list(ids.fakes) + list(ids.texts) if k in text]
    if left or _ID_LIKE.search(text):
        raise AnonymizeError(f"{len(left)} original values left; id-like text: "
                             f"{bool(_ID_LIKE.search(text))}")  # fmt: skip
    for a, b in zip(lines, out, strict=True):
        ra, rb = json.loads(a), json.loads(b)
        if (ra["src"], ra["recv_ms"]) != (rb["src"], rb["recv_ms"]):
            raise AnonymizeError("line structure changed")
    return out, dict(ids.counts)


def anonymize_file(src: Path, dst: Path) -> dict[str, int]:
    # one file, also of a day with the prices in files of their own (D128)
    lines = [x.decode("utf-8").rstrip("\r\n") for x in one_file(day_lines(src))]
    out, counts = anonymize_lines(lines)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(dst, "wt", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(out) + "\n")
    return counts
