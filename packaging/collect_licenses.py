"""Copy the full licence texts of the bundled components next to the Windows build.

Run with the Python of the build environment (scripts/build_windows.ps1 does it), so that the
copied texts are those of the exact versions embedded by PyInstaller:

    python packaging/collect_licenses.py dist/ReefKit/licenses
"""

from __future__ import annotations

import shutil
import sys
from importlib import metadata
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
# Distribution name, licence file inside its metadata, name in the build.
PACKAGE_LICENSES = [
    ("pyinstaller", "COPYING.txt", "PyInstaller-COPYING.txt"),
    ("packaging", "LICENSE", "packaging-LICENSE.txt"),
    ("packaging", "LICENSE.APACHE", "packaging-LICENSE.APACHE.txt"),
    ("packaging", "LICENSE.BSD", "packaging-LICENSE.BSD.txt"),
]
FONT_LICENSE = ROOT / "src" / "reefkit_launcher" / "assets" / "fonts" / "chakra-petch-OFL.txt"


def package_license(distribution: str, file_name: str) -> Path:
    # The shortest match is the package's own licence, inside its dist-info folder.
    files = sorted(metadata.distribution(distribution).files or [], key=lambda entry: len(str(entry)))
    for entry in files:
        if entry.name == file_name and "dist-info" in str(entry):
            return Path(str(entry.locate()))
    raise FileNotFoundError(f"{file_name} introuvable dans les métadonnées de {distribution}")


def collect(destination: Path) -> list[Path]:
    destination.mkdir(parents=True, exist_ok=True)
    sources = [(Path(sys.base_prefix) / "LICENSE.txt", "Python-LICENSE.txt")]
    sources += [(package_license(name, file_name), target) for name, file_name, target in PACKAGE_LICENSES]
    sources += [(path, path.name) for path in sorted((HERE / "licenses").glob("*.txt"))]
    sources.append((FONT_LICENSE, "ChakraPetch-OFL.txt"))
    sources.append((ROOT / "THIRD_PARTY_NOTICES.md", "THIRD_PARTY_NOTICES.md"))
    written = []
    for source, target in sources:
        if not source.is_file():
            raise FileNotFoundError(f"Licence introuvable : {source}")
        written.append(Path(shutil.copyfile(source, destination / target)))
    return written


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage : python collect_licenses.py <dossier de destination>")
    for path in collect(Path(sys.argv[1])):
        print(path.name)
