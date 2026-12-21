"""The day reports of a folder: their names, and the strip over a served report that leads to the
days beside it (D103). A report is one finished file (D52), so a link written into it when it was
made would not know the later days: the server adds the strip each time it serves the page. A
report opened from the disk has none."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

REPORT_NAME = re.compile(r"report_\d{4}-\d{2}-\d{2}\.html")
META = '<div class="strip" id="meta"></div>'
STYLE = (
    "display:flex;flex-wrap:wrap;gap:6px 24px;font-size:14px;"
    # the left edge of the cards under it (.wrap of the report)
    "padding:10px max(clamp(14px,4vw,56px),calc((100% - 1440px) / 2 + clamp(14px,4vw,56px)));"
    "background:var(--panel);border-bottom:1px solid var(--line)"
)


def report_names(folder: Path) -> list[str]:
    """The reports of `folder`, the newest first."""
    try:
        names = [p.name for p in Path(folder).iterdir() if REPORT_NAME.fullmatch(p.name)]
    except OSError:
        return []
    return sorted(names, reverse=True)


def _day(name: str) -> str:
    day = name[len("report_") : -len(".html")]
    try:
        d = date.fromisoformat(day)
    except ValueError:  # a file somebody named after a day that does not exist
        return day
    return f"{d:%a} {d.day} {d:%b}"


def with_days(html: str, name: str, names: list[str]) -> str:
    """`html` of the report `name` with links to the report before it and the one after it."""

    def link(to: str, text: str) -> str:
        return f'<a href="{to}" style="color:var(--set)">{text}</a>'

    before = max((n for n in names if n < name), default=None)
    after = min((n for n in names if n > name), default=None)
    links = [
        link(before, f"← {_day(before)}") if before else "",
        link("../#reports", "All reports"),
        link(after, f"{_day(after)} →") if after else "",
    ]
    strip = f'<nav aria-label="Other days" style="{STYLE}">{"".join(links)}</nav>'
    at = html.find(META)
    if at < 0:
        return html
    at += len(META)
    return html[:at] + strip + html[at:]
