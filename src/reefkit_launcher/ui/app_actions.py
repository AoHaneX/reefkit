"""Every action on an application, whichever view asks: context menu, confirmations, history windows.

The library tiles, the sidebar and the details page all go through :class:`AppActions`, so the menu, the
dialogs and the resulting state are the same everywhere. The menu content itself comes from
:func:`core.library.menu_items`, computed from the controller's state at the moment it opens.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMenu, QPushButton, QWidget, QWidgetAction

from reefkit_launcher.core import versions, windows
from reefkit_launcher.core.library import manage_items, menu_items
from reefkit_launcher.core.processes import CloseResult
from reefkit_launcher.ui import dialogs
from reefkit_launcher.ui.controller import Controller
from reefkit_launcher.ui.history_window import HistoryWindow
from reefkit_launcher.ui.mascot_window import MascotWindow
from reefkit_launcher.ui.widgets import line_icon

MANAGE_ICONS = {
    "check": "refresh",
    "history": "notes",
    "folder": "folder",
    "shortcut": "shortcut",
    "github": "github",
    "portfolio": "page",
    "mascot": "mascot",
    "repair": "refresh",
    "uninstall": "trash",
}


def menu_origin(anchor: QRect, menu: QSize, area: QRect) -> QPoint:
    """Where to open a menu under ``anchor`` (right edges aligned) so that it stays inside ``area``.

    All rectangles are in global coordinates; near the bottom the menu opens above its button instead.
    """
    x = anchor.right() - menu.width() + 1
    y = anchor.bottom() + 4
    if y + menu.height() > area.bottom():
        y = anchor.top() - menu.height() - 4
    x = max(area.left(), min(x, area.right() - menu.width() + 1))
    y = max(area.top(), min(y, area.bottom() - menu.height() + 1))
    return QPoint(x, y)


def _instances(count: int) -> str:
    return f"{count} instance{'s' if count > 1 else ''}"


class AppActions(QObject):
    open_app = Signal(str)

    def __init__(self, controller: Controller, window: QWidget) -> None:
        super().__init__(window)
        self.controller = controller
        self.window = window
        self.history_windows: dict[str, HistoryWindow] = {}
        self._uninstall_after_close: set[str] = set()
        controller.close_finished.connect(self._close_finished)
        controller.close_failed.connect(self._close_failed)
        controller.uninstall_blocked.connect(self._uninstall_blocked)
        controller.history_loaded.connect(self._history_loaded)
        controller.repair_unavailable.connect(self._repair_unavailable)
        controller.views_changed.connect(self._refresh_history_windows)

    # --- context menu ----------------------------------------------------------------------------------

    def build_menu(self, app_id: str, parent: QWidget | None = None) -> QMenu | None:
        view = self.controller.view(app_id)
        if view is None:
            return None
        items = menu_items(
            view,
            running=self.controller.running_count(app_id),
            history=self.controller.has_history(app_id),
            uninstall_reason=self.controller.uninstall_reason(app_id) if view.installation else None,
        )
        menu = QMenu(parent or self.window)
        menu.setToolTipsVisible(True)
        for item in items:
            if item.key == "-":
                if menu.actions() and not menu.actions()[-1].isSeparator():
                    menu.addSeparator()
                continue
            if item.key == "uninstall":
                action = self._danger_action(menu, item.label, item.enabled, item.tip)
            else:
                action = menu.addAction(item.label)
                action.setEnabled(item.enabled)
                action.setToolTip(item.tip)
            action.setData(item.key)
            action.triggered.connect(lambda _=False, key=item.key: self.run(key, app_id))
        return menu

    def build_manage_menu(self, app_id: str, parent: QWidget | None = None) -> QMenu | None:
        """The « ⋯ » menu: folder, desktop shortcut, GitHub, project page, then « Désinstaller » apart and in red.

        A tool also gets the update search and its release notes, first.
        """
        view = self.controller.view(app_id)
        if view is None:
            return None
        installation = view.installation
        items = manage_items(
            view,
            folder_exists=bool(installation and installation.directory.is_dir()),
            has_repository=bool(view.app.repository),
            has_portfolio=bool(view.app.portfolio_url),
            uninstall_reason=self.controller.uninstall_reason(app_id) if installation else None,
            repairable=self.controller.can_repair(app_id),
        )
        if not items:
            return None
        menu = QMenu(parent or self.window)
        menu.setObjectName("manageMenu")
        menu.setToolTipsVisible(True)
        for item in items:
            if item.key == "-":
                menu.addSeparator()
                continue
            if item.key == "uninstall":
                action = self._danger_action(menu, item.label, item.enabled, item.tip)
                action.defaultWidget().setIcon(line_icon("trash", "danger.hover.border"))
            else:
                action = menu.addAction(line_icon(MANAGE_ICONS[item.key]), item.label)
                action.setEnabled(item.enabled)
                action.setToolTip(item.tip)
                if item.key == "check" and self.controller.checking:
                    action.setText("Vérification…")
                    action.setEnabled(False)
            action.setData(item.key)
            action.triggered.connect(lambda _=False, key=item.key: self.run(key, app_id))
        return menu

    def show_manage_menu(self, app_id: str, anchor: QWidget) -> None:
        """Open the « ⋯ » menu under its button, kept entirely inside the window."""
        menu = self.build_manage_menu(app_id, anchor)
        if menu is None:
            return
        top_left = anchor.mapToGlobal(QPoint(0, 0))
        area = QRect(self.window.mapToGlobal(QPoint(0, 0)), self.window.size())
        menu.exec(menu_origin(QRect(top_left, anchor.size()), menu.sizeHint(), area))
        menu.deleteLater()

    def open_folder(self, app_id: str) -> None:
        view = self.controller.view(app_id)
        if view and view.installation and view.installation.directory.is_dir():
            windows.open_folder(view.installation.directory)

    def open_github(self, app_id: str) -> None:
        view = self.controller.view(app_id)
        if view and view.app.repository:
            QDesktopServices.openUrl(QUrl(view.app.repository_url))

    def open_portfolio(self, app_id: str) -> None:
        view = self.controller.view(app_id)
        if view and view.app.portfolio_url:
            QDesktopServices.openUrl(QUrl(view.app.portfolio_url))

    def choose_mascot(self, app_id: str) -> None:
        """« Thème de la mascotte »: this application's gallery; the choice only changes this application."""
        view = self.controller.view(app_id)
        if view is None:
            return
        window = MascotWindow(
            view.app,
            self.controller.mascot_variants(app_id),
            view.mascot_id,
            hint=self.controller.has_hidden_mascots(app_id),
            parent=self.window,
        )
        if window.exec() == MascotWindow.DialogCode.Accepted and window.chosen:
            self.controller.set_mascot(app_id, window.chosen)
        window.deleteLater()

    @staticmethod
    def _danger_action(menu: QMenu, label: str, enabled: bool, tip: str) -> QWidgetAction:
        """A red menu entry (a style sheet cannot colour one QAction): a flat button inside the menu."""
        action = QWidgetAction(menu)
        button = QPushButton(label)
        button.setObjectName("menuDanger")
        button.setFlat(True)
        button.setEnabled(enabled)
        button.setToolTip(tip)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(action.trigger)
        button.clicked.connect(menu.close)
        action.setDefaultWidget(button)
        action.setEnabled(enabled)
        action.setToolTip(tip)
        menu.addAction(action)
        return action

    def show_menu(self, app_id: str, global_pos: QPoint) -> None:
        menu = self.build_menu(app_id)
        if menu is not None:
            menu.exec(global_pos)
            menu.deleteLater()

    def run(self, key: str, app_id: str) -> None:
        handlers = {
            "open": lambda: self.open_app.emit(app_id),
            "launch": lambda: self.controller.launch(app_id),
            "install": lambda: self.install(app_id),
            "update": lambda: self.install(app_id),
            "close": lambda: self.close_instances(app_id),
            "history": lambda: self.show_history(app_id),
            "check": lambda: self.controller.check_updates(manual=True),
            "uninstall": lambda: self.uninstall(app_id),
            "folder": lambda: self.open_folder(app_id),
            "shortcut": lambda: self.controller.create_shortcut(app_id),
            "github": lambda: self.open_github(app_id),
            "portfolio": lambda: self.open_portfolio(app_id),
            "mascot": lambda: self.choose_mascot(app_id),
            "repair": lambda: self.repair(app_id),
        }
        handler = handlers.get(key)
        if handler is not None:
            handler()

    # --- install / update --------------------------------------------------------------------------------

    def install(self, app_id: str) -> None:
        view = self.controller.view(app_id)
        if view is None:
            return
        installation = view.installation
        if self.controller.is_pc_copy(app_id):
            outside = view.outside_sandbox
            version = f" {outside.version}" if outside.version else ""
            if not dialogs.confirm(
                self.window,
                f"Mettre à jour {view.app.display_name}",
                f"{view.app.display_name}{version} est installée sur ce PC ({outside.directory}).",
                "Installer une copie séparée",
                destructive=False,
                details="Dans le bac à sable, la nouvelle version est installée à part, dans le bac à sable : "
                "votre installation du PC n'est pas modifiée.",
            ):
                return
            self.controller.install(app_id)
            return
        unmanaged_update = installation is not None and not installation.managed and view.update_available
        if unmanaged_update and not dialogs.confirm(
            self.window,
            "Installer avec ReefKit",
            "Cette installation n'est pas gérée par ReefKit. La nouvelle version sera installée dans le dossier "
            "de ReefKit ; l'ancienne reste en place et vos données sont conservées.",
            "Continuer",
            destructive=False,
        ):
            return
        self.controller.install(app_id)

    # --- a chosen version ----------------------------------------------------------------------------------------

    def install_version(self, app_id: str, version: str) -> None:
        """« Installer cette version » of the history: confirm (older versions with a warning), then install."""
        view = self.controller.view(app_id)
        if view is None or not version:
            return
        name, current = view.app.display_name, view.installation
        window = self.history_windows.get(app_id)
        if window is not None:  # the button may be stale: ask the controller again
            entry = next((item for item in window.entries if item.version == version), None)
            if entry is None or self.controller.version_install_reason(app_id, entry):
                return
        if current is not None and versions.is_newer(current.version, version):
            newest = view.resolved.version if view.resolved else None
            later = f" La version {newest} n'est pas réinstallée automatiquement." if newest else ""
            if not dialogs.confirm(
                self.window,
                f"Revenir à la version {version}",
                f"Remplacer {name} {current.version} par la version {version}, plus ancienne ?",
                f"Installer la version {version}",
                destructive=False,
                details="Les données créées par une version plus récente ne sont peut-être pas lisibles par une "
                "version plus ancienne ; ReefKit ne les modifie pas. La version actuelle reste sur le disque : "
                f"« Restaurer » la remet en place.{later} « Mettre à jour » reprend les mises à jour à tout moment.",
            ):
                return
        elif not dialogs.confirm(
            self.window,
            f"Installer la version {version}",
            f"Installer {name} {version} ?",
            "Installer",
            destructive=False,
            details="Vos données sont conservées."
            + (
                " Cette installation n'est pas gérée par ReefKit : la version sera installée dans le dossier de "
                "ReefKit, l'ancienne reste en place."
                if current is not None and not current.managed
                else ""
            ),
        ):
            return
        self.controller.install_version(app_id, version)

    # --- repair ----------------------------------------------------------------------------------------------

    def repair(self, app_id: str) -> None:
        view, current = self.controller.view(app_id), self.controller.repair_target(app_id)
        if view is None or current is None:
            return
        name = view.app.display_name
        if not view.app.is_tool and self.controller.running_count(app_id):
            dialogs.inform(self.window, f"Réparer {name}", f"{name} est ouverte : fermez-la, puis réessayez.")
            return
        data = ", ".join(location.content.lower() for location in view.app.user_data)
        if dialogs.confirm(
            self.window,
            f"Réparer {name}",
            f"Réparer {name} {current.version} ?",
            "Réparer",
            destructive=False,
            details="ReefKit télécharge de nouveau le paquet officiel de cette version, vérifie son empreinte puis "
            "le compare aux fichiers installés : seuls les fichiers abîmés ou manquants justifient un "
            "remplacement. Vos données" + (f" ({data})" if data else "") + " ne sont pas touchées.",
        ):
            self.controller.repair(app_id)

    def _repair_unavailable(self, app_id: str, version: str) -> None:
        """The exact version is gone: say so, and only offer the newest compatible one (never install it unasked)."""
        view = self.controller.view(app_id)
        if view is None:
            return
        name, newest = view.app.display_name, view.resolved
        if newest is None or newest.version == version:
            dialogs.inform(
                self.window,
                f"Réparer {name}",
                f"La version {version} de {name} n'est plus disponible en téléchargement vérifiable, "
                "et aucune autre version compatible n'est proposée pour le moment.",
            )
            return
        if dialogs.confirm(
            self.window,
            f"Réparer {name}",
            f"La version {version} de {name} n'est plus disponible en téléchargement vérifiable.",
            f"Installer la version {newest.version}",
            destructive=False,
            details=f"La version {newest.version} est la plus récente version compatible. Elle remplacera "
            "l'installation actuelle ; vos données sont conservées. Rien n'est installé sans votre accord.",
        ):
            self.install(app_id)

    # --- closing running instances ---------------------------------------------------------------------

    def close_instances(self, app_id: str) -> None:
        view = self.controller.view(app_id)
        count = self.controller.running_count(app_id)
        if view is None or not count:
            return
        name = view.app.display_name
        text = (
            f"{_instances(count)} de {name} {'sont' if count > 1 else 'est'} actuellement "
            f"ouverte{'s' if count > 1 else ''}.\n\nVoulez-vous {'toutes les' if count > 1 else 'la'} fermer ?"
        )
        if dialogs.confirm(
            self.window,
            f"Fermer {name}",
            text,
            "Tout fermer" if count > 1 else "Fermer",
            details="Chaque fenêtre reçoit une demande de fermeture normale : un travail non enregistré peut "
            "encore être sauvegardé.",
        ):
            self.controller.close_instances(app_id)

    def _close_finished(self, app_id: str, result: CloseResult, forced: bool) -> None:
        view = self.controller.view(app_id)
        name = view.app.display_name if view else app_id
        if result.complete:
            self.controller.message.emit("info", f"{name} : {_instances(len(result.closed))} fermée(s).")
            if app_id in self._uninstall_after_close:
                self._uninstall_after_close.discard(app_id)
                self.controller.uninstall(app_id)
            return
        remaining = len(result.remaining)
        if forced:
            self._uninstall_after_close.discard(app_id)
            dialogs.inform(
                self.window,
                f"Fermer {name}",
                f"{_instances(remaining)} de {name} n'{'ont' if remaining > 1 else 'a'} pas pu être fermée(s).",
                "Le processus est peut-être protégé ou appartient à une autre session.",
            )
            return
        uninstall_next = app_id in self._uninstall_after_close
        then = " La désinstallation se poursuivra ensuite." if uninstall_next else ""
        forced_now = dialogs.confirm(
            self.window,
            f"Fermer {name}",
            f"{_instances(remaining)} de {name} {'ne se sont' if remaining > 1 else 'ne s’est'} pas fermée(s).",
            "Forcer la fermeture",
            details="L'application attend peut-être une réponse (« Enregistrer ? »). Forcer la fermeture arrête "
            "immédiatement le programme : tout travail non enregistré sera perdu." + then,
        ) and self.controller.close_instances(app_id, force=True, targets=result.remaining)
        if not forced_now:
            # « Fermer et désinstaller » keeps its promise only through the forced close: otherwise it stops here.
            self._uninstall_after_close.discard(app_id)

    def _close_failed(self, app_id: str) -> None:
        self._uninstall_after_close.discard(app_id)  # never uninstall later on an unrelated close

    # --- uninstall -----------------------------------------------------------------------------------------

    def uninstall(self, app_id: str) -> None:
        view = self.controller.view(app_id)
        if view is None or view.installation is None:
            return
        reason = self.controller.uninstall_reason(app_id)
        name = view.app.display_name
        if reason:
            dialogs.inform(self.window, f"Désinstaller {name}", reason)
            return
        data = ", ".join(location.content.lower() for location in view.app.user_data)
        details = "Vos données" + (f" ({data})" if data else "") + " sont conservées."
        if dialogs.confirm(
            self.window,
            f"Désinstaller {name}",
            f"Voulez-vous désinstaller {name} de votre ordinateur ?",
            "Désinstaller",
            details=details,
        ):
            self.controller.uninstall(app_id)

    def _uninstall_blocked(self, app_id: str) -> None:
        view = self.controller.view(app_id)
        count = self.controller.running_count(app_id)
        if view is None:
            return
        name = view.app.display_name
        if not count:
            # A tool has no window to close: the assistants that started its server are what keeps it open.
            reason = (
                f"Un assistant IA utilise {name}. Fermez complètement vos assistants (Claude, Codex…), puis réessayez."
                if view.app.is_tool
                else f"{name} est ouverte : fermez-la puis réessayez."
            )
            dialogs.inform(self.window, f"Désinstaller {name}", reason)
            return
        if dialogs.confirm(
            self.window,
            f"Désinstaller {name}",
            f"{_instances(count)} de {name} {'sont' if count > 1 else 'est'} ouverte(s). "
            "Les fermer, puis désinstaller ?",
            "Fermer et désinstaller",
        ):
            self._uninstall_after_close.add(app_id)
            self.controller.close_instances(app_id)

    # --- version history -----------------------------------------------------------------------------------

    def show_history(self, app_id: str) -> None:
        view = self.controller.view(app_id)
        if view is None:
            return
        window = self.history_windows.get(app_id)
        if window is None:
            window = HistoryWindow(view.app.display_name, self.window)
            window.install_reason = lambda entry, key=app_id: self.controller.version_install_reason(key, entry)
            window.install_requested.connect(lambda version, key=app_id: self.install_version(key, version))
            self.history_windows[app_id] = window
        window.set_versions(*self._history_versions(view))
        cached = self.controller.cached_history(app_id)
        window.set_result(cached, loading=True)
        window.show()
        window.raise_()
        window.activateWindow()
        self.controller.load_history(app_id)

    @staticmethod
    def _history_versions(view) -> tuple[str | None, str | None]:
        installed = view.installation.version if view.installation else None
        return installed, view.resolved.version if view.update_available and view.resolved else None

    def _refresh_history_windows(self) -> None:
        """An install, a restore or a check moved the versions: the open windows follow (tags, button)."""
        for app_id, window in self.history_windows.items():
            view = self.controller.view(app_id)
            if view is not None and window.isVisible():
                window.set_versions(*self._history_versions(view))
                window.refresh()

    def _history_loaded(self, app_id: str, result) -> None:
        window = self.history_windows.get(app_id)
        if window is not None:
            window.set_result(result)
