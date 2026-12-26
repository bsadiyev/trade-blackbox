"""The Settings page of the website and its sections (H5a, D135): page, script and mails agree."""

# ruff: noqa: F811 (the fixture `env` of test_site_keys, imported so that pytest finds it here)

from __future__ import annotations

import re
from importlib import resources

import pytest

pytest.importorskip("starlette")
pytest.importorskip("argon2")
pytest.importorskip("nacl")

from test_site_keys import env, trader  # noqa: E402, F401

PACKAGE = resources.files("blackbox")
SCRIPT = PACKAGE.joinpath("web/site/site.js").read_text("utf-8")
SECTIONS = re.findall(r'"(\w+)"', re.search(r"const SECTIONS = \[(.*?)\];", SCRIPT)[1])


def test_every_section_has_its_link_and_its_pane(env):
    page = trader(env, "a@example.com").get("/app").text
    menu = page.split('id="setNav"')[1].split("</nav>")[0]
    # the feedback has its link at the foot of every page, not in the menu
    listed = [name for name in SECTIONS if name != "feedback"]
    assert re.findall(r'href="#(\w+)"', menu) == listed
    assert re.search(r'href="(/app)?#feedback"', page)
    panes = re.findall(r'class="set-pane" id="pane(\w+)" hidden', page)
    assert [name.lower() for name in panes] == SECTIONS
    # a link inside the text of a section leads to a section too
    assert set(re.findall(r'href="#(\w+)"', page.split("<main")[1])) <= set(SECTIONS)


def test_the_script_finds_everything_it_asks_for(env):
    page = trader(env, "a@example.com").get("/app").text
    work = SCRIPT.split("    async app() {")[1].split("  const start = () =>")[0]
    asked = set(re.findall(r'\$\("(\w+)"\)', work))
    asked |= set(re.findall(r'(?:say|raw|val|fold)\("(\w+)"', work))
    assert len(asked) > 40
    assert sorted(i for i in asked if f'id="{i}"' not in page) == []


def test_a_form_waits_from_the_first_paint(env):
    """The button of a form waits for its fields, also while the script is still loading."""
    page = trader(env, "a@example.com").get("/app").text
    for button in ("keyGo", "emGo", "pwGo", "secondEnable", "secondDisable", "fbGo"):
        tag = re.search(rf'<wa-button id="{button}"[^>]*>', page)[0]
        assert " disabled" in tag, button
    # what is folded in stays so until its row is opened, and has a way back
    for form in ("emForm", "pwForm", "secondSetup", "secondOff"):
        part = page.split(f'id="{form}"')[1]
        assert part.startswith(" hidden>") and "data-cancel" in part.split("set-row")[0], form


def test_the_mails_lead_to_a_section_that_exists():
    links = []
    for name in ("accounts", "users", "watch"):
        text = PACKAGE.joinpath(f"site/{name}.py").read_text("utf-8")
        links += re.findall(r"site_url\}/app(#\w+)?", text)
    assert len(links) == 4 and {link[1:] for link in links} <= set(SECTIONS)
