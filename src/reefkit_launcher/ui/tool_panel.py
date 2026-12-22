"""Small widgets for tools without a window: copying a command to the clipboard."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLineEdit, QPushButton, QTextBrowser, QVBoxLayout, QWidget

from reefkit_launcher.ui.widgets import Label

KIND_LABEL = "Outil sans interface"
COPIED_MS = 1500


def copy_text(text: str) -> None:
    """Put ``text`` on the system clipboard."""
    QApplication.clipboard().setText(text)


def muted(text: str) -> Label:
    label = Label(text)
    label.setObjectName("muted")
    label.setWordWrap(True)
    return label


def text_view(text: str, lines: int) -> QTextBrowser:
    """Read-only plain text, ``lines`` high, scrolling beyond."""
    view = QTextBrowser()
    view.setPlainText(text)
    view.setFixedHeight(view.fontMetrics().lineSpacing() * lines + 36)
    return view


class CommandRow(QWidget):
    """A title, the read-only text to copy, and a « Copier » button."""

    def __init__(self, title: str, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.text = text
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(muted(title))
        line = QHBoxLayout()
        line.setSpacing(8)
        if "\n" in text:
            self.field = text_view(text, text.count("\n") + 1)
        else:
            self.field = QLineEdit(text)
            self.field.setReadOnly(True)
            self.field.setCursorPosition(0)
        self.field.setAccessibleName(title)
        self.button = QPushButton("Copier")
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.setAccessibleName(f"Copier : {title}")
        self.button.clicked.connect(self._copy)
        line.addWidget(self.field, 1)
        line.addWidget(self.button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(line)

    def _copy(self) -> None:
        copy_text(self.text)
        self.button.setText("Copié")
        QTimer.singleShot(COPIED_MS, self, lambda: self.button.setText("Copier"))
