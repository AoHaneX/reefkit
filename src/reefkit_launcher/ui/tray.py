"""Windows notification-area icon and menu."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from reefkit_launcher import APP_NAME


class Tray(QSystemTrayIcon):
    open_requested = Signal()
    check_requested = Signal()
    quit_requested = Signal()

    def __init__(self, icon: QIcon, parent: QObject | None = None) -> None:
        super().__init__(icon, parent)
        self.setToolTip(APP_NAME)
        menu = QMenu()
        self._menu = menu  # QSystemTrayIcon does not take ownership of its menu
        open_action = QAction("Ouvrir ReefKit", menu)
        open_action.triggered.connect(self.open_requested)
        check_action = QAction("Vérifier les mises à jour", menu)
        check_action.triggered.connect(self.check_requested)
        quit_action = QAction("Quitter ReefKit", menu)
        quit_action.triggered.connect(self.quit_requested)
        menu.addAction(open_action)
        menu.addAction(check_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        menu.setDefaultAction(open_action)
        self.setContextMenu(menu)
        self.activated.connect(self._activated)
        self.messageClicked.connect(self.open_requested)
        if self.isSystemTrayAvailable():
            self.show()

    def _activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.open_requested.emit()

    def set_update_count(self, count: int) -> None:
        self.setToolTip(f"{APP_NAME} — {count} mise(s) à jour disponible(s)" if count else APP_NAME)

    def notify(self, title: str, text: str) -> None:
        if self.isVisible() and self.supportsMessages():
            self.showMessage(title, text, self.icon(), 8000)
