"""Static files of the local pages: the vendored Web Awesome build and our theme (D52).

Served under `/assets/` by the app page server and by `blackbox dashboard`. Only the files listed
in `web/vendor/webawesome/manifest.json`, our theme and scripts and the alert sounds are served,
read from the package, so the same code works from source and in the Windows program. The request
path is only a key into that table: nothing from it reaches the file system.
"""

from __future__ import annotations

import hashlib
import json
from functools import cache
from importlib import resources

from .alerts.signals import SOUNDS

PREFIX = "/assets/"
# what a page of the local servers may load: its own files only
CSP = (
    "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'none'"
)
VENDOR = "web/vendor/webawesome"
THEME = "web/theme.css"
THEME_JS = "web/theme.js"  # the light / dark switch (D59)
# the Rules page (D139), the sounds (D134), requests and the lamp REC (D170)
SCRIPTS = ("rules.js", "sounds.js", "ticker.js", "wire.js")
TYPES = {
    "js": "text/javascript; charset=utf-8",
    "css": "text/css; charset=utf-8",
    "svg": "image/svg+xml",
    "wav": "audio/wav",
}


def manifest() -> dict:
    """The vendored build's manifest: versions, bundled packages and the SHA-256 of every file."""
    text = resources.files("blackbox").joinpath(f"{VENDOR}/manifest.json").read_text("utf-8")
    return json.loads(text)


@cache
def table() -> dict[str, str]:
    """Served path below `/assets/` -> resource path inside the package."""
    out = {"theme.css": THEME, "theme.js": THEME_JS}
    out |= {name: f"web/{name}" for name in SCRIPTS}
    out |= {f"sounds/{name}.wav": f"web/sounds/{name}.wav" for name in SOUNDS}
    for name in manifest()["files"]:
        if name.rsplit(".", 1)[-1] in TYPES:
            out[f"webawesome/{name}"] = f"{VENDOR}/{name}"
    return out


def asset(route: str) -> tuple[str, bytes] | None:
    """Content type and bytes for a served path, or None when the path is not one of ours."""
    if not route.startswith(PREFIX):
        return None
    resource = table().get(route[len(PREFIX) :])
    if resource is None:
        return None
    ctype = TYPES[resource.rsplit(".", 1)[-1]]
    return ctype, resources.files("blackbox").joinpath(resource).read_bytes()


def verify() -> str:
    """Checks every vendored file against the manifest and that the theme is there (self-test)."""
    root = resources.files("blackbox")
    data = manifest()
    for name, digest in data["files"].items():
        actual = hashlib.sha256(root.joinpath(f"{VENDOR}/{name}").read_bytes()).hexdigest()
        if actual != digest:
            raise RuntimeError(f"{name} does not match the manifest")
    if not root.joinpath(THEME).read_text("utf-8").count(".tb-theme"):
        raise RuntimeError("theme.css is not the expected file")
    if "tb-theme-btn" not in root.joinpath(THEME_JS).read_text("utf-8"):
        raise RuntimeError("theme.js is not the expected file")
    return f"Web Awesome {data['version']}, {len(data['files'])} files, theme"
