"""Stage 10a part A: the vendored Web Awesome files and the theme, served under /assets/ (D52)."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

import pytest

import blackbox
from blackbox import assets
from blackbox.app import CSP
from blackbox.dashboard import LiveView
from blackbox.dashboard import make_server as dashboard_server

WEB = Path(blackbox.__file__).resolve().parent / "web"
VENDOR = WEB / "vendor" / "webawesome"
RECIPE = Path(__file__).resolve().parents[1] / "packaging" / "webawesome"


def test_vendored_files_match_the_manifest():
    data = json.loads((VENDOR / "manifest.json").read_text(encoding="utf-8"))
    files = [p for p in VENDOR.rglob("*") if p.is_file() and p.name != "manifest.json"]
    on_disk = sorted(p.relative_to(VENDOR).as_posix() for p in files)
    assert sorted(data["files"]) == on_disk  # nothing added or left out by hand
    for name, digest in data["files"].items():
        assert hashlib.sha256((VENDOR / name).read_bytes()).hexdigest() == digest, name
    assert assets.verify().startswith(f"Web Awesome {data['version']}")


def test_recipe_pins_the_versions_in_the_manifest():
    data = json.loads((VENDOR / "manifest.json").read_text(encoding="utf-8"))
    recipe = json.loads((RECIPE / "package.json").read_text(encoding="utf-8"))["devDependencies"]
    assert recipe["@awesome.me/webawesome"] == data["version"]
    assert recipe["esbuild"] == data["esbuild"]
    lock = json.loads((RECIPE / "package-lock.json").read_text(encoding="utf-8"))
    assert lock["packages"]["node_modules/@awesome.me/webawesome"]["version"] == data["version"]


def test_every_bundled_package_has_its_license():
    data = json.loads((VENDOR / "manifest.json").read_text(encoding="utf-8"))
    notices = (VENDOR / "LICENSES.md").read_text(encoding="utf-8")
    for package in data["bundled"]:
        assert f"## {package} " in notices, package


def test_every_icon_the_bundle_asks_for_is_served():
    script = (VENDOR / "webawesome.js").read_text(encoding="utf-8")
    urls = set(re.findall(r"/assets/webawesome/icons/[a-z-]+\.svg", script))
    assert len(urls) >= 10
    for url in urls:
        found = assets.asset(url)
        assert found is not None and found[0] == "image/svg+xml", url
        assert found[1].lstrip().startswith(b"<svg")


def test_no_outside_address_is_loaded_by_the_styles():
    for css in (VENDOR / "webawesome.css", WEB / "theme.css"):
        text = css.read_text(encoding="utf-8")
        assert "@font-face" not in text and "@import" not in text
        assert not re.search(r"url\(\s*['\"]?(https?:)?//", text), css.name


@pytest.mark.parametrize(
    ("route", "ctype"),
    [
        ("/assets/webawesome/webawesome.js", "text/javascript; charset=utf-8"),
        ("/assets/webawesome/webawesome.css", "text/css; charset=utf-8"),
        ("/assets/theme.css", "text/css; charset=utf-8"),
        ("/assets/webawesome/icons/solid-chevron-down.svg", "image/svg+xml"),
    ],
)
def test_asset_table_serves_our_files(route, ctype):
    found = assets.asset(route)
    assert found is not None and found[0] == ctype and found[1]


@pytest.mark.parametrize(
    "route",
    [
        "/assets/",
        "/assets/webawesome/manifest.json",
        "/assets/webawesome/LICENSES.md",
        "/assets/../app.py",
        "/assets/webawesome/../../app.html",
        "/assets/webawesome/icons/../../theme.css",
        "/assets/%2e%2e/app.py",
        "/assets/THEME.CSS",
        "/web/theme.css",
    ],
)
def test_asset_table_refuses_anything_else(route):
    assert assets.asset(route) is None


def test_csp_allows_own_scripts_and_styles_only():
    parts = dict(p.strip().split(" ", 1) for p in CSP.split(";"))
    assert parts["default-src"] == "'none'"
    assert parts["script-src"] == "'self' 'unsafe-inline'"
    assert parts["style-src"] == "'self' 'unsafe-inline'"
    assert parts["connect-src"] == "'self'"  # Web Awesome fetches its icons from /assets/
    assert "http" not in CSP


def test_dashboard_server_serves_the_assets(tmp_path):
    server = dashboard_server(LiveView(tmp_path, date(2026, 11, 16)), 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(base + "/assets/theme.css") as r:
            assert r.status == 200 and r.headers["Content-Type"] == "text/css; charset=utf-8"
            assert b".tb-theme" in r.read()
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/assets/webawesome/manifest.json")
    finally:
        server.shutdown()
        server.server_close()
