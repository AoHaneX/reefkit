"""« Le carnet du récif »: the local usage counters, behind a small easter egg of the Settings page.

Nothing here is sent anywhere; the window only shows what ``core/usage.py`` counted on this PC (the reset is in
Settings, next to the switch).
"""

from __future__ import annotations

import time
from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QWidget

from reefkit_launcher.core.usage import Snapshot
from reefkit_launcher.ui.app_page import format_date
from reefkit_launcher.ui.widgets import Label, button, clear

EGG_CLICKS = 7  # quick clicks on the version number
EGG_GAP_S = 1.5  # a longer pause starts the count again

# (counter, wording) in the order of the window; « Applications lancées » is the total of the per-application launches.
ROWS = (
    ("launcher_opens", "Ouvertures de ReefKit"),
    ("launches", "Applications lancées"),
    ("installs", "Installations réussies"),
    ("updates", "Mises à jour réussies"),
    ("mascot_clicks", "Clics sur une mascotte"),
    ("animations", "Animations déclenchées"),
    ("variants_unlocked", "Variantes de mascotte débloquées"),
    ("codes_used", "Codes valides utilisés"),
)


class ClickEgg(QObject):
    """Calls ``action`` after ``EGG_CLICKS`` quick clicks on ``target``; the clicks still reach the widget."""

    def __init__(self, target: QWidget, action: Callable[[], None]) -> None:
        super().__init__(target)
        self._action = action
        self._count = 0
        self._last = 0.0
        target.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            now = time.monotonic()
            self._count = self._count + 1 if now - self._last <= EGG_GAP_S else 1
            self._last = now
            if self._count >= EGG_CLICKS:
                self._count = 0
                self._action()
        return False


def since_text(snapshot: Snapshot) -> str:
    """When the counting began, or that nothing was counted yet (never a date the launcher does not know)."""
    if not snapshot.since:
        return "Rien n'a encore été compté."
    since, days = format_date(f"{snapshot.since}T00:00:00"), snapshot.active_days
    return f"Compté depuis le {since} — {days} jour{'s' if days > 1 else ''} d'utilisation."


class UsageWindow(QDialog):
    def __init__(self, controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle("Le carnet du récif")
        self.setModal(True)
        self.setMinimumWidth(440)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 16)
        root.setSpacing(10)
        title = Label("Le carnet du récif")
        title.setObjectName("section")
        self.since = Label()
        self.since.setObjectName("muted")
        self.since.setWordWrap(True)
        self.paused = Label("Le comptage est désactivé dans les Paramètres : rien de nouveau n'est ajouté.")
        self.paused.setObjectName("warning")
        self.paused.setWordWrap(True)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(6)
        note = Label(
            "Ces chiffres restent sur ce PC : ils ne sont jamais envoyés, ne contiennent ni code, ni chemin, ni nom, "
            "et ne servent qu'à cet écran."
        )
        note.setObjectName("muted")
        note.setWordWrap(True)
        for widget in (title, self.since, self.paused):
            root.addWidget(widget)
        root.addLayout(self.rows)
        root.addWidget(note)
        close = button("Fermer", "accent")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(close)
        root.addLayout(footer)
        self.refresh()

    def refresh(self) -> None:
        snapshot = self.controller.usage_snapshot()
        self.since.setText(since_text(snapshot))
        self.paused.setVisible(not self.controller.settings.usage_statistics)
        clear(self.rows)
        totals = {**snapshot.counters, "launches": snapshot.launches_total}
        names = {app.id: app.display_name for app in self.controller.apps()}  # a hidden application is never named
        for key, text in ROWS:
            self._row(text, totals[key])
            if key == "launches":  # the detail sits under its total
                for app_id, launches in sorted(snapshot.launches.items(), key=lambda item: -item[1]):
                    if app_id in names:
                        self._row(names[app_id], launches, muted=True)

    def _row(self, text: str, value: int, muted: bool = False) -> None:
        line = QHBoxLayout()
        name = Label(text)
        name.setObjectName("muted" if muted else "fieldLabel")
        number = Label(f"{value:,}".replace(",", "\u202f"))  # a narrow no-break space groups the thousands
        number.setObjectName("muted" if muted else "fieldValue")
        number.setAlignment(Qt.AlignmentFlag.AlignRight)
        line.addWidget(name, 1)
        line.addWidget(number)
        holder = QWidget()
        holder.setLayout(line)
        line.setContentsMargins(18 if muted else 0, 0, 0, 0)
        self.rows.addWidget(holder)


def show(controller, parent: QWidget | None = None) -> None:
    window = UsageWindow(controller, parent)
    window.exec()
    window.deleteLater()


__all__ = ["ClickEgg", "UsageWindow", "show", "since_text"]
