"""Main window: sidebar + stacked pages, navigation history, tray integration, close behaviour."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, Qt
from PySide6.QtGui import QCloseEvent, QIcon, QKeySequence, QMouseEvent, QShortcut
from PySide6.QtWidgets import QApplication, QHBoxLayout, QMainWindow, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from reefkit_launcher import APP_NAME
from reefkit_launcher.core import tools
from reefkit_launcher.core.tools import TOOL_ID
from reefkit_launcher.paths import is_sandbox
from reefkit_launcher.ui.app_actions import AppActions
from reefkit_launcher.ui.app_page import AppPage
from reefkit_launcher.ui.controller import Controller
from reefkit_launcher.ui.library_page import LibraryPage
from reefkit_launcher.ui.navigation import History, Route
from reefkit_launcher.ui.settings_page import SettingsPage
from reefkit_launcher.ui.sidebar import Sidebar
from reefkit_launcher.ui.tools_page import ToolsPage
from reefkit_launcher.ui.tray import Tray
from reefkit_launcher.ui.widgets import Banner, OceanBackground, SuggestionBar, app_pixmap


class MainWindow(QMainWindow):
    def __init__(self, controller: Controller, icon: QIcon) -> None:
        super().__init__()
        self.controller = controller
        # A sandbox (REEFKIT_HOME) is flagged in the title so it is never mistaken for the real profile.
        self.setWindowTitle(f"{APP_NAME} — bac à sable" if is_sandbox() else APP_NAME)
        self.setWindowIcon(icon)
        self.setMinimumSize(760, 560)
        self.resize(1240, 820)
        self._quitting = False
        self.launcher_handoff: tuple[Path, tuple[str, ...]] | None = None

        root = OceanBackground()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.sidebar = Sidebar()
        layout.addWidget(self.sidebar)
        main = QWidget()
        main_layout = QVBoxLayout(main)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        self.banner = Banner()
        banner_wrap = QHBoxLayout()
        banner_wrap.setContentsMargins(32, 14, 32, 0)
        banner_wrap.addWidget(self.banner)
        self.launcher_update_button = QPushButton()
        self.launcher_update_button.hide()
        self.launcher_update_button.clicked.connect(self._apply_launcher_update)
        banner_wrap.addWidget(self.launcher_update_button)
        main_layout.addLayout(banner_wrap)
        self.suggestion = SuggestionBar()
        self.suggestion_app = ""
        self._suggested = False  # one per session: installing several applications never stacks them
        suggestion_wrap = QVBoxLayout()
        suggestion_wrap.setContentsMargins(32, 0, 32, 0)
        suggestion_wrap.addWidget(self.suggestion)
        main_layout.addLayout(suggestion_wrap)
        self.stack = QStackedWidget()
        main_layout.addWidget(self.stack, 1)
        layout.addWidget(main, 1)

        self.library = LibraryPage(controller)
        self.app_page = AppPage(controller)
        self.settings_page = SettingsPage(controller)
        self.tools_page = ToolsPage(controller)
        for page in (self.library, self.tools_page, self.app_page, self.settings_page):
            self.stack.addWidget(page)

        self.actions = AppActions(controller, self)
        self.app_page.set_actions(self.actions)
        self.tools_page.set_actions(self.actions)
        self.actions.open_app.connect(lambda app_id: self.go(Route.app(app_id)))
        self.library.menu_requested.connect(self.actions.show_menu)
        self.sidebar.menu_requested.connect(self.actions.show_menu)
        self.sidebar.reordered.connect(controller.set_app_order)
        controller.order_changed.connect(self._views_changed)

        self.history = History(Route.library())
        self.library.open_app.connect(lambda app_id: self.go(Route.app(app_id)))
        self.app_page.back_to_library.connect(lambda: self.go(Route.library()))
        self.sidebar.navigate.connect(self.go)
        self.sidebar.back.connect(self.back)
        self.sidebar.update_check_requested.connect(lambda: controller.check_updates(manual=True))
        self.sidebar.set_brand(controller.launcher_mascot())
        controller.launcher_mascot_changed.connect(lambda: self.sidebar.set_brand(controller.launcher_mascot()))
        self.sidebar.forward.connect(self.forward)
        self.settings_page.settings_changed.connect(self._settings_changed)
        self.settings_page.open_app.connect(lambda app_id: self.go(Route.app(app_id)))
        self.app_page.connector_state = self.tools_page.connector_state
        self.app_page.open_tools.connect(self._open_connector)
        self.suggestion.accepted.connect(lambda: self._open_connector(self.suggestion_app))
        self.suggestion.snoozed.connect(self._snooze_suggestion)
        self.suggestion.dismissed.connect(self._dismiss_suggestion)
        controller.first_install.connect(self._first_install)

        controller.views_changed.connect(self._views_changed)
        controller.view_changed.connect(self._view_changed)
        controller.message.connect(self.banner.show_message)
        controller.launcher_update_changed.connect(self._refresh_launcher_update)
        controller.launcher_download_changed.connect(self._refresh_launcher_update)

        QShortcut(QKeySequence(QKeySequence.StandardKey.Back), self, activated=self.back)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Forward), self, activated=self.forward)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Find), self, activated=self._find)
        QShortcut(
            QKeySequence(QKeySequence.StandardKey.Refresh), self, activated=lambda: controller.check_updates(True)
        )

        self.tray = Tray(icon, self, self._tray_launchers)
        self.tray.launch_requested.connect(controller.launch)  # no need to open the window
        self.tray.open_requested.connect(self.bring_to_front)
        self.tray.check_requested.connect(lambda: controller.check_updates(manual=True))
        self.tray.quit_requested.connect(self.quit)
        controller.notify.connect(self.tray.notify)

        if controller.settings.window_geometry:
            self.restoreGeometry(QByteArray.fromBase64(controller.settings.window_geometry.encode("ascii")))
        self._views_changed()
        self._show(self.history.current)
        controller.set_window_visible(False)  # until the first show

    def _tray_launchers(self) -> list[tuple[str, str, QIcon]]:
        return [
            (view.app.id, view.app.display_name, QIcon(app_pixmap(view.app, 32, icon=view.mascot_icon)))
            for view in self.controller.launchable_favorites()
        ]

    # --- navigation ---------------------------------------------------------------------------------

    def go(self, route: Route) -> None:
        if route == Route.app(TOOL_ID):  # it has its own page, not an application's
            route = Route.tools()
        if route.page == "app" and self.controller.view(route.app_id or "") is None:
            route = Route.library()
        self.history.visit(route)
        self._show(route)

    def back(self) -> None:
        route = self.history.back()
        if route:
            self._show(route)

    def forward(self) -> None:
        route = self.history.forward()
        if route:
            self._show(route)

    def _show(self, route: Route) -> None:
        if route.page == "app" and route.app_id:
            self.app_page.show_app(route.app_id)
            self.stack.setCurrentWidget(self.app_page)
        elif route.page == "tools":
            self.stack.setCurrentWidget(self.tools_page)
            self.tools_page.show_page()
        elif route.page == "settings":
            self.settings_page.refresh()
            self.stack.setCurrentWidget(self.settings_page)
        else:
            self.stack.setCurrentWidget(self.library)
        self.sidebar.select(route)
        self.sidebar.set_history(self.history.can_go_back(), self.history.can_go_forward())

    # --- assistant suggestions ------------------------------------------------------------------------

    def _open_connector(self, app_id: str) -> None:
        self.go(Route.tools())
        self.tools_page.show_connector(app_id)

    def _first_install(self, app_id: str, automatic: bool) -> None:
        if automatic:
            return
        settings = self.controller.settings
        if app_id == TOOL_ID:
            self.suggestion.hide()
            if not settings.assistants_offered:
                settings.assistants_offered = True
                self.controller.save_settings()
                self.tools_page.offer_connections()
            return
        kind = tools.suggestion(app_id, self.controller.views, settings, datetime.now())
        if kind is None or self._suggested:
            return
        self._suggested = True
        self.suggestion_app = app_id
        info = tools.connector_info(app_id, self.controller.views)
        if kind == "discover":
            self.suggestion.propose(f"Utilisez {info.name} avec votre assistant IA !", info.pitch, "Découvrir")
        else:
            self.suggestion.propose(
                f"{info.name} est disponible pour vos assistants IA", f"À autoriser : {info.needs}", "Configurer"
            )

    def _snooze_suggestion(self) -> None:
        later = datetime.now() + tools.SNOOZE
        self.controller.settings.tool_suggestion_after = later.isoformat(timespec="seconds")
        self.controller.save_settings()

    def _dismiss_suggestion(self) -> None:
        self.controller.settings.tool_suggestions = False
        self.controller.save_settings()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.BackButton:
            self.back()
        elif event.button() == Qt.MouseButton.ForwardButton:
            self.forward()
        else:
            super().mousePressEvent(event)

    def _find(self) -> None:
        self.go(Route.library())
        self.library.focus_search()

    def _views_changed(self) -> None:
        views = [self.controller.views[app_id] for app_id in self.controller.app_order()]
        self.sidebar.set_apps(views)
        self.sidebar.set_tool(self.controller.view(TOOL_ID))
        known = set(self.controller.views)
        for route_app in {r.app_id for r in [self.history.current] if r.app_id}:
            if route_app not in known:
                self.history.forget_app(route_app)
                self._show(self.history.current)
        self.sidebar.select(self.history.current)
        self.tray.set_update_count(self.controller.update_count())

    def _view_changed(self, app_id: str) -> None:
        view = self.controller.view(app_id)
        if view:
            self.sidebar.update_app(view)

    def _settings_changed(self) -> None:
        self.tray.setVisible(True)

    def _refresh_launcher_update(self) -> None:
        update = self.controller.launcher_update
        button = self.launcher_update_button
        button.setVisible(update is not None)
        if update is None:
            return
        button.setEnabled(self.controller.launcher_download is None)
        if self.controller.launcher_download:
            button.setText(f"Préparation de ReefKit {update.version}…")
        elif self.controller.prepared_launcher:
            action = "Installer" if update.installer_scope else "Ouvrir la version portable"
            button.setText(f"{action} · ReefKit {update.version}")
        else:
            button.setText(f"Télécharger ReefKit {update.version}")

    def _apply_launcher_update(self) -> None:
        controller = self.controller
        if controller.busy():
            controller.message.emit("info", "Attendez la fin de l’opération en cours pour mettre à jour ReefKit.")
            return
        if not controller.prepared_launcher:
            controller.download_launcher_update()
            return
        target, _ = controller.prepared_launcher
        if not target.is_file():
            controller.prepared_launcher = None
            self._refresh_launcher_update()
            controller.message.emit("error", "Le fichier de mise à jour a disparu. Téléchargez-le à nouveau.")
            return
        self.launcher_handoff = controller.prepared_launcher
        self.quit()

    # --- window lifecycle ---------------------------------------------------------------------------

    def _sync_scanning(self) -> None:
        self.controller.set_window_visible(self.isVisible() and not self.isMinimized())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_scanning()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._sync_scanning()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._sync_scanning()

    def bring_to_front(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def quit(self) -> None:
        self._quitting = True
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        settings = self.controller.settings
        settings.window_geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
        self.controller.save_settings()
        if settings.close_to_tray and not self._quitting and self.tray.isSystemTrayAvailable():
            event.ignore()
            self.hide()
            if not settings.tray_hint_shown:
                settings.tray_hint_shown = True
                self.controller.save_settings()
                self.tray.notify(APP_NAME, "ReefKit reste disponible dans la zone de notification.")
            return
        installing = self.controller.installing()
        if installing:
            self._refuse_quit_while_installing(installing)
            event.ignore()
            self._quitting = False
            return
        if self.controller.busy() and not self._confirm_quit_while_busy():
            event.ignore()
            self._quitting = False
            return
        self.tray.hide()
        self.controller.shutdown()
        event.accept()
        QApplication.quit()

    def _refuse_quit_while_installing(self, names: list[str]) -> None:
        from PySide6.QtWidgets import QMessageBox

        QMessageBox.information(
            self,
            "Quitter ReefKit",
            f"Installation en cours ({', '.join(names)}) : cette étape ne peut pas être interrompue. "
            "ReefKit pourra être fermé dès qu'elle sera terminée.",
        )

    def _confirm_quit_while_busy(self) -> bool:
        from PySide6.QtWidgets import QMessageBox

        answer = QMessageBox.question(
            self,
            "Quitter ReefKit",
            "Une opération est en cours. Quitter l'annulera. Quitter ?",
        )
        return answer == QMessageBox.StandardButton.Yes
