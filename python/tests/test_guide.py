"""The Guide page (D141): one page for the PC program, the website with a key and the demo."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from importlib import resources

import pytest


class _Place(HTMLParser):
    """What one place of the app shows of the Guide: the words of its steps, where links go."""

    VOID = {"path", "rect", "circle", "br"}

    def __init__(self, guide: str, place: str) -> None:
        super().__init__()
        self.place, self.stack, self.part = place, [], ""
        self.links: dict[str, set[str]] = {}
        self.steps: dict[str, list[str]] = {}
        self.step = False
        self.feed(guide)
        assert not self.stack

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        off = any(c.startswith("for-") and c != f"for-{self.place}" for c in cls)
        off = off or f"not-{self.place}" in cls or (bool(self.stack) and self.stack[-1][1])
        if tag not in self.VOID:
            self.stack.append((tag, off))
        self.part = a.get("data-part", self.part)
        if off:
            return
        if tag == "li":
            self.steps.setdefault(self.part, []).append("")
        if tag == "a":
            self.links.setdefault(self.part, set()).add(a["href"])

    def handle_endtag(self, tag):
        if tag not in self.VOID:
            assert self.stack.pop()[0] == tag

    def handle_data(self, data):
        if self.stack and not self.stack[-1][1] and "li" in [t for t, _ in self.stack]:
            self.steps[self.part][-1] += data


def _html() -> str:
    return resources.files("blackbox").joinpath("web/app.html").read_text("utf-8")


def _guide() -> str:
    return _html().split('<wa-tab-panel name="guide">')[1].split("</wa-tab-panel>")[0]


def test_the_guide_has_its_own_steps_for_every_place():
    """The Guide in sections (D141): what is done once, the day, the signals, the questions."""
    guide = _guide()
    parts = re.findall(r'data-part="(\w+)"', guide)
    assert parts == ["start", "day", "signals", "questions"]
    menu = guide.split("<nav")[1].split("</nav>")[0]
    assert re.findall(r'href="#guide/(\w+)"', menu) == parts
    places = {name: _Place(guide, name) for name in ("pc", "own", "demo")}
    count = {name: [len(p.steps["start"]), len(p.steps["day"])] for name, p in places.items()}
    assert count == {"pc": [4, 4], "own": [3, 4], "demo": [5, 4]}
    pc, own, demo = places.values()
    # each place leads to its own pages, and to no page of another place
    assert pc.links["start"] == {
        *("#settings", "#rules", "#settings/sounds", "#settings/notifications", "#guide/day")
    }
    assert own.links["start"] == {"/app", "#rules", "/app#sounds", "#guide/day"}
    assert demo.links["start"] == {
        *("dashboard/", "#reports", "#rules", "#session", "/create", "/app", "#guide/day")
    }
    assert pc.links["day"] == {"#session", "dashboard/", "#guide/signals", "#reports"}
    assert own.links["day"] == demo.links["day"] == {*pc.links["day"], "plan/"} - {"#session"}
    # a button that starts the recording is on the PC only, "Start session" on the website only
    assert "Start recording" in "".join(pc.steps["day"])
    assert "Start session" in "".join(own.steps["day"])
    assert "Start recording" not in "".join(own.steps["day"] + demo.steps["day"])


def test_the_guide_shows_only_states_that_the_page_knows():
    guide = _guide()
    script = _html().split("function drawGuide() {")[1].split("\n}\n")[0]
    states = script.split("const is = {")[1].split("};")[0]
    known = {item.split(":")[0].strip() for item in states.split(",")}
    used = {w.lstrip("!") for said in re.findall(r'data-if="([^"]+)"', guide) for w in said.split()}
    assert used and used <= known
    steps = set(re.findall(r'data-step="(\w+)"', guide))
    assert steps == set(re.findall(r"^    (\w+): \[", script, re.M))
    # the lock: one title for each of its states, the closed and the open sign
    titles = re.findall(r'<b data-if="([^"]+)">', guide)
    assert titles == ["lock !traded", "lock traded", "open today", "open !today"]


def test_a_link_to_a_part_of_settings_finds_it():
    html, site = _html(), resources.files("blackbox").joinpath("web/site/site.js")
    cards = dict(re.findall(r'(\w+): "(\w+)"', html.split("const CARDS = {")[1].split("}")[0]))
    wanted = set(re.findall(r'href="#settings/(\w+)"', _guide()))
    assert wanted == set(cards) and all(f'id="{card}"' in html for card in cards.values())
    sections = site.read_text("utf-8").split("const SECTIONS = [")[1].split("]")[0]
    assert set(re.findall(r'href="/app#(\w+)"', _guide())) <= set(re.findall(r'"(\w+)"', sections))


def test_the_guide_is_the_last_page_of_the_bar_and_the_welcome_leads_to_it():
    pytest.importorskip("starlette")
    from blackbox.site.web import DEMO, screen

    assert 'href="#guide"' in _html().split('id="welcome"')[1].split("</section>")[0]
    demo, _ = screen("", DEMO)
    nav = demo.split('class="tb-sitenav"')[1].split("</nav>")[0]
    assert nav.rstrip("</a>").endswith('href="/demo/#guide">Guide')
