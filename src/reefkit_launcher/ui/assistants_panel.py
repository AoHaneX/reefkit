"""« Connecter mon assistant IA » : one card per assistant, automatic connection first.

Detection and every change run in workers. A change only happens after the user confirmed what it does
(``core/assistants.py`` writes; this file asks and reports). The prompt and the manual steps stay available for
each assistant, behind the « ⋯ » button. Whatever must be read or copied opens in a window of its own.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QFileInfo, QSize, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFileIconProvider,
    QFrame,
    QHBoxLayout,
    QMenu,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from reefkit_launcher.core import assistants, tools
from reefkit_launcher.core.assistants import ASSISTANTS, Environment, Outcome, State, Status, assistant
from reefkit_launcher.core.mcp_config import Backups, ConfigError
from reefkit_launcher.core.tools_cli import Snapshot
from reefkit_launcher.paths import is_sandbox
from reefkit_launcher.ui import dialogs, theme
from reefkit_launcher.ui.tool_panel import CommandRow, copy_text, muted, text_view
from reefkit_launcher.ui.widgets import (
    Chip,
    Label,
    breakable,
    button,
    clear,
    default_logo,
    flow,
    line_icon,
    refresh_button,
    split_row,
    title,
)

COPIED_MESSAGE = "Prompt copié ! Collez-le dans votre assistant IA."
COPIED_MS = 5000
OTHER = "other"
ICON_SIZE = 36
MAIN_WIDTH = 170  # « Vérifier la connexion », « Connecter » and « Réparer » share it
TONES = {
    State.NOT_DETECTED: "",
    State.AVAILABLE: "",
    State.NOT_CONFIGURED: "",
    State.CONFIGURED: "ok",
    State.RESTART: "update",
    State.VERIFIED: "ok",
    State.WRONG: "error",
    State.INCOMPATIBLE: "error",
}
CONNECTED = (State.CONFIGURED, State.RESTART, State.VERIFIED)


def permission_lines(snapshot: Snapshot | None) -> list[str]:
    """What an assistant can do today through ReefKit Tools, in plain words."""
    if snapshot is None:
        return ["Les permissions seront visibles dès que ReefKit Tools aura répondu."]
    lines = []
    for connector in snapshot.connectors:
        if connector.state != "available":
            continue
        rights = "lecture seule" if connector.read_only else "modifications autorisées"
        if connector.id == "shrimpit":
            rights += f", {len(snapshot.allowed_dirs)} dossier(s) autorisé(s)"
        lines.append(f"{connector.name} : {rights}")
    return lines or ["Aucune application n'est encore utilisable."]


class AssistantsPanel(QFrame):
    def __init__(self, page, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.page = page  # the ToolsPage: the installed tool, its command line and its connectors
        self.controller = page.controller
        home = self.controller.paths.home
        self.env = Environment.isolated(home / "profile") if is_sandbox() else Environment.system()
        self.backups = Backups(home / "Backups" / "assistants")
        self.statuses: dict[str, Status] = {}
        self.messages: dict[str, str] = {}
        self.restart: set[str] = set()  # changed here: the assistant has not been restarted as far as we know
        self.verified: set[str] = set()
        self.busy = False
        self.offer_pending = False  # first installation: propose to connect several assistants
        self.dialog: ConnectDialog | None = None
        self.help: HelpDialog | None = None  # verification, prompt or manual steps
        self.icons: dict[str, Path] = {}

        self.setObjectName("panel")
        box = QVBoxLayout(self)
        box.setContentsMargins(*theme.PANEL_MARGINS)
        box.setSpacing(theme.PANEL_SPACING)
        box.addWidget(title("Connecter mon assistant IA"))
        box.addWidget(
            muted(
                "Connectez votre assistant une seule fois pour lui permettre d'utiliser les applications ReefKit "
                "compatibles. Les assistants utilisés seulement dans un navigateur ne sont pas concernés."
            )
        )
        self.connect_several = button("Connecter plusieurs assistants…")
        self.connect_several.clicked.connect(self.open_group)
        self.detect_button = refresh_button("Actualiser la détection")
        self.detect_button.clicked.connect(self.detect)
        box.addWidget(flow(self.connect_several, self.detect_button))
        self.hint = muted("")
        box.addWidget(self.hint)
        self.copied = Label(COPIED_MESSAGE)
        self.copied.setObjectName("accent")
        self.copied.setWordWrap(True)
        self.copied.hide()
        self._copied_timer = QTimer(self)
        self._copied_timer.setSingleShot(True)
        self._copied_timer.timeout.connect(self.copied.hide)
        box.addWidget(self.copied)
        self.path_warning = Label()
        self.path_warning.setObjectName("warning")
        self.path_warning.setWordWrap(True)
        box.addWidget(self.path_warning)
        self.cards = QVBoxLayout()
        self.cards.setSpacing(10)
        box.addLayout(self.cards)

    # --- state ----------------------------------------------------------------------------------------

    def executable(self) -> Path | None:
        return self.page.executable()

    def custom(self, key: str) -> str | None:
        value = self.controller.settings.assistant_files.get(key)
        return value if isinstance(value, str) else None

    def state_of(self, status: Status) -> State:
        if status.state is State.CONFIGURED:
            if status.key in self.verified:
                return State.VERIFIED
            if status.key in self.restart:
                return State.RESTART
        return status.state

    def refresh(self) -> None:
        executable = self.executable()
        ready = executable is not None
        hint = "" if ready else "Installez ReefKit Tools pour connecter votre assistant."
        if ready and self.busy:
            hint = "Recherche de vos assistants…" if not self.statuses else "Opération en cours…"
        self.hint.setText(hint)
        self.hint.setVisible(bool(hint))
        warning = ""
        if ready and not executable.is_relative_to(self.controller.paths.bin / tools.TOOL_ID):
            warning = (
                "Le chemin permanent n'a pas pu être créé : une connexion faite maintenant serait à refaire après "
                "la prochaine mise à jour. Réinstallez ReefKit Tools pour le rétablir."
            )
        self.path_warning.setText(warning)
        self.path_warning.setVisible(bool(warning))
        self.connect_several.setEnabled(ready and not self.busy and bool(self.statuses))
        self.detect_button.setEnabled(not self.busy)
        clear(self.cards)
        installed, others = [], []
        for item in ASSISTANTS:
            status = self.statuses.get(item.key)
            if status is not None and (ready or status.present):
                (installed if status.present else others).append(self._card(item.key, item.label, status))
        if ready:
            others.append(self._other_card())
        self._group("installed", "Installés sur ce PC", installed)
        self._group("others", "Non installés et autres", others)
        if not ready:
            self.copied.hide()
            if self.help is not None:
                self.help.close()

    def _group(self, key: str, label: str, cards: list[QFrame]) -> None:
        """Cards under a heading that folds them away; open until the user closes it, then remembered."""
        if not cards:
            return
        heading = button(f"{label} ({len(cards)})", "group")
        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(self.cards.spacing())
        for card in cards:
            column.addWidget(card)

        def show(closed: bool) -> None:
            heading.setIcon(line_icon("chevron-right" if closed else "chevron-down"))
            heading.setAccessibleDescription("Groupe replié" if closed else "Groupe ouvert")
            body.setVisible(not closed)

        def toggle() -> None:
            folded = self.controller.settings.assistant_groups_closed
            closed = key not in folded
            folded.append(key) if closed else folded.remove(key)
            self.controller.save_settings()
            show(closed)

        heading.clicked.connect(toggle)
        self.cards.addWidget(heading)
        self.cards.addWidget(body)
        show(key in self.controller.settings.assistant_groups_closed)

    def detect(self) -> None:
        """Look for the assistants again (a few files, in a worker)."""
        self._work(lambda: None)

    def _work(self, action: Callable[[], object], done: Callable[[object], None] | None = None) -> None:
        if self.busy:
            return
        env, backups, executable = self.env, self.backups, self.executable()
        custom = {item.key: self.custom(item.key) for item in ASSISTANTS}

        def work(report, cancelled):
            error, result = "", None
            try:
                result = action()
            except (ConfigError, OSError) as failure:
                error = str(failure) if isinstance(failure, ConfigError) else "Accès refusé ou fichier indisponible."
            statuses = {
                item.key: assistants.inspect(env, item, executable, backups, custom[item.key]) for item in ASSISTANTS
            }
            icons = {item.key: found for item in ASSISTANTS if (found := assistants.icon_file(env, item))}
            return statuses, icons, result, error

        def finished(outcome: tuple) -> None:
            statuses, self.icons, result, error = outcome
            self.busy, self.statuses = False, statuses
            if executable != self.executable():  # installed or removed meanwhile: these states are stale
                self._work(lambda: None)
                return
            if error:
                self.messages[""] = error
                dialogs.inform(self, "Connexion", error)
            elif done is not None:
                done(result)
            self.refresh()
            if self.offer_pending:
                self.offer_pending = False
                if any(s.present and s.state not in CONNECTED for s in statuses.values()):
                    self.open_group()

        def failed(_error: BaseException) -> None:
            self.busy = False
            self.refresh()
            self.hint.setText("La détection a échoué (voir les journaux).")
            self.hint.show()

        self.busy = True
        self.refresh()
        self.controller.runner.start(work, finished, failed)

    # --- cards ----------------------------------------------------------------------------------------

    def _logo(self, key: str) -> Label:
        ratio = self.devicePixelRatioF()
        side = round(ICON_SIZE * ratio)
        source, pixmap = self.icons.get(key), QPixmap()
        if source is not None and source.suffix.lower() == ".png":
            pixmap = QPixmap(str(source))
            if not pixmap.isNull():
                smooth = Qt.TransformationMode.SmoothTransformation
                pixmap = pixmap.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio, smooth)
                pixmap.setDevicePixelRatio(ratio)
        elif source is not None:
            pixmap = QFileIconProvider().icon(QFileInfo(str(source))).pixmap(QSize(ICON_SIZE, ICON_SIZE), ratio)
        if pixmap.isNull():
            pixmap = default_logo(key, side)
            pixmap.setDevicePixelRatio(ratio)
        logo = Label(alignment=Qt.AlignmentFlag.AlignCenter)
        logo.setFixedSize(ICON_SIZE, ICON_SIZE)
        logo.setPixmap(pixmap)
        return logo

    def _frame(self, key: str) -> tuple[QFrame, QVBoxLayout]:
        """A card: the logo on the left, everything else in a column beside it."""
        frame = QFrame()
        frame.setObjectName("panel")
        frame.setProperty("assistant", key)
        row = QHBoxLayout(frame)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(14)
        row.addWidget(self._logo(key), 0, Qt.AlignmentFlag.AlignTop)
        layout = QVBoxLayout()
        layout.setSpacing(8)
        row.addLayout(layout, 1)
        return frame, layout

    def _card(self, key: str, label: str, status: Status) -> QFrame:
        frame, layout = self._frame(key)
        state = self.state_of(status)
        name = Label(label)
        name.setObjectName("fieldValue")
        more = button("", "manage")  # « ⋯ » drawn as an icon, as on the application pages
        more.setIcon(line_icon("more", "text.primary"))
        more.setIconSize(QSize(20, 20))
        more.setFixedSize(38, 38)  # as high as the buttons: every card has the same first line
        more.setToolTip(f"Autres options — {label}")
        more.setAccessibleName(f"Autres options — {label}")
        more.setEnabled(not self.busy)
        more.clicked.connect(lambda _=False, k=key, anchor=more: self._show_menu(k, anchor))
        notes = [status.problem, self.messages.get(key, "")]
        shared = assistant(key).reads
        if state not in CONNECTED and shared and self.statuses[shared].configured:
            notes.append(
                f"Il lit aussi la configuration de {assistant(shared).label} : ReefKit peut déjà y apparaître."
            )
        if state is State.RESTART:
            notes.append(assistant(key).restart)
        for note in dict.fromkeys(filter(None, notes)):
            layout.addWidget(muted(breakable(note)))
        if status.duplicates:
            names = ", ".join(duplicate.label for duplicate in status.duplicates)
            layout.addWidget(muted(f"Doublon : {names} propose les mêmes fonctions que ReefKit Tools."))

        ready = self.executable() is not None
        controls: list[QWidget] = []
        doubles = None
        if status.present:
            if state in (State.AVAILABLE, State.NOT_CONFIGURED):
                main = button("Connecter", "accent")
                main.clicked.connect(lambda _=False, k=key: self.connect_assistant(k))
            elif state is State.WRONG and status.configured:
                main = button("Réparer", "accent")
                main.clicked.connect(lambda _=False, k=key: self.connect_assistant(k))
            elif state in CONNECTED:
                main = button("Vérifier la connexion")
                main.clicked.connect(lambda _=False, k=key: self.verify(k))
            else:
                main = None
            if main is not None:
                main.setEnabled(ready and not self.busy)
                main.setMinimumWidth(MAIN_WIDTH)
                controls.append(main)
            if status.configured:
                leave = button("Déconnecter", "danger")
                leave.setEnabled(not self.busy)
                leave.clicked.connect(lambda _=False, k=key: self.disconnect(k))
                controls.append(leave)
            if status.duplicates:
                doubles = button("Désactiver le doublon…", "danger")
                doubles.setEnabled(not self.busy)
                doubles.clicked.connect(lambda _=False, k=key: self.disable_duplicates(k))
        # The main action is last, next to « ⋯ »: it lines up from one card to the next.
        layout.insertWidget(0, split_row([name, Chip(state.value, TONES[state])], [*reversed(controls), more]))
        if doubles is not None:  # under the line that explains it; the first line stays short
            layout.addWidget(doubles, 0, Qt.AlignmentFlag.AlignRight)
        return frame

    def _other_card(self) -> QFrame:
        frame, layout = self._frame(OTHER)
        name = Label("Autre assistant")
        name.setObjectName("fieldValue")
        prompt = button("Copier le prompt de connexion")
        prompt.clicked.connect(lambda: self.copy_prompt(OTHER))
        manual = button("Configuration manuelle")
        manual.clicked.connect(lambda: self.show_detail(OTHER, "manual"))
        layout.addWidget(split_row([name], [prompt, manual]))
        layout.addWidget(muted("Pour une application installée sur ce PC qui accepte les serveurs MCP."))
        return frame

    def menu_entries(self, key: str) -> list[tuple[str, Callable[[], None]] | None]:
        """The rarer actions of a card; ``None`` is a separator."""
        status = self.statuses[key]
        ready = self.executable() is not None
        repair: list[tuple[str, Callable[[], None]]] = []
        if ready and status.present and status.configured and status.state is not State.WRONG:
            repair.append(("Réparer la configuration", lambda: self.connect_assistant(key)))
        if status.can_restore:
            repair.append(("Restaurer une sauvegarde", lambda: self.restore(key)))
        manual: list[tuple[str, Callable[[], None]]] = []
        if ready:
            manual.append(("Copier le prompt de connexion", lambda: self.copy_prompt(key)))
            manual.append(("Voir le prompt", lambda: self.show_detail(key, "prompt")))
            manual.append(("Configuration manuelle", lambda: self.show_detail(key, "manual")))
        where = [("Indiquer le fichier de configuration…", lambda: self.pick_file(key))]
        if self.custom(key):
            where.append(("Revenir à l'emplacement habituel", lambda: self._set_file(key, None)))
        entries: list[tuple[str, Callable[[], None]] | None] = []
        for group in filter(None, (repair, manual, where)):
            entries += ([None] if entries else []) + group
        return entries

    def _menu(self, key: str) -> QMenu:
        menu = QMenu(self)
        menu.setObjectName("manageMenu")
        for entry in self.menu_entries(key):
            if entry is None:
                menu.addSeparator()
            else:
                menu.addAction(entry[0]).triggered.connect(lambda _=False, run=entry[1]: run())
        return menu

    def _show_menu(self, key: str, anchor: QWidget) -> None:
        menu = self._menu(key)
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))
        menu.deleteLater()

    # --- actions, each after an explicit confirmation -------------------------------------------------

    def connect_assistant(self, key: str) -> None:
        executable = self.executable()
        if executable is None or self.busy:
            return
        item = assistant(key)
        files = "\n".join(str(path) for path in self.statuses[key].targets)
        permissions = "\n".join(f"• {line}" for line in permission_lines(self.page.snapshot))
        if not dialogs.confirm(
            self,
            f"Connecter {item.label}",
            f"{item.label} pourra utiliser, sur cet ordinateur, les applications ReefKit que vous autorisez.",
            "Connecter",
            destructive=False,
            details=(
                f"Ce qui change : l'entrée « reefkit » est ajoutée ou corrigée dans\n{files}\n"
                "Une copie de sauvegarde est faite avant ; vos autres réglages ne bougent pas.\n\n"
                f"Permissions actuelles, inchangées et communes à tous vos assistants :\n{permissions}"
            ),
        ):
            return
        env, backups, custom, cli = self.env, self.backups, self.custom(key), self.page.cli()

        def action():
            changed = assistants.connect(env, item, executable, backups, custom)
            return changed, assistants.verify(env, item, executable, backups, cli.mcp_tool_count, custom)

        def done(result: tuple) -> None:
            changed, verification = result
            self.restart.discard(key)
            self.verified.discard(key)
            if changed and verification.state is State.CONFIGURED:
                self.restart.add(key)
            self.show_result(key, verification)

        self._work(action, done)

    def verify(self, key: str) -> None:
        executable, cli = self.executable(), self.page.cli()
        if executable is None or cli is None:
            return
        env, backups, custom, item = self.env, self.backups, self.custom(key), assistant(key)

        def done(verification: assistants.Verification) -> None:
            self.restart.discard(key)
            self.verified.discard(key)
            self.show_result(key, verification)

        self._work(lambda: assistants.verify(env, item, executable, backups, cli.mcp_tool_count, custom), done)

    def disconnect(self, key: str) -> None:
        item = assistant(key)
        if not dialogs.confirm(
            self,
            f"Déconnecter {item.label}",
            f"Retirer ReefKit Tools de {item.label} ?",
            "Déconnecter",
            details="Seule l'entrée « reefkit » est retirée. Une copie de sauvegarde est faite avant.",
        ):
            return
        env, backups, custom = self.env, self.backups, self.custom(key)

        def done(_result: object) -> None:
            self.restart.discard(key)
            self.verified.discard(key)
            self.messages[key] = f"ReefKit Tools a été retiré. {item.restart}"

        self._work(lambda: assistants.disconnect(env, item, backups, custom), done)

    def restore(self, key: str) -> None:
        item = assistant(key)
        folder = self.backups.latest(key)
        if folder is None:
            return
        details = "La configuration revient à ce qu'elle était avant la dernière modification faite par ReefKit."
        if self.backups.modified_since(folder):
            details = (
                "Le fichier a été modifié depuis. Seules les entrées touchées par ReefKit seront remises ; "
                "vos autres changements sont conservés."
            )
        if not dialogs.confirm(
            self, f"Restaurer {item.label}", "Restaurer la dernière sauvegarde ?", "Restaurer", details=details
        ):
            return
        backups = self.backups

        def done(_result: object) -> None:
            self.restart.discard(key)
            self.verified.discard(key)
            self.messages[key] = f"Sauvegarde restaurée. {item.restart}"

        self._work(lambda: backups.restore(key), done)

    def disable_duplicates(self, key: str) -> None:
        item = assistant(key)
        names = "\n".join(f"• {d.label} ({d.path})" for d in self.statuses[key].duplicates)
        if not dialogs.confirm(
            self,
            "Désactiver le doublon",
            "ReefKit Tools propose déjà ces fonctions : votre assistant les voit en double.",
            "Désactiver",
            details=f"{names}\n\nUne sauvegarde est faite ; « Restaurer une sauvegarde » les remet.",
        ):
            return
        env, backups, custom = self.env, self.backups, self.custom(key)

        def done(_result: object) -> None:
            self.messages[key] = f"Doublon désactivé. {item.restart}"

        self._work(lambda: assistants.disable_duplicates(env, item, backups, custom), done)

    def pick_file(self, key: str) -> None:
        item = assistant(key)
        suffix = Path(item.configs[0]).suffix
        path, _ = QFileDialog.getOpenFileName(
            self, f"Configuration de {item.label}", str(self.env.home), f"Configuration (*{suffix})"
        )
        if path and Path(path).suffix.lower() == suffix:
            self._set_file(key, str(Path(path)))

    def _set_file(self, key: str, path: str | None) -> None:
        files = dict(self.controller.settings.assistant_files)
        if path is None:
            files.pop(key, None)
        else:
            files[key] = path
        self.controller.settings.assistant_files = files
        self.controller.save_settings()
        self.detect()

    # --- prompt and manual steps ----------------------------------------------------------------------

    def prompt(self, key: str) -> str:
        executable = self.executable()
        if executable is None:
            return ""
        return tools.connection_prompt(key, executable, self.page.view().installation.version)

    def copy_prompt(self, key: str) -> None:
        text = self.prompt(key)
        if not text:
            return
        copy_text(text)
        self.copied.show()
        self._copied_timer.start(COPIED_MS)

    def show_result(self, key: str, verification: assistants.Verification) -> None:
        """The outcome of a connection or a verification, and the sentence that proves it from the assistant."""
        item = assistant(key)
        self.messages.pop(key, None)
        if verification.state is State.VERIFIED:
            self.verified.add(key)
            heading = "Connexion vérifiée"
        elif verification.state is State.CONFIGURED:
            heading = f"Tout est prêt pour {item.label}"
        else:
            heading = f"{item.label} : à corriger"
            self.messages[key] = verification.message  # stays on the card once the window is closed
        dialog = self._open_help(heading)
        dialog.say(breakable(verification.message))
        if verification.state in (State.CONFIGURED, State.VERIFIED):
            dialog.say(f"Si vous venez de le connecter : {item.restart}")
            dialog.say(f"Envoyez cette phrase à {item.label} :")
            dialog.sentence = text_view(tools.CHECK_SENTENCE, 3)  # read in full, not cut in a one-line field
            dialog.add(dialog.sentence)
            copy = button("Copier la phrase", "accent")
            copy.clicked.connect(lambda: (copy_text(tools.CHECK_SENTENCE), copy.setText("Copié")))
            dialog.add(copy, Qt.AlignmentFlag.AlignLeft)
        dialog.open()

    def show_detail(self, key: str, kind: str) -> None:
        """The prompt or the manual steps of one assistant."""
        executable = self.executable()
        if executable is None:
            return
        label = dict(tools.CLIENTS)[key]
        dialog = self._open_help(f"{label} — {'prompt de connexion' if kind == 'prompt' else 'configuration manuelle'}")
        if kind == "prompt":
            dialog.add(text_view(self.prompt(key), 16))
            copy = button("Copier ce prompt", "accent")
            copy.clicked.connect(lambda: (self.copy_prompt(key), copy.setText("Copié")))
            dialog.add(copy, Qt.AlignmentFlag.AlignLeft)
        else:
            for number, step in enumerate(tools.manual_steps(key, executable), 1):
                text = f"{number}. {step.title}"
                dialog.add(muted(text) if step.text is None else CommandRow(text, step.text))
            docs = button("Ouvrir la documentation complète", "link")
            docs.clicked.connect(self.page.open_guide)
            dialog.add(docs, Qt.AlignmentFlag.AlignLeft)
        dialog.open()

    def _open_help(self, heading: str) -> HelpDialog:
        if self.help is not None:
            self.help.close()
            self.help.deleteLater()
        self.help = HelpDialog(self.window(), heading)
        return self.help

    # --- several at once ------------------------------------------------------------------------------

    def open_group(self) -> None:
        if self.executable() is None or not self.statuses:
            return
        self.dialog = ConnectDialog(self)
        self.dialog.open()  # not exec(): never blocks the launcher


class HelpDialog(QDialog):
    """A result or instructions: read, copy, close. It scrolls when the steps are long."""

    def __init__(self, parent: QWidget, heading: str) -> None:
        super().__init__(parent)
        self.setObjectName("root")
        self.setWindowTitle(heading)
        self.setMinimumWidth(560)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(*theme.PANEL_MARGINS)
        outer.setSpacing(theme.PANEL_SPACING)
        self.heading = title(heading)
        self.sentence: QWidget | None = None  # the verification sentence, when there is one
        outer.addWidget(self.heading)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        scroll.setWidget(body)
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(10)
        self.body.addStretch()
        outer.addWidget(scroll, 1)
        close = button("Fermer", "danger")
        close.clicked.connect(self.accept)
        outer.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        self.scroll, self.close_button = scroll, close

    def add(self, widget: QWidget, alignment: Qt.AlignmentFlag | None = None) -> None:
        if alignment is None:
            self.body.insertWidget(self.body.count() - 1, widget)
        else:
            self.body.insertWidget(self.body.count() - 1, widget, 0, alignment)

    def say(self, text: str) -> None:
        self.add(muted(text))

    def command_rows(self) -> list[CommandRow]:
        widgets = (self.body.itemAt(i).widget() for i in range(self.body.count()))
        return [widget for widget in widgets if isinstance(widget, CommandRow)]

    def showEvent(self, event) -> None:
        # As tall as its content, within the screen.
        outer, width = self.layout(), self.minimumWidth() + 40
        margins, body = outer.contentsMargins(), self.scroll.widget().layout()
        inner = width - margins.left() - margins.right()
        content = body.heightForWidth(inner) if body.hasHeightForWidth() else body.sizeHint().height()
        around = self.heading.sizeHint().height() + self.close_button.sizeHint().height() + 2 * outer.spacing()
        wanted = content + around + margins.top() + margins.bottom() + 8
        self.resize(width, min(wanted, int(self.screen().availableGeometry().height() * 0.8)))
        super().showEvent(event)


class ConnectDialog(QDialog):
    """« Quels assistants souhaitez-vous connecter ? » : nothing is ticked for the user."""

    def __init__(self, panel: AssistantsPanel) -> None:
        super().__init__(panel.window())
        self.panel = panel
        self.setObjectName("root")
        self.setWindowTitle("Connecter mes assistants")
        self.setMinimumWidth(520)
        box = QVBoxLayout(self)
        box.setContentsMargins(*theme.PANEL_MARGINS)
        box.setSpacing(theme.PANEL_SPACING)
        box.addWidget(title("Quels assistants souhaitez-vous connecter ?"))
        box.addWidget(
            muted(
                "Pour chaque case cochée, ReefKit sauvegarde la configuration puis y ajoute l'entrée « reefkit ». "
                "Aucune permission supplémentaire n'est accordée."
            )
        )
        self.boxes: dict[str, QCheckBox] = {}
        self.results: dict[str, Label] = {}
        for item in ASSISTANTS:
            status = panel.statuses[item.key]
            if not status.present or status.state is State.INCOMPATIBLE:
                continue
            done = status.state in CONNECTED
            check = QCheckBox(f"{item.label} (déjà configuré)" if done else item.label)
            check.setEnabled(not done)
            box.addWidget(check)
            result = muted("")
            result.setContentsMargins(28, 0, 0, 0)  # under its box
            result.hide()
            box.addWidget(result)
            self.boxes[item.key], self.results[item.key] = check, result
        if not self.boxes:
            box.addWidget(muted("Aucun assistant compatible n'a été détecté sur ce PC."))
        self.select_all = button("Tout sélectionner", "link")
        self.select_all.clicked.connect(lambda: self._tick(True))
        self.select_none = button("Tout désélectionner", "link")
        self.select_none.clicked.connect(lambda: self._tick(False))
        box.addWidget(flow(self.select_all, self.select_none))
        self.connect_button = button("Connecter les assistants sélectionnés", "primary")
        self.connect_button.clicked.connect(lambda: self.run(self.selected()))
        self.retry = button("Relancer les échecs")
        self.retry.hide()
        self.retry.clicked.connect(lambda: self.run(self.failed))
        self.later = button("Plus tard")
        self.later.clicked.connect(self.reject)
        box.addWidget(flow(self.connect_button, self.retry, self.later))
        # The other way round, for who prefers it or when ReefKit cannot write: the assistant does the work.
        self.prompt_link = button("Ou copier un prompt pour que mon assistant IA s'en charge", "link")
        self.prompt_link.clicked.connect(self.copy_prompt)
        box.addWidget(self.prompt_link, 0, Qt.AlignmentFlag.AlignLeft)
        self.copied = muted(COPIED_MESSAGE)
        self.copied.hide()
        box.addWidget(self.copied)
        self.failed: list[str] = []

    def _tick(self, value: bool) -> None:
        for check in self.boxes.values():
            if check.isEnabled():
                check.setChecked(value)

    def selected(self) -> list[str]:
        return [key for key, check in self.boxes.items() if check.isChecked() and check.isEnabled()]

    def _say(self, key: str, text: str) -> None:
        self.results[key].setText(text)
        self.results[key].show()

    def copy_prompt(self) -> None:
        self.panel.copy_prompt(tools.DETECT)
        self.copied.show()  # the panel's own message is behind this window

    def run(self, keys: list[str]) -> None:
        executable = self.panel.executable()
        if not keys or executable is None or self.panel.busy:
            return
        keys = list(keys)
        env, backups = self.panel.env, self.panel.backups
        custom = {key: self.panel.custom(key) for key in keys if self.panel.custom(key)}
        for key in keys:
            self._say(key, "En attente…")
        self.connect_button.setEnabled(False)
        self.retry.hide()
        self.panel.busy = True  # the cards must not write the same files meanwhile
        self.panel.refresh()

        def work(report, cancelled):
            return assistants.connect_many(env, keys, executable, backups, custom, report)

        def done(outcomes: list[Outcome]) -> None:
            self.failed = [o.key for o in outcomes if not o.ok]
            for outcome in outcomes:
                self._say(outcome.key, f"{'Configuré' if outcome.ok else 'Échec'} — {outcome.message}")
                if outcome.ok:
                    self.boxes[outcome.key].setEnabled(False)  # ticked and greyed: done
                    self.panel.restart.add(outcome.key)
            self.connect_button.setEnabled(True)
            self.retry.setVisible(bool(self.failed))
            self.later.setText("Fermer")
            self.panel.busy = False
            self.panel.detect()

        def failed(_error: BaseException) -> None:
            self.connect_button.setEnabled(True)
            self.panel.busy = False
            self.panel.refresh()
            for key in keys:
                self._say(key, "Échec — erreur inattendue (voir les journaux).")

        self.panel.controller.runner.start(work, done, failed, lambda key: self._say(key, "Configuration en cours…"))
