"""Details page of one application, driven entirely by the catalogue and its AppView."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QBoxLayout,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from reefkit_launcher.core import windows
from reefkit_launcher.core.catalog import AppStatus
from reefkit_launcher.core.library import Status, dev_build_action, human_size, primary_action, secondary_actions
from reefkit_launcher.core.tools import connector_info
from reefkit_launcher.ui import dialogs, theme
from reefkit_launcher.ui.controller import Controller
from reefkit_launcher.ui.markdown_view import MarkdownView
from reefkit_launcher.ui.mascot_effects import MascotLabel
from reefkit_launcher.ui.tool_panel import KIND_LABEL
from reefkit_launcher.ui.widgets import (
    STATUS_TONES,
    Chip,
    FavoriteButton,
    HelpBubble,
    Label,
    app_pixmap,
    line_icon,
    status_text,
)
from reefkit_launcher.ui.widgets import button as text_button

STAGES = {
    "verify": "Vérification des empreintes…",
    "download": "Téléchargement",
    "extract": "Extraction de l'archive…",
    "compare": "Comparaison avec le paquet officiel…",
    "install": "Installation…",
}


def format_date(iso: str) -> str:
    try:
        moment = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return iso or "—"
    months = [
        "janvier",
        "février",
        "mars",
        "avril",
        "mai",
        "juin",
        "juillet",
        "août",
        "septembre",
        "octobre",
        "novembre",
        "décembre",
    ]
    return f"{moment.day} {months[moment.month - 1]} {moment.year}"


def panel() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(*theme.PANEL_MARGINS)
    layout.setSpacing(theme.PANEL_SPACING)
    return frame, layout


def pick_executable(parent: QWidget, controller: Controller, app_id: str) -> None:
    """Point ReefKit at a copy it did not detect."""
    view = controller.view(app_id)
    if view is None:
        return
    start = str(Path.home())
    if view.app.installer and view.app.installer.default_directory:
        candidate = Path(windows.expand(view.app.installer.default_directory))
        start = str(candidate if candidate.is_dir() else candidate.parent)
    path, _ = QFileDialog.getOpenFileName(
        parent,
        f"Exécutable de {view.app.display_name}",
        start,
        f"{view.app.executable_name} ({view.app.executable_name})",
    )
    if not path:
        return
    problem = controller.set_manual_executable(view.app.id, Path(path))
    if problem:
        QMessageBox.warning(parent, "Exécutable refusé", problem)


class AppPage(QWidget):
    back_to_library = Signal()
    open_tools = Signal(str)  # app id: ReefKit Tools, at this application's connector

    def __init__(self, controller: Controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.app_id: str | None = None
        self.connector_state: Callable[[str], str] = lambda app_id: ""  # set by the main window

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

        # Header: icon, name, description, status and actions.
        header_frame, header_box = panel()
        self.header = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.header.setSpacing(24)
        header_box.addLayout(self.header)
        self.icon = MascotLabel(alignment=Qt.AlignmentFlag.AlignCenter)  # a click plays its effect, if any
        self.icon.setFixedSize(168, 168)
        self.header.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        info = QVBoxLayout()
        info.setSpacing(10)
        self.name = Label()
        self.name.setObjectName("heroTitle")
        self.name.setWordWrap(True)
        self.star = FavoriteButton(30)
        self.star.toggled_by_user.connect(lambda: self.app_id and self.controller.toggle_favorite(self.app_id))
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        title_row.addWidget(self.name, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(self.star, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch()
        self.description = Label()
        self.description.setObjectName("muted")
        self.description.setWordWrap(True)
        chips = QHBoxLayout()
        chips.setSpacing(8)
        self.status_chip = Chip()
        self.help = HelpBubble()
        self.new_chip = Chip("Nouveau", "new")
        self.kind_chip = Chip(KIND_LABEL)
        self.versions_label = Label()
        self.versions_label.setObjectName("accent")
        chips.addWidget(self.status_chip)
        chips.addWidget(self.help)
        chips.addWidget(self.new_chip)
        chips.addWidget(self.kind_chip)
        chips.addWidget(self.versions_label)
        chips.addStretch()
        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.primary = QPushButton()
        self.primary.setObjectName("primary")
        self.primary.setCursor(Qt.CursorShape.PointingHandCursor)
        self.primary.setMinimumWidth(190)
        self.primary.clicked.connect(self._primary_clicked)
        self.secondary = QPushButton()
        self.secondary.setCursor(Qt.CursorShape.PointingHandCursor)
        self.secondary.clicked.connect(lambda: self.app_id and self.controller.launch(self.app_id))
        # Secondary actions: never as prominent as « Lancer ». Red is kept for the final confirmation.
        # « ⋯ »: secondary actions (folder, desktop shortcut, GitHub, project page, uninstall) in one menu.
        self.manage_button = QPushButton()  # « ⋯ » drawn as an icon: the charter fonts have no such glyph
        self.manage_button.setObjectName("manage")
        self.manage_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.manage_button.setToolTip("Gérer l'application")
        self.manage_button.setAccessibleName("Gérer l'application")
        self.manage_button.clicked.connect(self._show_manage_menu)
        # Running instances: a cross right after « Lancer » closes them all (after a confirmation).
        self.close_button = QPushButton()  # cross drawn as an icon: the font glyph « × » sits off-centre
        self.close_button.setObjectName("closeInstances")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(lambda: self._act("close"))
        self.history_button = QPushButton("Historique des versions")
        self.history_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.history_button.clicked.connect(lambda: self._act("history"))
        # Same height as « Lancer » so the row lines up; the cross stays square.
        height = self.primary.sizeHint().height()
        self.close_button.setFixedSize(height, height)
        self.manage_button.setFixedSize(height, height)
        self.manage_button.setIcon(line_icon("more", "text.primary"))
        self.manage_button.setIconSize(QSize(22, 22))
        self.close_button.setIcon(line_icon("close", "danger.text"))
        self.close_button.setIconSize(QSize(22, 22))
        actions.addWidget(self.primary)
        actions.addWidget(self.close_button)
        actions.addWidget(self.secondary)
        actions.addWidget(self.manage_button)
        actions.addStretch()
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress_label = Label()
        self.progress_label.setObjectName("muted")
        self.error = Label()
        self.error.setObjectName("warning")
        self.error.setWordWrap(True)
        # Planned / in development: what the details page says instead of a download button.
        self.lifecycle = Label()
        self.lifecycle.setObjectName("accent")
        self.lifecycle.setWordWrap(True)
        info.addLayout(title_row)
        info.addWidget(self.description)
        info.addLayout(chips)
        info.addWidget(self.lifecycle)
        info.addSpacing(4)
        info.addLayout(actions)
        info.addWidget(self.progress)
        info.addWidget(self.progress_label)
        info.addWidget(self.error)
        # Discreet: only for applications the tool declares, detailed on demand.
        self.assistant_link = text_button("Compatible avec les assistants IA", "link")
        self.assistant_link.setCheckable(True)
        self.assistant_info = QWidget()
        assistant_box = QVBoxLayout(self.assistant_info)
        assistant_box.setContentsMargins(0, 0, 0, 0)
        self.assistant_text = Label()
        self.assistant_text.setObjectName("muted")
        self.assistant_text.setWordWrap(True)
        self.assistant_open = text_button("Ouvrir ReefKit Tools")
        self.assistant_open.clicked.connect(lambda: self.open_tools.emit(self.app_id or ""))
        assistant_box.addWidget(self.assistant_text)
        assistant_box.addWidget(self.assistant_open, 0, Qt.AlignmentFlag.AlignLeft)
        self.assistant_link.toggled.connect(self.assistant_info.setVisible)
        self.assistant_info.hide()
        info.addWidget(self.assistant_link, 0, Qt.AlignmentFlag.AlignLeft)
        info.addWidget(self.assistant_info)
        info.addStretch()
        self.header.addLayout(info, 1)
        root.addWidget(header_frame)

        # Developer test build: only built when GitHub confirmed access to the private repository.
        self.dev_frame, dev_box = panel()
        dev_header = QHBoxLayout()
        dev_title = Label("Version de test")
        dev_title.setObjectName("section")
        self.dev_chip = Chip("Accès développeur vérifié", "test")
        dev_header.addWidget(dev_title)
        dev_header.addWidget(self.dev_chip)
        dev_header.addStretch()
        self.dev_link = QPushButton("Voir la release de test sur GitHub")
        self.dev_link.setObjectName("link")
        self.dev_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dev_link.clicked.connect(self._open_dev_release)
        dev_header.addWidget(self.dev_link)
        dev_box.addLayout(dev_header)
        self.dev_info = Label()
        self.dev_info.setObjectName("fieldValue")
        self.dev_info.setWordWrap(True)
        self.dev_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.dev_hint = Label()
        self.dev_hint.setObjectName("muted")
        self.dev_hint.setWordWrap(True)
        self.dev_problem = Label()
        self.dev_problem.setObjectName("warning")
        self.dev_problem.setWordWrap(True)
        self.dev_button = QPushButton()
        self.dev_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dev_button.clicked.connect(self._dev_clicked)
        dev_box.addWidget(self.dev_info)
        dev_box.addWidget(self.dev_hint)
        dev_box.addWidget(self.dev_problem)
        dev_box.addWidget(self.dev_button, 0, Qt.AlignmentFlag.AlignLeft)
        root.addWidget(self.dev_frame)

        # Details grid.
        details_frame, details_box = panel()
        section = Label("Informations")
        section.setObjectName("section")
        details_box.addWidget(section)
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(8)
        self.fields: dict[str, QLabel] = {}
        rows = [
            ("installed", "Version installée"),
            ("latest", "Dernière version"),
            ("published", "Publiée le"),
            ("size", "Taille du téléchargement"),
            ("status", "Statut"),
            ("source", "Installation"),
            ("location", "Emplacement"),
        ]
        for index, (key, label) in enumerate(rows):
            name = Label(label)
            name.setObjectName("fieldLabel")
            value = Label("—")
            value.setObjectName("fieldValue")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(name, index, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(value, index, 1)
            self.fields[key] = value
        grid.setColumnStretch(1, 1)
        details_box.addLayout(grid)
        self.repo_link = QPushButton()
        self.repo_link.setObjectName("link")
        self.repo_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.repo_link.clicked.connect(self._open_repository)
        details_box.addWidget(self.repo_link, 0, Qt.AlignmentFlag.AlignLeft)
        self.repo_link.hide()  # « Voir sur GitHub » lives in the « ⋯ » menu
        self.note = Label()
        self.note.setObjectName("muted")
        self.note.setWordWrap(True)
        details_box.addWidget(self.note)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.open_folder = QPushButton("Ouvrir le dossier")
        self.open_folder.clicked.connect(self._open_folder)
        self.rollback = QPushButton()
        self.rollback.clicked.connect(self._rollback)
        self.pick_exe = QPushButton("Choisir l'exécutable…")
        self.pick_exe.setToolTip("Indiquer l'emplacement d'une installation que ReefKit n'a pas détectée")
        self.pick_exe.clicked.connect(self._pick_executable)
        self.forget = QPushButton("Oublier cet exécutable")
        self.forget.clicked.connect(lambda: self.app_id and self.controller.forget_manual(self.app_id))
        self.postpone = QPushButton("Reporter la mise à jour")
        self.postpone.clicked.connect(lambda: self.app_id and self.controller.postpone(self.app_id))
        self.open_folder.hide()  # « Ouvrir le dossier d'installation » lives in the « ⋯ » menu
        for button in (self.history_button, self.rollback, self.pick_exe, self.forget, self.postpone):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            tools.addWidget(button)
        tools.addStretch()
        details_box.addLayout(tools)
        root.addWidget(details_frame)

        # Release notes ("Nouveautés").
        notes_frame, notes_box = panel()
        notes_header = QHBoxLayout()
        self.notes_title = Label("Nouveautés")
        self.notes_title.setObjectName("section")
        self.release_link = QPushButton("Voir la release sur GitHub")
        self.release_link.setObjectName("link")
        self.release_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.release_link.clicked.connect(self._open_release)
        notes_header.addWidget(self.notes_title)
        notes_header.addStretch()
        notes_header.addWidget(self.release_link)
        notes_box.addLayout(notes_header)
        self.notes_meta = Label()
        self.notes_meta.setObjectName("muted")
        notes_box.addWidget(self.notes_meta)
        self.notes = MarkdownView()
        self.notes.setMinimumHeight(260)
        self.notes.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.notes_empty = Label()
        self.notes_empty.setObjectName("muted")
        self.notes_empty.setWordWrap(True)
        notes_box.addWidget(self.notes, 1)
        notes_box.addWidget(self.notes_empty)
        root.addWidget(notes_frame, 1)
        self.notes_frame = notes_frame
        self.bottom_stretch = QWidget()
        root.addWidget(self.bottom_stretch, 1)

        self.actions = None  # AppActions, set by the main window
        controller.view_changed.connect(self._maybe_refresh)
        controller.instances_changed.connect(self._refresh_if_shown)
        controller.views_changed.connect(self._refresh_if_shown)
        controller.running_conflict.connect(self._running_conflict)

    # --- binding --------------------------------------------------------------------------------------

    def show_app(self, app_id: str) -> None:
        if app_id != self.app_id:
            self.assistant_link.setChecked(False)
        self.app_id = app_id
        self.refresh()
        self.controller.mark_notes_seen(app_id)
        self.controller.mark_news_seen(app_id)

    def set_actions(self, actions) -> None:
        self.actions = actions

    def _show_manage_menu(self) -> None:
        if self.actions is not None and self.app_id:
            self.actions.show_manage_menu(self.app_id, self.manage_button)

    def _act(self, key: str) -> None:
        if self.actions is not None and self.app_id:
            self.actions.run(key, self.app_id)

    def _maybe_refresh(self, app_id: str) -> None:
        if app_id == self.app_id:
            self._refresh_if_shown()

    def _refresh_if_shown(self) -> None:
        # A page behind another one is refreshed by show_app() when it comes back.
        if self.isVisibleTo(self.window()):
            self.refresh()

    def resizeEvent(self, event) -> None:
        narrow = self.width() < 720
        self.header.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        super().resizeEvent(event)

    def refresh(self) -> None:
        view = self.controller.view(self.app_id) if self.app_id else None
        if view is None:
            if self.app_id is not None and self.isVisible():
                self.back_to_library.emit()
            return
        app, installation, release = view.app, view.installation, view.release
        small = app_pixmap(app, 160, greyed=view.greyed, icon=view.mascot_icon)
        self.icon.set_mascot(small, view.mascot_id, app_pixmap(app, 256, greyed=view.greyed, icon=view.mascot_icon))
        self.name.setText(app.display_name)
        self.star.set_favorite(view.favorite, app.display_name)
        self.description.setText(app.description or "Aucune description.")
        self.status_chip.setText(status_text(view))
        self.status_chip.set_tone(STATUS_TONES[view.status])
        self.help.set_content(app.display_name, app.features)
        self.new_chip.setVisible(view.notes_unseen)
        self.kind_chip.setVisible(app.is_tool)
        known = connector_info(app.id, self.controller.views)
        self.assistant_link.setVisible(known is not None)
        self.assistant_info.setVisible(known is not None and self.assistant_link.isChecked())
        if known:
            self.assistant_text.setText(
                f"{known.features}\nÀ autoriser : {known.needs}\n{self.connector_state(app.id)}"
            )
        if view.update_available and installation and view.resolved:
            self.versions_label.setText(f"{installation.version}  →  {view.resolved.version}")
        else:
            self.versions_label.setText("")

        action = primary_action(view)
        self.primary.setText(action.label)
        self.primary.setEnabled(action.enabled)
        self.primary.setProperty("action", action.key)
        self.primary.setVisible(action.key != "none")
        busy_now = view.task is not None
        self.manage_button.setVisible(True)  # « Thème de la mascotte » is always in the menu
        self.manage_button.setEnabled(not busy_now or installation is None)
        running = self.controller.running_count(app.id)
        self.close_button.setVisible(running > 0 and not app.is_tool)
        plural = "s" if running > 1 else ""
        tip = f"Fermer {app.display_name} ({running} instance{plural} ouverte{plural})"
        self.close_button.setToolTip(tip)
        self.close_button.setAccessibleName(tip)
        self.history_button.setVisible(self.controller.has_history(app.id))
        lifecycle = ""
        if app.is_tool and app.status is not AppStatus.AVAILABLE:
            lifecycle = "Cet outil n'est pas encore publié : aucune version n'est téléchargeable pour le moment."
        elif app.status is AppStatus.IN_DEVELOPMENT:
            lifecycle = "Cette application est en cours de développement. Aucune version publique n'est disponible."
        elif app.status is AppStatus.PLANNED:
            lifecycle = "Cette application est prévue dans la suite ReefKit. Elle n'est pas encore téléchargeable."
        if lifecycle and app.development_builds:
            lifecycle += " Des versions de test sont réservées aux testeurs autorisés."
        self.lifecycle.setText(lifecycle)
        self.lifecycle.setVisible(bool(lifecycle))
        self._refresh_dev(view)
        secondary = secondary_actions(view)
        self.secondary.setVisible(bool(secondary))
        if secondary:
            self.secondary.setText(secondary[0].label)

        task = view.task
        self.progress.setVisible(task is not None)
        self.progress_label.setVisible(task is not None)
        if task is not None:
            if task.fraction is None:
                self.progress.setRange(0, 0)
            else:
                self.progress.setRange(0, 1000)
                self.progress.setValue(int(task.fraction * 1000))
            text = STAGES.get(task.stage, "")
            if task.stage == "download" and task.total:
                text += f" : {human_size(task.done)} sur {human_size(task.total)}"
            self.progress_label.setText(text)
        self.error.setVisible(bool(view.error))
        self.error.setText(view.error or "")

        f = self.fields
        f["installed"].setText(installation.version or "inconnue" if installation else "Non installée")
        latest = view.latest_version or "—"
        if view.release_from_cache and release is not None:
            latest += "  (cache)"
        f["latest"].setText(latest)
        f["published"].setText(format_date(release.published_at) if release else "—")
        f["size"].setText(human_size(view.download_size))
        shown = status_text(view)
        f["status"].setText((view.release_error and f"{shown} — {view.release_error}") or shown)
        source = installation.source if installation else "—"
        if installation is not None and installation.development:
            source += " · version de test"
        f["source"].setText(source)
        f["location"].setText(str(installation.directory) if installation else "—")
        self.repo_link.setText(f"Dépôt GitHub : {app.repository}")
        self.repo_link.setVisible(False)

        notes = []
        if release is not None and view.resolved is None:
            notes.append("Cette release ne contient aucun fichier Windows compatible : installation impossible.")
        if view.resolved is not None and view.resolved.legacy:
            notes.append("Release antérieure à la convention ReefKit : fichiers reconnus grâce au catalogue.")
        outside = view.outside_sandbox
        pc_copy = self.controller.is_pc_copy(app.id)
        if pc_copy:
            notes.append(
                "Bac à sable : copie installée sur ce PC, en lecture seule. Vous pouvez la lancer ; une mise à jour "
                "installe une copie séparée dans le bac à sable, et la désinstallation se fait avec Lancer-ReefKit.bat."
            )
        elif outside is not None:
            version = f" {outside.version}" if outside.version else ""
            notes.append(
                f"Bac à sable : cette copie de test est séparée de celle installée sur ce PC"
                f"{version} ({outside.directory}), qui n'est pas modifiée."
            )
        if installation is not None and not installation.managed and not pc_copy:
            notes.append(
                "Cette installation n'a pas été faite par ReefKit : une mise à jour installera la nouvelle version "
                "dans le dossier de ReefKit, sans modifier ni supprimer l'emplacement actuel."
            )
        if view.postponed_version and view.update_available:
            notes.append(f"Mise à jour {view.postponed_version} reportée : elle ne sera pas installée automatiquement.")
        if app.user_data:
            places = ", ".join(location.content.lower() for location in app.user_data)
            notes.append(f"Vos données ({places}) sont conservées lors des mises à jour.")
        self.note.setText("\n".join(notes))
        self.note.setVisible(bool(notes))

        busy = task is not None
        self.open_folder.setVisible(False)
        previous = self.controller.previous_version(app.id)
        self.rollback.setVisible(bool(previous) and not busy)
        self.rollback.setText(f"Restaurer la version {previous}" if previous else "")
        manual = installation is not None and installation.kind == "manual"
        self.pick_exe.setVisible(installation is None and not busy and app.published)
        self.forget.setVisible(manual and not busy)
        self.postpone.setVisible(
            view.update_available and not busy and view.postponed_version != (view.resolved and view.resolved.version)
        )

        self.notes_frame.setVisible(view.available)
        self.bottom_stretch.setVisible(not view.available)
        self.release_link.setVisible(release is not None)
        if release is None:
            self.notes_meta.setText("")
            self.notes.hide()
            self.notes_empty.show()
            self.notes_empty.setText(
                view.release_error or "Les notes de version seront affichées après la vérification des mises à jour."
            )
        else:
            self.notes_title.setText(f"Nouveautés de la version {release.version}")
            self.notes_meta.setText(f"{release.name} · publiée le {format_date(release.published_at)}")
            if release.body.strip():
                self.notes.set_markdown(release.body)
                self.notes.show()
                self.notes_empty.hide()
            else:
                self.notes.hide()
                self.notes_empty.show()
                self.notes_empty.setText("Cette release ne contient pas de notes de version.")

    def _refresh_dev(self, view) -> None:
        """The test-build panel exists only for a verified developer; everyone else sees the public page."""
        dev = view.dev
        self.dev_frame.setVisible(dev is not None)
        if dev is None:
            return
        release = dev.release
        self.dev_link.setVisible(bool(release and release.html_url.startswith("https://github.com/")))
        if release is not None:
            kind = "installeur Windows" if release.asset.kind == "installer" else "archive portable"
            channel = "pré-release" if release.prerelease else "release"
            self.dev_info.setText(
                f"Version {release.version} ({channel}) · publiée le {format_date(release.published_at)}\n"
                f"{release.asset.name} · {kind} · {human_size(release.asset.size)}"
            )
            hints = ["Empreinte SHA-256 fournie : le fichier sera vérifié avant l'installation."]
            if view.installation is not None and view.installation.development:
                hints.append(f"Version de test installée : {view.installation.version or 'inconnue'}.")
            if not view.app.published:
                hints.append(
                    "Le catalogue ne décrit pas encore l'exécutable de cette application : installation impossible."
                )
            self.dev_hint.setText("\n".join(hints))
        else:
            self.dev_info.setText("Aucune version de test installable.")
            self.dev_hint.setText("")
        self.dev_hint.setVisible(bool(self.dev_hint.text()))
        self.dev_problem.setText(dev.problem or "")
        self.dev_problem.setVisible(bool(dev.problem))
        action = dev_build_action(view)
        self.dev_button.setVisible(action is not None)
        if action is not None:
            self.dev_button.setText(action.label)
            self.dev_button.setEnabled(action.enabled)

    def _dev_clicked(self) -> None:
        view = self.controller.view(self.app_id) if self.app_id else None
        if view is None or not view.test_build:
            return
        release = view.dev.release
        integrity = "Sa taille et son empreinte SHA-256 seront vérifiées."
        if release.asset.kind == "installer":
            consequence = (
                "Après vérification, l'installeur sera exécuté avec les options du catalogue "
                "(installation pour votre compte, sans droits d'administrateur)."
            )
        else:
            consequence = (
                "L'archive sera extraite dans le dossier de ReefKit ; rien n'est exécuté avant que vous lanciez."
            )
        if dialogs.ask(
            self,
            "Installer une version de test",
            f"Télécharger {release.asset.name} ({human_size(release.asset.size)}), version de test "
            f"{release.version} de {view.app.display_name} ?\n\n{integrity}\n{consequence}\n\n"
            "Une version de test peut être instable. Vos données sont conservées.",
        ):
            self.controller.install_dev(view.app.id)

    def _open_dev_release(self) -> None:
        view = self.controller.view(self.app_id) if self.app_id else None
        if view and view.dev and view.dev.release and view.dev.release.html_url.startswith("https://github.com/"):
            QDesktopServices.openUrl(QUrl(view.dev.release.html_url))

    # --- actions --------------------------------------------------------------------------------------

    def _primary_clicked(self) -> None:
        if not self.app_id:
            return
        action = self.primary.property("action")
        if action == "launch":
            self.controller.launch(self.app_id)
        elif action in ("install", "update"):
            # One path for every install: the same confirmations as the context menu (set by the main window).
            if self.actions is not None:
                self.actions.install(self.app_id)
        elif action == "cancel":
            self.controller.cancel(self.app_id)
        elif action == "retry":
            self.controller.retry(self.app_id)

    def _running_conflict(self, app_id: str) -> None:
        view = self.controller.view(app_id)
        if view is None:
            return
        # A test build has no public update to postpone: its dialog offers "Annuler" instead of "Reporter".
        test_build = self.controller.last_was_test_build(app_id)
        box = dialogs.message_box(self, "Application ouverte", f"{view.app.display_name} est en cours d'utilisation.")
        box.setIcon(QMessageBox.Icon.Information)
        if test_build:
            box.setInformativeText(
                "Fermez-la puis réessayez pour installer la version de test. ReefKit ne la fermera pas."
            )
        else:
            box.setInformativeText("Fermez-la puis réessayez, ou reportez la mise à jour. ReefKit ne la fermera pas.")
        retry = box.addButton("Réessayer", QMessageBox.ButtonRole.AcceptRole)
        later = box.addButton("Annuler" if test_build else "Reporter", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(retry)
        box.exec()
        if box.clickedButton() is retry:
            self.controller.retry_after_conflict(app_id)
        elif box.clickedButton() is later and not test_build:
            self.controller.postpone(app_id)

    def _open_repository(self) -> None:
        view = self.controller.view(self.app_id) if self.app_id else None
        if view:
            QDesktopServices.openUrl(QUrl(view.app.repository_url))

    def _open_release(self) -> None:
        view = self.controller.view(self.app_id) if self.app_id else None
        if view and view.release and view.release.html_url.startswith("https://github.com/"):
            QDesktopServices.openUrl(QUrl(view.release.html_url))

    def _open_folder(self) -> None:
        view = self.controller.view(self.app_id) if self.app_id else None
        if view and view.installation and view.installation.directory.is_dir():
            windows.open_folder(view.installation.directory)

    def _rollback(self) -> None:
        if not self.app_id:
            return
        previous = self.controller.previous_version(self.app_id)
        if dialogs.ask(
            self,
            "Restaurer la version précédente",
            f"Revenir à la version {previous} ? La version actuelle reste disponible pour revenir en arrière.",
        ):
            self.controller.rollback(self.app_id)

    def _pick_executable(self) -> None:
        if self.app_id:
            pick_executable(self, self.controller, self.app_id)


__all__ = ["AppPage", "Status"]
