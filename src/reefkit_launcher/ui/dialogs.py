"""Confirmation dialogs in the launcher's style: Cancel, Escape and the title-bar ✕ never act."""

from __future__ import annotations

from PySide6.QtWidgets import QMessageBox, QWidget


def confirm(
    parent: QWidget | None,
    title: str,
    text: str,
    confirm_label: str,
    destructive: bool = True,
    details: str = "",
) -> bool:
    """``True`` only when the confirm button was clicked. The confirm button is red when ``destructive``."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.NoIcon)
    box.setWindowTitle(title)
    box.setText(text)
    if details:
        box.setInformativeText(details)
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
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.NoIcon)
    box.setWindowTitle(title)
    box.setText(text)
    if details:
        box.setInformativeText(details)
    box.addButton("OK", QMessageBox.ButtonRole.AcceptRole)
    box.exec()
