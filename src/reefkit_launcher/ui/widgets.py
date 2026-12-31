"""Small reusable widgets: flow layout, status chips, app icons, message banner, ocean background."""

from __future__ import annotations

import math
from functools import cache
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
    QWidgetItem,
)

from reefkit_launcher.core.catalog import AppEntry
from reefkit_launcher.core.library import AppView, Status
from reefkit_launcher.paths import asset
from reefkit_launcher.ui import theme


class FlowLayout(QLayout):
    """Left-to-right layout that wraps to the next row (Qt's classic flow layout example).

    ``grid`` gives every item the same width (tiles); without it each keeps its own (rows of actions).
    ``apart`` then pushes the last one to the right edge, wrapped or not."""

    def __init__(
        self, parent: QWidget | None = None, spacing: int = 16, grid: bool = True, apart: bool = False
    ) -> None:
        super().__init__(parent)
        self._items: list[QWidgetItem] = []
        self._spacing = spacing
        self._grid = grid
        self._apart = apart

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._layout(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._layout(rect, apply=True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def _layout(self, rect: QRect, apply: bool) -> int:
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        visible = [item for item in self._items if not item.widget() or not item.widget().isHidden()]
        if not visible:
            return margins.top() + margins.bottom()
        if not self._grid:
            return self._rows(rect, area, visible, apply) + margins.bottom()
        item_width = max(item.sizeHint().width() for item in visible)
        columns = max(1, (area.width() + self._spacing) // (item_width + self._spacing))
        # Spread the free space evenly so rows stay aligned to the grid when the window is resized.
        extra = (area.width() - columns * item_width - (columns - 1) * self._spacing) // max(columns, 1)
        cell_width = item_width + max(0, min(extra, 40))
        x, y, row_height, column = area.x(), area.y(), 0, 0
        for item in visible:
            hint = item.sizeHint()
            if column == columns:
                x, y, column = area.x(), y + row_height + self._spacing, 0
                row_height = 0
            if apply:
                item.setGeometry(QRect(QPoint(x, y), QSize(cell_width, hint.height())))
            x += cell_width + self._spacing
            row_height = max(row_height, hint.height())
            column += 1
        return y + row_height - rect.y() + margins.bottom()

    def _rows(self, rect: QRect, area: QRect, items: list, apply: bool) -> int:
        rows, used = [[]], 0
        for item in items:
            width = item.sizeHint().width()
            if rows[-1] and used + width > area.width():
                rows.append([])
                used = 0
            rows[-1].append(item)
            used += width + self._spacing
        y = area.y()
        for row in rows:
            x, height = area.x(), max(item.sizeHint().height() for item in row)
            for item in row:
                hint = item.sizeHint()
                if apply:  # links are lower than buttons: centred on the row
                    size = QSize(min(hint.width(), area.width()), hint.height())
                    if self._apart and item is items[-1]:
                        x = max(x, area.x() + area.width() - size.width())
                    item.setGeometry(QRect(QPoint(x, y + (height - hint.height()) // 2), size))
                x += hint.width() + self._spacing
            y += height + self._spacing
        return y - self._spacing - rect.y()


def _tile(size: int) -> QPixmap:
    """The empty rounded square behind a placeholder image."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(2, 2, size - 4, size - 4, size * 0.18, size * 0.18)
    painter.fillPath(path, theme.color("button.default.background"))
    painter.setPen(theme.color("navigation.selected.border"))
    painter.drawPath(path)
    painter.end()
    return pixmap


def default_logo(name: str, size: int) -> QPixmap:
    """Image of an assistant without a logo on this PC: a neutral pictogram (no brand logo, no mascot)."""
    pixmap = _tile(size)
    inner = round(size * 0.7)
    painter = QPainter(pixmap)
    painter.drawPixmap((size - inner) // 2, (size - inner) // 2, _pictogram(name, "text.accent", inner))
    painter.end()
    return pixmap


def monogram(name: str, size: int) -> QPixmap:
    """Placeholder for an application without an icon in the launcher assets: its initial, charter colours.

    This is deliberately not a mascot: the official mascot of a new application must be added to
    ``assets/apps/<id>.png`` and referenced by the catalogue's ``icon`` field.
    """
    pixmap = _tile(size)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setFont(theme.title_font(int(size * 0.5)))
    painter.setPen(theme.color("text.accent"))
    painter.drawText(QRect(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, name[:1].upper())
    painter.end()
    return pixmap


_remote_icons: Path | None = None  # mascots downloaded (and verified) with the official catalogue


ICON_SOURCE_MAX = 512  # a bigger mascot (the catalogue allows 2048 px) is kept at this size, saving memory
_icon_epoch = 0  # moves whenever the set of mascots changes, so cached renderings can tell they are stale


def icon_epoch() -> int:
    return _icon_epoch


def set_remote_icons(directory: Path | None) -> None:
    """Prefer the mascots of this folder over the bundled ones; ``None`` goes back to the bundled set."""
    global _remote_icons, _icon_epoch
    _remote_icons = directory
    _icon_epoch += 1
    _icon_image.cache_clear()


@cache
def _icon_image(icon: str | None) -> QImage | None:
    """The downloaded mascot, else the bundled one, else ``None`` (the caller draws the monogram)."""
    if not icon:
        return None
    for path in (_remote_icons / icon if _remote_icons else None, asset("apps", icon), asset("brand", icon)):
        image = QImage(str(path)) if path is not None and path.is_file() else QImage()
        if not image.isNull():
            if max(image.width(), image.height()) > ICON_SOURCE_MAX:  # the biggest use is 256 px (2x: 512)
                keep, smooth = Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                image = image.scaled(ICON_SOURCE_MAX, ICON_SOURCE_MAX, keep, smooth)
            return image
    return None


def icon_image(icon: str | None) -> QImage | None:
    """The picture of a mascot by file name (downloaded first, then bundled), or ``None``."""
    return _icon_image(icon)


GREYED_OPACITY = 0.7


def desaturated(pixmap: QPixmap, opacity: float = GREYED_OPACITY) -> QPixmap:
    """Grey copy of an icon, computed at display time from the original (the source file is never changed).

    The luminance keeps every detail of the pixel art; the alpha channel is kept as is, so outlines stay
    clean on the ocean background; a slight fade tells the application is not available yet.
    """
    source = pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32)
    grey = source.convertToFormat(QImage.Format.Format_Grayscale8).convertToFormat(QImage.Format.Format_ARGB32)
    grey.setAlphaChannel(source.convertToFormat(QImage.Format.Format_Alpha8))
    result = QPixmap(pixmap.size())
    result.setDevicePixelRatio(pixmap.devicePixelRatio())
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setOpacity(opacity)
    painter.drawImage(0, 0, grey)
    painter.end()
    return result


def app_pixmap(app: AppEntry, size: int, greyed: bool = False, icon: str | None = None) -> QPixmap:
    """The mascot of ``app`` at ``size``; ``icon`` is the file of the variant the user picked (default: the official
    one). A variant whose picture is missing or unreadable falls back to the official mascot, then the monogram."""
    image = _icon_image(icon or app.icon) or _icon_image(app.icon)
    if image is None:
        pixmap = monogram(app.display_name, size)
    else:
        pixmap = QPixmap.fromImage(
            image.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        )
    return desaturated(pixmap) if greyed else pixmap


def badge_dot(pixmap: QPixmap, tone: str = "update", slot: int = 0) -> QPixmap:
    """Draw a small status dot in the top-right corner of an icon: ``update`` (an update is available), ``new``
    (release notes unseen) or ``news`` (the blue dot: something new in the catalogue). ``slot`` 1 sits just left of
    slot 0, for an icon that has two dots. Sizes follow the icon's device-independent size, so the dot keeps its
    proportions and stays sharp whatever the screen's scale factor."""
    result = QPixmap(pixmap)
    size = int(result.deviceIndependentSize().width())
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    radius = max(5, size // 7)
    if tone == "news":  # a light ring keeps the blue readable on the dark window and apart from the cyan update dot
        painter.setBrush(theme.color("button.primary.end"))
        painter.setPen(QPen(theme.color("text.primary"), max(1.5, radius / 4)))
    else:
        fill = (
            theme.color("button.action.background") if tone == "update" else QColor(theme.COLORS["decor.metal.brass"])
        )
        painter.setBrush(fill)
        painter.setPen(theme.color("surface.window"))
    centre = QPoint(size - radius - 1 - slot * (2 * radius + 2), radius + 1)
    painter.drawEllipse(centre, radius, radius)
    painter.end()
    return result


def asset_icon(name: str) -> QIcon:
    return QIcon(str(asset("icons", name)))


STATUS_TONES = {
    Status.NOT_INSTALLED: "",
    Status.UP_TO_DATE: "ok",
    Status.UPDATE_AVAILABLE: "update",
    Status.DOWNLOADING: "busy",
    Status.INSTALLING: "busy",
    Status.ERROR: "error",
    Status.IN_DEVELOPMENT: "dev",
    Status.PLANNED: "dev",
    Status.TEST_INSTALLED: "test",
    Status.UNINSTALLING: "busy",
}
TEST_BUILD_LABEL = "Version de test"


class Label(QLabel):
    """A label that always shows plain text: names coming from GitHub are never interpreted as HTML."""

    def __init__(self, text: str = "", parent: QWidget | None = None, **properties) -> None:
        super().__init__(parent, **properties)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setText(text)


class HelpBubble(QPushButton):
    """A small round « ? » that opens a bullet list of what is possible; hidden while it has nothing to say."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("?", parent)
        self.setObjectName("helpBubble")
        self.setFixedSize(20, 20)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._title = ""
        self._bullets: tuple[str, ...] = ()
        self.popup: QFrame | None = None
        self.clicked.connect(self.open_popup)
        self.hide()

    def set_content(self, title: str, bullets) -> None:
        self._title, self._bullets = title, tuple(bullets)
        label = f"Ce que fait {title}" if title else "Ce qu'il est possible de faire"
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setVisible(bool(self._bullets))

    def open_popup(self) -> None:
        if not self._bullets:
            return
        popup = QFrame(self, Qt.WindowType.Popup)
        popup.setObjectName("helpPopup")
        popup.setMaximumWidth(380)
        layout = QVBoxLayout(popup)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)
        heading = Label(f"Ce que fait {self._title}" if self._title else "Ce qu'il est possible de faire")
        heading.setObjectName("fieldValue")
        layout.addWidget(heading)
        for bullet in self._bullets:
            line = Label(f"•  {bullet}")
            line.setObjectName("muted")
            line.setWordWrap(True)
            layout.addWidget(line)
        popup.setFixedWidth(340)
        popup.adjustSize()
        spot = self.mapToGlobal(QPoint(0, self.height() + 4))
        screen = self.screen().availableGeometry()
        spot.setX(max(screen.left(), min(spot.x(), screen.right() - popup.width())))
        if spot.y() + popup.height() > screen.bottom():  # no room below: above the bubble
            spot.setY(self.mapToGlobal(QPoint(0, 0)).y() - popup.height() - 4)
        popup.move(spot)
        popup.show()
        self.popup = popup


class FavoriteButton(QPushButton):
    """The star of an application: empty while it is not a favourite, filled in brass gold once it is.

    Drawn at runtime at twice its size, so it stays sharp at every Windows scale. It only says what was asked
    (``toggled_by_user``): the controller decides, and the star follows the application's view.
    """

    toggled_by_user = Signal()

    def __init__(self, size: int = 26, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("favoriteStar")
        self.setFixedSize(size, size)
        self.setIconSize(QSize(size - 8, size - 8))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._outline = line_icon("star", "text.secondary", 64)
        self._filled = line_icon("star-filled", "decor.metal.brass", 64)
        self.favorite = False
        self.clicked.connect(self.toggled_by_user)
        self.set_favorite(False)

    def set_favorite(self, favorite: bool, name: str = "") -> None:
        self.favorite = favorite
        self.setIcon(self._filled if favorite else self._outline)
        tip = "Retirer des favoris" if favorite else "Ajouter aux favoris"
        tip += f" : {name}" if name else ""
        self.setToolTip(tip)
        self.setAccessibleName(tip)


class Chip(Label):
    def __init__(self, text: str = "", tone: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("chip")
        self.set_tone(tone)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    def set_tone(self, tone: str) -> None:
        self.setProperty("tone", tone)
        self.style().unpolish(self)
        self.style().polish(self)


def status_text(view: AppView) -> str:
    status = view.status
    if status is Status.DOWNLOADING and view.task and view.task.fraction is not None:
        return f"Téléchargement {view.task.fraction:.0%}".replace("%", " %")
    return status.value


class Banner(QFrame):
    """Transient message strip at the top of the main area."""

    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("panel")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 8, 8)
        self.label = Label()
        self.label.setWordWrap(True)
        close = QPushButton("×")
        close.setObjectName("link")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setToolTip("Fermer")
        close.clicked.connect(self.hide)
        layout.addWidget(self.label, 1)
        layout.addWidget(close)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self.hide()

    def show_message(self, level: str, text: str) -> None:
        self.label.setText(text)
        self.label.setObjectName("warning" if level == "error" else "accent")
        self.label.style().unpolish(self.label)
        self.label.style().polish(self.label)
        self.show()
        self._timer.start(9000 if level == "error" else 5000)


class OceanBackground(QWidget):
    """The charter's pixel-art ocean, darkened so text stays readable (Shrimp'It / Narwhave background)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("root")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._image: QPixmap | None = None  # decoded at the first paint: a tray-started window never pays for it
        self._scaled: QPixmap | None = None

    def resizeEvent(self, event) -> None:
        self._scaled = None
        super().resizeEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme.color("surface.window"))
        if self._image is None:
            self._image = QPixmap(str(asset("backgrounds", "ocean.png")))
        if not self._image.isNull():
            if self._scaled is None or self._scaled.size() != self.size():
                self._scaled = self._image.scaled(
                    self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.FastTransformation
                )
            painter.setOpacity(0.35)
            x = (self.width() - self._scaled.width()) // 2
            y = (self.height() - self._scaled.height()) // 2
            painter.drawPixmap(x, y, self._scaled)
            painter.setOpacity(1)
        overlay = QColor(theme.color("surface.window"))
        overlay.setAlpha(150)
        painter.fillRect(self.rect(), overlay)
        painter.end()


def line_icon(name: str, colour: str = "text.accent", size: int = 32) -> QIcon:
    """Small line pictograms in the charter colours (same family as Narwhave's icons): folder, shortcut,
    external link, trash… Drawn at runtime, so no extra asset file is needed."""
    pixmap = _pictogram(name, colour, size)
    icon = QIcon(pixmap)
    icon.addPixmap(pixmap, QIcon.Mode.Disabled)
    return icon


def _pictogram(name: str, colour: str, size: int) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(theme.color(colour), size / 13)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    s = size / 32

    def stroke(*points: tuple[int, int]) -> None:
        painter.drawPolyline([QPointF(x * s, y * s) for x, y in points])

    if name == "folder":
        path = QPainterPath()
        path.moveTo(4 * s, 9 * s)
        path.lineTo(12 * s, 9 * s)
        path.lineTo(15 * s, 12 * s)
        path.lineTo(28 * s, 12 * s)
        path.lineTo(28 * s, 25 * s)
        path.lineTo(4 * s, 25 * s)
        path.closeSubpath()
        painter.drawPath(path)
    elif name == "shortcut":
        painter.drawRoundedRect(4 * s, 8 * s, 18 * s, 18 * s, 3 * s, 3 * s)
        painter.drawLine(QPoint(int(13 * s), int(19 * s)), QPoint(int(27 * s), int(5 * s)))
        painter.drawLine(QPoint(int(19 * s), int(5 * s)), QPoint(int(27 * s), int(5 * s)))
        painter.drawLine(QPoint(int(27 * s), int(5 * s)), QPoint(int(27 * s), int(13 * s)))
    elif name == "github":
        painter.drawEllipse(QRect(int(5 * s), int(5 * s), int(22 * s), int(22 * s)))
        painter.drawLine(QPoint(int(5 * s), int(16 * s)), QPoint(int(27 * s), int(16 * s)))
        painter.drawEllipse(QRect(int(11 * s), int(5 * s), int(10 * s), int(22 * s)))
    elif name == "page":
        painter.drawRoundedRect(4 * s, 5 * s, 24 * s, 22 * s, 3 * s, 3 * s)
        painter.drawLine(QPoint(int(4 * s), int(12 * s)), QPoint(int(28 * s), int(12 * s)))
        painter.drawLine(QPoint(int(9 * s), int(18 * s)), QPoint(int(23 * s), int(18 * s)))
        painter.drawLine(QPoint(int(9 * s), int(22 * s)), QPoint(int(17 * s), int(22 * s)))
    elif name == "more":
        painter.setBrush(theme.color(colour))
        for x in (8, 16, 24):
            painter.drawEllipse(QRect(int((x - 2) * s), int(14 * s), int(4 * s), int(4 * s)))
    elif name == "close":
        painter.drawLine(QPoint(int(10 * s), int(10 * s)), QPoint(int(22 * s), int(22 * s)))
        painter.drawLine(QPoint(int(22 * s), int(10 * s)), QPoint(int(10 * s), int(22 * s)))
    elif name == "trash":
        painter.drawLine(QPoint(int(6 * s), int(9 * s)), QPoint(int(26 * s), int(9 * s)))
        painter.drawLine(QPoint(int(13 * s), int(5 * s)), QPoint(int(19 * s), int(5 * s)))
        path = QPainterPath()
        path.moveTo(9 * s, 9 * s)
        path.lineTo(10 * s, 27 * s)
        path.lineTo(22 * s, 27 * s)
        path.lineTo(23 * s, 9 * s)
        painter.drawPath(path)
        painter.drawLine(QPoint(int(14 * s), int(13 * s)), QPoint(int(14 * s), int(23 * s)))
        painter.drawLine(QPoint(int(18 * s), int(13 * s)), QPoint(int(18 * s), int(23 * s)))
    elif name == "mascot":  # a sparkle, as next to the mascots
        stroke((16, 4), (19, 13), (28, 16), (19, 19), (16, 28), (13, 19), (4, 16), (13, 13), (16, 4))
    elif name == "notes":  # a sheet with lines
        painter.drawRoundedRect(QRectF(7 * s, 4 * s, 18 * s, 24 * s), 3 * s, 3 * s)
        for y in (11, 16, 21):
            stroke((12, y), (20, y))
    elif name in ("star", "star-filled"):  # five points: outer radius 13, inner 5.4, centred a little low
        path = QPainterPath()
        for index in range(10):
            angle = -math.pi / 2 + index * math.pi / 5
            radius = (13 if index % 2 == 0 else 5.4) * s
            point = QPointF(16 * s + radius * math.cos(angle), 17 * s + radius * math.sin(angle))
            if index == 0:
                path.moveTo(point)
            else:
                path.lineTo(point)
        path.closeSubpath()
        if name == "star-filled":
            painter.setBrush(theme.color(colour))
        painter.drawPath(path)
    elif name == "refresh":
        painter.drawArc(QRectF(7 * s, 7 * s, 18 * s, 18 * s), 40 * 16, 300 * 16)
        stroke((23, 5), (23, 11), (17, 11))
    elif name == "chevron-down":
        stroke((9, 13), (16, 20), (23, 13))
    elif name == "chevron-right":
        stroke((13, 9), (20, 16), (13, 23))
    elif name == "claude-code":  # a terminal
        painter.drawRoundedRect(QRectF(3 * s, 6 * s, 26 * s, 20 * s), 3 * s, 3 * s)
        stroke((8, 12), (13, 16), (8, 20))
        stroke((16, 21), (23, 21))
    elif name == "claude-desktop":  # a window
        painter.drawRoundedRect(QRectF(3 * s, 6 * s, 26 * s, 20 * s), 3 * s, 3 * s)
        stroke((3, 12), (29, 12))
        stroke((8, 9), (9, 9))
    elif name == "codex":  # code
        stroke((10, 9), (3, 16), (10, 23))
        stroke((22, 9), (29, 16), (22, 23))
        stroke((19, 7), (13, 25))
    elif name == "antigravity":  # lifting off
        stroke((8, 15), (16, 7), (24, 15))
        stroke((8, 23), (16, 15), (24, 23))
    elif name == "grok":  # building blocks
        for x, y in ((11, 5), (4, 18), (18, 18)):
            painter.drawRoundedRect(QRectF(x * s, y * s, 10 * s, 9 * s), 2 * s, 2 * s)
    elif name == "other":
        stroke((16, 7), (16, 25))
        stroke((7, 16), (25, 16))
    painter.end()
    return pixmap


def button(text: str, object_name: str = "") -> QPushButton:
    result = QPushButton(text)
    result.setObjectName(object_name)
    result.setCursor(Qt.CursorShape.PointingHandCursor)
    return result


def refresh_button(what: str) -> QPushButton:
    """The round arrow; what it refreshes shows on hover."""
    result = button("", "manage")
    result.setIcon(line_icon("refresh", "text.primary"))
    result.setIconSize(QSize(20, 20))
    result.setFixedSize(34, 30)
    result.setToolTip(what)
    result.setAccessibleName(what)
    return result


def title(text: str) -> Label:
    label = Label(text)
    label.setObjectName("section")
    label.setWordWrap(True)
    return label


def flow(*controls: QWidget) -> QWidget:
    """A row of actions that wraps on narrow windows."""
    host = QWidget()
    layout = FlowLayout(host, spacing=14, grid=False)
    layout.setContentsMargins(0, 0, 0, 0)
    for control in controls:
        layout.addWidget(control)
    return host


def split_row(left: list[QWidget], right: list[QWidget]) -> QWidget:
    """Two groups on one line, the second against the right edge; it goes below on narrow windows."""
    host = QWidget()
    outer = FlowLayout(host, spacing=14, grid=False, apart=True)
    outer.setContentsMargins(0, 0, 0, 0)
    for controls in (left, right):
        group = QWidget()
        row = QHBoxLayout(group)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        for control in controls:
            row.addWidget(control)
        outer.addWidget(group)
    return host


def clear(layout) -> None:
    """Remove and delete every widget of a box layout."""
    while layout.count():
        widget = layout.takeAt(0).widget()
        if widget is not None:
            widget.hide()
            widget.deleteLater()


def breakable(text: str) -> str:
    """A long path may wrap after its separators instead of widening the window."""
    return text.replace("\\", "\\\u200b").replace("/", "/\u200b")


class SuggestionBar(QFrame):
    """A discreet, non-blocking proposal under the banner; it stays until the user answers."""

    accepted = Signal()
    snoozed = Signal()
    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("panel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(8)
        self.heading = Label()
        self.heading.setObjectName("accent")
        self.heading.setWordWrap(True)
        self.text = Label()
        self.text.setObjectName("muted")
        self.text.setWordWrap(True)
        self.accept_button = button("Découvrir", "accent")
        later = button("Plus tard")
        never = button("Ne plus afficher", "link")
        for control, signal in (
            (self.accept_button, self.accepted),
            (later, self.snoozed),
            (never, self.dismissed),
        ):
            control.clicked.connect(lambda _=False, signal=signal: (self.hide(), signal.emit()))
        for widget in (self.heading, self.text, flow(self.accept_button, later, never)):
            layout.addWidget(widget)
        self.hide()

    def propose(self, heading: str, text: str, accept_label: str) -> None:
        self.heading.setText(heading)
        self.text.setText(text)
        self.accept_button.setText(accept_label)
        self.show()
