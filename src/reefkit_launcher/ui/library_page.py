"""Home page: the application grid with filters and search."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QContextMenuEvent, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from reefkit_launcher.core.library import AppView, Filter, Status, apply_filter
from reefkit_launcher.ui.controller import Controller
from reefkit_launcher.ui.tool_panel import KIND_LABEL
from reefkit_launcher.ui.widgets import (
    STATUS_TONES,
    TEST_BUILD_LABEL,
    Chip,
    FavoriteButton,
    FlowLayout,
    HelpBubble,
    Label,
    app_pixmap,
    badge_dot,
    icon_epoch,
    status_text,
)

TILE_WIDTH, TILE_HEIGHT, ICON = 196, 246, 112


class AppTile(QFrame):
    activated = Signal(str)
    menu_requested = Signal(str, QPoint)
    favorite_toggled = Signal(str)

    def __init__(self, view: AppView, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("tile")
        self.setFixedSize(TILE_WIDTH, TILE_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 16, 14, 14)
        layout.setSpacing(8)
        self.icon = Label(alignment=Qt.AlignmentFlag.AlignCenter)
        self.icon.setFixedHeight(ICON + 4)
        self.name = Label(alignment=Qt.AlignmentFlag.AlignCenter)
        self.name.setObjectName("tileName")
        self.name.setWordWrap(True)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        chips.addStretch()
        self.chip = Chip()
        self.new_chip = Chip("Nouveau", "new")
        chips.addWidget(self.chip)
        chips.addWidget(self.new_chip)
        chips.addStretch()
        # Developer mode only: a verified test build exists (second row, the tile is narrow).
        test_row = QHBoxLayout()
        test_row.addStretch()
        self.test_chip = Chip(TEST_BUILD_LABEL, "test")
        test_row.addWidget(self.test_chip)
        self.kind_chip = Chip(KIND_LABEL)  # a GUI-less tool, in the same narrow row
        test_row.addWidget(self.kind_chip)
        test_row.addStretch()
        layout.addWidget(self.icon)
        layout.addWidget(self.name)
        layout.addStretch()
        layout.addLayout(chips)
        layout.addLayout(test_row)
        self.app_id = view.app.id
        # Mirror the favorite star without shifting the centered status row.
        self.help = HelpBubble(self)
        self.help.move(9, 9)
        # The star floats over the corner: empty ones only show while the tile is hovered or focused.
        self.star = FavoriteButton(26, self)
        self.star.move(TILE_WIDTH - 26 - 6, 6)
        self.star.toggled_by_user.connect(lambda: self.favorite_toggled.emit(self.app_id))
        self._hovered = False
        self.update_view(view)

    def update_view(self, view: AppView) -> None:
        # A progress tick only moves the chip text: the icon and the style depend on these four values.
        look = (
            icon_epoch(),
            view.mascot_icon,
            view.app.display_name,
            view.greyed,
            view.update_available,
            view.installed,
            bool(view.news),
        )
        if look != getattr(self, "_look", None):
            self._look = look
            ratio = self.devicePixelRatioF() or 1.0  # drawn at the screen's density: sharp dots at 125 %, 150 %…
            pixmap = app_pixmap(view.app, round(ICON * ratio), greyed=view.greyed, icon=view.mascot_icon)
            pixmap.setDevicePixelRatio(ratio)
            if view.update_available:
                pixmap = badge_dot(pixmap)
            if view.news:
                pixmap = badge_dot(pixmap, "news", slot=int(view.update_available))
            self.icon.setPixmap(pixmap)
            self.setProperty("greyed", "true" if view.greyed else "false")
            self.style().unpolish(self)
            self.style().polish(self)
            self.name.setProperty("installed", "true" if view.installed else "false")
            self.name.style().unpolish(self.name)
            self.name.style().polish(self.name)
        self.name.setText(view.app.display_name)
        self.chip.setText(status_text(view))
        self.chip.set_tone(STATUS_TONES[view.status])
        self.help.set_content(view.app.display_name, view.app.features)
        self.star.set_favorite(view.favorite, view.app.display_name)
        self._show_star()
        self.new_chip.setVisible(view.notes_unseen)
        self.kind_chip.setVisible(view.app.is_tool)
        self.test_chip.setVisible(view.test_build and view.task is None and view.status is not Status.TEST_INSTALLED)
        tip = f"{view.app.display_name} — {view.status.value}"
        if view.app.is_tool:
            tip += f"\n{KIND_LABEL} : installé par ReefKit, jamais lancé"
        if view.greyed:
            tip += "\nCliquez pour voir la fiche."
        if view.installation and view.installation.version:
            tip += f"\nVersion installée : {view.installation.version}"
        if view.latest_version:
            tip += f"\nDernière version : {view.latest_version}"
        if view.news:
            tip += f"\n{view.news}"
        self.setToolTip(tip)
        self.setAccessibleName(f"{view.app.display_name}, {view.status.value}")

    def _show_star(self) -> None:
        self.star.setVisible(self.star.favorite or self._hovered or self.hasFocus() or self.star.hasFocus())

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self._show_star()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self._show_star()

    def event(self, event) -> bool:
        if event.type() in (event.Type.HoverEnter, event.Type.HoverLeave):
            self._hovered = event.type() == event.Type.HoverEnter
            self._show_star()
            self.setProperty("hover", "true" if self._hovered else "false")
            self.style().unpolish(self)
            self.style().polish(self)
        return super().event(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.activated.emit(self.app_id)
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self.menu_requested.emit(self.app_id, event.globalPos())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.activated.emit(self.app_id)
            return
        super().keyPressEvent(event)


class LibraryPage(QWidget):
    open_app = Signal(str)
    menu_requested = Signal(str, QPoint)

    def __init__(self, controller: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.filter = Filter.ALL
        self.tiles: dict[str, AppTile] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 20)
        root.setSpacing(16)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = Label("Bibliothèque")
        title.setObjectName("pageTitle")
        self.subtitle = Label()
        self.subtitle.setObjectName("muted")
        titles.addWidget(title)
        titles.addWidget(self.subtitle)
        header.addLayout(titles, 1)
        self.refresh = QPushButton("Vérifier les mises à jour")
        self.refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh.clicked.connect(lambda: controller.check_updates(manual=True))
        header.addWidget(self.refresh, 0, Qt.AlignmentFlag.AlignBottom)
        root.addLayout(header)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.filters = QButtonGroup(self)
        self.filters.setExclusive(True)
        for kind in Filter:
            button = QPushButton(kind.value)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setChecked(kind is Filter.ALL)
            button.clicked.connect(lambda _=False, k=kind: self.set_filter(k))
            self.filters.addButton(button)
            bar.addWidget(button)
        bar.addSpacing(12)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Rechercher une application…")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(360)
        self.search.textChanged.connect(self.populate)
        bar.addWidget(self.search, 1)
        self.favorites_first = QPushButton("Favoris en premier")
        self.favorites_first.setCheckable(True)
        self.favorites_first.setChecked(controller.settings.favorites_first)
        self.favorites_first.setCursor(Qt.CursorShape.PointingHandCursor)
        self.favorites_first.setToolTip("Place les applications favorites avant les autres")
        self.favorites_first.toggled.connect(controller.set_favorites_first)
        bar.addWidget(self.favorites_first)
        bar.addStretch()
        root.addLayout(bar)

        self.loading = QProgressBar()
        self.loading.setRange(0, 0)
        self.loading.setFixedWidth(220)
        self.loading_label = Label("Vérification des mises à jour…")
        self.loading_label.setObjectName("muted")
        loading_row = QHBoxLayout()
        loading_row.addWidget(self.loading_label)
        loading_row.addWidget(self.loading)
        loading_row.addStretch()
        root.addLayout(loading_row)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.grid_host = QWidget()
        self.grid = FlowLayout(self.grid_host, spacing=18)
        self.grid.setContentsMargins(2, 4, 2, 4)
        self.scroll.setWidget(self.grid_host)
        self.content = QStackedWidget()
        self.content.addWidget(self.scroll)
        root.addWidget(self.content, 1)

        self.empty = QFrame()
        self.empty.setObjectName("panel")
        empty_layout = QVBoxLayout(self.empty)
        empty_layout.setContentsMargins(*([24] * 4))
        self.empty_label = Label(alignment=Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setWordWrap(True)
        self.empty_label.setObjectName("muted")
        reset = QPushButton("Afficher toutes les applications")
        reset.clicked.connect(self.reset_filters)
        empty_layout.addWidget(self.empty_label)
        empty_layout.addWidget(reset, 0, Qt.AlignmentFlag.AlignCenter)
        empty_page = QWidget()
        empty_page_layout = QVBoxLayout(empty_page)
        empty_page_layout.setContentsMargins(0, 4, 0, 0)
        empty_page_layout.addWidget(self.empty)
        empty_page_layout.addStretch()
        self.content.addWidget(empty_page)
        self.empty_page = empty_page

        controller.views_changed.connect(self.populate)
        controller.view_changed.connect(self.update_tile)
        controller.favorites_changed.connect(self.populate)
        controller.checking_changed.connect(self.set_checking)
        self.set_checking(controller.checking)
        self.populate()

    def set_filter(self, kind: Filter) -> None:
        self.filter = kind
        self.populate()

    def reset_filters(self) -> None:
        self.search.clear()
        self.filters.buttons()[0].setChecked(True)
        self.set_filter(Filter.ALL)

    def set_checking(self, checking: bool) -> None:
        self.loading.setVisible(checking)
        self.loading_label.setVisible(checking)
        self.refresh.setEnabled(not checking)
        self.refresh.setText("Vérification…" if checking else "Vérifier les mises à jour")

    def populate(self) -> None:
        views = self.controller.library_views()
        first = self.controller.settings.favorites_first
        if self.favorites_first.isChecked() != first:  # a reset or an import changed it behind the button's back
            self.favorites_first.blockSignals(True)
            self.favorites_first.setChecked(first)
            self.favorites_first.blockSignals(False)
        shown = apply_filter(views, self.filter, self.search.text(), first)
        for app_id in list(self.tiles):
            if app_id not in {view.app.id for view in views}:
                tile = self.tiles.pop(app_id)
                self.grid.removeWidget(tile)
                tile.deleteLater()
        order = [view.app.id for view in shown]
        for view in views:
            tile = self.tiles.get(view.app.id)
            if tile is None:
                tile = AppTile(view, self.grid_host)
                tile.activated.connect(self.open_app)
                tile.favorite_toggled.connect(self.controller.toggle_favorite)
                tile.menu_requested.connect(self.menu_requested)
                self.tiles[view.app.id] = tile
            else:
                tile.update_view(view)
            tile.setVisible(view.app.id in order)
        # Re-insert in display order (FlowLayout lays items out in insertion order).
        for app_id in order:
            self.grid.removeWidget(self.tiles[app_id])
            self.grid.addWidget(self.tiles[app_id])
        self.grid.invalidate()

        installed = sum(1 for view in views if view.installed)
        updates = sum(1 for view in views if view.update_available)
        parts = [f"{len(views)} application(s)", f"{installed} installée(s)"]
        if updates:
            parts.append(f"{updates} mise(s) à jour disponible(s)")
        if self.controller.offline:
            parts.append("hors ligne")
        self.subtitle.setText(" · ".join(parts))

        self.content.setCurrentWidget(self.scroll if shown else self.empty_page)
        if not views:
            self.empty_label.setText("Le catalogue ne contient encore aucune application publiée.")
        elif self.search.text().strip():
            self.empty_label.setText(f"Aucune application ne correspond à « {self.search.text().strip()} ».")
        elif self.filter is Filter.INSTALLED:
            self.empty_label.setText("Aucune application installée pour le moment.")
        elif self.filter is Filter.FAVORITES:
            self.empty_label.setText("Aucun favori pour le moment : cliquez sur l'étoile d'une application.")
        else:
            self.empty_label.setText("Toutes les applications du catalogue sont installées.")

    def update_tile(self, app_id: str) -> None:
        view = self.controller.view(app_id)
        tile = self.tiles.get(app_id)
        if view and tile:
            tile.update_view(view)

    def focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()
