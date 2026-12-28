"""Windows notification-area icon and menu."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from reefkit_launcher import APP_NAME

# What the « Lancer » submenu lists: (application id, name, icon of the mascot in use).
Launcher = tuple[str, str, QIcon]


class Tray(QSystemTrayIcon):
    open_requested = Signal()
    check_requested = Signal()
    quit_requested = Signal()
    launch_requested = Signal(str)  # application id: a favourite picked in the « Lancer » submenu

    def __init__(
        self, icon: QIcon, parent: QObject | None = None, launchers: Callable[[], list[Launcher]] | None = None
    ) -> None:
        super().__init__(icon, parent)
        self.setToolTip(APP_NAME)
        self._launchers = launchers or (lambda: [])
        menu = QMenu()
        menu.setToolTipsVisible(True)  # the greyed-out « Lancer » explains itself
        self._menu = menu  # QSystemTrayIcon does not take ownership of its menu
        open_action = QAction("Ouvrir ReefKit", menu)
        open_action.triggered.connect(self.open_requested)
        check_action = QAction("Vérifier les mises à jour", menu)
        check_action.triggered.connect(self.check_requested)
        quit_action = QAction("Quitter ReefKit", menu)
        quit_action.triggered.connect(self.quit_requested)
        # « Lancer » is filled each time the menu opens: nothing to keep in step with installs and stars.
        self.launch_menu = QMenu("Lancer", menu)
        self.launch_menu.setToolTipsVisible(True)
        self._launch_action = self.launch_menu.menuAction()
        menu.aboutToShow.connect(self.refresh_launchers)
        menu.addAction(open_action)
        menu.addMenu(self.launch_menu)
        menu.addAction(check_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        menu.setDefaultAction(open_action)
        self.setContextMenu(menu)
        self.activated.connect(self._activated)
        self.messageClicked.connect(self.open_requested)
        if self.isSystemTrayAvailable():
            self.show()

    def refresh_launchers(self) -> None:
        """List the launchable favourites; the submenu is greyed out, never hidden, when there are none."""
        self.launch_menu.clear()
        launchers = self._launchers()
        for app_id, name, icon in launchers:
            action = self.launch_menu.addAction(icon, name)
            action.triggered.connect(lambda _=False, key=app_id: self.launch_requested.emit(key))
        self._launch_action.setEnabled(bool(launchers))
        self._launch_action.setToolTip("" if launchers else "Aucun favori installé : ajoutez une étoile à une app.")

    def _activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.open_requested.emit()

    def set_update_count(self, count: int) -> None:
        self.setToolTip(f"{APP_NAME} — {count} mise(s) à jour disponible(s)" if count else APP_NAME)

    def notify(self, title: str, text: str) -> None:
        if self.isVisible() and self.supportsMessages():
            self.showMessage(title, text, self.icon(), 8000)
