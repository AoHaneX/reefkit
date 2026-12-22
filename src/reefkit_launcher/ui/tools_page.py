"""The ReefKit Tools page: connect an AI assistant, see the connectors, check that everything works.

Installing, updating and uninstalling go through the same controller and actions as any application. Questions
to the installed tool (``core/tools_cli.py``) run in workers, and only after an install, an update, a change or
an explicit click: opening the page again asks nothing.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QProgressBar,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from reefkit_launcher.core import tools, windows
from reefkit_launcher.core.library import AppView, human_size, primary_action
from reefkit_launcher.core.tools_cli import SOLUTIONS, Connector, Snapshot, ToolsCli, ToolsCliError, diagnose, log_dir
from reefkit_launcher.paths import asset, is_sandbox
from reefkit_launcher.ui import dialogs
from reefkit_launcher.ui.app_page import STAGES, panel, pick_executable
from reefkit_launcher.ui.assistants_panel import AssistantsPanel
from reefkit_launcher.ui.controller import Controller
from reefkit_launcher.ui.tool_panel import CommandRow, muted
from reefkit_launcher.ui.widgets import (
    STATUS_TONES,
    Chip,
    Label,
    app_pixmap,
    breakable,
    button,
    clear,
    flow,
    status_text,
    title,
)

DESCRIPTION = (
    "Connectez vos assistants IA à vos applications ReefKit et automatisez vos tâches directement depuis votre "
    "ordinateur."
)
REPOSITORY = "https://github.com/AoHaneX/ReefKit-Tools"
DOCS = f"{REPOSITORY}/blob/main/docs"
STATE_TONES = {
    "available": "ok",
    "not_installed": "",
    "not_configured": "update",
    "disabled": "",
    "incompatible": "error",
    "connection_error": "error",
}


def _open(url: str) -> None:
    QDesktopServices.openUrl(QUrl(url))


class ToolsPage(QWidget):
    def __init__(self, controller: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.actions = None  # AppActions, set by the main window
        self.cli_factory: Callable[..., ToolsCli] = ToolsCli
        self.snapshot: Snapshot | None = None
        self.busy = False
        self._error = ""
        self._key: tuple | None = None  # what the snapshot was asked for
        self._rows: dict[str, QFrame] = {}
        self._folders_open = False
        self._wanted = ""  # connector to scroll to once the tool has answered

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(18)
        self._build_header(root)
        self.assistants = AssistantsPanel(self)
        root.addWidget(self.assistants)
        self._build_connectors(root)
        self._build_permissions(root)
        self._build_check(root)
        self._build_advanced(root)
        root.addStretch()

        controller.view_changed.connect(self._view_changed)
        controller.views_changed.connect(self.refresh)
        controller.checking_changed.connect(self.refresh)

    # --- construction ---------------------------------------------------------------------------------

    def _build_header(self, root: QVBoxLayout) -> None:
        frame, box = panel()
        self.header = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.header.setSpacing(24)
        box.addLayout(self.header)
        self.icon = Label(alignment=Qt.AlignmentFlag.AlignCenter)
        self.icon.setFixedSize(136, 136)
        self.header.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        info = QVBoxLayout()
        info.setSpacing(10)
        title = Label("ReefKit Tools")
        title.setObjectName("heroTitle")
        title.setWordWrap(True)
        info.addWidget(title)
        info.addWidget(muted(DESCRIPTION))
        chips = QHBoxLayout()
        chips.setSpacing(8)
        self.status_chip = Chip()
        self.version = Label()
        self.version.setObjectName("accent")
        chips.addWidget(self.status_chip)
        chips.addWidget(self.version)
        chips.addStretch()
        info.addLayout(chips)
        self.primary = button("", "primary")
        self.primary.clicked.connect(self._primary_clicked)
        self.check_updates = button("Vérifier les mises à jour", "link")
        self.check_updates.clicked.connect(lambda: self.controller.check_updates(manual=True))
        self.notes = button("Notes de version", "link")
        self.notes.clicked.connect(lambda: self._act("history"))
        self.uninstall = button("Désinstaller…", "link")
        self.uninstall.clicked.connect(lambda: self._act("uninstall"))
        info.addWidget(flow(self.primary))
        info.addWidget(flow(self.check_updates, self.notes, self.uninstall))
        self.progress = QProgressBar()
        self.progress_label = muted("")
        self.error = Label()
        self.error.setObjectName("warning")
        self.error.setWordWrap(True)
        info.addWidget(self.progress)
        info.addWidget(self.progress_label)
        info.addWidget(self.error)
        self.header.addLayout(info, 1)
        root.addWidget(frame)

    def _build_connectors(self, root: QVBoxLayout) -> None:
        frame, box = panel()
        box.addWidget(title("Applications et connecteurs"))
        self.refresh_connectors = button("Actualiser les connecteurs")
        self.refresh_connectors.clicked.connect(lambda: self.load())
        box.addWidget(flow(self.refresh_connectors))
        self.connectors_status = muted("")
        box.addWidget(self.connectors_status)
        self.connectors_box = QVBoxLayout()
        self.connectors_box.setSpacing(12)
        box.addLayout(self.connectors_box)
        root.addWidget(frame)

    def _build_permissions(self, root: QVBoxLayout) -> None:
        frame, box = panel()
        box.addWidget(title("Permissions et configuration"))
        box.addWidget(
            muted(
                "Connecter un assistant ne donne aucun nouveau droit. Ces réglages sont partagés par tous les "
                "assistants connectés : activer une application, choisir les dossiers, autoriser les modifications."
            )
        )
        self.permissions_box = QVBoxLayout()
        self.permissions_box.setSpacing(8)
        box.addLayout(self.permissions_box)
        root.addWidget(frame)

    def _build_check(self, root: QVBoxLayout) -> None:
        frame, box = panel()
        box.addWidget(title("Diagnostic"))
        self.check = button("Vérifier le fonctionnement")
        self.check.clicked.connect(self._diagnose)
        box.addWidget(flow(self.check))
        self.check_box = QVBoxLayout()
        self.check_box.setSpacing(8)
        box.addLayout(self.check_box)
        root.addWidget(frame)

    def _build_advanced(self, root: QVBoxLayout) -> None:
        frame, box = panel()
        self.advanced_toggle = button("Options avancées", "link")
        self.advanced_toggle.setCheckable(True)
        box.addWidget(self.advanced_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.advanced = QWidget()
        advanced = QVBoxLayout(self.advanced)
        advanced.setContentsMargins(0, 0, 0, 0)
        advanced.setSpacing(10)
        self.advanced_info = muted("")
        advanced.addWidget(self.advanced_info)
        self.commands = QVBoxLayout()
        self.commands.setSpacing(10)
        advanced.addLayout(self.commands)
        self.open_folder = button("Dossier d'installation")
        self.open_folder.clicked.connect(lambda: self._act("folder"))
        self.open_logs = button("Journaux")
        self.open_logs.clicked.connect(self._open_logs)
        self.rollback = button("")
        self.rollback.clicked.connect(self._rollback)
        self.postpone = button("Reporter la mise à jour")
        self.postpone.clicked.connect(lambda: self.controller.postpone(tools.TOOL_ID))
        self.pick_exe = button("Choisir l'exécutable…")
        self.pick_exe.clicked.connect(lambda: pick_executable(self, self.controller, tools.TOOL_ID))
        advanced.addWidget(flow(self.open_folder, self.open_logs, self.rollback, self.postpone, self.pick_exe))
        links = []
        for label, url in (
            ("Documentation MCP", f"{DOCS}/mcp.md"),
            ("Documentation CLI", f"{DOCS}/cli.md"),
            ("Guide de connexion complet", f"{DOCS}/connexion-assistants.md"),
            ("Dépôt GitHub", REPOSITORY),
        ):
            link = button(label, "link")
            link.clicked.connect(lambda _=False, u=url: _open(u))
            links.append(link)
        advanced.addWidget(flow(*links))
        self.advanced.hide()
        self.advanced_toggle.toggled.connect(self.advanced.setVisible)
        box.addWidget(self.advanced)
        root.addWidget(frame)

    # --- state ----------------------------------------------------------------------------------------

    def set_actions(self, actions) -> None:
        self.actions = actions

    def open_guide(self) -> None:
        _open(f"{DOCS}/connexion-assistants.md")

    def offer_connections(self) -> None:
        """After the first installation: propose to connect the detected assistants."""
        self.assistants.offer_pending = True
        if self.isVisible():
            self.assistants.detect()

    def show_connector(self, connector: str) -> None:
        """Scroll to one application's card, now or as soon as the tool has answered."""
        self._wanted = connector
        self._scroll_to_wanted()

    def _scroll_to_wanted(self) -> None:
        connector = self._wanted
        if connector not in self._rows:
            return
        self._wanted = ""

        def scroll() -> None:
            if connector in self._rows:  # rebuilt meanwhile: the card of the same application
                self.findChild(QScrollArea).ensureWidgetVisible(self._rows[connector])

        QTimer.singleShot(0, self, scroll)

    def connector_state(self, connector: str) -> str:
        """One line for an application's page."""
        view = self.view()
        if view is None or view.installation is None:
            return "ReefKit Tools n'est pas installé."
        if self.snapshot is None:
            return "L'état du connecteur est visible dans ReefKit Tools."
        for found in self.snapshot.connectors:
            if found.id == connector:
                return f"Connecteur : {found.state_label}"
        return "La version installée de ReefKit Tools ne propose pas encore ce connecteur."

    def view(self) -> AppView | None:
        return self.controller.view(tools.TOOL_ID)

    def executable(self) -> Path | None:
        """The launch point of the installed tool; ``None`` while absent or being installed or removed."""
        view = self.view()
        if view is None or view.installation is None or view.task is not None:
            return None
        return self.controller.launch_point(view)

    def cli(self) -> ToolsCli | None:
        executable = self.executable()
        if executable is None:
            return None
        # A sandbox never changes the real ReefKit Tools configuration.
        return self.cli_factory(executable, home=self.controller.paths.home / "Tools" if is_sandbox() else None)

    def _state_key(self) -> tuple | None:
        view = self.view()
        executable = self.executable()
        if view is None or executable is None:
            return None
        companions = tools.compatible_apps(view.app, self.controller.views)
        return (executable, view.installation.version, tuple(companions))

    def show_page(self) -> None:
        self.refresh()
        self.controller.mark_notes_seen(tools.TOOL_ID)
        self.assistants.detect()
        self._load_if_changed()

    def resizeEvent(self, event) -> None:
        narrow = self.width() < 720
        self.header.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        super().resizeEvent(event)

    def _view_changed(self, app_id: str) -> None:
        view = self.view()
        if view is None or (app_id != tools.TOOL_ID and app_id not in view.app.compatible_apps):
            return
        self.refresh()

    def refresh(self, *_args) -> None:
        view = self.view()
        if view is None:
            return
        self._refresh_header(view)
        self.assistants.refresh()
        self._refresh_advanced(view)
        key = self._state_key()
        if key != self._key:  # installed, updated or removed: what was shown no longer holds
            self.snapshot, self._key, self._error = None, None, ""
            clear(self.check_box)
            self._render_connectors()
            if self.isVisible():
                self._load_if_changed()
                self.assistants.detect()
        elif key is None:  # not installed: the compatible applications follow their own installations
            self._render_connectors()

    def _load_if_changed(self) -> None:
        if self._state_key() != self._key:
            self.load()

    def _refresh_header(self, view: AppView) -> None:
        self.icon.setPixmap(app_pixmap(view.app, 128))
        self.status_chip.setText(status_text(view))
        self.status_chip.set_tone(STATUS_TONES[view.status])
        installation = view.installation
        if installation is None:
            self.version.setText("")
        elif view.update_available and view.resolved:
            self.version.setText(f"Version {installation.version}  →  {view.resolved.version}")
        else:
            self.version.setText(f"Version {installation.version or 'inconnue'} installée")
        action = primary_action(view)
        key, label, enabled = action.key, action.label, action.enabled
        if key == "unavailable" and view.release is None and not view.release_error:
            # Nothing was asked yet: « Indisponible » would suggest the tool does not exist.
            key, label, enabled = "check", "Rechercher la version à installer", not self.controller.checking
        self.primary.setText(label)
        self.primary.setEnabled(enabled)
        self.primary.setProperty("action", key)
        self.check_updates.setVisible(key != "check")  # already the main button
        self.primary.setVisible(action.key != "none")
        checking = self.controller.checking
        self.check_updates.setEnabled(not checking)
        self.check_updates.setText("Vérification…" if checking else "Vérifier les mises à jour")
        self.notes.setVisible(self.controller.has_history(view.app.id))
        self.uninstall.setVisible(installation is not None and view.task is None)

        task = view.task
        self.progress.setVisible(task is not None)
        self.progress_label.setVisible(task is not None)
        if task is not None:
            self.progress.setRange(0, 0 if task.fraction is None else 1000)
            if task.fraction is not None:
                self.progress.setValue(int(task.fraction * 1000))
            text = STAGES.get(task.stage, "")
            if task.stage == "download" and task.total:
                text += f" : {human_size(task.done)} sur {human_size(task.total)}"
            self.progress_label.setText(text)
        self.error.setText(view.error or view.release_error or "")
        self.error.setVisible(bool(self.error.text()))

    # --- connectors -----------------------------------------------------------------------------------

    def load(self, change: Callable[[ToolsCli], None] | None = None) -> None:
        """Ask the tool for its connectors in a worker, after ``change`` when the user made one."""
        cli = self.cli()
        if cli is None or self.busy:
            return
        key = self._state_key()
        self.busy, self._key, self._error = True, key, ""

        def work(report, cancelled):
            if change is not None:
                change(cli)
            return cli.snapshot()

        def done(snapshot: Snapshot) -> None:
            self._finished(key, snapshot, "")

        def failed(error: BaseException) -> None:
            text = str(error) if isinstance(error, ToolsCliError) else "Erreur inattendue (voir les journaux)."
            self._finished(key, self.snapshot, text)

        self._render_connectors()
        self.controller.runner.start(work, done, failed)

    def _finished(self, key: tuple | None, snapshot: Snapshot | None, error: str) -> None:
        self.busy = False
        if key != self._state_key():  # updated or removed meanwhile: ask again
            self._key = None
            self._load_if_changed()
        else:
            self.snapshot, self._error = snapshot, error
        self._render_connectors()

    def _render_connectors(self) -> None:
        view = self.view()
        clear(self.connectors_box)
        clear(self.permissions_box)
        self._rows = {}
        installed = self.executable() is not None
        self.refresh_connectors.setVisible(installed)
        self.refresh_connectors.setEnabled(not self.busy)
        self.check.setEnabled(installed and not self.busy)
        status = self._error
        if not installed:
            status = "Installez ReefKit Tools pour voir l'état des connecteurs."
        elif self.busy:
            status = "Interrogation de ReefKit Tools…"
        elif self.snapshot is None and not status:
            status = "Cliquez sur « Actualiser les connecteurs »."
        self.connectors_status.setText(status)
        self.connectors_status.setVisible(bool(status))
        if view is None:
            return
        if not installed:
            for item in tools.compatible_apps(view.app, self.controller.views):
                known = tools.CONNECTORS.get(item.app_id)
                name = known.name if known else item.name
                self.connectors_box.addWidget(muted(f"{name} : {item.presence.value.lower()}"))
        elif self.snapshot is not None:
            for connector in self.snapshot.connectors:
                self._rows[connector.id] = self._connector_row(connector)
                self.connectors_box.addWidget(self._rows[connector.id])
            self._render_permissions()
            self._scroll_to_wanted()
        if self.permissions_box.count() == 0:
            self.permissions_box.addWidget(muted("Les permissions apparaissent quand ReefKit Tools a répondu."))

    def _connector_row(self, connector: Connector) -> QFrame:
        row = QFrame()
        row.setObjectName("panel")
        row.setProperty("connector", connector.id)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(14)
        icon = Label()
        image = QPixmap(str(asset("apps", f"{connector.id}.png")))
        if not image.isNull():
            icon.setPixmap(
                image.scaled(48, 48, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            )
        icon.setFixedWidth(48)
        layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        info = QVBoxLayout()
        info.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(8)
        name = Label(connector.name)
        name.setObjectName("fieldValue")
        chip = Chip(connector.state_label, STATE_TONES.get(connector.state, "error"))
        chip.setToolTip(connector.detail)
        head.addWidget(name)
        head.addWidget(chip)
        head.addStretch()
        info.addLayout(head)
        known = tools.CONNECTORS.get(connector.id)
        summary = known.features if known else ""
        if connector.features:
            summary = f"{connector.features} fonctionnalité(s). {summary}"
        info.addWidget(muted(summary))
        if connector.state != "available":
            solution = muted(SOLUTIONS.get(connector.state, ""))
            solution.setToolTip(connector.detail)
            info.addWidget(solution)
        elif connector.extra.get("octotap_installed") is False:
            info.addWidget(muted("OctoTap n'est pas installé : les fichiers sont créés, à importer plus tard."))
        controls = self._connector_controls(connector)
        for control in controls:
            control.setEnabled(not self.busy)
        info.addWidget(flow(*controls))
        layout.addLayout(info, 1)
        return row

    def _connector_controls(self, connector: Connector) -> list[QWidget]:
        controls: list[QWidget] = []
        app = self.controller.view(connector.id)  # only the connectors whose application is in the catalogue
        if app is not None and app.resolved is not None and app.task is None:
            label = ""
            if app.installation is None and connector.state == "not_installed":
                label = f"Installer {app.app.display_name}"
            elif app.update_available and connector.state in ("incompatible", "not_installed"):
                label = f"Mettre à jour {app.app.display_name}"
            if label and self.actions is not None:
                install = button(label, "accent")
                install.clicked.connect(lambda _=False, app_id=connector.id: self.actions.install(app_id))
                controls.append(install)
        enabled = connector.state != "disabled"
        toggle = button("Désactiver" if enabled else "Activer")
        toggle.clicked.connect(
            lambda _=False, c=connector.id, value=not enabled: self.load(lambda cli: cli.set_enabled(c, value))
        )
        controls.append(toggle)
        return controls

    def _render_permissions(self) -> None:
        for connector in self.snapshot.connectors:
            if connector.state == "disabled":
                continue
            writing = QCheckBox(f"Autoriser les modifications — {connector.name}")
            writing.setChecked(not connector.read_only)
            writing.setEnabled(not self.busy)
            writing.clicked.connect(lambda checked, c=connector: self._set_read_only(c, not checked))
            self.permissions_box.addWidget(writing)
            if connector.id == "shrimpit":
                self._add_folders()

    def _add_folders(self) -> None:
        folders = self.snapshot.allowed_dirs
        if folders:
            toggle = button(f"{len(folders)} dossier(s) autorisé(s) pour Shrimp'It", "link")
            toggle.setCheckable(True)
            toggle.setChecked(self._folders_open)
            toggle.clicked.connect(self._toggle_folders)
            self.permissions_box.addWidget(toggle, 0, Qt.AlignmentFlag.AlignLeft)
        else:
            self.permissions_box.addWidget(muted("Aucun dossier autorisé : Shrimp'It ne peut lire aucune image."))
        for folder in folders if self._folders_open else ():
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(16, 0, 0, 0)
            label = Label(breakable(folder))
            label.setWordWrap(True)
            remove = button("Retirer", "link")
            remove.setEnabled(not self.busy)
            remove.clicked.connect(lambda _=False, f=folder: self.load(lambda cli: cli.remove_dir(f)))
            line.addWidget(label, 1)
            line.addWidget(remove)
            self.permissions_box.addWidget(row)
        add = button("Ajouter un dossier…")
        add.setEnabled(not self.busy)
        add.clicked.connect(self._add_folder)
        self.permissions_box.addWidget(add, 0, Qt.AlignmentFlag.AlignLeft)

    def _toggle_folders(self, opened: bool) -> None:
        self._folders_open = opened
        self._render_connectors()

    def _set_read_only(self, connector: Connector, read_only: bool) -> None:
        if not read_only and not dialogs.confirm(
            self,
            f"Autoriser les modifications — {connector.name}",
            f"Permettre aux assistants connectés de modifier ou créer des données avec {connector.name} ?",
            "Autoriser",
            destructive=False,
        ):
            self._render_connectors()
            return
        self.load(lambda cli: cli.set_read_only(connector.id, read_only))

    def _add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Autoriser un dossier pour Shrimp'It", str(Path.home()))
        if folder:
            native = str(Path(folder))
            self.load(lambda cli: cli.add_dir(native))

    # --- diagnosis ------------------------------------------------------------------------------------

    def _diagnose(self) -> None:
        cli = self.cli()
        if cli is None or self.busy:
            return
        key = self._state_key()
        version = self.view().installation.version or "inconnue"
        self.check.setEnabled(False)
        clear(self.check_box)
        self.check_box.addWidget(muted("Vérification en cours…"))

        def done(checks: list) -> None:
            if key != self._state_key():
                return
            self.check.setEnabled(True)
            clear(self.check_box)
            for check in checks:
                self.check_box.addWidget(self._check_row(check))
            self.check_box.addWidget(CommandRow("Phrase à envoyer à votre assistant", tools.CHECK_SENTENCE))

        def failed(error: BaseException) -> None:
            self.check.setEnabled(True)
            clear(self.check_box)
            self.check_box.addWidget(muted("La vérification a échoué (voir les journaux)."))

        self.controller.runner.start(lambda report, cancelled: diagnose(cli, version), done, failed)

    @staticmethod
    def _check_row(check) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        text, tone = {True: ("OK", "ok"), False: ("Problème", "error"), None: ("À vérifier", "update")}[check.ok]
        layout.addWidget(Chip(text, tone), 0, Qt.AlignmentFlag.AlignTop)
        label = Label(f"{check.label} — {check.detail}" if check.detail else check.label)
        label.setWordWrap(True)
        layout.addWidget(label, 1)
        return row

    # --- advanced and actions -------------------------------------------------------------------------

    def _refresh_advanced(self, view: AppView) -> None:
        installation = view.installation
        executable = self.executable()
        info = [f"Dernière version : {view.latest_version or 'inconnue'}"]
        if installation is not None:
            info.append(f"Version installée : {installation.version or 'inconnue'} ({installation.source})")
            info.append(f"Dossier : {installation.directory}")
        self.advanced_info.setText("\n".join(info))
        shown = [self.commands.itemAt(i).widget() for i in range(self.commands.count())]
        if executable is None:
            clear(self.commands)
        elif not shown or shown[0].text != str(executable):
            clear(self.commands)
            quoted = f'& "{executable}"'  # PowerShell
            for heading, text in (
                ("Chemin de l'exécutable", str(executable)),
                ("Diagnostic complet (PowerShell)", f"{quoted} doctor --deep"),
                ("Connecteurs (PowerShell)", f"{quoted} connectors list"),
            ):
                self.commands.addWidget(CommandRow(heading, text))
        busy = view.task is not None
        self.open_folder.setVisible(installation is not None and installation.directory.is_dir())
        self.open_logs.setVisible(installation is not None)
        previous = self.controller.previous_version(view.app.id)
        self.rollback.setVisible(bool(previous) and not busy)
        self.rollback.setText(f"Restaurer la version {previous}" if previous else "")
        self.postpone.setVisible(
            view.update_available and not busy and view.postponed_version != (view.resolved and view.resolved.version)
        )
        self.pick_exe.setVisible(installation is None and not busy and view.app.published)

    def _open_logs(self) -> None:
        cli = self.cli()
        folder = log_dir(cli.env) if cli else None
        if folder and folder.is_dir():
            windows.open_folder(folder)
        else:
            dialogs.inform(self, "Journaux", "ReefKit Tools n'a pas encore écrit de journal.")

    def _rollback(self) -> None:
        previous = self.controller.previous_version(tools.TOOL_ID)
        if previous and dialogs.ask(
            self,
            "Restaurer la version précédente",
            f"Revenir à la version {previous} ? La version actuelle reste disponible pour revenir en arrière.",
        ):
            self.controller.rollback(tools.TOOL_ID)

    def _act(self, key: str) -> None:
        if self.actions is not None:
            self.actions.run(key, tools.TOOL_ID)

    def _primary_clicked(self) -> None:
        action = self.primary.property("action")
        if action in ("install", "update"):
            if self.actions is not None:
                self.actions.install(tools.TOOL_ID)
        elif action == "check":
            self.controller.check_updates(manual=True)
        elif action == "cancel":
            self.controller.cancel(tools.TOOL_ID)
        elif action == "retry":
            self.controller.retry(tools.TOOL_ID)
