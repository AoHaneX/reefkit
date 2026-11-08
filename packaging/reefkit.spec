# PyInstaller recipe for the Windows build: one folder, no console window.
# Run it through scripts/build_windows.ps1, which also self-tests and archives the result.

import re
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

ROOT = Path(SPECPATH).parent
SOURCE = ROOT / "src" / "reefkit_launcher"
VERSION = re.search(r'__version__ = "([^"]+)"', (SOURCE / "__init__.py").read_text(encoding="utf-8"))[1]
NUMBERS = (*(int(part) for part in VERSION.split(".")), 0)

VERSION_INFO = VSVersionInfo(
    ffi=FixedFileInfo(filevers=NUMBERS, prodvers=NUMBERS),
    kids=[
        StringFileInfo(
            [
                StringTable(
                    "040C04B0",
                    [
                        StringStruct("CompanyName", "BlueShrimp"),
                        StringStruct("FileDescription", "ReefKit"),
                        StringStruct("FileVersion", VERSION),
                        StringStruct("InternalName", "ReefKit"),
                        StringStruct("LegalCopyright", "AoHane"),
                        StringStruct("OriginalFilename", "ReefKit.exe"),
                        StringStruct("ProductName", "ReefKit"),
                        StringStruct("ProductVersion", VERSION),
                    ],
                )
            ]
        ),
        VarFileInfo([VarStruct("Translation", [0x040C, 1200])]),
    ],
)

# Assets keep their package-relative layout; the catalogue sits next to them (see paths.resource_dir()).
DATAS = [
    (str(path), str(Path("reefkit_launcher") / path.parent.relative_to(SOURCE)))
    for path in (SOURCE / "assets").rglob("*")
    if path.is_file()
]
DATAS.append((str(ROOT / "catalog.json"), "reefkit_launcher"))

analysis = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT / "src")],
    datas=DATAS,
    excludes=["tkinter", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtPdf"],
    noarchive=False,
)
# Widgets only: no software OpenGL renderer, no Qt Quick / QML / PDF.
UNUSED_BINARIES = {"opengl32sw.dll", "Qt6Quick.dll", "Qt6Qml.dll", "Qt6QmlModels.dll", "Qt6QmlMeta.dll", "Qt6Pdf.dll"}
analysis.binaries = [entry for entry in analysis.binaries if Path(entry[0]).name not in UNUSED_BINARIES]
# The interface is in French only: keep Qt's French translations.
analysis.datas = [
    entry
    for entry in analysis.datas
    if not (Path(entry[0]).parent.name == "translations" and not entry[0].endswith("_fr.qm"))
]

pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="ReefKit",
    console=False,
    icon=str(ROOT / "packaging" / "reefkit.ico"),
    version=VERSION_INFO,
    upx=False,
)
COLLECT(exe, analysis.binaries, analysis.datas, name="ReefKit", upx=False)
