"""Version history of one application: release list on the left, its patch notes on the right."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from reefkit_launcher.core import versions
from reefkit_launcher.core.github import HistoryEntry, HistoryResult
from reefkit_launcher.ui.markdown_view import MarkdownView
from reefkit_launcher.ui.widgets import Label

EMPTY = "Aucun historique de versions disponible."
VERSION_ROLE = Qt.ItemDataRole.UserRole


def _date(iso: str) -> str:
    from reefkit_launcher.ui.app_page import format_date

    return format_date(iso) if iso else "date inconnue"


class HistoryWindow(QDialog):
    """One window per application, reused: selecting a version only changes the reading pane."""

    def __init__(self, display_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Historique — {display_name}")
        self.setModal(False)
        self.resize(900, 600)
        self.entries: list[HistoryEntry] = []
        self.installed: str | None = None
        self.latest: str | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)
        self.status = Label()
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.list = QListWidget()
        self.list.setObjectName("versionList")
        self.list.setMinimumWidth(180)
        self.list.currentItemChanged.connect(self._show_selected)
        splitter.addWidget(self.list)
        pane = QWidget()
        pane_layout = QVBoxLayout(pane)
        pane_layout.setContentsMargins(12, 0, 0, 0)
        pane_layout.setSpacing(6)
        self.title = Label()
        self.title.setObjectName("section")
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.meta = Label()
        self.meta.setObjectName("muted")
        self.meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.notes = MarkdownView()  # GitHub Markdown without HTML, no remote resources, https links only
        pane_layout.addWidget(self.title)
        pane_layout.addWidget(self.meta)
        pane_layout.addWidget(self.notes, 1)
        splitter.addWidget(pane)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([220, 680])
        root.addWidget(splitter, 1)
        row = QHBoxLayout()
        row.addStretch()
        root.addLayout(row)
        self.set_result(None, loading=True)

    def set_versions(self, installed: str | None, latest: str | None) -> None:
        self.installed, self.latest = installed, latest

    def set_result(self, result: HistoryResult | None, loading: bool = False) -> None:
        """Show ``result`` (keeps the selected version when it still exists)."""
        selected = self.current_version()
        entries = result.entries if result else []
        self.entries = entries
        self.list.blockSignals(True)
        self.list.clear()
        for entry in entries:
            item = QListWidgetItem(self._label(entry))
            item.setData(VERSION_ROLE, entry.version)
            self.list.addItem(item)
        self.list.blockSignals(False)
        if loading and not entries:
            self.status.setText("Chargement de l'historique…")
        elif not entries:
            self.status.setText(EMPTY)
        elif result and result.from_cache and result.error is not None:
            self.status.setText("Hors ligne ou GitHub indisponible : historique affiché depuis le cache.")
        else:
            self.status.setText(f"{len(entries)} version(s) publiée(s), de la plus récente à la plus ancienne.")
        self.list.setVisible(bool(entries))
        index = next((i for i, e in enumerate(entries) if e.version == selected), 0)
        if entries:
            self.list.setCurrentRow(index)
        else:
            self._clear_pane()

    def _label(self, entry: HistoryEntry) -> str:
        tags = []
        if self.installed and versions.parse(self.installed) == versions.parse(entry.version):
            tags.append("Installée")
        elif (
            self.latest
            and entry.version == self.latest
            and self.installed
            and versions.is_newer(entry.version, self.installed)
        ):
            tags.append("Disponible")
        if entry.prerelease:
            tags.append("pré-version")
        return f"v{entry.version}" + (f"   · {' · '.join(tags)}" if tags else "")

    def current_version(self) -> str | None:
        item = self.list.currentItem()
        return item.data(VERSION_ROLE) if item else None

    def _clear_pane(self) -> None:
        self.title.setText("")
        self.meta.setText("")
        self.notes.set_markdown("")

    def _show_selected(self, current: QListWidgetItem | None, _previous=None) -> None:
        if current is None:
            self._clear_pane()
            return
        version = current.data(VERSION_ROLE)
        entry = next((e for e in self.entries if e.version == version), None)
        if entry is None:
            return
        self.title.setText(
            f"Version {entry.version}" + (f" — {entry.name}" if entry.name not in (entry.tag, "") else "")
        )
        self.meta.setText(f"Publiée le {_date(entry.published_at)}" + (" · pré-version" if entry.prerelease else ""))
        self.notes.set_markdown(entry.body.strip() or "_Cette version n'a pas de notes de version._")
