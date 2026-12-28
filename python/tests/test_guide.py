"""The Guide page (D141): one page for the PC program, the website with a key and the demo."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from importlib import resources
from pathlib import Path

import pytest

from blackbox.alerts import modes

ROOT = Path(__file__).parents[2]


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
    assert count == {"pc": [4, 4], "own": [3, 7], "demo": [6, 4]}
    pc, own, demo = places.values()
    # each place leads to its own pages, and to no page of another place
    assert pc.links["start"] == {
        *("#settings", "#rules", "#rules/mode", "#settings/sounds"),
        *("#settings/notifications", "#guide/day"),
    }
    assert own.links["start"] == {"/app", "#rules", "#rules/mode", "/app#sounds", "#guide/day"}
    assert demo.links["start"] == {
        *("dashboard/", "#reports", "#rules", "#session", "#session/ask"),
        *("/create", "/app", "#rules/mode", "#guide/day"),
    }
    assert pc.links["day"] == {"#session", "dashboard/", "#guide/signals", "#reports"}
    assert own.links["day"] == demo.links["day"] == {*pc.links["day"], "plan/"} - {"#session"}
    # a button that starts the recording is on the PC only, "Start session" on the website only
    assert "Start recording" in "".join(pc.steps["day"])
    assert "Start session" in "".join(own.steps["day"])
    assert "Start recording" not in "".join(own.steps["day"] + demo.steps["day"])


def test_the_guide_names_the_file_of_the_day_as_its_report_does():
    """D200: the website only; the words are those of the report, the demo and the start page."""
    guide, full = _guide(), " ".join((ROOT / "docs/guide.md").read_text("utf-8").split())
    card = guide.split('id="guideAsk"')[1].split("</section>")[0]
    assert '<section class="card for-own" id="guideAsk">' in guide  # the program has no such file
    site = resources.files("blackbox").joinpath("web/site")
    report, start, demo = (
        site.joinpath(f"{name}.html").read_text("utf-8") for name in ("day", "start", "ask")
    )
    for words in ("Take this day to your AI", "Download this day", "Copy prompt"):
        assert words in report and words in card and f"**{words}**" in full, words
    for words in ("What you upload goes to the AI's service.", "one chat for all your days"):
        assert words in report and words in card and words in full, words
    assert all("Your record. Your AI." in page for page in (card, start, demo))
    question = re.search(r"“(.+?)”", card)[1]
    assert f'"{question}"' in full


def test_the_guide_shows_only_states_that_the_page_knows():
    guide = _guide()
    script = _html().split("function drawGuide() {")[1].split("\n}\n")[0]
    states = script.split("const is = {")[1].split("};")[0]
    known = {item.split(":")[0].strip() for item in states.split(",")}
    used = {w.lstrip("!") for said in re.findall(r'data-if="([^"]+)"', guide) for w in said.split()}
    assert used and used <= known
    steps = set(re.findall(r'data-step="(\w+)"', guide))
    assert steps == set(re.findall(r"^    (\w+): \[", script, re.M))
    # the mode is named by the server, the page has no title of its own for it (D179)
    assert not re.findall(r'<b data-if="([^"]+)">', guide)


def test_the_guide_takes_the_words_of_the_modes_from_the_program():
    """One tile for each mode there is, so a third one needs no change here (D196)."""
    guide = _guide()
    for site, demo in ((True, False), (False, False), (False, True)):
        for card in modes.cards(modes.Moment(site, demo, traded=True, recorded=True)):
            for key in ("door", "text", "example", "then"):
                assert card[key] and card[key] not in guide, card[key]
    assert modes.SAME not in guide and 'id="guideWays"></div>' in guide
    # only the program has a next start: the website and its demo apply a rule at once
    says = {
        place: [c["then"] for c in modes.cards(modes.Moment(site, demo, True, True))]
        for place, site, demo in (("own", True, False), ("pc", False, False), ("demo", False, True))
    }
    assert says["own"] == says["demo"] and says["pc"][1] == says["own"][1]
    assert (says["own"][0], says["pc"][0]) == ("$400 from now on", "$400 from the next start")


def test_the_questions_of_every_place():
    guide = _guide().split('data-part="questions"')[1]
    asked = re.findall(r'<details name="guide"(?: class="([\w-]+)")?><summary>(.+?)<svg', guide)
    shown = {
        "own": [q for c, q in asked if c in ("", "not-demo", "for-own")],
        "pc": [q for c, q in asked if c in ("", "not-demo", "for-pc")],
        "demo": [q for c, q in asked if c in ("", "for-demo")],
    }
    assert {place: len(q) for place, q in shown.items()} == {"own": 7, "pc": 6, "demo": 6}
    for questions in shown.values():  # what a new trader asks comes first
        assert questions[:2] == ["I don't know my rules yet", "Which mode is for me?"]
    # two paragraphs of one answer stand in a box of their place: the space between them would
    # otherwise count a paragraph that is not shown there
    for answer in re.findall(r"</summary>(.*?)</details>", guide, re.S):
        bare = re.sub(r"<div class=.*?</div>", "", answer, flags=re.S)
        places = re.findall(r"<p([^>]*)>", bare)
        assert len(places) == len(set(places)), answer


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


def test_every_first_page_says_what_the_tool_is_for_in_the_same_words():
    pytest.importorskip("starlette")
    from blackbox.site.web import SAYS

    html = _html()
    places = {
        "the Guide": _guide(),
        "the greeting of the program": html.split('id="welcome"')[1].split("</section>")[0],
    }
    for name in ("README.md", "docs/guide.md", "docs/index.html"):
        places[name] = (ROOT / name).read_text("utf-8")
    for place, text in places.items():
        assert SAYS in " ".join(text.split()), place


def test_the_links_inside_the_full_guide_lead_to_a_heading():
    text = (ROOT / "docs/guide.md").read_text("utf-8")
    heads = re.findall(r"^#+ (.+)$", text, re.M)
    marks = [re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in heads]  # as on GitHub
    links = re.findall(r"\]\(#([^)]+)\)", text)
    assert links and set(links) <= set(marks) and len(marks) == len(set(marks))
