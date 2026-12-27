# PyInstaller spec for TradeBlackbox.exe (stage 9c, D47). Run through packaging/build.py.
# A folder build (onedir), not one file: one-file programs unpack themselves to a temporary
# folder on every start, which antivirus heuristics flag far more often. No UPX, for the same reason.

import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

from blackbox import __version__

HERE = Path(SPECPATH)  # noqa: F821 (set by PyInstaller)
NUMBERS = tuple(int(p) for p in re.match(r"(\d+)\.(\d+)\.(\d+)", __version__).groups()) + (0,)

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=NUMBERS, prodvers=NUMBERS),
    kids=[
        StringFileInfo(
            [
                StringTable(
                    "040904B0",
                    [
                        StringStruct("ProductName", "Trade Blackbox"),
                        StringStruct(
                            "FileDescription", "Trade Blackbox: read-only recorder and alerts"
                        ),
                        StringStruct("FileVersion", __version__),
                        StringStruct("ProductVersion", __version__),
                        StringStruct("OriginalFilename", "TradeBlackbox.exe"),
                        StringStruct("LegalCopyright", "MIT License"),
                    ],
                )
            ]
        ),
        VarFileInfo([VarStruct("Translation", [0x0409, 1200])]),
    ],
)

a = Analysis(  # noqa: F821
    [str(HERE / "launcher.py")],
    datas=collect_data_files("blackbox", excludes=["web/site/film.mp4"]) + collect_data_files("tzdata"),
    hiddenimports=collect_submodules("blackbox"),
    excludes=["tkinter", "pytest", "ruff"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TradeBlackbox",
    console=True,
    upx=False,
    icon=str(HERE / "blackbox.ico"),
    version=version_info,
)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="TradeBlackbox")  # noqa: F821
