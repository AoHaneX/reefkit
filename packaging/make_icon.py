"""Generate the provisional ReefKit icon (PNG + multi-size ICO) from the charter tokens.

No official ReefKit logo exists yet. This typographic "RK" monogram (Chakra Petch, charter colours)
is a placeholder: replace ``src/reefkit_launcher/assets/brand/reefkit.png`` and ``packaging/reefkit.ico``
with the official logo when it is drawn, and delete this script.

    python packaging/make_icon.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen  # noqa: E402


def draw(size: int) -> QImage:
    from reefkit_launcher.ui import theme

    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    margin = size * 0.04
    rect = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)
    path = QPainterPath()
    path.addRoundedRect(rect, size * 0.2, size * 0.2)
    painter.fillPath(path, theme.color("surface.dialog"))
    painter.setPen(QPen(theme.color("navigation.selected.border"), max(1.0, size * 0.035)))
    painter.drawPath(path)
    painter.setPen(theme.color("text.accent"))
    painter.setFont(theme.title_font(int(size * 0.46)))
    painter.drawText(QRectF(0, -size * 0.04, size, size), Qt.AlignmentFlag.AlignCenter, "RK")
    rule = QLinearGradient(size * 0.25, 0, size * 0.75, 0)
    for stop, name in ((0, "decor.metal.copper"), (0.5, "decor.metal.brass"), (1, "decor.metal.copper")):
        rule.setColorAt(stop, theme.QColor(theme.COLORS[name]))
    painter.fillRect(QRectF(size * 0.25, size * 0.74, size * 0.5, max(1.0, size * 0.045)), rule)
    painter.end()
    return image


def main() -> int:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)  # noqa: F841 - fonts need an application
    png = ROOT / "src" / "reefkit_launcher" / "assets" / "brand" / "reefkit.png"
    png.parent.mkdir(parents=True, exist_ok=True)
    if not draw(256).save(str(png)):
        raise SystemExit(f"cannot write {png}")
    ico = ROOT / "packaging" / "reefkit.ico"
    # Qt's ICO writer stores one image per file; build the multi-size icon by hand (PNG-compressed entries).
    import struct

    from PySide6.QtCore import QBuffer, QIODevice

    entries = []
    for size in (16, 24, 32, 48, 64, 128, 256):
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        draw(size).save(buffer, "PNG")
        entries.append((size, bytes(buffer.data())))
    header = struct.pack("<HHH", 0, 1, len(entries))
    offset = 6 + 16 * len(entries)
    directory, blobs = b"", b""
    for size, data in entries:
        dim = 0 if size == 256 else size
        directory += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset + len(blobs))
        blobs += data
    ico.write_bytes(header + directory + blobs)
    print(png, ico)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
