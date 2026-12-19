"""Build the Windows program (stage 9c, D47): folder, self-test, zip, SHA-256.

Run from `python/` on Windows, in an environment with the package and PyInstaller installed:

    python -m pip install --require-hashes -r requirements/setup.txt -r requirements/windows.txt
    python -m pip install --no-deps --no-build-isolation -e .
    python packaging/build.py

Writes `dist/TradeBlackbox/` (the program), `dist/TradeBlackbox-<version>-windows-x64.zip` and the
zip's `.sha256` line. CI runs the same script (`.github/workflows/release.yml`).
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent  # python/
DIST = ROOT / "dist"
APP = DIST / "TradeBlackbox"
README = """Trade Blackbox {version}

Start: double-click TradeBlackbox.exe. The app page opens in the browser; keep the console
window open while you trade. Close the app from its page.

Read-only: the program never places, changes or cancels orders. Settings and the encrypted API key
live in %APPDATA%\\TradeBlackbox, recorded days in Documents\\TradeBlackbox (or the folder chosen
on the page). Removing this folder removes the program; the settings and logs stay.

Check: TradeBlackbox.exe self-test
Source, docs and checksums: https://github.com/bsadiyev/trade-blackbox
"""


def run(*cmd: str) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT)


def main() -> int:
    if sys.platform != "win32":
        print("the Windows program is built on Windows", file=sys.stderr)
        return 2
    sys.path.insert(0, str(ROOT / "src"))
    from blackbox import __version__

    shutil.rmtree(DIST, ignore_errors=True)
    shutil.rmtree(ROOT / "build", ignore_errors=True)
    run(
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath",
        str(DIST),
        "--workpath",
        str(ROOT / "build"),
        str(HERE / "blackbox.spec"),
    )
    (APP / "README.txt").write_text(README.format(version=__version__), encoding="utf-8")
    run(str(APP / "TradeBlackbox.exe"), "self-test")

    archive = DIST / f"TradeBlackbox-{__version__}-windows-x64.zip"
    # The top folder carries the version: unzipped into Documents it must not become
    # Documents\TradeBlackbox, the default data folder, which an update would then replace.
    top = f"TradeBlackbox-{__version__}"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(APP.rglob("*")):
            if path.is_file():
                zf.write(path, f"{top}/{path.relative_to(APP).as_posix()}")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    line = f"{digest}  {archive.name}\n"
    (DIST / f"{archive.name}.sha256").write_text(line, encoding="ascii", newline="\n")
    size = archive.stat().st_size / 1024 / 1024
    print(f"{archive.name}: {size:.1f} MB, SHA-256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
