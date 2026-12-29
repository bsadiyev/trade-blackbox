"""Day view, HTML report and live dashboard server (stage 5, D29)."""

from __future__ import annotations

import csv
import json
import threading
import urllib.request
from datetime import UTC, date, datetime
from importlib import resources
from pathlib import Path

import pytest
from test_rebuild import T0, fill, stop_order, tick

from blackbox.dashboard import PLACEHOLDER, LiveView, LogTail, make_server, page, write_report
from blackbox.days import trading_day
from blackbox.rebuild import read_log
from blackbox.reports import CASING, META, report_names, with_days
from blackbox.site.demo import MARK
from blackbox.site.web import NAV_STYLE
from blackbox.view import day_view

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "examples" / "sample" / "events_2026-11-16.jsonl"
SAMPLE_TRADES = ROOT / "examples" / "sample" / "trades_2026-11-16.csv"
FIXTURES = sorted((Path(__file__).parent / "fixtures").glob("scenario_*.jsonl.gz"))
DAY = "2026-11-16"


def _ms(h: int, m: int, s: int = 0) -> int:
    return int(datetime(2026, 11, 16, h, m, s, tzinfo=UTC).timestamp() * 1000)


def _records_until(recv_ms: int) -> list[dict]:
    return [r for r in read_log(SAMPLE) if r["recv_ms"] < recv_ms]


def _embedded(html: str) -> dict:
    start = html.index('<script id="data" type="application/json">') + len(
        '<script id="data" type="application/json">'
    )
    return json.loads(html[start : html.index("</script>", start)])


# --------------------------------------------------------------------------- view


def test_sample_view_matches_the_trades_csv():
    view = day_view(read_log(SAMPLE), DAY)
    with open(SAMPLE_TRADES, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [t["trade_no"] for t in view["trades"]] == [int(r["trade_no"]) for r in rows]
    for t, r in zip(view["trades"], rows, strict=True):
        assert t["result_usd_net"] == pytest.approx(float(r["result_usd_net"]))
        assert t["no_stop_sec"] == pytest.approx(float(r["no_stop_sec"]))
        assert t["exit_reason"] == r["exit_reason"]
    s = view["accounts"][0]["summary"]
    assert (s["closed"], s["open"], s["won"], s["lost"]) == (4, 0, 2, 2)
    assert s["net_usd"] == pytest.approx(35.53, abs=0.005)  # same as the console summary
    assert s["net_r"] == pytest.approx(2.87, abs=0.005) and s["trades_with_r"] == 2
    assert (s["worst_mae_usd"], s["worst_mae_trade"]) == (pytest.approx(73.2), 2)
    assert s["no_stop_trades"] == 3 and s["no_stop_sec"] == pytest.approx(168, abs=1)
    assert view["positions"] == [] and view["status"]["mode"] == "report"


def test_view_says_when_the_risk_grew():
    def view(*more):
        records = [
            stop_order(1, 0, "s1", "sell", 1.0, 99.0),
            fill(2, 0, "f1", "buy", 1.0, 100.0, "long", 1.0),
            *more,
        ]
        return day_view(records, DAY)

    add = [
        stop_order(3, 20_000, "s2", "sell", 3.0, 99.0),
        fill(4, 20_000, "f2", "buy", 3.0, 100.0, "long", 4.0),
    ]
    out = [fill(5, 60_000, "f3", "sell", 4.0, 101.0, None, 0.0, pnl=4.0)]
    grown = view(*add, *out)
    assert grown["trades"][0]["risk_grew"] == pytest.approx(4.0)
    assert grown["accounts"][0]["summary"]["risk_grew"] == pytest.approx(4.0)
    same = view(fill(5, 60_000, "f3", "sell", 1.0, 101.0, None, 0.0, pnl=1.0))
    assert same["trades"][0]["risk_grew"] is None
    assert same["accounts"][0]["summary"]["risk_grew"] is None


def _lost(exit_price, fee, *between, covered=20.0):
    """`loss_parts` of 20 units bought at 1000 with a stop at 994 for `covered` of them: at most
    $120 at risk. Sold by hand."""
    records = [
        stop_order(1, 0, "s1", "sell", covered, 994.0),
        fill(2, 0, "f1", "buy", 20.0, 1000.0, "long", 20.0, fee=fee),
        *between,
        fill(9, 60_000, "f3", "sell", 20.0, exit_price, None, 0.0,
             pnl=20 * (exit_price - 1000), fee=fee),
    ]  # fmt: skip
    [trade] = day_view(records, DAY)["trades"]
    return trade["loss_parts"]


def test_a_loss_of_more_than_one_r_has_its_parts():
    """The risk at the entry is the distance to the stop: a fill past it and the fees come on top
    (D118)."""
    assert _lost(990.0, 15.0) == pytest.approx({"past_stop_usd": 80.0, "fees_usd": 30.0})
    # closed at the stop, or before it: only the fees
    assert _lost(994.0, 15.0) == pytest.approx({"past_stop_usd": 0.0, "fees_usd": 30.0})
    assert _lost(995.0, 15.0) == pytest.approx({"past_stop_usd": 0.0, "fees_usd": 30.0})
    # a part under 1% of the risk is rounding
    assert _lost(993.95, 15.0)["past_stop_usd"] == 0.0
    assert _lost(990.0, 0.5)["fees_usd"] == 0.0


def test_a_loss_has_no_parts_when_the_stop_does_not_explain_it():
    assert _lost(994.0, 2.0) is None  # -1.03 R: rounding or a normal fill
    assert _lost(1010.0, 15.0) is None
    assert _lost(990.0, 15.0, covered=10.0) is None  # half of the size had no stop
    away = stop_order(3, 20_000, "s1", "sell", 20.0, 985.0, event="edited")
    assert _lost(980.0, 15.0, away) is None  # "risk grew" says it
    gone = stop_order(3, 20_000, "s1", "sell", 20.0, 994.0, event="canceled", status="canceled")
    assert _lost(990.0, 15.0, gone) is None  # "manual no stop" says it


OLD_REPORT = '<header class="casing"></header><div class="stripes"></div>' + META + "<main></main>"


@pytest.mark.parametrize("html", [page({"day": "2026-12-17"}), OLD_REPORT], ids=["now", "old"])
def test_served_report_links_the_days_beside_it(tmp_path, html):
    names = [f"report_2026-12-{d}.html" for d in ("16", "17", "20")]
    for name in (*names, "report_x.html", "trades_2026-12-18.csv"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    assert report_names(tmp_path) == names[::-1]
    assert report_names(tmp_path / "nothing") == []
    mid = with_days(html, names[1], names)
    assert f'href="{names[0]}"' in mid and "← Wed 16 Dec" in mid
    assert f'href="{names[2]}"' in mid and "Sun 20 Dec →" in mid
    assert 'href="../#reports"' in mid and "All reports" not in html
    on_the_site = with_days(html, names[1], names, all_reports=False)  # its tabs lead to the list
    assert "All reports" not in on_the_site and "← Wed 16 Dec" in on_the_site
    first = with_days(html, names[0], names)
    assert "←" not in first and "Thu 17 Dec →" in first
    assert with_days("<p>other</p>", names[0], names) == "<p>other</p>"


def test_the_header_of_every_page_stands_over_the_session_screen_cards():
    """The name, the menu and the strips under them have one left edge (D163), so nothing moves
    from page to page; a report written before gets it when it is served."""
    root = resources.files("blackbox")
    theme = root.joinpath("web/theme.css").read_text("utf-8")
    report = root.joinpath("web/dashboard.html").read_text("utf-8")
    session = root.joinpath("web/session.html").read_text("utf-8")
    assert ".page { max-width: 1440px;" in session and "--space-page: 56px;" in theme
    edge = "max({0}, calc((100% - 1440px) / 2 + {0}))"
    assert f"--space-casing: {edge.format('var(--space-page)')};" in theme
    # the report is one file and has the same three sides at the same widths (D208)
    assert f"--space-page: {edge.format('var(--side)')};" in report
    assert "--side: 56px;" in report and "--space-casing: var(--space-page);" in report
    for most, side in ((1180, 24), (640, 16)):
        at = f"@media (max-width: {most}px) {{ "
        assert f"{at}.tb-theme {{ --space-page: {side}px; }} }}" in theme
        assert f"{at}:root {{ --side: {side}px; }} }}" in report
    for css, name, up in (
        (theme, ".tb-casing", 11),
        (theme, ".tb-strip", 10),
        (report, ".casing", 11),
    ):
        rule = css.split(f"\n{name} {{" if css is theme else f"\n  {name} {{")[1].split("}")[0]
        assert f"padding: {up}px var(--space-casing)" in rule, name
    assert "padding:8px var(--space-casing," in NAV_STYLE and "var(--space-casing)" in MARK

    name, old = "report_2026-12-17.html", "<head><style></style></head>" + OLD_REPORT
    assert with_days(old, name, [name]).count(CASING) == 1
    assert edge.format("56px").replace(", ", ",") in CASING
    assert CASING not in with_days(page({"day": "2026-12-17"}), name, [name])


def test_only_a_served_report_asks_for_the_state_of_the_recorder():
    """A file opened from the disk cannot know whether a recording runs: no lamp (D122)."""
    name, html = "report_2026-12-17.html", page({"day": "2026-12-17"})
    assert '<i id="lamp" hidden></i><span id="rec-text">DAY REPORT</span>' in html
    bar = '<nav class="days" aria-label="Days" data-served>'
    assert bar not in html
    assert with_days(html, name, [name], all_reports=False).count(f'{bar}<b id="date"></b>') == 1
    # one bar: the date is between the days beside it, and nothing else names the day over the page
    served = with_days(html, name, ["report_2026-12-16.html", name, "report_2026-12-18.html"])
    order = [served.index(x) for x in ("All reports", "← Wed 16", '<b id="date">', "Fri 18 Dec →")]
    assert order == sorted(order) and META not in served


def test_view_has_no_ids():
    text = json.dumps(day_view(read_log(SAMPLE), DAY))
    assert "acc_demo" not in text and "ord_" not in text and "fill_" not in text
    assert "account_id" not in text and "order_id" not in text


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name)
def test_fixture_views_serialize(path):
    view = day_view(read_log(path), "x")
    json.dumps(view, allow_nan=False)  # strict JSON for the page
    assert view["trades"] and all(t["account"] == 1 for t in view["trades"])


def test_open_position_without_a_stop_counts_up_to_now():
    records = _records_until(_ms(14, 38))  # trade 2 open, no stop yet (stop comes at 14:38:50)
    last_recv = records[-1]["recv_ms"]
    view = day_view(records, DAY, pc_now_ms=last_recv + 10_000)
    [pos] = view["positions"]
    assert (pos["trade_no"], pos["side"], pos["size"], pos["has_stop"]) == (2, "long", 2.0, False)
    assert pos["risk_usd"] is None and pos["uncovered_size"] == 2.0
    assert pos["mark"] is not None and pos["unrealized_usd"] is not None
    # entry 14:37:30; last server time 14:37:58 (+ recv delay), then 10 s of PC time
    assert pos["no_stop_now_sec"] == pytest.approx(pos["no_stop_sec"])
    assert 35 <= pos["no_stop_sec"] <= 40
    open_row = view["trades"][-1]
    assert open_row["open"] and open_row["no_stop_sec"] == pos["no_stop_sec"]
    assert view["status"]["mode"] == "live" and view["status"]["recording"] is True


def test_open_position_with_a_stop():
    records = _records_until(_ms(14, 39, 10))  # stop placed at 14:38:50, before the add fills
    view = day_view(records, DAY, pc_now_ms=records[-1]["recv_ms"])
    [pos] = view["positions"]
    assert pos["has_stop"] and pos["stop_price"] is not None and pos["risk_usd"] > 0
    assert pos["no_stop_now_sec"] is None and pos["no_stop_sec"] == pytest.approx(80)


def test_recording_state_from_meta_and_arrival():
    records = [r for r in read_log(SAMPLE) if r["frame"].get("type") != "stop"]
    last = max(r["recv_ms"] for r in records if r["src"] == "account")
    assert day_view(records, DAY, pc_now_ms=last + 1000)["status"]["recording"] is True
    assert day_view(records, DAY, pc_now_ms=last + 60_000)["status"]["recording"] is False
    stopped = records + [{"recv_ms": last + 1, "src": "meta", "frame": {"type": "stop"}}]
    st = day_view(stopped, DAY, pc_now_ms=last + 1000)["status"]
    assert st["recording"] is False and st["stopped"] is True


def test_recording_after_midnight_rotation():
    # a recorder running through New York midnight opens the new day file with `rotate`, not `start`
    records = [r for r in read_log(SAMPLE) if r["frame"].get("type") not in ("start", "stop")]
    first = min(r["recv_ms"] for r in records)
    last = max(r["recv_ms"] for r in records if r["src"] == "account")
    st = day_view(records, DAY, pc_now_ms=last + 1000)["status"]
    assert st["stopped"] is True  # no `start` and no `rotate`: not known to run
    rotate = {"type": "rotate", "from_day": "2026-11-15", "to_day": DAY}
    rotated = [{"recv_ms": first - 1, "src": "meta", "frame": rotate}] + records
    st = day_view(rotated, DAY, pc_now_ms=last + 1000)["status"]
    assert st["stopped"] is False and st["recording"] is True
    stopped = rotated + [{"recv_ms": last + 1, "src": "meta", "frame": {"type": "stop"}}]
    assert day_view(stopped, DAY, pc_now_ms=last + 1000)["status"]["stopped"] is True


def test_empty_log():
    view = day_view([], DAY)
    assert view["accounts"] == [] and view["trades"] == [] and view["now_ms"] is None


# --------------------------------------------------------------------------- page and report


def test_page_embeds_the_view_safely():
    view = {"day": DAY, "evil": "</script><script>alert(1)</script> & more"}
    html = page(view)
    assert PLACEHOLDER not in html and "</script><script>alert" not in html
    assert _embedded(html) == view


def test_report_file(tmp_path):
    path = write_report(SAMPLE, tmp_path, DAY)
    assert path.name == f"report_{DAY}.html"
    html = path.read_text(encoding="utf-8")
    assert "acc_demo" not in html and "http://" not in html and "https://" not in html
    assert _embedded(html)["accounts"][0]["summary"]["closed"] == 4


# --------------------------------------------------------------------------- live


def test_log_tail_reads_only_complete_lines(tmp_path):
    path = tmp_path / "events.jsonl"
    tail = LogTail(path)
    assert tail.poll() == 0  # no file yet
    line = json.dumps({"recv_ms": 1, "src": "meta", "frame": {"type": "start"}})
    path.write_bytes((line + "\n" + line[:10]).encode())
    assert tail.poll() == 1
    with open(path, "ab") as fh:
        fh.write((line[10:] + "\n").encode())
    assert tail.poll() == 1 and len(tail.records) == 2
    assert tail.poll() == 0


@pytest.mark.parametrize("source", [SAMPLE, *FIXTURES], ids=lambda p: p.name)
def test_live_view_read_in_pieces_equals_the_whole_rebuild(tmp_path, source):
    """The live view keeps no records: it reads each new line once and draws every view from a
    copy of its rebuild. At every point it must equal a rebuild of the whole log so far."""
    import gzip

    data = gzip.decompress(source.read_bytes()) if source.suffix == ".gz" else source.read_bytes()
    first = json.loads(data.split(b"\n", 1)[0])
    day = date.fromisoformat(source.name.split("_")[1].split(".")[0])
    path = tmp_path / f"events_{day.isoformat()}.jsonl"
    now = first["recv_ms"] + 10 * 3600_000
    live = LiveView(tmp_path, day, clock=lambda: now)
    cuts = [len(data) * k // 7 + 3 for k in range(1, 7)] + [len(data)]  # mid-line cuts
    done = 0
    for cut in cuts:
        with open(path, "ab") as fh:
            fh.write(data[done:cut])
        done = cut
        got = live.current()
        got = {**got, "can_close": None}
        want = day_view(_complete(path), day.isoformat(), pc_now_ms=now)
        assert json.dumps(got, sort_keys=True) == json.dumps(
            {**want, "can_close": None}, sort_keys=True
        )
    assert live.reader is not None and live.reader.tail.records == []  # nothing kept


def _complete(path: Path) -> list[dict]:
    tail = LogTail(path)
    tail.poll()
    return tail.records


def test_live_view_follows_the_new_york_day(tmp_path):
    clock = [_ms(23, 0)]  # 18:00 New York, trading day 2026-11-16
    (tmp_path / f"events_{DAY}.jsonl").write_text(SAMPLE.read_text(encoding="utf-8"), "utf-8")
    live = LiveView(tmp_path, clock=lambda: clock[0])
    assert live.current()["day"] == DAY and len(live.current()["trades"]) == 4
    clock[0] = _ms(23, 0) + 6 * 3600_000  # past New York midnight
    view = live.current()
    assert view["day"] == "2026-11-17" and view["trades"] == []
    fixed = LiveView(tmp_path, date(2026, 11, 16), clock=lambda: clock[0])
    assert len(fixed.current()["trades"]) == 4


def test_server_serves_page_and_view(tmp_path):
    (tmp_path / f"events_{DAY}.jsonl").write_text(SAMPLE.read_text(encoding="utf-8"), "utf-8")
    server = make_server(LiveView(tmp_path, date(2026, 11, 16)), 0)
    assert server.server_address[0] == "127.0.0.1"  # never reachable from the network
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(base + "/") as r:
            assert r.status == 200 and _embedded(r.read().decode("utf-8")) is None
            assert r.headers["X-Frame-Options"] == "DENY"
            assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
        with urllib.request.urlopen(base + "/api/view") as r:
            view = json.loads(r.read())
        assert view["day"] == DAY and len(view["trades"]) == 4
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/events_2026-11-16.jsonl")  # no file serving
    finally:
        server.shutdown()
        server.server_close()


def test_server_refuses_another_host(tmp_path):
    """DNS rebinding: a page on another site whose name points at 127.0.0.1 reads nothing."""
    (tmp_path / f"events_{DAY}.jsonl").write_text(SAMPLE.read_text(encoding="utf-8"), "utf-8")
    server = make_server(LiveView(tmp_path, date(2026, 11, 16)), 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    try:
        for path in ("/", "/api/view"):
            request = urllib.request.Request(base + path, headers={"Host": f"evil.example:{port}"})
            with pytest.raises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request)
            assert caught.value.code == 403
        request = urllib.request.Request(base + "/api/view", headers={"Host": f"localhost:{port}"})
        with urllib.request.urlopen(request) as r:
            assert r.status == 200
    finally:
        server.shutdown()
        server.server_close()


def test_report_shares_the_theme_choice_and_the_header_colours():
    root = resources.files("blackbox")
    report = root.joinpath("web/dashboard.html").read_text("utf-8")
    switch = root.joinpath("web/theme.js").read_text("utf-8")
    assert 'const KEY = "bb-theme"' in switch
    assert 'store.get("bb-theme")' in report and 'store.set("bb-theme", theme)' in report
    theme = root.joinpath("web/theme.css").read_text("utf-8")
    assert "--casing: #ff5f15" in theme and "--brand: #ff5f15" in report


def test_every_page_is_dark_until_a_theme_is_chosen():
    """D172, with the reports written before: one with the shared choice, one with its own."""
    web = Path(str(resources.files("blackbox"))) / "web"
    pages = {p.name: p.read_text("utf-8") for p in [*web.glob("*.html"), *web.glob("site/*.html")]}
    report = pages.pop("dashboard.html")
    assert "<html" not in pages.pop("day.html")  # a part of a trader's own report (D198)
    assert "<html" not in pages.pop("ask.html")  # parts of two pages of the demo, not a page (D197)
    assert len(pages) >= 9
    for name, html in pages.items():
        assert '<html lang="en" class="wa-dark tb-theme">' in html, name
    assert 'isTheme(savedTheme) ? savedTheme : "dark";' in report
    light = 'mode === "report" ? "light" : "dark"'
    name = "report_2026-12-11.html"
    shared = f"let theme = isTheme(savedTheme) ? savedTheme : {light};"
    served = with_days(shared, name, [name])
    assert served == 'let theme = isTheme(savedTheme) ? savedTheme : "dark";'
    key = "`bb-theme-${mode}`"
    own = f"let theme = store.get({key}) || ({light}); store.set({key}, theme);"
    served = with_days(own, name, [name])
    assert served == 'let theme = store.get("bb-theme") || ("dark"); store.set("bb-theme", theme);'


def _late_stop(*stops):
    """A long from 100 at T0 with stops `(second, trigger)` placed after the entry."""
    moves = [
        stop_order(0, t * 1000, "s", "sell", 1.0, p, "created" if i == 0 else "updated")
        for i, (t, p) in enumerate(stops)
    ]
    records = [fill(1, 0, "e", "buy", 1.0, 100.0, "long", 1.0), *moves, tick(90_000, 101.0)]
    [pos] = day_view(records, trading_day(T0).isoformat(), pc_now_ms=T0 + 90_000)["positions"]
    return pos


def test_a_stop_set_after_the_entry_gives_the_r_of_the_bar_only():
    pos = _late_stop((41, 98.0), (60, 97.0))
    pr = pos["price_r"]
    assert (pr["unit"], pr["late_sec"], pr["stop"], pr["now"]) == (2.0, 41.0, -1.5, 0.5)
    assert pr["stop_moved"] and pos["initial_risk_usd"] is None  # the trade itself has no R
    assert _late_stop((41, 100.0))["price_r"] is None  # at the entry: no risk to measure from
    assert _late_stop((41, 100.5), (60, 98.0))["price_r"] is None
    assert _late_stop((0, 98.0))["price_r"]["late_sec"] is None


def test_open_position_in_price_r_matches_the_trade_excursions():
    records = _records_until(_ms(14, 36, 9))  # trade 1 open, a stop at entry, just before its exit
    view = day_view(records, DAY, pc_now_ms=records[-1]["recv_ms"])
    [pos] = view["positions"]
    pr = pos["price_r"]
    trades = {int(t["trade_no"]): t for t in csv.DictReader(SAMPLE_TRADES.open(encoding="utf-8"))}
    # one entry fill: the price range in R is the trade's MAE and MFE in R (D90)
    assert pr["low"] == pytest.approx(-float(trades[1]["mae_r"]))
    assert pr["high"] == pytest.approx(float(trades[1]["mfe_r"]))
    assert pr["stop"] == pytest.approx(-1.0) and pr["cuts"] == []
    assert pos["realized_usd"] < 0 and not pos["partly_closed"]  # the entry fee so far


def test_a_second_program_does_not_take_a_port_in_use(tmp_path):
    """On Windows both had it, and nobody knew which of the two answered (D170)."""
    from blackbox.app import App, Console, _bind
    from blackbox.appstore import AppStore

    first = make_server(LiveView(tmp_path, None), 0)
    port = first.server_address[1]
    try:
        with pytest.raises(OSError):
            make_server(LiveView(tmp_path, None), port)
        second = _bind(App(AppStore(tmp_path / "home"), Console()), port)
        assert second is not None and second.server_address[1] > port
        second.server_close()
    finally:
        first.server_close()
