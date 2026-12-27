"""The website on recorded data, to look at the screens: no key, no network, nothing kept.

    python scripts/preview.py [--port 8770] [--log <events_<day>.jsonl[.gz]> ...]
                              [--my-day <day>] [--my-start <second>] [--new]

Open http://127.0.0.1:<port>/preview. It lists the moments of the recorded days (every entry, exit
and alert), each with a link that sets the replay to that moment: the session screen, the day plan,
the check-out and, after the end of the day, the report then show it. It also signs a test account
in, so the trader's own pages under /my/ work: a recording that goes on, with the inputs applied
as by a worker, and the report of an earlier day.

The days are the demo's, the sample's and the fixtures'; `--log` adds one, for example synthetic
frames for a state that none of them has. `--my-day` and `--my-start` choose the day under /my/ and
the second it starts at. `--new`: the trader under /my/ has just connected a key, with no trade yet
and the first question not answered.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import secrets
import shutil
import signal
import socket
import sys
import tempfile
import threading
import time
from html import escape
from pathlib import Path
from typing import Any

import uvicorn
from nacl.public import PrivateKey
from starlette.responses import HTMLResponse, RedirectResponse
from starlette.routing import Route

from blackbox.alerts import first
from blackbox.alerts.editor import write
from blackbox.alerts.live import LiveAlerts, read_alert_rows
from blackbox.alerts.lock import lock_for_day
from blackbox.alerts.settings import load as load_rules
from blackbox.alerts.sound import Sound
from blackbox.companion import Companion
from blackbox.dashboard import write_report
from blackbox.days import trading_day
from blackbox.market_volume import volumes_of
from blackbox.rawlog import RawLog
from blackbox.rebuild import read_log, rebuild_file
from blackbox.session_markets import write_markets, write_volumes
from blackbox.site.accounts import Accounts, MailQueue
from blackbox.site.box import Box, load_key
from blackbox.site.connect import KeyService
from blackbox.site.demo import Day, Demo, Demos, day_from, demo_rules, load_day
from blackbox.site.mail import FolderMailer
from blackbox.site.passwords import Hasher
from blackbox.site.store import Store
from blackbox.site.web import create_app

ROOT = Path(__file__).resolve().parents[1]
LOGS = [
    ROOT / "examples" / "sample" / "events_2026-11-16.jsonl",
    ROOT / "python" / "tests" / "fixtures" / "scenario_2026-12-05.jsonl.gz",
    ROOT / "python" / "tests" / "fixtures" / "btc_2026-12-19.jsonl.gz",
]
MARKETS = ROOT / "python" / "tests" / "fixtures" / "market_stats_2026-12-24.jsonl.gz"
PREFIX = "blackbox-preview-"  # and the port: the temporary folder a preview works in
OLD_SEC = 24 * 3600
EMAIL = "preview@example.test"
MY_START_SEC = 330  # the recording under /my/ begins here in its day: trades and a pause


def read_day(path: Path) -> Day:
    found = re.search(r"\d{4}-\d\d-\d\d", path.name)
    if found is None:
        raise SystemExit(f"{path.name}: no day in the name (events_YYYY-MM-DD.jsonl)")
    return day_from(found[0], list(read_log(path)))


def moments(day: Day, folder: Path) -> list[tuple[int, str]]:
    """(second of the replay, what happened): the fills, the alerts and the end of the day. The day
    is replayed once, so an alert stands at the second it comes, which a gap can make late."""
    demo = Demo(day, folder, 0.0)
    alerts = demo.data / f"alerts_{day.day}.jsonl"
    out, told, size = [], 0, 0
    end = (day.end_ms - day.start_ms) // 1000 + 1
    for sec in range(1, end + 1):
        demo.advance(float(sec))
        now = alerts.stat().st_size if alerts.exists() else 0
        if now != size:
            size, rows = now, [r for r in read_alert_rows(alerts) or [] if r.get("message")]
            out += [(sec, f"{r['severity']}: {r['message']}") for r in rows[told:]]
            told = len(rows)
    demo.close()
    for rec in day.records:
        frame = rec["frame"]
        if rec["src"] == "account" and frame.get("type") == "fill":
            fill = frame.get("fill") or frame
            words = [str(fill.get(k)) for k in ("side", "size", "symbol") if fill.get(k)]
            sec = (rec["recv_ms"] - day.start_ms) // 1000 + 1
            if 0 < sec <= end:
                out.append((sec, " ".join(["fill", *words])))
    return [*sorted(out), (end, "the end of the day")]


def moved(value: Any, by: int) -> Any:
    """A record with every time in it moved: times are the numbers that are epoch milliseconds."""
    if isinstance(value, dict):
        return {k: moved(v, by) for k, v in value.items()}
    if isinstance(value, list):
        return [moved(v, by) for v in value]
    if isinstance(value, int | float) and 1.6e12 < value < 2.2e12:
        return value + by
    return value


class Supervisor:
    """What the website asks the supervisor: the worker of every key runs."""

    def ask(self, request: dict) -> dict:
        return {"ok": True, "key": True, "worker": {"state": "running", "since_ms": 1}}


class Worker(threading.Thread):
    """The recording under /my/: a recorded day moved to now, its records written as they are due,
    with the alerts, the settings lock and the inputs of a real worker."""

    def __init__(self, day: Day, folder: Path, inputs: Path, start_sec: int, new: bool) -> None:
        super().__init__(daemon=True)
        self.folder, self.inputs = folder, inputs
        self.over = threading.Event()
        by = int(time.time() * 1000) - day.start_ms - start_sec * 1000
        self.records = [moved(r, by) for r in day.records if r["recv_ms"] < day.end_ms]
        self.next = 0
        today = trading_day(int(time.time() * 1000)).isoformat()
        self.log = folder / f"events_{today}.jsonl"
        self.writer = RawLog(folder)  # the files of a real recording, the prices apart (D128)
        if new:  # as the worker does: no rule is on before the answer
            first.prepare(folder, int(time.time() * 1000))
        else:
            write(demo_rules(), folder / "alerts.toml", today)
        settings = load_rules(folder / "alerts.toml")
        sound = Sound(page=True, folder=folder)  # the session screen plays the alerts (D134)
        self.alerts = LiveAlerts(settings, folder, status=lambda _line: None, sound=sound)
        self.alerts.sound_file = folder / "alerts.toml"
        self.alerts.catch_up(self.log, today)
        self.write()
        self.rules()

    def rules(self) -> None:
        """The saved rules, held by the settings lock, as a real worker takes them."""
        settings, record = lock_for_day(load_rules(self.folder / "alerts.toml"), self.log)
        self.writer.meta("alert_settings", **record)
        self.alerts.reload(settings, record, self.log)

    def write(self) -> None:
        now = time.time() * 1000
        while self.next < len(self.records) and self.records[self.next]["recv_ms"] <= now:
            rec = self.records[self.next]
            text = json.dumps(rec["frame"], separators=(",", ":"))  # as the server sends it (D146)
            self.writer.write_text(rec["src"], text, recv_ms=rec["recv_ms"])
            self.alerts.on_record(rec)
            self.next += 1
        self.alerts.tick()

    def run(self) -> None:
        async def loop() -> None:
            screens = Companion(
                self.folder,
                self.inputs,
                status=print,
                reload_rules=self.rules,
                sound=self.alerts.sound,
            )
            while not self.over.is_set():
                self.write()
                await screens.step()
                await asyncio.sleep(0.5)

        asyncio.run(loop())

    def finish(self) -> None:
        """Stop and close the files, so that the folder can be deleted."""
        self.over.set()
        self.join(10)
        self.alerts.close()
        self.writer.close()


def market_list(folder: Path, now: int) -> None:
    """The firm's markets and their volumes, as a worker writes them for the day plan (D144)."""
    volumes: dict[str, float] = {}
    for rec in read_log(MARKETS):
        if rec["src"] == "rest":
            write_markets(folder, rec["frame"]["body"]["data"], now)
        elif rec["frame"]["type"] == "market_stats":
            volumes.update(volumes_of(rec["frame"]["frame"]))
    write_volumes(folder, volumes, now)


def build(
    home: Path,
    url: str,
    logs: list[Path],
    my_day: str = "",
    my_start: int = MY_START_SEC,
    new: bool = False,
):
    """The website with /preview on it, and the worker of the test account, not started."""
    days = {d.day: d for d in [load_day(), *map(read_day, logs)]}
    lists = {name: moments(d, home / "moments" / name) for name, d in days.items()}
    first = next(iter(days.values()))

    hasher = Hasher(time_cost=1, memory_cost=8, parallelism=1)
    mail = MailQueue(FolderMailer(home / "mail"), background=False)
    box = Box(load_key(home / "secret.key"))
    accounts = Accounts(Store(home / "app.db"), mail, box, url, hasher=hasher)
    password = secrets.token_urlsafe(16)
    now = int(time.time() * 1000)
    with accounts.store.tx() as db:
        uid = db.execute(
            "INSERT INTO users (email, pw_hash, created_ms, confirmed_ms) VALUES (?,?,?,?)",
            (EMAIL, hasher.hash(password), now, now),
        ).lastrowid
        db.execute(
            "INSERT INTO api_keys (user_id, env, masked, added_ms) VALUES (?,?,?,?)",
            (uid, "sandbox", "fp_test_…0000", now),
        )

    folder, inputs = home / "traders" / str(uid), home / "inputs" / str(uid)
    folder.mkdir(parents=True)
    if not new:
        past = folder / f"events_{first.day}.jsonl"
        past.write_text("".join(json.dumps(r) + "\n" for r in first.records), "utf-8")
        rebuild_file(past, folder, first.day)
        write_report(past, folder, first.day)
    market_list(folder, now)
    worker = Worker(days.get(my_day, first), folder, inputs, my_start, new)

    demos = Demos(home, day=first)
    keys = KeyService(
        accounts, ("sandbox",), PrivateKey.generate().public_key, Supervisor(),
        traders=folder.parent, inputs=inputs.parent,
    )  # fmt: skip
    app = create_app(accounts, url, demos, keys)
    site = app.state.site

    def index(request):
        rows = []
        for name, items in lists.items():
            rows.append(f"<h2>{name}</h2><ul>")
            for sec, text in items:
                at = f"{sec // 60}:{sec % 60:02d}"
                rows.append(f'<li>{at} <a href="/preview/{name}/{sec}">{escape(text)}</a></li>')
            rows.append("</ul>")
        response = HTMLResponse(
            "<!doctype html><title>Preview</title><h1>Preview</h1>"
            '<p><a href="/my/">/my/</a> · <a href="/my/dashboard/">/my/dashboard/</a> · '
            '<a href="/app">/app</a> · <a href="/demo/">/demo/</a> at the moment chosen last</p>'
            + "".join(rows)
        )
        if site._session(request) is None:
            _, (token, _) = accounts.sign_in(EMAIL, password, False, "preview", "127.0.0.1")
            site._set_cookie(response, token, keep=False)
        return response

    def jump(request):
        day = days.get(request.path_params["day"])
        if day is None:
            return HTMLResponse("No such day.", 404)
        demo, token = site._demo(request)
        demo.day = day
        demo.restart(demos.clock() - request.path_params["sec"])
        demo.seen = demos.clock()
        return site._with_cookie(RedirectResponse("/demo/dashboard/", 303), token)

    app.router.routes[:0] = [
        Route("/preview", index),
        Route("/preview/{day}/{sec:int}", jump),
    ]
    return app, worker


def remove(folder: Path) -> bool:
    """Delete a folder. Files may stay busy for a moment after a stop, so it is tried for five
    seconds; one that stays is named."""
    error: OSError | None = None
    for _ in range(20):
        if not folder.exists():
            return True
        try:
            shutil.rmtree(folder)
        except OSError as exc:
            error = exc
            time.sleep(0.25)
    if not folder.exists():
        return True
    print(f"{folder} was not deleted: {error}", file=sys.stderr, flush=True)
    return False


def hold(port: int) -> socket.socket:
    """The port of this preview, taken before anything else: its folder is named by it."""
    sock = socket.socket()
    if os.name != "nt":  # there it would let two programs take one port
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", port))
        sock.listen()
    except OSError:
        sock.close()
        raise
    return sock


def clear_old(root: Path) -> None:
    """Delete the folders of previews that were killed: they had no chance to do it themselves. A
    folder is named by the port, so it is left over when nobody holds that port."""
    for folder in root.glob(f"{PREFIX}*"):
        port = folder.name.removeprefix(PREFIX)
        try:
            left = time.time() - folder.stat().st_mtime > OLD_SEC
            if not left and port.isdecimal() and 0 < int(port) < 65536:
                hold(int(port)).close()
                left = True
        except OSError:  # that preview runs, or another one deletes the folder just now
            continue
        if left:
            remove(folder)


def main() -> None:
    parser = argparse.ArgumentParser(description="The website on recorded data.")
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--log", type=Path, action="append", default=[], help="one more day")
    parser.add_argument("--my-day", default="", help="the day recorded under /my/ (the demo's)")
    parser.add_argument("--my-start", type=int, help="its second at the start")
    parser.add_argument("--new", action="store_true", help="a trader without rules and trades")
    args = parser.parse_args()
    start = args.my_start or (1 if args.new else MY_START_SEC)
    # without a handler of our own these end the program at once, and its folder stays
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: sys.exit(0))
    root = Path(tempfile.gettempdir())
    clear_old(root)
    try:
        sock = hold(args.port)
    except OSError as exc:
        raise SystemExit(f"port {args.port} cannot be used, take another --port: {exc}") from None
    home = root / f"{PREFIX}{args.port}"
    try:
        home.mkdir()
        url = f"http://127.0.0.1:{args.port}"
        app, worker = build(home, url, [*LOGS, *args.log], args.my_day, start, args.new)
        try:
            worker.start()
            print(f"{url}/preview", flush=True)
            uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[sock])
        finally:
            worker.finish()
            app.state.site.demos.close()
            app.state.site.accounts.store.close()
    finally:
        remove(home)
        sock.close()


if __name__ == "__main__":
    main()
