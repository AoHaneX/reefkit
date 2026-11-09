"""Left icon rail: brand, history buttons, home, one button per application, settings."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from reefkit_launcher.core.library import AppView
from reefkit_launcher.ui import theme
from reefkit_launcher.ui.navigation import Route
from reefkit_launcher.ui.widgets import app_pixmap, asset_icon, badge_dot

ICON_SIZE = 40


def _rail_button(icon: QIcon, tooltip: str) -> QToolButton:
    button = QToolButton()
    button.setObjectName("rail")
    button.setIcon(icon)
    button.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
    button.setFixedSize(theme.NAV_HEIGHT + 8, theme.NAV_HEIGHT + 8)
    button.setCheckable(True)
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    return button


class Sidebar(QFrame):
    navigate = Signal(object)  # Route
    back = Signal()
    forward = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setFixedWidth(theme.SIDEBAR_WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 14, 10, 14)
        layout.setSpacing(8)

        # No official ReefKit logo exists yet: the wordmark uses the charter title font.
        brand = QLabel("Reef\nKit")
        brand.setObjectName("brand")
        brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand.setToolTip("ReefKit")
        layout.addWidget(brand)
        rule = QFrame()
        rule.setObjectName("metalRule")
        layout.addWidget(rule)

        history = QHBoxLayout()
        history.setSpacing(6)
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
            button.setFixedSize(32, 30)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(signal)
            history.addWidget(button)
        layout.addLayout(history)

        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.home = _rail_button(asset_icon("home.png"), "Accueil — Bibliothèque")
        self.home.clicked.connect(lambda: self.navigate.emit(Route.library()))
        self.group.addButton(self.home)
        layout.addWidget(self.home, 0, Qt.AlignmentFlag.AlignHCenter)

        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.HLine)
        separator.setStyleSheet(f"color: {theme.COLORS['border.panel']};")
        layout.addWidget(separator)

        self.apps_scroll = QScrollArea()
        self.apps_scroll.setWidgetResizable(True)
        self.apps_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.apps_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget()
        self.apps_layout = QVBoxLayout(host)
        self.apps_layout.setContentsMargins(0, 0, 0, 0)
        self.apps_layout.setSpacing(6)
        self.apps_layout.addStretch()
        self.apps_scroll.setWidget(host)
        layout.addWidget(self.apps_scroll, 1)
        self.app_buttons: dict[str, QToolButton] = {}

        self.settings = _rail_button(asset_icon("settings.png"), "Paramètres")
        self.settings.clicked.connect(lambda: self.navigate.emit(Route.settings()))
        self.group.addButton(self.settings)
        layout.addWidget(self.settings, 0, Qt.AlignmentFlag.AlignHCenter)

    def set_history(self, can_back: bool, can_forward: bool) -> None:
        self.back_button.setEnabled(can_back)
        self.forward_button.setEnabled(can_forward)

    def set_apps(self, views: list[AppView]) -> None:
        wanted = [view.app.id for view in views]
        for app_id in list(self.app_buttons):
            if app_id not in wanted:
                button = self.app_buttons.pop(app_id)
                self.group.removeButton(button)
                button.deleteLater()
        for index, view in enumerate(views):
            button = self.app_buttons.get(view.app.id)
            if button is None:
                button = _rail_button(QIcon(), view.app.display_name)
                button.clicked.connect(lambda _=False, app_id=view.app.id: self.navigate.emit(Route.app(app_id)))
                self.group.addButton(button)
                self.app_buttons[view.app.id] = button
            self.apps_layout.removeWidget(button)
            self.apps_layout.insertWidget(index, button, 0, Qt.AlignmentFlag.AlignHCenter)
            self.update_app(view)

    def update_app(self, view: AppView) -> None:
        button = self.app_buttons.get(view.app.id)
        if button is None:
            return
        pixmap = app_pixmap(view.app, ICON_SIZE * 2, greyed=view.greyed)
        if view.update_available:
            pixmap = badge_dot(pixmap)
        elif view.notes_unseen:
            pixmap = badge_dot(pixmap, "new")
        button.setIcon(QIcon(pixmap))
        tip = view.app.display_name
        if view.update_available and view.resolved:
            tip += f" — mise à jour {view.resolved.version} disponible"
        elif view.greyed and not view.installed:
            tip += f" — {view.app.status.label.lower()}"
        elif not view.installed:
            tip += " — non installée"
        button.setToolTip(tip)

    def select(self, route: Route) -> None:
        if route.page == "library":
            target = self.home
        elif route.page == "settings":
            target = self.settings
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
