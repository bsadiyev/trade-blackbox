"""The website's HTTP side (stage H3 part A): pages and the JSON API of accounts (D66).

Guards, as in the local app (D43) and more:
- every POST needs a JSON body, the header `X-Blackbox: 1` and, when the browser sends one,
  an `Origin` of this site; a form on another site cannot send that;
- the session is a `__Host-` cookie, HttpOnly, Secure, SameSite=Lax; the server keeps only its hash;
- a strict CSP: scripts only from this site, no inline script, no outside request, no framing;
- links from mail carry their token after `#`, so it reaches no server log and no referrer.
Every text from the server is set with textContent on the pages, never as HTML.

The demo (part B, D67) is the session screen of the PC under `/demo/`: its one inline script is
allowed by its SHA-256 in the CSP, nothing else inline runs. A demo is found by a cookie of its
own, `__Host-tbdemo`, that ends with the browser; it needs no account.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from functools import cache
from importlib import resources
from typing import Any

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from .. import assets
from ..dashboard import session_page
from ..presses import KINDS
from .accounts import AccountError, Accounts, Session
from .demo import DemoError, Demos

COOKIE = "__Host-tb"
DEMO_COOKIE = "__Host-tbdemo"
MAX_BODY = 16_384
PAGES = ("start", "create", "signin", "reset", "confirm", "app")
SECURITY = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
}


def csp(script: str = "") -> str:
    """`script`: a source added to `script-src`, the hash of the demo page's inline script."""
    return (
        "default-src 'none'; "
        f"script-src 'self'{' ' + script if script else ''}; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )


def page_text(name: str) -> str:
    return resources.files("blackbox").joinpath(f"web/site/{name}.html").read_text("utf-8")


@cache
def demo_page() -> tuple[str, str]:
    """The session screen for the demo and the CSP source that lets its inline script run."""
    html = session_page(None, assets.PREFIX)
    inline = re.findall(r"<script>(.*?)</script>", html, flags=re.S)
    if len(inline) != 1:
        raise RuntimeError("the session screen must have exactly one inline script")
    sha = base64.b64encode(hashlib.sha256(inline[0].encode("utf-8")).digest()).decode("ascii")
    return html, f"'sha256-{sha}'"


SITE_ASSETS = {"site.css": "text/css; charset=utf-8", "site.js": "text/javascript; charset=utf-8"}


def site_asset(route: str) -> tuple[str, bytes] | None:
    """The site's own stylesheet and script; the request path is only a key into SITE_ASSETS."""
    name = route[len(assets.PREFIX) :] if route.startswith(assets.PREFIX) else ""
    if name not in SITE_ASSETS:
        return None
    return SITE_ASSETS[name], resources.files("blackbox").joinpath(f"web/site/{name}").read_bytes()


class Site:
    def __init__(self, accounts: Accounts, site_url: str, demos: Demos | None = None) -> None:
        self.accounts = accounts
        self.origin = site_url.rstrip("/")
        self.demos = demos

    # ---- helpers

    def _ip(self, request: Request) -> str:
        return request.client.host if request.client else "unknown"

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
        raw = await request.body()
        if len(raw) > MAX_BODY:
            raise AccountError("Too large.", 413)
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

    async def page(self, request: Request) -> Response:
        name = request.path_params.get("name") or "start"
        if name not in PAGES:
            return self._secure(Response("Not found", 404, media_type="text/plain"))
        signed_in = self._session(request) is not None
        if name == "app" and not signed_in:
            return self._secure(RedirectResponse("/signin", 303))
        if name in ("start", "create", "signin") and signed_in:
            return self._secure(RedirectResponse("/app", 303))
        html = page_text(name).replace("__BLACKBOX_ASSETS__", assets.PREFIX)
        response = Response(html, media_type="text/html; charset=utf-8")
        response.headers["Content-Security-Policy"] = csp()
        return self._secure(response)

    async def asset(self, request: Request) -> Response:
        route = request.url.path
        found = site_asset(route) or assets.asset(route)
        if found is None:
            return self._secure(Response("Not found", 404, media_type="text/plain"))
        ctype, data = found
        response = Response(data, media_type=ctype)
        response.headers["Cache-Control"] = "public, max-age=3600"
        for name, value in SECURITY.items():
            response.headers[name] = value
        return response

    # ---- the demo (part B)

    async def demo_page(self, request: Request) -> Response:
        if self.demos is None:
            return self._secure(Response("Not found", 404, media_type="text/plain"))
        html, script = demo_page()
        response = Response(html, media_type="text/html; charset=utf-8")
        response.headers["Content-Security-Policy"] = csp(script)
        return self._secure(response)

    def _demo_error(self, exc: DemoError) -> Response:
        response = self._json({"error": exc.message}, exc.status)
        if exc.retry_after:
            response.headers["Retry-After"] = str(int(exc.retry_after))
        return response

    async def demo_view(self, request: Request) -> Response:
        """The demo's day view now; the first request starts the demo and sets its cookie."""
        if self.demos is None:
            return self._json({"error": "Not found."}, 404)
        demos = self.demos

        def run() -> Response:
            demo = demos.find(request.cookies.get(DEMO_COOKIE))
            token = None
            if demo is None:
                signed_in = self._session(request) is not None
                token, demo = demos.start(self._ip(request), signed_in)
            response = self._json(demo.view(demos.clock()))
            if token is not None:
                response.set_cookie(
                    DEMO_COOKIE, token, path="/", secure=True, httponly=True, samesite="lax"
                )
            return response

        try:
            return await run_in_threadpool(run)
        except DemoError as exc:
            return self._demo_error(exc)

    async def demo_action(self, request: Request) -> Response:
        """A press on the demo's screen, or the day replayed from its start."""
        if self.demos is None:
            return self._json({"error": "Not found."}, 404)
        demos = self.demos
        action = request.path_params["action"]
        try:
            data = await self._body(request)
        except AccountError as exc:
            return self._error(exc)
        demo = demos.find(request.cookies.get(DEMO_COOKIE))
        if demo is None:
            return self._json({"error": "This demo has ended. Reload the page."}, 404)
        try:
            if action == "press":
                kind = data.get("kind")
                if kind not in KINDS:
                    raise DemoError("Unknown press.", 400)
                await run_in_threadpool(demo.press, kind, demos.clock())
            elif action == "restart":
                await run_in_threadpool(demo.restart, demos.clock())
            else:
                return self._json({"error": "Not found."}, 404)
        except DemoError as exc:
            return self._demo_error(exc)
        return self._json({"ok": True})

    # ---- API

    async def api(self, request: Request) -> Response:
        action = request.path_params["action"]
        handler = getattr(self, "api_" + action.replace("/", "_").replace("-", "_"), None)
        if handler is None or action not in API:
            return self._json({"error": "Not found."}, 404)
        try:
            if request.method == "GET":
                if API[action] != "GET":
                    return self._json({"error": "Not found."}, 404)
                data: dict[str, Any] = {}
            else:
                if API[action] != "POST":
                    return self._json({"error": "Not found."}, 404)
                data = await self._body(request)
            session = self._session(request)
            if action not in PUBLIC and session is None:
                raise AccountError("Sign in first.", 401)
            # password hashes take a fraction of a second: off the event loop
            return await run_in_threadpool(handler, request, data, session)
        except AccountError as exc:
            return self._error(exc)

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
            self._str(data, "token"), request.headers.get("user-agent", "")
        )
        if found is None:
            return self._json({"ok": True, "next": "/signin"})
        response = self._json({"ok": True, "next": "/app"})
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
        response = self._json({"ok": True, "next": "/app"})
        self._set_cookie(response, value[0], keep)
        return response

    def api_signin_code(self, request, data, _s) -> Response:
        token, session = self.accounts.second_step(
            self._str(data, "ticket"), self._str(data, "code"), self._ip(request)
        )
        keep = self.accounts.store.one(
            "SELECT keep FROM sessions WHERE token_hash = ?", session.token_hash
        )["keep"]
        response = self._json({"ok": True, "next": "/app"})
        self._set_cookie(response, token, bool(keep))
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
        return self._secure(Response(svg, media_type="image/svg+xml"))

    def api_second_enable(self, request, data, s) -> Response:
        return self._json(
            {"ok": True, "recovery": self.accounts.totp_enable(s, self._str(data, "code"))}
        )

    def api_second_disable(self, request, data, s) -> Response:
        self.accounts.totp_disable(s, self._str(data, "password"), self._str(data, "code"))
        return self._json({"ok": True})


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
}
PUBLIC = {"register", "resend", "confirm", "signin", "signin/code", "reset", "reset/finish"}


async def _headers(request: Request, call_next) -> Response:
    """The security headers also on what Starlette answers by itself (404, 405)."""
    response = await call_next(request)
    for name, value in SECURITY.items():
        response.headers.setdefault(name, value)
    return response


def create_app(accounts: Accounts, site_url: str, demos: Demos | None = None) -> Starlette:
    """`demos`: the open demos; None = no demo on this site."""
    site = Site(accounts, site_url, demos)
    routes = [
        Route("/", site.page, methods=["GET"]),
        Route("/demo", lambda _r: site._secure(RedirectResponse("/demo/", 308)), methods=["GET"]),
        Route("/demo/", site.demo_page, methods=["GET"]),
        Route("/demo/api/view", site.demo_view, methods=["GET"]),
        Route("/demo/api/{action}", site.demo_action, methods=["POST"]),
        Route("/assets/{path:path}", site.asset, methods=["GET"]),
        Route("/api/{action:path}", site.api, methods=["GET", "POST"]),
        Route("/{name}", site.page, methods=["GET"]),
    ]
    app = Starlette(routes=routes, middleware=[Middleware(BaseHTTPMiddleware, dispatch=_headers)])
    app.state.site = site
    return app
