"""Stage 9b: the alert settings form (D45): writing alerts.toml and the settings lock preview."""

from __future__ import annotations

import json
import tomllib

import pytest
from fakes import earlier_trade

from blackbox.alerts.editor import (
    HEADER,
    dumps,
    form_schema,
    from_form,
    lock_preview,
    minimal,
    settings_data,
    with_zone,
    write,
)
from blackbox.alerts.engine import TEMPLATES
from blackbox.alerts.lock import lock_for_day
from blackbox.alerts.params import SettingsError
from blackbox.alerts.settings import load, parse

DAY = "2026-12-10"


def _round_trip(s):
    return parse(tomllib.loads(dumps(s, DAY)), "check")


def test_defaults_write_an_empty_file_and_read_back():
    s = parse({}, "defaults")
    text = dumps(s, DAY)
    assert text.startswith(HEADER)
    assert "[" not in text  # no tables: every value is a default
    assert settings_data(_round_trip(s)) == settings_data(s)


def test_every_own_rule_template_round_trips():
    rules = {}
    for cls in TEMPLATES.values():
        if not cls.builtin:
            rules[f"my_{cls.template}"] = {"template": cls.template}
    s = parse({"rules": rules})
    back = _round_trip(s)
    assert settings_data(back) == settings_data(s)
    data = minimal(s)
    for name, values in data["rules"].items():
        if name.startswith("my_"):
            cls = TEMPLATES[values["template"]]
            assert {p.name for p in cls.params} <= set(values)  # own settings spelled out


def test_changed_values_of_every_kind_round_trip():
    data = {
        "outcome": {"r_band": 0.25, "scratch_mode": "usd", "usd_band": 7.5},
        "rules": {
            "fast_reentry": {"window_sec": 120, "severity": "limit", "channels": ["console"]},
            "no_stop": {"enabled": False},
            "trade_window": {
                "template": "trading_hours",
                "start": "09:30",
                "end": "11:00",
                "timezone": "America/New_York",
            },
        },
        "telegram": {"summary": False, "second_recipient": True},
    }
    s = parse(data)
    text = dumps(s, DAY)
    assert "[rules.no_stop]\nenabled = false" in text
    assert 'channels = ["console"]' in text
    assert settings_data(_round_trip(s)) == settings_data(s)


def test_strings_and_odd_names_are_quoted():
    rules = {'odd name "x"': {"template": "daily_limit", "count": "trades", "max": 3}}
    s = parse({"rules": rules})
    text = dumps(s, DAY)
    assert '[rules."odd name \\"x\\""]' in text
    assert settings_data(_round_trip(s)) == settings_data(s)


def test_write_keeps_a_hand_edited_file_as_backup(tmp_path):
    path = tmp_path / "alerts.toml"
    hand = '# my notes\n[rules.max_trades]\ntemplate = "daily_limit"\nmax = 2\n'
    path.write_text(hand, encoding="utf-8")
    s = parse({"rules": {"max_trades": {"template": "daily_limit", "max": 3}}})
    assert write(s, path, DAY) == "alerts.toml.bak"
    assert (tmp_path / "alerts.toml.bak").read_text(encoding="utf-8") == hand
    assert load(path).rules == s.rules
    # the app's own file is not backed up again: the backup keeps the hand-edited one
    s2 = parse({"rules": {"max_trades": {"template": "daily_limit", "max": 4}}})
    assert write(s2, path, DAY) is None
    assert (tmp_path / "alerts.toml.bak").read_text(encoding="utf-8") == hand


def test_from_form_checks_names_and_values():
    with pytest.raises(SettingsError, match="rule name"):
        from_form({"rules": {"Bad Name": {"template": "daily_limit"}}})
    # a name already in the file stays allowed
    s = from_form({"rules": {"Bad-Name": {"template": "daily_limit"}}}, {"Bad-Name"})
    assert any(r.name == "Bad-Name" for r in s.rules)
    with pytest.raises(SettingsError, match="window_sec"):
        from_form({"rules": {"fast_reentry": {"window_sec": None}}})
    with pytest.raises(SettingsError):
        from_form(["not", "an", "object"])


def test_form_schema_carries_what_the_page_draws():
    schema = form_schema()
    rules = [r for section in schema["sections"] for r in section["rules"]]
    assert {r["template"] for r in rules} == set(TEMPLATES)
    mode = schema["bands"]["fields"][1]
    assert mode["choices"] == [["fees", "by fees", True], ["usd", "by USD", True]]
    json.dumps(schema)  # the page gets it as JSON


def _log_with_lock(tmp_path, locked):
    earlier_trade(tmp_path)
    _, record = lock_for_day(locked, tmp_path / "none.jsonl")
    log = tmp_path / "events.jsonl"
    lines = [
        json.dumps({"recv_ms": 1, "src": "ticks", "frame": {"type": "tick"}}),
        json.dumps({"recv_ms": 2, "src": "meta", "frame": {"type": "alert_settings", **record}}),
        '{"cut off',
    ]
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return log


def test_lock_preview_matches_the_lock_record_runs(tmp_path):
    missing = lock_preview(parse({}), tmp_path / "missing.jsonl")
    assert missing == {"first": True, "traded": False, "locked": True, "changes": []}
    locked = parse({"rules": {"max_trades": {"template": "daily_limit", "max": 3}}})
    log = _log_with_lock(tmp_path, locked)

    same = lock_preview(locked, log)
    assert same == {"first": False, "traded": True, "locked": True, "changes": []}

    new = parse(
        {
            "rules": {
                "max_trades": {"template": "daily_limit", "max": 2},  # tighter: now
                "no_stop": {"enabled": False},  # looser: next day
            }
        }
    )
    preview = lock_preview(new, log)
    by_rule = {c["rule"]: c for c in preview["changes"]}
    assert by_rule["max_trades"]["applied"] is True
    assert by_rule["no_stop"]["applied"] is False
    assert by_rule["no_stop"]["text"].endswith("from the next trading day")
    # the same answer `record` gets at its next start
    _, record = lock_for_day(new, log)
    assert [c["applied"] for c in record["changes"]] == [c["applied"] for c in preview["changes"]]


def test_own_rule_slots_are_valid_rules_with_plain_names():
    from blackbox.alerts.editor import RULE_NAME, SLOTS

    rules = {}
    for line in SLOTS:
        assert RULE_NAME.match(line.name) and not TEMPLATES[line.template].builtin
        rules[line.name] = {"template": line.template, "enabled": True, **line.fixed}
    s = parse({"rules": rules})
    assert {r.name for r in s.rules} >= set(rules)


def test_example_own_rules_are_page_slots():
    # alerts.example.toml uses the names the page shows (D46)
    from pathlib import Path

    from blackbox.alerts.editor import SLOTS

    example = Path(__file__).resolve().parents[2] / "alerts.example.toml"
    names = {r.name for r in load(example).rules if not TEMPLATES[r.template].builtin}
    assert names <= {line.name for line in SLOTS}


# ---- the website: "local" would be the server's clock (D137)

ON_THE_CLOCK = {
    "trading_hours": {"template": "trading_hours"},
    "warmup": {"enabled": True, "mode": "time"},
}


def _zones(s):
    return {r.name: r.settings["timezone"] for r in s.rules if "timezone" in r.settings}


def test_a_rule_that_goes_by_the_clock_gets_the_traders_zone():
    s = with_zone(parse({"rules": ON_THE_CLOCK}), "Europe/Berlin")
    zones = _zones(s)
    assert zones["trading_hours"] == zones["warmup"] == "Europe/Berlin"
    assert _zones(_round_trip(s)) == zones  # written to the file
    # a session counted from the first fill uses no clock: its zone stays as it was
    assert zones["session_deadline"] == zones["scheduled_break"] == "local"


def test_a_zone_the_trader_chose_stays():
    rules = {"trading_hours": {"template": "trading_hours", "timezone": "Europe/London"}}
    s = parse({"rules": rules})
    assert with_zone(s, "Europe/Berlin") is s


@pytest.mark.parametrize("zone", [None, "local", "Mars/Base", "", 5, ["UTC"], "x" * 5000])
def test_without_a_known_zone_such_a_rule_is_not_saved(zone):
    with pytest.raises(SettingsError, match="no time zone. Reload the page"):
        with_zone(parse({"rules": ON_THE_CLOCK}), zone)
    off = {name: {**values, "enabled": False} for name, values in ON_THE_CLOCK.items()}
    s = parse({"rules": off})
    assert with_zone(s, zone) is s  # nothing goes by the clock: other rules can be saved


def _in_force(tmp_path, data):
    earlier_trade(tmp_path)
    log = tmp_path / f"events_{DAY}.jsonl"
    _, record = lock_for_day(parse(data), log)
    frame = {"recv_ms": 1, "src": "meta", "frame": {"type": "alert_settings", **record}}
    log.write_text(json.dumps(frame) + "\n", encoding="utf-8")
    return log


def test_the_zone_does_not_hold_back_a_stricter_rule(tmp_path):
    log = _in_force(tmp_path, {})
    shorter = with_zone(parse({"rules": {"session_deadline": {"minutes": 90}}}), "Europe/Berlin")
    (change,) = lock_preview(shorter, log)["changes"]
    assert change["param"] == "minutes" and change["applied"]


def test_the_zone_of_hours_in_force_waits_like_any_change_of_a_time(tmp_path):
    hours = {"rules": {"trading_hours": {"template": "trading_hours"}}}
    log = _in_force(tmp_path, hours)
    (change,) = lock_preview(with_zone(parse(hours), "Europe/Berlin"), log)["changes"]
    assert change["param"] == "timezone" and not change["applied"]
