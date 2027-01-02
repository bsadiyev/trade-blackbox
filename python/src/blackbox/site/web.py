"""The website's HTTP side (stage H3 part A): pages and the JSON API of accounts (D66).

Guards, as in the local app (D43) and more:
- every POST needs a JSON body, the header `X-Blackbox: 1` and, when the browser sends one,
  an `Origin` of this site; a form on another site cannot send that;
- the session is a `__Host-` cookie, HttpOnly, Secure, SameSite=Lax; the server keeps only its hash;
- a strict CSP: scripts only from this site, no inline script, no outside request, no framing;
- links from mail carry their token after `#`, so it reaches no server log and no referrer.
Every text from the server is set with textContent on the pages, never as HTML.

The demo (parts B and C, D67, D68) is the app of the PC under `/demo/`, by the same paths as under
`/` on the PC: the tabs, `dashboard/` (the session screen), `plan/`, `checkout/` and `reports/`.
The one inline script of each page is allowed by its SHA-256 in the CSP, nothing else inline runs.
A demo is found by a cookie of its own, `__Host-tbdemo`, that ends with the browser; it needs no
account, and a signed-in trader's demo keeps the rules in the account's folder.

The same pages under `/my/` (stage H4 part C1, D75) work on the signed-in trader's own recording:
the trader is the one of the web session, never one named in the request.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from functools import cache
from html import escape
from importlib import resources
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from .. import __released__, __version__, assets, day_file
from ..alerts import modes
from ..dashboard import ASSETS, session_page
from ..presses import KINDS
from .accounts import AccountError, Accounts, Session, is_day
from .connect import KeyService
from .demo import Demo, DemoError, Demos
from .keys import NOTICE_VERSION
from .limits import Limited, visitor
from .passwords import Busy

COOKIE = "__Host-tb"
DEMO_COOKIE = "__Host-tbdemo"
MAX_BODY = 16_384
PAGES = ("start", "create", "signin", "reset", "confirm", "app", "privacy")
SECURITY = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
}


def csp(script: str = "", film: bool = False) -> str:
    """`script`: a source added to `script-src`, the hash of the demo page's inline script.
    `film`: the page plays a film of this site, which only the start page does."""
    return (
        "default-src 'none'; "
        f"script-src 'self'{' ' + script if script else ''}; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
        f"{"media-src 'self'; " if film else ''}"
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )


SITE_ASSETS = {
    "site.css": "text/css; charset=utf-8",
    "site.js": "text/javascript; charset=utf-8",
    "casing.js": "text/javascript; charset=utf-8",
    "nav.js": "text/javascript; charset=utf-8",
    "ask.js": "text/javascript; charset=utf-8",
    "day.js": "text/javascript; charset=utf-8",
    "trading-days.zip": "application/zip",  # ten invented days (examples/make_trading_days.py)
    "film.webp": "image/webp",  # the start page (D192): the still of the film, and one invented day
    "day-plan.webp": "image/webp",
    "day-pause.webp": "image/webp",
    "day-signal.webp": "image/webp",
    "day-report.webp": "image/webp",
    "social-preview.png": "image/png",  # for links to the site (D181), a copy too
}
FILM = "film.mp4"  # the start page plays it when the file is there, else its still stands alone
MARK = re.compile(r"[0-9a-f]{12}")


def site_file(name: str) -> Path:
    return Path(str(resources.files("blackbox").joinpath(f"web/site/{name}")))


if site_file(FILM).is_file():
    SITE_ASSETS[FILM] = "video/mp4"


def site_asset(route: str) -> tuple[str, bytes] | None:
    """The site's own styles, scripts, pictures; the request path is only a key into SITE_ASSETS."""
    name = route[len(assets.PREFIX) :] if route.startswith(assets.PREFIX) else ""
    if name not in SITE_ASSETS:
        return None
    return SITE_ASSETS[name], site_file(name).read_bytes()


@cache
def asset_mark() -> str:
    """A mark of the content of every file the pages load. It is a folder in their addresses, so a
    page never meets a script of another version that the browser still keeps (D154)."""
    digest = hashlib.sha256()
    for name in sorted([*SITE_ASSETS, *assets.table()]):
        route = assets.PREFIX + name
        digest.update(name.encode() + b"\0" + (site_asset(route) or assets.asset(route))[1])
    return digest.hexdigest()[:12]


def asset_base() -> str:
    """Where the pages of the website load their files from. A folder and not a `?v=`: the scripts
    find each other by the end of their own address."""
    return f"{assets.PREFIX}{asset_mark()}/"


SAYS = (
    "You decide while calm. "
    "It reminds you under pressure and shows afterwards what really happened."
)
_WHAT = f"{SAYS} For traders on MyFundedPerps, with a read-only key."
_DEMO = f"{SAYS} The demo is a recorded sandbox day on the real screens, no account or key needed."
# What a chat, X or a search shows for a link to a public page (D181): its title and a sentence.
# The same for every visitor. Any other page, a trader's own ones first of all, gets no tags.
CARDS = {
    "/": ("A flight recorder for your trading day", _WHAT),
    "/demo/": ("Demo: a flight recorder for your trading day", _DEMO),
    "/demo/dashboard/": ("Demo: a flight recorder for your trading day", _DEMO),
    "/signin": ("Sign in", _WHAT),
    "/create": ("Create account", _WHAT),
    "/privacy": (
        "Privacy and beta terms",
        "What Trade Blackbox keeps, who can see it, and how to have it deleted.",
    ),
}
CARD_ALT = (
    "Trade Blackbox, a flight recorder for your trading day. The session screen after two losses "
    "in a row: a countdown and the words: Pause. Step away from the desk."
)


def with_card(html: str, origin: str, path: str) -> str:
    """`html` with the tags for a link to it. The addresses are full ones: who reads the tags is not
    on this site. The picture's address changes with its content, as that of every file here."""
    if path not in CARDS:
        return html
    title, text = CARDS[path]
    tags = [
        ("name", "description", text),
        ("property", "og:type", "website"),
        ("property", "og:site_name", "Trade Blackbox"),
        ("property", "og:title", title),
        ("property", "og:description", text),
        ("property", "og:url", f"{origin}{path}"),
        ("property", "og:image", f"{origin}{asset_base()}social-preview.png"),
        ("property", "og:image:width", "1280"),
        ("property", "og:image:height", "640"),
        ("property", "og:image:alt", CARD_ALT),
        ("name", "twitter:card", "summary_large_image"),
    ]
    lines = "".join(f'\n<meta {kind}="{key}" content="{escape(v)}">' for kind, key, v in tags)
    return html.replace("</title>", f"</title>{lines}", 1)


VISITOR = modes.Moment(site=True, demo=False, traded=False, recorded=False)


def start_page(html: str) -> str:
    """The start page: the two doors in the words of a new trader's first step (D187), the day of
    the release, and the film, whose markup leaves the page while there is no file."""
    for card in modes.cards(VISITOR):
        words = {**card, "term": card["term"][:1].lower() + card["term"][1:]}  # after "Steady · "
        for key in ("door", "name", "term", "says", "example", "then"):
            html = html.replace(f"__{card['id'].upper()}_{key.upper()}__", escape(words[key]))
    html = html.replace("__MODES_SAME__", escape(modes.SAME))
    html = html.replace("__BLACKBOX_RELEASED__", __released__)
    kept = r"\1" if FILM in SITE_ASSETS else ""
    return re.sub(r"<!--film-->(.*?)<!--/film-->", kept, html, flags=re.S)


def page_text(name: str) -> str:
    return resources.files("blackbox").joinpath(f"web/site/{name}.html").read_text("utf-8")


def one_script(html: str) -> str:
    """The CSP source that lets the one inline script of a page run, by its SHA-256. A data block
    (`<script type="application/json">`) is not run, so it needs none."""
    inline = re.findall(r"<script>(.*?)</script>", html, flags=re.S)
    if len(inline) != 1:
        raise RuntimeError("a page of the demo must have exactly one inline script")
    sha = base64.b64encode(hashlib.sha256(inline[0].encode("utf-8")).digest()).decode("ascii")
    return f"'sha256-{sha}'"


# the pages of the app under /demo/, by the same paths as under / on the PC: the links between them
# are relative, so they work in both places
SCREENS = {"": "app.html", "plan": "plan.html", "checkout": "checkout.html"}


DEMO, OWN = "/demo/", "/my/"

# The website's navigation over the pages of the app: the pages are the PC's, which has no such bar
# (its session screen opens in a tab of its own), so the website adds it under the casing when it
# serves them. Links only: `nav.js` right after them marks a tab of the app page and brings the link
# into sight on a phone, before the first frame. `current` marks the page shown.
NAV = (
    ("dashboard", "Session screen", "dashboard/"),
    ("", "Overview", ""),
    ("plan", "Plan", "plan/"),
    ("rules", "Rules", "#rules"),
    ("reports", "Reports", "#reports"),
    ("settings", "Settings", "#settings"),
    ("guide", "Guide", "#guide"),
)
NAV_STYLE = (
    "<style>"
    ".tb-sitenav{display:flex;align-items:center;gap:4px 18px;"
    "padding:8px var(--space-casing,var(--space-page,16px));overflow-x:auto;"
    "white-space:nowrap;border-bottom:1px solid var(--line,rgba(127,127,127,.3));"
    "font:600 14px/1.4 var(--font-sans,var(--sans,system-ui,sans-serif));scrollbar-width:none}"
    ".tb-sitenav a{color:var(--text-2,var(--dim,inherit));text-decoration:none;padding:2px 0;"
    "border-bottom:2px solid transparent}"
    "@media (hover:hover){.tb-sitenav a:hover{color:var(--text,inherit)}}"
    ".tb-sitenav a[aria-current]{color:var(--text,inherit);border-bottom-color:currentColor}"
    ".tb-sitenav .grow{flex:1}"
    # a click leaves no ring; the keyboard still shows where it is
    ".tb-sitenav a:focus{outline:none}"
    ".tb-sitenav a:focus-visible{outline:2px solid var(--value,currentColor);outline-offset:2px}"
    "@media (max-width:640px){.tb-sitenav{padding:8px 16px}}"
    # for a finger the links are 44 px high, and look as they do for a mouse
    "@media (max-width:1023px){.tb-sitenav{padding-block:9px}.tb-sitenav a{position:relative}"
    '.tb-sitenav a::after{content:"";position:absolute;inset:-9px}}'
    # it goes on past the edge; the line under it does not fade
    ".tb-sitenav.more{-webkit-mask:linear-gradient(#000,#000) bottom/100% 1px no-repeat,"
    "linear-gradient(to right,#000 calc(100% - 44px),transparent);"
    "mask:linear-gradient(#000,#000) bottom/100% 1px no-repeat,"
    "linear-gradient(to right,#000 calc(100% - 44px),transparent)}"
    # the app page's own tabs repeat these links on the website: the bar alone switches them
    "#tabs::part(nav){display:none}"
    "#tabs wa-tab-panel::part(base){padding-top:0}"
    "</style>"
)


def site_nav(base: str, current: str, *, hidden: bool = False) -> str:
    """The navigation bar of the website over the pages under `base` (DEMO or OWN)."""
    links = []
    for name, text, href in NAV:
        mark = ' aria-current="page"' if name == current else ""
        # the trader's settings are the account page (D88); the demo keeps its own tab
        url = "/app" if base == OWN and name == "settings" else f"{base}{href}"
        links.append(f'<a href="{url}"{mark}>{text}</a>')
    attrs = ' id="siteNav" hidden' if hidden else ""
    bar = f'<nav class="tb-sitenav" aria-label="Pages"{attrs}>{"".join(links)}</nav>'
    return f'{NAV_STYLE}{bar}<script src="{asset_base()}nav.js"></script>'


# a page opened from a tab marks that tab (the check-out is opened from the reports)
PARENT = {"checkout": "reports"}


def with_nav(html: str, base: str, current: str) -> str:
    """`html` with the website's navigation under its casing and the stripes below it (D86), or at
    the top of its body when it has neither. A page with none of them is served as it is."""
    found = (
        re.search(r'<div class="(?:tb-)?stripes[^"]*"[^>]*></div>', html)
        or re.search(r"</header>", html)
        or re.search(r"<body[^>]*>", html)
    )
    if found is None:
        return html
    return html[: found.end()] + site_nav(base, current) + html[found.end() :]


# "Send feedback" at the bottom of a report written before it had the line of `with_foot` (D208).
# The website adds it when it serves the page, like the bar above: the PC and the demo have no
# account (D136). A new tab: the session screen has to
# stay open to be heard (D134), and the check-out may hold answers that are not saved.
FEEDBACK_STYLE = (
    "<style>"
    ".tb-fb{flex-basis:100%;margin:0;font-size:14px;line-height:1.5;"
    "color:var(--text-2,var(--dim,inherit))}"
    ".tb-fb a{color:var(--text,inherit);font-weight:600;text-underline-offset:3px;"
    "white-space:nowrap}"
    ".tb-fb a:focus-visible{outline:2px solid var(--value,currentColor);outline-offset:2px}"
    "@media print{.tb-fb{display:none}}"
    "</style>"
)


def with_feedback(html: str, page: str, day: str = "") -> str:
    """`html` with the link "Send feedback" at its bottom. `page`: one of FEEDBACK_PAGES; `day`: the
    day it shows."""
    href = f"/app#feedback/{page}" + (f"/{day}" if is_day(day) else "")
    line = (
        f'{FEEDBACK_STYLE}<p class="tb-fb">Something unclear or wrong on this page? '
        f'<a href="{href}" target="_blank" rel="noopener">Send feedback</a></p>'
    )
    return html.replace("<footer>", f"<footer>{line}", 1)


# the first part of a report under the sentence of the day, in every version of the page
FACTS = re.compile(r'^ *<(?:div|section) class="[^"]*" id="accounts"', re.M)


def with_day_file(html: str, name: str, rules: list[dict] | None) -> str:
    """`html` of a trader's own report with "Take this day to your AI" (D198). Added when the report
    is served, so the reports written before have it too. A day without a trade has none."""
    files = day_file.parts(day_file.report_views(html), bool(rules))
    if not files or not FACTS.search(html):
        return html
    said = json.dumps(files, separators=(",", ":")).replace("<", "\\u003c")
    part = page_text("day").replace("__DAY_PROMPT__", escape(day_file.site_text("day-prompt.txt")))
    part = part.replace("__DAY_FROM__", f"{name}/day.zip").replace("__DAY_FILES__", said)
    script = f'<script src="{asset_base()}day.js" defer></script>\n</body>'
    return FACTS.sub(lambda m: part + m[0], html, count=1).replace("</body>", script, 1)


FOOT = '<span id="envText"></span></footer>'


def with_foot(html: str, env: str | None, about: str = "", *, account: bool = False) -> str:
    """`html` with the rest of the line at its foot (D163): the environment, the version and the two
    links. `about`: what the message is about, "/checkout/<day>". The session screen gives no day:
    it stays open past midnight, so the form takes the day of the click. A new tab, as above, but on
    the account page, where the form is a section of the page itself."""
    said = (f"{env.capitalize()} · " if env else "") + f"v{__version__}"
    tab = "" if account else ' target="_blank" rel="noopener"'
    form = "#feedback" if account else f"/app#feedback{about}"
    return html.replace(
        FOOT,
        f'<span id="envText">{said}</span> · <a href="/privacy"{tab}>Privacy and beta terms</a>'
        f' · <a href="{form}"{tab}>Send feedback</a></footer>',
        1,
    )


def with_ask(html: str, name: str) -> str:
    """`html` of a page of the demo with "What is the record for?" (D197): the sample days, the
    prompt and the author's reason on the Overview, a line to it on the session screen."""
    _, *found = re.split(r"<!--part:(\w+)-->\n", page_text("ask"))
    parts = dict(zip(found[::2], found[1::2], strict=True))
    if name == "":
        size = round(site_file("trading-days.zip").stat().st_size / 1024)
        prompt = site_file("ask-prompt.txt").read_text("utf-8")
        main = parts["main"].replace("__ASK_KB__", str(size))
        main = main.replace("__ASK_ZIP__", f"{asset_base()}trading-days.zip")
        main = main.replace("__ASK_PROMPT__", escape(prompt))
        places = {"<!--ask:main-->": main, "<!--ask:why-->": parts["why"]}
        places["</body>"] = f'<script src="{asset_base()}ask.js" defer></script>\n</body>'
    elif name == "dashboard":
        places = {'  <div class="top">\n': parts["strip"] + '  <div class="top">\n'}
    else:
        return html
    for place, text in {"</head>": parts["style"] + "</head>", **places}.items():
        if html.count(place) != 1:
            raise RuntimeError(f"the page {name!r} of the demo must have one {place!r}")
        html = html.replace(place, text)
    return html


@cache
def screen(name: str, base: str = DEMO) -> tuple[str, str]:
    """A page of the app under `base` and the CSP source that lets its inline script run."""
    if name == "dashboard":
        html = session_page(None, asset_base())
    else:
        page = resources.files("blackbox").joinpath(f"web/{SCREENS[name]}").read_text("utf-8")
        html = page.replace(ASSETS, asset_base())
        # "the app page" is what the PC calls it; here the bar names it
        html = html.replace("Back to the app page", "Back to Overview")
        html = html.replace("from the app page", "from Overview")
    html = with_nav(html, base, PARENT.get(name, name))
    if base == DEMO:
        html = with_ask(html, name)
    return html, one_script(html)


THEME_BUTTON = '<button type="button" class="tb-theme-btn"></button></span></header>'


def casing_script() -> str:
    return f'<script src="{asset_base()}casing.js" defer></script>'


@cache
def icon_link() -> str:
    """The icon line of the site's pages (D212), for a page that is written here."""
    return re.search(r'<link rel="icon"[^>]*>', page_text("signin"))[0]


# in place of a report that is not made now
SAID = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trade Blackbox</title>
{icon}
<p>{message}</p>
<p><a href="/demo/#reports">Back to the demo</a></p>
"""


def account_menu(email: str, env: str | None) -> str:
    """The account button of the website's casing and its menu (D88): the address, the key's
    environment and the version, Settings, the theme, "Sign out". `casing.js` opens it."""
    initial = escape((email[:1] or "?").upper())
    kind = f"{env.capitalize()} key · " if env else ""
    return (
        '<span class="tb-acct">'
        f'<button type="button" class="tb-acct-btn" id="acctBtn" aria-haspopup="true" '
        'aria-expanded="false" aria-controls="acctMenu" '
        f'aria-label="Account menu">{initial}</button>'
        '<span class="tb-acct-menu" id="acctMenu" hidden>'
        f'<span class="tb-acct-who"><span id="who">{escape(email)}</span>'
        f'<span id="acctEnv" data-version="{__version__}">'
        f"{escape(kind)}v{__version__}</span></span>"
        '<a href="/app">Settings</a>'
        '<button type="button" class="tb-theme-btn" data-long></button>'
        '<button type="button" id="signout">Sign out</button>'
        "</span></span>"
    )


def own_casing(html: str, env: str | None, email: str) -> str:
    """A page under /my/ with the account menu in place of the theme button (D88)."""
    return html.replace(
        THEME_BUTTON, account_menu(email, env) + "</span></header>" + casing_script(), 1
    )


class Site:
    """The handlers. Those that do not read a body are plain functions: Starlette runs them in its
    thread pool, so neither the database nor a report holds up the other visitors."""

    def __init__(
        self,
        accounts: Accounts,
        site_url: str,
        demos: Demos | None = None,
        keys: KeyService | None = None,
    ) -> None:
        self.accounts = accounts
        self.origin = site_url.rstrip("/")
        self.demos = demos
        self.keys = keys or KeyService(accounts, (), None, None)

    # ---- helpers

    def _ip(self, request: Request) -> str:
        return visitor(request.client.host) if request.client else "unknown"

    def _session(self, request: Request) -> Session | None:
        return self.accounts.session(request.cookies.get(COOKIE))

    def _secure(self, response: Response) -> Response:
        for name, value in SECURITY.items():
            response.headers.setdefault(name, value)
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    def _json(self, data: Any, status: int = 200) -> Response:
        return self._secure(JSONResponse(data, status_code=status))

    def _error(self, exc: AccountError) -> Response:
        response = self._json({"error": exc.message}, exc.status)
        if exc.retry_after:
            response.headers["Retry-After"] = str(int(exc.retry_after))
        return response

    def _set_cookie(self, response: Response, token: str, keep: bool) -> None:
        response.set_cookie(
            COOKIE,
            token,
            max_age=30 * 86400 if keep else None,
            path="/",
            secure=True,
            httponly=True,
            samesite="lax",
        )

    def _clear_cookie(self, response: Response) -> None:
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")

    async def _body(self, request: Request) -> dict[str, Any]:
        """The checks every POST must pass; AccountError otherwise."""
        if request.headers.get("x-blackbox") != "1":
            raise AccountError("Forbidden.", 403)
        origin = request.headers.get("origin")
        if origin is not None and origin.rstrip("/") != self.origin:
            raise AccountError("Forbidden.", 403)
        if request.headers.get("sec-fetch-site") not in (None, "same-origin"):
            raise AccountError("Forbidden.", 403)
        if not request.headers.get("content-type", "").startswith("application/json"):
            raise AccountError("Send JSON.", 415)
        # the size is checked before the body is read: by its header, then while it streams
        length = request.headers.get("content-length")
        if length is not None and (not length.isdigit() or int(length) > MAX_BODY):
            raise AccountError("Too large.", 413)
        chunks: list[bytes] = []
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_BODY:
                raise AccountError("Too large.", 413)
            chunks.append(chunk)
        raw = b"".join(chunks)
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            raise AccountError("Send JSON.", 400) from None
        if not isinstance(data, dict):
            raise AccountError("Send JSON.", 400)
        return data

    @staticmethod
    def _str(data: dict, name: str) -> str:
        value = data.get(name, "")
        return value if isinstance(value, str) else ""

    # ---- pages

    def _home(self, session: Session) -> str:
        """Where a signed-in trader starts (D88): the overview with a key, else the account page."""
        own = self.keys.own(session)
        return "/my/" if own is not None and own.has_key() else "/app"

    def page(self, request: Request) -> Response:
        name = request.path_params.get("name") or "start"
        if name not in PAGES:
            return self._secure(Response("Not found", 404, media_type="text/plain"))
        session = self._session(request)
        if name == "app" and session is None:
            return self._secure(RedirectResponse("/signin", 303))
        if name in ("start", "create", "signin") and session is not None:
            return self._secure(RedirectResponse(self._home(session), 303))
        html = page_text(name)
        if name == "start":
            html = start_page(html)
        html = html.replace(ASSETS, asset_base())
        html = with_card(html, self.origin, "/" if name == "start" else f"/{name}")
        html = html.replace("__NOTICE_VERSION__", str(NOTICE_VERSION))
        html = html.replace("__BLACKBOX_VERSION__", __version__)
        env = None
        if session is not None:
            own = self.keys.own(session)
            env = own.key_env() if own is not None else None
            menu = account_menu(session.email, env) + casing_script()
            html = html.replace("<!--ACCOUNT_MENU-->", menu)
        # on the account page: the bar to the trader's own pages and REC, shown with a key, when the
        # account page is the trader's Settings tab; here and not by the script, so that the bar
        # does not push the page down (D151). The script follows a key connected or taken away
        html = html.replace("<!--SITE_NAV-->", site_nav(OWN, "settings", hidden=env is None))
        html = with_foot(html, env, account=True)
        if env is not None:
            html = html.replace('id="rec" hidden>', 'id="rec">', 1)
        response = Response(html, media_type="text/html; charset=utf-8")
        response.headers["Content-Security-Policy"] = csp(film=name == "start")
        return self._secure(response)

    async def asset(self, request: Request) -> Response:
        # under the current mark the content never changes. A page of another version, still open,
        # gets the files of this one and must not keep them under its own mark. Without a mark:
        # the icons, whose address Web Awesome holds itself
        mark, _, name = request.url.path[len(assets.PREFIX) :].partition("/")
        marked = MARK.fullmatch(mark) is not None
        route = assets.PREFIX + name if marked else request.url.path
        keep = "public, max-age=31536000, immutable" if mark == asset_mark() else "no-store"
        response: Response
        if route == assets.PREFIX + FILM and FILM in SITE_ASSETS:
            # in parts: a browser asks for the ranges it needs, and Safari plays nothing without
            response = FileResponse(site_file(FILM), media_type=SITE_ASSETS[FILM])
        else:
            found = site_asset(route) or assets.asset(route)
            if found is None:
                return self._secure(Response("Not found", 404, media_type="text/plain"))
            ctype, data = found
            response = Response(data, media_type=ctype)
        response.headers["Cache-Control"] = keep if marked else "public, max-age=3600"
        for name, value in SECURITY.items():
            response.headers[name] = value
        return response

    # ---- the demo (parts B and C): the app of the PC under /demo/, on a recorded day

    def _uid(self, request: Request) -> int | None:
        session = self._session(request)
        return session.user_id if session is not None else None

    def _demo_error(self, exc: DemoError) -> Response:
        body = {"ok": False, "error": exc.message, "message": exc.message}
        if exc.recording is not None:
            body["recording"] = exc.recording
        response = self._json(body, exc.status)
        if exc.retry_after:
            response.headers["Retry-After"] = str(int(exc.retry_after))
        return response

    def _off(self) -> Response:
        return self._secure(Response("Not found", 404, media_type="text/plain"))

    def _demo(self, request: Request) -> tuple[Demo, str | None]:
        """The demo of this browser, started when there is none: a new cookie token, or None."""
        assert self.demos is not None
        uid = self._uid(request)
        demo = self.demos.find(request.cookies.get(DEMO_COOKIE), uid)
        if demo is not None:
            return demo, None
        token, demo = self.demos.start(self._ip(request), uid)
        return demo, token

    def _with_cookie(self, response: Response, token: str | None) -> Response:
        if token is not None:
            response.set_cookie(
                DEMO_COOKIE, token, path="/", secure=True, httponly=True, samesite="lax"
            )
        return response

    async def demo_screen(self, request: Request) -> Response:
        """A page of the app under /demo/: the tabs, the session screen, the plan, the check-out."""
        name = request.path_params.get("screen", "")
        if self.demos is None or not (name in SCREENS or name == "dashboard"):
            return self._off()
        if not request.url.path.endswith("/"):  # the relative links between the pages need it
            return self._secure(RedirectResponse(f"/demo/{name}/", 308))
        html, script = screen(name, DEMO)
        html = with_card(html, self.origin, request.url.path)
        response = Response(html, media_type="text/html; charset=utf-8")
        response.headers["Content-Security-Policy"] = csp(script)
        return self._secure(response)

    async def demo_get(self, request: Request) -> Response:
        """What the demo pages read; the first request starts the demo and sets its cookie."""
        if self.demos is None:
            return self._json({"error": "Not found."}, 404)
        demos = self.demos
        name = request.path_params["name"]
        if name not in DEMO_GET:
            return self._json({"error": "Not found."}, 404)

        def run() -> Response:
            demo, token = self._demo(request)
            now = demos.clock()
            status = 200
            if name == "view":
                data: Any = demo.view(now)
            elif name == "state":
                data = demo.state(now)
            elif name == "rules":
                data = demo.rules_state()
            elif name == "plan":
                data = demo.plan_state(now)
            else:
                status, data = demo.checkout_state(request.query_params.get("day"), now)
            return self._with_cookie(self._json(data, status), token)

        try:
            return await run_in_threadpool(run)
        except DemoError as exc:
            return self._demo_error(exc)

    async def demo_post(self, request: Request) -> Response:
        """A press, a replay, saved rules, a day plan, a check-out or a screen setting."""
        if self.demos is None:
            return self._json({"error": "Not found."}, 404)
        demos = self.demos
        action = request.path_params["action"]
        if action not in DEMO_POST:
            return self._json({"error": "Not found."}, 404)
        try:
            data = await self._body(request)
        except AccountError as exc:
            return self._error(exc)

        def run() -> tuple[int, dict[str, Any]]:
            demo = demos.find(request.cookies.get(DEMO_COOKIE), self._uid(request))
            if demo is None:
                raise DemoError("This demo has ended. Reload the page.", 404)
            now = demos.clock()
            if action == "press":
                kind = data.get("kind")
                if kind not in KINDS:
                    raise DemoError("Unknown press.", 400)
                demo.press(kind, now)
            elif action == "restart":
                demo.restart(now)
            elif action in ("rules/preview", "rules/save"):
                return demo.rules_action(action == "rules/save", data)
            elif action == "plan/save":
                return demo.plan_save(data, now)
            elif action == "plan/no-session":
                return demo.plan_no_session(data, now)
            elif action == "checkout/save":
                return demo.checkout_save(data, now)
            else:
                return demo.set_display(data)
            return 200, {"ok": True}

        try:
            status, answer = await run_in_threadpool(run)
        except DemoError as exc:
            return self._demo_error(exc)
        return self._json(answer, status)

    def demo_report(self, request: Request) -> Response:
        """The report of the demo's day."""
        if self.demos is None:
            return self._off()
        demos = self.demos
        demo = demos.find(request.cookies.get(DEMO_COOKIE), self._uid(request))
        if demo is None:
            return self._off()
        ip = self._ip(request)
        try:
            html = demo.report(
                request.path_params["name"], demos.clock(), lambda: demos.count_report(ip)
            )
        except DemoError as exc:  # opened as a page: words and a way back, not JSON
            page = SAID.format(icon=icon_link(), message=escape(exc.message))
            response = self._secure(Response(page, exc.status, media_type="text/html"))
            response.headers["Content-Security-Policy"] = csp()
            if exc.retry_after:
                response.headers["Retry-After"] = str(int(exc.retry_after))
            return response
        if html is None:
            return self._off()
        html = with_nav(html, DEMO, "reports")
        response = Response(html, media_type="text/html; charset=utf-8")
        response.headers["Content-Security-Policy"] = csp(one_script(html))
        return self._secure(response)

    # ---- the trader's own screens (stage H4 part C1, D75): the same pages under /my/

    def _own(self, request: Request):
        session = self._session(request)
        if session is None:
            raise AccountError("Sign in first.", 401)
        own = self.keys.own(session)
        if own is None:
            raise AccountError("Not found.", 404)
        return own

    def own_screen(self, request: Request) -> Response:
        name = request.path_params.get("screen", "")
        if self.keys.traders is None or not (name in SCREENS or name == "dashboard"):
            return self._off()
        session = self._session(request)
        if session is None:
            return self._secure(RedirectResponse("/signin", 303))
        if not request.url.path.endswith("/"):
            return self._secure(RedirectResponse(f"/my/{name}/", 308))
        html, script = screen(name, OWN)
        own = self.keys.own(session)
        env = own.key_env() if own is not None else None
        html = own_casing(html, env, session.email)
        if name == "dashboard":
            html = with_foot(html, env, "/session")
        elif name == "checkout":
            asked = request.query_params.get("day")
            day = own.checkout_shown(asked) if own is not None else ""
            html = with_foot(html, env, "/checkout" + (f"/{day}" if is_day(day) else ""))
        else:
            html = with_foot(html, env)
        response = Response(html, media_type="text/html; charset=utf-8")
        response.headers["Content-Security-Policy"] = csp(script)
        return self._secure(response)

    async def own_get(self, request: Request) -> Response:
        name = request.path_params["name"]
        if name not in OWN_GET:
            return self._json({"error": "Not found."}, 404)

        def run() -> Response:
            own = self._own(request)
            status = 200
            if name == "checkout":  # reads the day's log, unlike the others
                try:
                    self.accounts.limits.hit(f"checkout:{own.user_id}", 30, 60)
                except Limited as exc:
                    raise DemoError(
                        "Too many requests. Try again in a minute.", 429, exc.retry_after
                    ) from None
            if name == "view":
                data: Any = own.view()
            elif name == "state":
                data = own.state()
            elif name == "rules":
                data = own.rules_state()
            elif name == "plan":
                data = own.plan_state()
            elif name == "sounds":
                data = own.sounds_state()
            elif name == "reports":
                names = own.reports()
                data = {"reports": names, "report_days": own.report_days(names)}
            else:
                status, data = own.checkout_state(request.query_params.get("day"))
            return self._json(data, status)

        try:
            return await run_in_threadpool(run)
        except AccountError as exc:
            return self._error(exc)
        except DemoError as exc:
            return self._demo_error(exc)

    async def own_post(self, request: Request) -> Response:
        action = request.path_params["action"]
        if action not in OWN_POST:
            return self._json({"error": "Not found."}, 404)
        try:
            data = await self._body(request)
        except AccountError as exc:
            return self._error(exc)

        def run() -> tuple[int, dict[str, Any]]:
            own = self._own(request)
            if action == "press":
                kind = data.get("kind")
                if kind not in KINDS:
                    raise DemoError("Unknown press.", 400)
                own.press(kind)
            elif action in ("rules/preview", "rules/save"):
                return own.rules_action(action == "rules/save", data)
            elif action == "rules/none":
                return own.rules_none()
            elif action == "plan/save":
                return own.plan_save(data)
            elif action == "plan/no-session":
                return own.plan_no_session(data)
            elif action == "plan/markets":
                return own.plan_markets(data)
            elif action == "checkout/save":
                return own.checkout_save(data)
            elif action == "sounds":
                return own.sounds_save(data)
            elif action == "mute":
                return own.mute(data)
            else:
                return own.set_display(data)
            return 200, {"ok": True}

        try:
            status, answer = await run_in_threadpool(run)
        except AccountError as exc:
            return self._error(exc)
        except DemoError as exc:
            return self._demo_error(exc)
        return self._json(answer, status)

    def own_report(self, request: Request) -> Response:
        try:
            own = self._own(request)
        except AccountError:
            return self._off()
        name = request.path_params["name"]
        html = own.report(name)
        if html is None:
            return self._off()
        html = with_nav(html, OWN, "reports")
        day = name.removeprefix("report_").removesuffix(".html")
        if FOOT in html:  # its environment is on the page, and the key may be of another one by now
            html = with_foot(html, None, f"/report/{day}" if is_day(day) else "/report")
        else:
            html = with_feedback(html, "report", day)
        html = with_day_file(html, name, own.report_rules(name))
        response = Response(html, media_type="text/html; charset=utf-8")
        response.headers["Content-Security-Policy"] = csp(one_script(html))
        return self._secure(response)

    def own_day_file(self, request: Request) -> Response:
        """One day of the signed-in trader as a zip, from the report of that day (D198)."""
        try:
            own = self._own(request)
        except AccountError:
            return self._off()
        name, asked = request.path_params["name"], request.query_params
        account = asked.get("account", "")
        html = own.report(name)
        if html is None or not re.fullmatch(r"[0-9]{0,4}", account):
            return self._off()
        made = day_file.day_zip(
            day_file.report_views(html),
            asked.get("env", ""),
            int(account) if account else None,
            own.report_rules(name),
        )
        if made is None:
            return self._off()
        response = Response(made[1], media_type="application/zip")
        response.headers["Content-Disposition"] = f'attachment; filename="{made[0]}"'
        return self._secure(response)

    # ---- API

    async def api(self, request: Request) -> Response:
        action = request.path_params["action"]
        handler = getattr(self, "api_" + action.replace("/", "_").replace("-", "_"), None)
        if handler is None or action not in API:
            return self._json({"error": "Not found."}, 404)
        try:
            if request.method != "POST":  # a HEAD is a GET without its body
                if API[action] != "GET":
                    return self._json({"error": "Not found."}, 404)
                data: dict[str, Any] = {}
            else:
                if API[action] != "POST":
                    return self._json({"error": "Not found."}, 404)
                data = await self._body(request)

            def run() -> Response:
                session = self._session(request)
                if action not in PUBLIC and session is None:
                    raise AccountError("Sign in first.", 401)
                return handler(request, data, session)

            # password hashes take a fraction of a second, the database may wait for another
            # request: off the event loop
            return await run_in_threadpool(run)
        except AccountError as exc:
            return self._error(exc)
        except Busy:
            return self._error(AccountError("The server is busy. Try again in a moment.", 503, 5))

    def api_register(self, request, data, _s) -> Response:
        self.accounts.register(
            self._str(data, "email"), self._str(data, "password"), self._ip(request)
        )
        return self._json({"ok": True})

    def api_resend(self, request, data, _s) -> Response:
        self.accounts.resend(self._str(data, "email"), self._ip(request))
        return self._json({"ok": True})

    def api_confirm(self, request, data, _s) -> Response:
        found = self.accounts.confirm(
            self._str(data, "token"),
            request.headers.get("user-agent", ""),
            password=self._str(data, "password"),
        )
        if found is None:
            return self._json({"ok": True, "next": "/signin"})
        response = self._json({"ok": True, "next": self._home(found[1])})
        self._set_cookie(response, found[0], keep=False)
        return response

    def api_signin(self, request, data, _s) -> Response:
        keep = data.get("keep") is True
        kind, value = self.accounts.sign_in(
            self._str(data, "email"),
            self._str(data, "password"),
            keep,
            request.headers.get("user-agent", ""),
            self._ip(request),
        )
        if kind == "code":
            return self._json({"step": "code", "ticket": value})
        response = self._json({"ok": True, "next": self._home(value[1])})
        self._set_cookie(response, value[0], keep)
        return response

    def api_signin_code(self, request, data, _s) -> Response:
        token, session, keep = self.accounts.second_step(
            self._str(data, "ticket"), self._str(data, "code"), self._ip(request)
        )
        response = self._json({"ok": True, "next": self._home(session)})
        self._set_cookie(response, token, keep)
        return response

    def api_signout(self, request, data, s) -> Response:
        self.accounts.sign_out(s)
        response = self._json({"ok": True, "next": "/"})
        self._clear_cookie(response)
        return response

    def api_reset(self, request, data, _s) -> Response:
        self.accounts.reset_request(self._str(data, "email"), self._ip(request))
        return self._json({"ok": True})

    def api_reset_finish(self, request, data, _s) -> Response:
        self.accounts.reset_finish(self._str(data, "token"), self._str(data, "password"))
        return self._json({"ok": True, "next": "/signin"})

    def api_me(self, request, data, s) -> Response:
        return self._json(self.accounts.me(s))

    def api_password(self, request, data, s) -> Response:
        self.accounts.change_password(s, self._str(data, "current"), self._str(data, "new"))
        return self._json({"ok": True})

    def api_email(self, request, data, s) -> Response:
        self.accounts.change_email(s, self._str(data, "email"), self._str(data, "password"))
        return self._json({"ok": True})

    def api_sessions_revoke(self, request, data, s) -> Response:
        self.accounts.revoke(s, self._str(data, "id"))
        return self._json({"ok": True})

    def api_sessions_revoke_others(self, request, data, s) -> Response:
        self.accounts.revoke_others(s)
        return self._json({"ok": True})

    def api_second_start(self, request, data, s) -> Response:
        return self._json(self.accounts.totp_start(s))

    def api_second_qr(self, request, data, s) -> Response:
        import io

        import segno

        uri = self.accounts.totp_uri(s)
        if uri is None:
            raise AccountError("No key is waiting.", 404)
        out = io.BytesIO()
        segno.make(uri, error="m").save(
            out, kind="svg", scale=4, border=2, dark="#111317", light="#ffffff", xmldecl=False
        )
        svg = out.getvalue()
        response = Response(svg, media_type="image/svg+xml")
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        return self._secure(response)

    def api_second_enable(self, request, data, s) -> Response:
        codes = self.accounts.totp_enable(s, self._str(data, "password"), self._str(data, "code"))
        return self._json({"ok": True, "recovery": codes})

    def api_second_disable(self, request, data, s) -> Response:
        self.accounts.totp_disable(s, self._str(data, "password"), self._str(data, "code"))
        return self._json({"ok": True})

    # ---- to the operator (D113)

    def api_feedback(self, request, data, s) -> Response:
        self.accounts.feedback(s, self._str(data, "text"), self._str(data, "about"))
        return self._json({"ok": True})

    def api_deletion_request(self, request, data, s) -> Response:
        asked = self.accounts.request_deletion(s, self._str(data, "password"))
        return self._json({"ok": True, "deletion_ms": asked})

    def api_deletion_cancel(self, request, data, s) -> Response:
        self.accounts.cancel_deletion(s)
        return self._json({"ok": True})

    # ---- the API key (stage H4 part A, D70): write-only, the page sees the mask

    def api_key(self, request, data, s) -> Response:
        return self._json(self.keys.state(s))

    def api_key_connect(self, request, data, s) -> Response:
        state = self.keys.connect(
            s,
            self._str(data, "env"),
            self._str(data, "key"),
            data.get("notice"),
            data.get("read_only"),
        )
        return self._json({"ok": True, **state})

    def api_key_disconnect(self, request, data, s) -> Response:
        return self._json({"ok": True, **self.keys.disconnect(s)})


# what the pages of the demo read and send
DEMO_GET = {"view", "state", "rules", "plan", "checkout"}
DEMO_POST = {
    "press",
    "restart",
    "rules/preview",
    "rules/save",
    "plan/save",
    "plan/no-session",
    "checkout/save",
    "display",
}

# what the trader's own pages read and send: the demo's without its replay, with the session's
# markets (the demo records no prices)
OWN_GET = DEMO_GET | {"sounds", "reports"}
OWN_POST = (DEMO_POST - {"restart"}) | {"plan/markets", "rules/none", "sounds", "mute"}

# action -> method; PUBLIC actions need no session
API = {
    "register": "POST",
    "resend": "POST",
    "confirm": "POST",
    "signin": "POST",
    "signin/code": "POST",
    "signout": "POST",
    "reset": "POST",
    "reset/finish": "POST",
    "me": "GET",
    "password": "POST",
    "email": "POST",
    "sessions/revoke": "POST",
    "sessions/revoke-others": "POST",
    "second/start": "POST",
    "second/qr": "GET",
    "second/enable": "POST",
    "second/disable": "POST",
    "feedback": "POST",
    "deletion/request": "POST",
    "deletion/cancel": "POST",
    "key": "GET",
    "key/connect": "POST",
    "key/disconnect": "POST",
}
PUBLIC = {"register", "resend", "confirm", "signin", "signin/code", "reset", "reset/finish"}


async def _headers(request: Request, call_next) -> Response:
    """The security headers also on what Starlette answers by itself (404, 405)."""
    response = await call_next(request)
    for name, value in SECURITY.items():
        response.headers.setdefault(name, value)
    return response


def create_app(
    accounts: Accounts,
    site_url: str,
    demos: Demos | None = None,
    keys: KeyService | None = None,
) -> Starlette:
    """`demos`: the open demos; None = no demo on this site. `keys`: connecting API keys; None =
    keys off."""
    site = Site(accounts, site_url, demos, keys)
    routes = [
        Route("/", site.page, methods=["GET"]),
        Route("/demo", lambda _r: site._secure(RedirectResponse("/demo/", 308)), methods=["GET"]),
        Route("/demo/", site.demo_screen, methods=["GET"]),
        Route("/demo/api/{name}", site.demo_get, methods=["GET"]),
        Route("/demo/api/{action:path}", site.demo_post, methods=["POST"]),
        Route("/demo/reports/{name}", site.demo_report, methods=["GET"]),
        Route("/demo/dashboard/api/{name}", site.demo_get, methods=["GET"]),
        Route("/demo/dashboard/api/{action}", site.demo_post, methods=["POST"]),
        Route("/demo/{screen}/", site.demo_screen, methods=["GET"]),
        Route("/demo/{screen}", site.demo_screen, methods=["GET"]),
        Route("/my", lambda _r: site._secure(RedirectResponse("/my/", 308)), methods=["GET"]),
        Route("/my/", site.own_screen, methods=["GET"]),
        Route("/my/api/{name}", site.own_get, methods=["GET"]),
        Route("/my/api/{action:path}", site.own_post, methods=["POST"]),
        Route("/my/reports/{name}", site.own_report, methods=["GET"]),
        Route("/my/reports/{name}/day.zip", site.own_day_file, methods=["GET"]),
        Route("/my/dashboard/api/{name}", site.own_get, methods=["GET"]),
        Route("/my/dashboard/api/{action}", site.own_post, methods=["POST"]),
        Route("/my/{screen}/", site.own_screen, methods=["GET"]),
        Route("/my/{screen}", site.own_screen, methods=["GET"]),
        Route("/assets/{path:path}", site.asset, methods=["GET"]),
        Route("/api/{action:path}", site.api, methods=["GET", "POST"]),
        Route("/{name}", site.page, methods=["GET"]),
    ]
    app = Starlette(routes=routes, middleware=[Middleware(BaseHTTPMiddleware, dispatch=_headers)])
    app.state.site = site
    return app
