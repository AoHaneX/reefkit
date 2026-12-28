"""Left icon rail: brand, history buttons, home and ReefKit Tools, one button per application, settings."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QDrag, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from reefkit_launcher.core.library import AppView
from reefkit_launcher.core.mascots import LAUNCHER_ICON, MascotVariant
from reefkit_launcher.core.tools import TOOL_ID
from reefkit_launcher.paths import asset
from reefkit_launcher.ui import theme
from reefkit_launcher.ui.mascot_effects import MascotLabel
from reefkit_launcher.ui.navigation import Route
from reefkit_launcher.ui.widgets import app_pixmap, asset_icon, badge_dot, icon_epoch, icon_image

ICON_SIZE = 40
COLUMN = theme.NAV_HEIGHT + 8  # width of a rail button; the logo and history buttons line up on it
DRAG_MIME = "application/x-reefkit-app"


def _rail_button(icon: QIcon, tooltip: str) -> QToolButton:
    button = QToolButton()
    button.setObjectName("rail")
    button.setIcon(icon)
    button.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
    button.setFixedSize(COLUMN, COLUMN)
    button.setCheckable(True)
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


class AppRailItem(QWidget):
    """One application in the rail (its button), the unit that is dragged to reorder the rail."""

    def __init__(self, app_id: str, button: QToolButton, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.app_id = app_id
        self.button = button
        size = button.width()
        self.setFixedSize(size + 12, size + 2)
        button.setParent(self)
        button.move(6, 1)


class _DragStarter(QObject):
    """Starts a drag from an app button once the mouse moved past the platform threshold.

    Below the threshold the press stays an ordinary click (navigation); a right click opens the menu.
    """

    def __init__(self, sidebar: Sidebar) -> None:
        super().__init__(sidebar)
        self.sidebar = sidebar
        self.origin: QPoint | None = None

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self.origin = event.position().toPoint()
        elif event.type() == QEvent.Type.MouseButtonRelease:
            self.origin = None
        elif (
            event.type() == QEvent.Type.MouseMove
            and self.origin is not None
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            distance = (event.position().toPoint() - self.origin).manhattanLength()
            if distance >= QApplication.startDragDistance():
                self.origin = None
                item = watched.parent()
                if isinstance(item, AppRailItem):
                    watched.setDown(False)
                    self.sidebar.start_drag(item)
                    return True
        return False


class _AppsHost(QWidget):
    """Container of the app items: accepts drops and draws the insertion line."""

    def __init__(self, sidebar: Sidebar) -> None:
        super().__init__()
        self.sidebar = sidebar
        self.setAcceptDrops(True)
        self.indicator = QFrame(self)
        self.indicator.setObjectName("dropIndicator")
        self.indicator.setFixedHeight(3)
        self.indicator.hide()

    def _accepts(self, event) -> bool:
        return event.mimeData().hasFormat(DRAG_MIME)

    def dragEnterEvent(self, event) -> None:
        if self._accepts(event):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if not self._accepts(event):
            return
        event.acceptProposedAction()
        _index, y = self.sidebar.drop_target(event.position().toPoint().y())
        self.indicator.setGeometry(4, max(0, y - 2), self.width() - 8, 3)
        self.indicator.show()
        self.indicator.raise_()
        self.sidebar.apps_scroll.ensureVisible(0, event.position().toPoint().y(), 0, 24)

    def dragLeaveEvent(self, event) -> None:
        self.indicator.hide()

    def dropEvent(self, event) -> None:
        self.indicator.hide()
        if not self._accepts(event):
            return
        app_id = bytes(event.mimeData().data(DRAG_MIME)).decode("utf-8")
        index, _ = self.sidebar.drop_target(event.position().toPoint().y())
        event.acceptProposedAction()
        self.sidebar.drop(app_id, index)


class Sidebar(QFrame):
    navigate = Signal(object)  # Route
    back = Signal()
    forward = Signal()
    reordered = Signal(list)  # app ids in their new order
    menu_requested = Signal(str, QPoint)  # app id, global position
    update_check_requested = Signal()  # the logo was clicked and is spinning

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setFixedWidth(theme.SIDEBAR_WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 14, 10, 14)
        layout.setSpacing(8)

        # Official ReefKit logo (assets/brand/reefkit-logo.png) or the mascot variant the user chose, scaled once for
        # the screen's pixel ratio. A click plays its effect, and checks for updates, whatever the mascot.
        self.brand = brand = MascotLabel()
        brand.setObjectName("brandLogo")
        brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand.setToolTip("ReefKit")
        brand.setAccessibleName("ReefKit")
        if not self.set_brand(None):
            brand.setText("Reef\nKit")
            brand.setObjectName("brand")
        brand.played.connect(lambda _effect: self.update_check_requested.emit())
        layout.addWidget(brand)
        rule = QFrame()
        rule.setObjectName("metalRule")
        layout.addWidget(rule)

        history = QHBoxLayout()
        history.setSpacing(4)
        history.addStretch()
        self.back_button = QToolButton()
        self.forward_button = QToolButton()
        for button, text, tip, signal in (
            (self.back_button, "‹", "Retour (Alt+Gauche)", self.back),
            (self.forward_button, "›", "Suivant (Alt+Droite)", self.forward),
        ):
            button.setObjectName("historyButton")
            button.setText(text)
            button.setToolTip(tip)
            button.setAccessibleName(tip)
            button.setFixedSize((COLUMN - 4) // 2, 30)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(signal)
            history.addWidget(button)
        history.addStretch()
        layout.addLayout(history)

        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.home = _rail_button(asset_icon("home.png"), "Accueil — Bibliothèque")
        self.home.clicked.connect(lambda: self.navigate.emit(Route.library()))
        self.group.addButton(self.home)
        layout.addWidget(self.home, 0, Qt.AlignmentFlag.AlignHCenter)
        # ReefKit Tools: a part of the suite, not one of the applications. Fixed: outside the scrolling,
        # draggable list, and present whether it is installed or not.
        self.tools = _rail_button(QIcon(), "ReefKit Tools")
        self.tools.clicked.connect(lambda: self.navigate.emit(Route.tools()))
        self.group.addButton(self.tools)
        layout.addWidget(self.tools, 0, Qt.AlignmentFlag.AlignHCenter)
        self.tools.hide()  # until the catalogue is known to describe it

        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.HLine)
        separator.setStyleSheet(f"color: {theme.COLORS['border.panel']};")
        layout.addWidget(separator)

        self.apps_scroll = QScrollArea()
        self.apps_scroll.setWidgetResizable(True)
        self.apps_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.apps_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # A scrollbar would push the applications off the column; the wheel still scrolls.
        self.apps_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = _AppsHost(self)
        self.apps_host = host
        self.apps_layout = QVBoxLayout(host)
        self.apps_layout.setContentsMargins(0, 0, 0, 0)
        self.apps_layout.setSpacing(6)
        self.apps_layout.addStretch()
        self.apps_scroll.setWidget(host)
        layout.addWidget(self.apps_scroll, 1)
        self.app_buttons: dict[str, QToolButton] = {}
        self.app_items: dict[str, AppRailItem] = {}
        self.order: list[str] = []
        self.installed: set[str] = set()
        self._drag_starter = _DragStarter(self)

        self.settings = _rail_button(asset_icon("settings.png"), "Paramètres")
        self.settings.setIconSize(QSize(36, 36))  # the gear fills more of its picture than the other icons
        self.settings.clicked.connect(lambda: self.navigate.emit(Route.settings()))
        self.group.addButton(self.settings)
        layout.addWidget(self.settings, 0, Qt.AlignmentFlag.AlignHCenter)

    def set_brand(self, variant: MascotVariant | None) -> bool:
        """Show ``variant`` (``None``: the official logo) as the logo's mascot; ``False`` if no picture is found."""
        icon = variant.icon if variant and not variant.official else None
        side = COLUMN + 4
        ratio = self.devicePixelRatioF() or 1.0
        image = icon_image(icon) if icon and icon != LAUNCHER_ICON else None
        logo = QPixmap.fromImage(image) if image is not None else QPixmap(str(asset("brand", "reefkit-logo.png")))
        if logo.isNull():
            return False
        scaled = logo.scaled(
            int(side * ratio),
            int(side * ratio),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(ratio)
        self.brand.set_mascot(scaled, variant.id if variant else "reefkit/default")
        self.brand.setFixedHeight(side)
        return True

    def set_history(self, can_back: bool, can_forward: bool) -> None:
        self.back_button.setEnabled(can_back)
        self.forward_button.setEnabled(can_forward)

    def set_tool(self, view: AppView | None) -> None:
        self.tools.setVisible(view is not None)
        if view is None:
            return
        pixmap = app_pixmap(view.app, ICON_SIZE * 2, icon=view.mascot_icon)
        tip = view.app.display_name
        if view.update_available and view.resolved:
            pixmap = badge_dot(pixmap)
            tip += f" — mise à jour {view.resolved.version} disponible"
        if view.news:
            pixmap = badge_dot(pixmap, "news", slot=int(view.update_available))
            tip += f"\n{view.news}"
        self.tools.setIcon(QIcon(pixmap))
        self.tools.setToolTip(tip)

    def set_apps(self, views: list[AppView]) -> None:
        """Show ``views`` in this order (the controller applies the user's saved order)."""
        wanted = [view.app.id for view in views]
        for app_id in list(self.app_items):
            if app_id not in wanted:
                item = self.app_items.pop(app_id)
                self.group.removeButton(self.app_buttons.pop(app_id))
                item.deleteLater()
        for index, view in enumerate(views):
            item = self.app_items.get(view.app.id)
            if item is None:
                app_id = view.app.id
                button = _rail_button(QIcon(), view.app.display_name)
                button.clicked.connect(lambda _=False, app_id=app_id: self.navigate.emit(Route.app(app_id)))
                button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                button.customContextMenuRequested.connect(
                    lambda pos, app_id=app_id, b=button: self.menu_requested.emit(app_id, b.mapToGlobal(pos))
                )
                button.installEventFilter(self._drag_starter)
                item = AppRailItem(app_id, button)
                self.group.addButton(button)
                self.app_buttons[app_id] = button
                self.app_items[app_id] = item
            self.apps_layout.removeWidget(item)
            self.apps_layout.insertWidget(index, item, 0, Qt.AlignmentFlag.AlignHCenter)
            self.update_app(view)
        self.order = wanted
        self.installed = {view.app.id for view in views if view.installed}

    # --- drag and drop ---------------------------------------------------------------------------------

    def drop_target(self, y: int) -> tuple[int, int]:
        """Insertion index for a drop at ``y`` (host coordinates) and the y of the insertion line."""
        items = [self.app_items[app_id] for app_id in self.order if app_id in self.app_items]
        for index, item in enumerate(items):
            geometry = item.geometry()
            if y < geometry.center().y():
                return index, geometry.top() - 3
        last = items[-1].geometry().bottom() + 3 if items else 0
        return len(items), last

    def start_drag(self, item: AppRailItem) -> None:
        mime = QMimeData()
        mime.setData(DRAG_MIME, item.app_id.encode("utf-8"))
        drag = QDrag(item)
        drag.setMimeData(mime)
        drag.setPixmap(item.button.icon().pixmap(QSize(ICON_SIZE, ICON_SIZE)))
        drag.setHotSpot(QPoint(ICON_SIZE // 2, ICON_SIZE // 2))
        fade = QGraphicsOpacityEffect(item)
        fade.setOpacity(0.35)  # the item being moved stays visible but faded
        item.setGraphicsEffect(fade)
        try:
            drag.exec(Qt.DropAction.MoveAction)  # Escape or a drop elsewhere cancels: order unchanged
        finally:
            item.setGraphicsEffect(None)
            self.apps_host.indicator.hide()

    def drop(self, app_id: str, index: int) -> None:
        """Move ``app_id`` before the item at ``index`` (indices of the order *before* the move)."""
        if app_id not in self.order:
            return
        current = self.order.index(app_id)
        target = index - 1 if index > current else index
        # Installed and not-installed applications are two groups: a drop stays inside the item's own group.
        group = [i for i, item in enumerate(self.order) if (item in self.installed) == (app_id in self.installed)]
        target = max(group[0], min(target, group[-1]))
        if target == current:
            return
        order = [item for item in self.order if item != app_id]
        order.insert(max(0, min(target, len(order))), app_id)
        self.reordered.emit(order)

    def update_app(self, view: AppView) -> None:
        if view.app.id == TOOL_ID:
            self.set_tool(view)
        button = self.app_buttons.get(view.app.id)
        if button is None:
            return
        # Not installed (whatever its status): greyed in the rail, still clickable and reorderable.
        name = view.app.display_name
        flags = (view.greyed, view.installed, view.update_available, view.notes_unseen, bool(view.news))
        look = (icon_epoch(), view.mascot_icon, name, *flags)
        if look != getattr(button, "_look", None):  # a progress tick leaves the icon as it is
            button._look = look
            pixmap = app_pixmap(
                view.app, ICON_SIZE * 2, greyed=view.greyed or not view.installed, icon=view.mascot_icon
            )
            if view.update_available:
                pixmap = badge_dot(pixmap)
            elif view.notes_unseen:
                pixmap = badge_dot(pixmap, "new")
            if view.news:
                pixmap = badge_dot(pixmap, "news", slot=int(view.update_available or view.notes_unseen))
            button.setIcon(QIcon(pixmap))
        tip = view.app.display_name
        if view.update_available and view.resolved:
            tip += f" — mise à jour {view.resolved.version} disponible"
        elif view.greyed and not view.installed:
            tip += f" — {view.app.status.label.lower()}"
        elif not view.installed:
            tip += " — non installée"
        if view.news:
            tip += f"\n{view.news}"
        button.setToolTip(tip)

    def select(self, route: Route) -> None:
        if route.page == "library":
            target = self.home
        elif route.page == "settings":
            target = self.settings
        elif route.page == "tools":
            target = self.tools
        else:
            target = self.app_buttons.get(route.app_id or "")
        if target is None:
            checked = self.group.checkedButton()
            if checked:
                self.group.setExclusive(False)
                checked.setChecked(False)
                self.group.setExclusive(True)
            return
        target.setChecked(True)
        if route.page == "app":
            self.apps_scroll.ensureWidgetVisible(target)
