"""Confirmation dialogs in the launcher's style: Cancel, Escape and the title-bar ✕ never act.

Texts are always shown as plain text: they may carry names that come from GitHub (release, asset, version),
which must never be interpreted as HTML.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QWidget


def message_box(parent: QWidget | None, title: str, text: str, details: str = "") -> QMessageBox:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.NoIcon)
    box.setTextFormat(Qt.TextFormat.PlainText)  # also applies to the informative text
    box.setWindowTitle(title)
    box.setText(text)
    if details:
        box.setInformativeText(details)
    return box


def confirm(
    parent: QWidget | None,
    title: str,
    text: str,
    confirm_label: str,
    destructive: bool = True,
    details: str = "",
) -> bool:
    """``True`` only when the confirm button was clicked. The confirm button is red when ``destructive``."""
    box = message_box(parent, title, text, details)
    cancel = box.addButton("Annuler", QMessageBox.ButtonRole.RejectRole)
    accept = box.addButton(confirm_label, QMessageBox.ButtonRole.DestructiveRole)
    accept.setObjectName("danger" if destructive else "accent")
    accept.style().unpolish(accept)  # the object name changed after creation: re-apply the style sheet
    accept.style().polish(accept)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return box.clickedButton() is accept


def inform(parent: QWidget | None, title: str, text: str, details: str = "") -> None:
    box = message_box(parent, title, text, details)
    box.addButton("OK", QMessageBox.ButtonRole.AcceptRole)
    box.exec()


def ask(parent: QWidget | None, title: str, text: str) -> bool:
    """A Yes / No question; ``True`` only for « Oui » (No is the default and the Escape answer)."""
    box = message_box(parent, title, text)
    no = box.addButton("Non", QMessageBox.ButtonRole.NoRole)
    yes = box.addButton("Oui", QMessageBox.ButtonRole.YesRole)
    box.setDefaultButton(yes)
    box.setEscapeButton(no)
    box.exec()
    return box.clickedButton() is yes
