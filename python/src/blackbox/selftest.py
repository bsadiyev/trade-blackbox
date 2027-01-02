"""`blackbox self-test`: checks that the program has everything it needs, with no network calls.

Run by the Windows build (stage 9c) right after PyInstaller and before the zip, and useful on a
tester's PC: a frozen program fails at runtime, not at build time, when a module or data file was
left out. It touches no settings, keys or logs; the DPAPI check encrypts a fixed test string.
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable

# Every module of the package. Imported by name, so a module PyInstaller missed shows up here.
MODULES = (
    "blackbox.__main__",
    "blackbox.account_stream",
    "blackbox.accounts",
    "blackbox.alerts.editor",
    "blackbox.alerts.engine",
    "blackbox.alerts.first",
    "blackbox.alerts.held",
    "blackbox.alerts.layout",
    "blackbox.alerts.live",
    "blackbox.alerts.lock",
    "blackbox.alerts.modes",
    "blackbox.alerts.params",
    "blackbox.alerts.plan",
    "blackbox.alerts.rules",
    "blackbox.alerts.settings",
    "blackbox.alerts.signals",
    "blackbox.alerts.sound",
    "blackbox.alerts.words",
    "blackbox.anonymize",
    "blackbox.many",
    "blackbox.marked",
    "blackbox.app",
    "blackbox.appstore",
    "blackbox.assets",
    "blackbox.breaks",
    "blackbox.checkout",
    "blackbox.kept",
    "blackbox.chronology",
    "blackbox.companion",
    "blackbox.config",
    "blackbox.dashboard",
    "blackbox.day_fact",
    "blackbox.day_file",
    "blackbox.days",
    "blackbox.inbox",
    "blackbox.files",
    "blackbox.logfiles",
    "blackbox.market_stream",
    "blackbox.market_volume",
    "blackbox.midnight",
    "blackbox.one_account",
    "blackbox.presses",
    "blackbox.price_runs",
    "blackbox.prices",
    "blackbox.rawlog",
    "blackbox.rebuild",
    "blackbox.report_view",
    "blackbox.report_days",
    "blackbox.reports",
    "blackbox.reconnect",
    "blackbox.record",
    "blackbox.rest",
    "blackbox.resting",
    "blackbox.risk_poll",
    "blackbox.session",
    "blackbox.session_markets",
    "blackbox.sessions",
    "blackbox.summary",
    "blackbox.telegram",
    "blackbox.unattended",
    "blackbox.view",
    "blackbox.watch",
    "blackbox.workproc",
)

# The website of the hosted version (stage H3): only where the `server` extra is installed.
SITE_MODULES = (
    "blackbox.site.accounts",
    "blackbox.site.box",
    "blackbox.site.config",
    "blackbox.site.connect",
    "blackbox.site.demo",
    "blackbox.site.disk",
    "blackbox.site.invitations",
    "blackbox.site.isolation",
    "blackbox.site.keys",
    "blackbox.site.limits",
    "blackbox.site.mail",
    "blackbox.site.own",
    "blackbox.site.passwords",
    "blackbox.site.releases",
    "blackbox.site.store",
    "blackbox.site.supervisor",
    "blackbox.site.totp",
    "blackbox.site.users",
    "blackbox.site.workers",
    "blackbox.site.watch",
    "blackbox.site.web",
)


def _modules() -> str:
    for name in MODULES:
        importlib.import_module(name)
    try:
        importlib.import_module("starlette")
    except ImportError:
        return f"{len(MODULES)} modules (website: server extra not installed)"
    for name in SITE_MODULES:
        importlib.import_module(name)
    return f"{len(MODULES)} modules, website {len(SITE_MODULES)} modules"


def _pages() -> str:
    from importlib import resources

    sizes = []
    for page in ("app.html", "dashboard.html", "session.html", "plan.html", "checkout.html"):
        text = resources.files("blackbox").joinpath(f"web/{page}").read_text("utf-8")
        if "Trade Blackbox</title>" not in text:
            raise RuntimeError(f"{page} is not the expected page")
        sizes.append(f"{page} {len(text) // 1024} KB")
    return ", ".join(sizes)


def _assets() -> str:
    from .assets import verify

    return verify()


def _time_zone() -> str:
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    from .days import trading_day

    ZoneInfo("America/New_York")
    trading_day(int(datetime(2026, 1, 2, 5, 0, tzinfo=UTC).timestamp() * 1000))
    return "America/New_York"


def _tls() -> str:
    import ssl

    import httpx

    ctx = httpx.create_ssl_context()
    count = len(ctx.get_ca_certs()) or ctx.cert_store_stats().get("x509_ca", 0)
    if not count:
        raise RuntimeError("no CA certificates loaded")
    return f"{ssl.OPENSSL_VERSION.split()[1]}, {count} CA certificates"


def _secrets() -> str:
    from .appstore import protect, protection_name, unprotect

    probe = "self-test"
    if unprotect(protect(probe)) != probe:
        raise RuntimeError("round trip changed the value")
    return protection_name()


def _sound() -> str:
    from .alerts.settings import SOUND_PARAMS
    from .alerts.signals import KINDS
    from .alerts.sound import sound_of, winsound_player

    settings = {p.name: p.default for p in SOUND_PARAMS}
    for kind in KINDS:  # every file is in the package and reads
        if len(sound_of(kind.name, settings, 50)) < 1000:
            raise RuntimeError(f"the sound of {kind.name} is empty")
    return "winsound" if winsound_player() is not None else "none on this system"


CHECKS: tuple[tuple[str, Callable[[], str]], ...] = (
    ("modules", _modules),
    ("pages", _pages),
    ("assets", _assets),
    ("time zone", _time_zone),
    ("TLS", _tls),
    ("secrets", _secrets),
    ("sound", _sound),
)


def run() -> int:
    from . import __version__

    frozen = " (Windows program)" if getattr(sys, "frozen", False) else ""
    print(f"Trade Blackbox {__version__}{frozen} self-test, Python {sys.version.split()[0]}")
    failed = 0
    for name, check in CHECKS:
        try:
            detail = check()
        except Exception as exc:  # report every check, then fail
            failed += 1
            print(f"  FAIL  {name}: {type(exc).__name__}: {exc}")
        else:
            print(f"  ok    {name}: {detail}")
    print("self-test failed" if failed else "self-test passed")
    return 1 if failed else 0
