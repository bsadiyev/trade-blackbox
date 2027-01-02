"""Stage 9c: the Windows program's icon, self-test and launcher (the build itself runs in CI)."""

from __future__ import annotations

import importlib.util
import pkgutil
import re
import struct
import zlib
from pathlib import Path

import blackbox
from blackbox import selftest
from blackbox.__main__ import main

PACKAGING = Path(__file__).resolve().parents[1] / "packaging"
WEB = Path(blackbox.__file__).resolve().parent / "web"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"packaging_{name}", PACKAGING / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ico_entries(data: bytes) -> list[tuple[int, bytes]]:
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    assert (reserved, kind) == (0, 1)
    out = []
    for i in range(count):
        entry = struct.unpack_from("<BBBBHHII", data, 6 + 16 * i)
        w, bits, size, offset = entry[0], entry[5], entry[6], entry[7]
        assert bits == 32
        out.append((w or 256, data[offset : offset + size]))
    return out


def _png_parts(data: bytes) -> tuple[bytes, bytes]:
    """The header and the unpacked pixels of a PNG as `icon.png` writes it: one IDAT chunk."""
    length = struct.unpack_from(">I", data, 33)[0]
    assert data[37:41] == b"IDAT"
    return data[:33], zlib.decompress(data[41 : 41 + length])


def test_icon_svg_is_what_the_generator_draws():
    icon = _load("icon")
    assert (PACKAGING / "icon.svg").read_text(encoding="utf-8") == icon.render_svg()


def test_every_page_carries_the_icon_as_favicon():
    """Every page is found by looking, not by a list: a new one cannot be missed (D212)."""
    link = _load("icon").favicon_link()
    root = PACKAGING.parents[1]
    seen = set()
    for folder in (WEB, root / "docs", root / "examples"):
        for path in folder.rglob("*.html"):
            text = path.read_text(encoding="utf-8")
            page = path.relative_to(root).as_posix()
            icons = re.findall(r"<link\b[^>]*\brel=[\"']?[^\"'>]*icon[^>]*>", text)
            part = not text.lstrip().lower().startswith("<!doctype")  # of a page
            if part:
                assert not icons, f"{page}: has an icon now, compare it too"
                continue
            assert icons == [link], f"{page}: run python packaging/icon.py and update the link"
            seen.add(page)
    web = "python/src/blackbox/web"
    assert {f"{web}/app.html", f"{web}/site/start.html", "docs/index.html"} <= seen
    assert any(page.startswith("examples/sample/report_") for page in seen)


def test_the_film_of_the_website_is_not_in_the_windows_program():
    spec = (PACKAGING / "blackbox.spec").read_text(encoding="utf-8")
    assert 'collect_data_files("blackbox", excludes=["web/site/film.mp4"])' in spec


def test_ico_holds_every_size_as_png_and_matches_the_drawing():
    icon = _load("icon")
    entries = _ico_entries((PACKAGING / "blackbox.ico").read_bytes())
    assert tuple(size for size, _ in entries) == icon.ICO_SIZES
    assert all(png.startswith(b"\x89PNG\r\n\x1a\n") for _, png in entries)
    # The pixels, not the files: another build of zlib packs the same picture into other bytes.
    drawn = _ico_entries(icon.render_ico())
    for (size, kept), (_, fresh) in zip(entries, drawn, strict=True):
        same = _png_parts(kept) == _png_parts(fresh)
        assert same, f"{size} px: run python packaging/icon.py"


def test_self_test_lists_every_module_of_the_package():
    found = {
        m.name
        for m in pkgutil.walk_packages(blackbox.__path__, "blackbox.")
        if not m.ispkg and m.name != "blackbox.selftest"
    }
    assert found == set(selftest.MODULES) | set(selftest.SITE_MODULES)


def test_self_test_passes_here(capsys):
    assert main(["self-test"]) == 0
    out = capsys.readouterr().out
    assert "self-test passed" in out
    assert "FAIL" not in out


def test_self_test_reports_a_failed_check(monkeypatch, capsys):
    def broken() -> str:
        raise RuntimeError("left out")

    monkeypatch.setattr(selftest, "CHECKS", (*selftest.CHECKS, ("broken", broken)))
    assert selftest.run() == 1
    out = capsys.readouterr().out
    assert "FAIL  broken: RuntimeError: left out" in out
    assert "self-test failed" in out


def test_launcher_starts_the_app_on_a_double_click(monkeypatch):
    launcher = _load("launcher")
    calls = []
    monkeypatch.setattr(launcher, "main", lambda argv: calls.append(argv) or 0)
    monkeypatch.setattr(launcher.sys, "argv", ["TradeBlackbox.exe"])
    assert launcher.run() == 0
    monkeypatch.setattr(launcher.sys, "argv", ["TradeBlackbox.exe", "self-test"])
    assert launcher.run() == 0
    assert calls == [["app"], ["self-test"]]


def test_launcher_waits_for_enter_only_after_a_failed_double_click(monkeypatch):
    launcher = _load("launcher")
    prompts = []
    monkeypatch.setattr("builtins.input", lambda text="": prompts.append(text) or "")
    monkeypatch.setattr(launcher, "main", lambda argv: 2)
    monkeypatch.setattr(launcher.sys, "argv", ["TradeBlackbox.exe"])
    assert launcher.run() == 2
    assert len(prompts) == 1
    monkeypatch.setattr(launcher.sys, "argv", ["TradeBlackbox.exe", "check"])
    assert launcher.run() == 2
    assert len(prompts) == 1  # started from a console: no wait
