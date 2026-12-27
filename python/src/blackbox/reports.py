"""The day reports of a folder: their names, and the links of a served report to the days beside it
(D103). A report is one finished file (D52), so a link written into it when it was made would not
know the later days: the server adds the links each time it serves the page, in the bar at its top
(D122). A report opened from the disk has none."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

REPORT_NAME = re.compile(r"report_\d{4}-\d{2}-\d{2}\.html")
DAYS = '<nav class="days" aria-label="Days">'
DATE = '<b id="date"></b>'
# a report written before D122: the links are a strip under the line with the day and the account
META = '<div class="strip" id="meta"></div>'
STYLE = (
    "display:flex;flex-wrap:wrap;gap:6px 24px;font-size:14px;"
    # the left edge of the cards under it (.wrap of the report)
    "padding:10px max(clamp(14px,4vw,56px),calc((100% - 1440px) / 2 + clamp(14px,4vw,56px)));"
    "background:var(--panel);border-bottom:1px solid var(--line)"
)
# a report written before D163 has its header at the edge of the window: served, it stands where the
# header of the other pages does. On a phone nothing changes
CASING = (
    "<style>@media (min-width:761px){"
    ":root{--space-casing:max(56px,calc((100% - 1440px) / 2 + 56px))}"
    ".casing{padding-inline:var(--space-casing)}}</style></head>"
)


# a report written before D172 is light until the trader chooses a theme, and one of the first
# versions has a choice of its own: served, it goes with the other pages
OLD_THEME = (
    ('mode === "report" ? "light" : "dark"', '"dark"'),
    ("`bb-theme-${mode}`", '"bb-theme"'),
)

REPORTS_SHOWN = 14  # in the state of the page, asked every 2 s; the page asks for the others once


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


def with_days(html: str, name: str, names: list[str], *, all_reports: bool = True) -> str:
    """`html` of the report `name` with links to the report before it and the one after it.
    `data-served` tells the page that the app's or the website's `../api/state` can say whether the
    recorder runs. `all_reports=False`: the website's tabs over the page lead to the list."""
    if "--space-casing" not in html:
        html = html.replace("</head>", CASING, 1)
    for was, now in OLD_THEME:
        html = html.replace(was, now)
    new = f"{DAYS}{DATE}" in html

    def link(to: str, text: str, kind: str = "") -> str:
        look = f' class="{kind}"' if new and kind else "" if new else ' style="color:var(--set)"'
        return f'<a href="{to}"{look}>{text}</a>'

    before = max((n for n in names if n < name), default=None)
    after = min((n for n in names if n > name), default=None)
    every = link("../#reports", "All reports", "all") if all_reports else ""
    back = link(before, f"← {_day(before)}") if before else ""
    on = link(after, f"{_day(after)} →") if after else ""
    if new:
        served = f"{DAYS[:-1]} data-served>{every}{back}{DATE}{on}"
        return html.replace(f"{DAYS}{DATE}", served, 1)
    strip = f'<nav aria-label="Other days" style="{STYLE}">{back}{every}{on}</nav>'
    at = html.find(META)
    if at < 0 or not (back or every or on):
        return html
    at += len(META)
    return html[:at] + strip + html[at:]
