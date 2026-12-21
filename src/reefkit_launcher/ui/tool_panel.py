"""Page section of a GUI-less tool: what it is, the apps it works with, and commands to copy for AI assistants."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLineEdit, QPushButton, QVBoxLayout, QWidget

from reefkit_launcher.core.library import AppView
from reefkit_launcher.core.tools import CompatibleApp, Presence, compatible_apps, connections
from reefkit_launcher.ui import theme
from reefkit_launcher.ui.widgets import Label

KIND_LABEL = "Outil sans interface"
COPIED_MS = 1500


def copy_text(text: str) -> None:
    """Put ``text`` on the system clipboard."""
    QApplication.clipboard().setText(text)


def _muted(text: str) -> Label:
    label = Label(text)
    label.setObjectName("muted")
    label.setWordWrap(True)
    return label


def _section(text: str) -> Label:
    label = Label(text)
    label.setObjectName("section")
    return label


class CommandRow(QWidget):
    """A title, a read-only field holding the command, and a « Copier » button."""

    def __init__(self, title: str, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(_muted(title))
        line = QHBoxLayout()
        line.setSpacing(8)
        self.field = QLineEdit(text)
        self.field.setReadOnly(True)
        self.field.setCursorPosition(0)
        self.field.setAccessibleName(title)
        self.button = QPushButton("Copier")
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.setAccessibleName(f"Copier : {title}")
        self.button.clicked.connect(self._copy)
        line.addWidget(self.field, 1)
        line.addWidget(self.button)
        layout.addLayout(line)

    def _copy(self) -> None:
        copy_text(self.field.text())
        self.button.setText("Copié")
        QTimer.singleShot(COPIED_MS, lambda: self.button.setText("Copier"))


class ToolPanel(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("panel")
        root = QVBoxLayout(self)
        root.setContentsMargins(*theme.PANEL_MARGINS)
        root.setSpacing(theme.PANEL_SPACING)

        root.addWidget(_section(KIND_LABEL))
        self.about = _muted("")
        root.addWidget(self.about)

        root.addWidget(_section("Applications compatibles détectées"))
        self.apps_box = QVBoxLayout()
        self.apps_box.setSpacing(4)
        root.addLayout(self.apps_box)
        root.addWidget(
            _muted(
                "D'après les installations que ReefKit connaît. Une application absente n'empêche pas les autres "
                "de fonctionner."
            )
        )

        root.addWidget(_section("Assistants IA"))
        self.assistants_box = QVBoxLayout()
        self.assistants_box.setSpacing(10)
        root.addLayout(self.assistants_box)
        self.rows: list[CommandRow] = []
        self._shown: tuple | None = None

    def update_view(self, view: AppView, views: dict[str, AppView]) -> None:
        name = view.app.display_name
        self.about.setText(
            f"{name} n'a pas de fenêtre. ReefKit l'installe, le met à jour et le désinstalle, mais ne le lance "
            "pas : il s'utilise en ligne de commande ou depuis un assistant IA (serveur MCP). "
            "Ses données ne sont jamais supprimées."
        )
        companions = compatible_apps(view.app, views)
        executable = view.installation.executable if view.installation else None
        key = (tuple(companions), executable)
        if key == self._shown:
            return
        self._shown = key
        self._fill_apps(companions)
        self._fill_assistants(executable)

    @staticmethod
    def _clear(box: QVBoxLayout) -> None:
        while box.count():
            item = box.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

    @staticmethod
    def app_line(item: CompatibleApp) -> str:
        if item.presence is Presence.INSTALLED:
            return f"{item.name} : installée" + (f" (version {item.version})" if item.version else "")
        return f"{item.name} : {item.presence.value.lower()}"

    def _fill_apps(self, companions: list[CompatibleApp]) -> None:
        self._clear(self.apps_box)
        if not companions:
            self.apps_box.addWidget(_muted("Le catalogue ne liste aucune application compatible."))
        for item in companions:
            label = Label(self.app_line(item))
            label.setObjectName("fieldValue" if item.presence is Presence.INSTALLED else "muted")
            self.apps_box.addWidget(label)

    def _fill_assistants(self, executable: Path | None) -> None:
        self._clear(self.assistants_box)
        self.rows = []
        if executable is None:
            self.assistants_box.addWidget(_muted("Installez l'outil pour obtenir les commandes de connexion."))
            return
        for connection in connections(executable):
            row = CommandRow(connection.title, connection.text)
            self.rows.append(row)
            self.assistants_box.addWidget(row)
        self.assistants_box.addWidget(
            _muted(
                "Ces commandes contiennent l'emplacement exact de la version installée. Il change à chaque mise à "
                "jour : copiez-les de nouveau et corrigez la configuration de votre assistant. L'ancien emplacement "
                "n'est conservé que le temps d'une version."
            )
        )
        self.assistants_box.addWidget(
            _muted(
                "ReefKit ne modifie jamais la configuration de vos assistants : copiez et collez vous-même, pour ne "
                "pas risquer vos autres serveurs MCP. Compatibilité avec chaque assistant : non testée."
            )
        )
