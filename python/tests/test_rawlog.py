import json
from datetime import date

from blackbox.days import trading_day_start_ms
from blackbox.logfiles import log_file
from blackbox.rawlog import RawLog, embed
from blackbox.rebuild import read_log


def lines_of(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def test_embed_keeps_original_number_text():
    text, parsed = embed('{"price": 1.10, "size":"0.001"}')
    assert text == '{"price": 1.10, "size":"0.001"}'
    assert parsed == {"price": 1.1, "size": "0.001"}


def test_embed_removes_line_breaks_only_outside_strings():
    text, parsed = embed('{\r\n  "a": "x\\ny"\n}\n')
    assert "\n" not in text and "\r" not in text
    assert json.loads(text) == parsed == {"a": "x\ny"}


def test_embed_non_json_and_nan_and_binary():
    assert embed("not json") == ('"not json"', None)
    assert embed('{"a": NaN}') == (json.dumps('{"a": NaN}'), None)
    text, parsed = embed(b"\xff\x00")
    assert parsed is None and json.loads(text) == {"binary_base64": "/wA="}
    assert embed(b'{"a":1}') == ('{"a":1}', {"a": 1})


def test_line_format_and_flush_while_open(tmp_path):
    t = trading_day_start_ms(date(2026, 11, 30)) + 1000
    log = RawLog(tmp_path, clock=lambda: t)
    log.write_frame("account", '{"type":"hello"}')
    # Readable before close: every line is flushed.
    raw = (tmp_path / "events_2026-11-30.jsonl").read_text(encoding="utf-8")
    assert raw == f'{{"recv_ms":{t},"src":"account","frame":{{"type":"hello"}}}}\n'
    log.meta("start", env="sandbox")
    log.close()
    assert lines_of(tmp_path / "events_2026-11-30.jsonl")[1]["frame"] == {
        "type": "start",
        "env": "sandbox",
    }


def test_unknown_source_rejected(tmp_path):
    log = RawLog(tmp_path)
    try:
        log.write_obj("other", {})
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")


def _rotation(tmp_path, old: date, new: date, utc_hour: int):
    boundary = trading_day_start_ms(new)
    assert (boundary // 1000 // 3600) % 24 == utc_hour
    log = RawLog(tmp_path)
    log.write_frame("market", '{"n":1}', recv_ms=boundary - 1)
    log.write_frame("market", '{"n":2}', recv_ms=boundary)
    log.close()
    old_lines, new_lines = (
        [r for r in read_log(log_file(tmp_path, day)) if r["frame"].get("type") != "price_file"]
        for day in (old, new)
    )
    rotate = {"type": "rotate", "from_day": old.isoformat(), "to_day": new.isoformat()}
    assert [ln["frame"] for ln in old_lines] == [{"n": 1}, rotate]
    midnight = {"type": "midnight", "prices": {}, "open": []}
    assert [ln["frame"] for ln in new_lines] == [rotate, midnight, {"n": 2}]
    assert new_lines[0]["src"] == "meta" and new_lines[0]["recv_ms"] == boundary


def test_rotation_at_new_york_midnight_winter(tmp_path):
    _rotation(tmp_path, date(2026, 11, 30), date(2026, 12, 1), utc_hour=5)


def test_rotation_at_new_york_midnight_summer(tmp_path):
    _rotation(tmp_path, date(2026, 6, 30), date(2026, 7, 1), utc_hour=4)


def test_rotation_on_dst_change_days(tmp_path):
    # Day after the autumn switch starts at 05:00 UTC, day after the spring switch at 04:00 UTC.
    _rotation(tmp_path / "fall", date(2026, 11, 1), date(2026, 11, 2), utc_hour=5)
    _rotation(tmp_path / "spring", date(2026, 3, 8), date(2026, 3, 9), utc_hour=4)


def test_restart_same_day_appends(tmp_path):
    t = trading_day_start_ms(date(2026, 11, 30)) + 5
    for n in (1, 2):
        log = RawLog(tmp_path, clock=lambda: t)
        log.write_obj("meta", {"type": "start", "n": n})
        log.close()
    lines = lines_of(tmp_path / "events_2026-11-30.jsonl")
    assert [ln["frame"]["n"] for ln in lines] == [1, 2]
