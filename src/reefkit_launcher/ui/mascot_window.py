"""« Thème de la mascotte »: the mascots of one application as a gallery; nothing changes until « Appliquer »."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from reefkit_launcher.core.catalog import AppEntry
from reefkit_launcher.core.mascots import LAUNCHER_ID, MascotVariant, official_id
from reefkit_launcher.ui.widgets import Chip, FlowLayout, Label, app_pixmap, button

CARD = QSize(132, 168)
PREVIEW = 144


class MascotCard(QFrame):
    """One mascot of the gallery: its picture, its name, and « Sélectionnée » when it is the one in use."""

    clicked = Signal(str)

    def __init__(self, app: AppEntry, variant: MascotVariant, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.variant = variant
        self.setObjectName("tile")
        self.setFixedSize(CARD)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 10, 8, 8)
        layout.setSpacing(6)
        picture = Label(alignment=Qt.AlignmentFlag.AlignCenter)
        picture.setPixmap(app_pixmap(app, 88, icon=variant.icon))
        picture.setFixedHeight(92)
        name = Label(variant.name, alignment=Qt.AlignmentFlag.AlignCenter)
        name.setObjectName("fieldValue")
        name.setWordWrap(True)
        self.chip = Chip("Sélectionnée", "ok")
        keep = self.chip.sizePolicy()
        keep.setRetainSizeWhenHidden(True)  # the cards keep their height whether or not one is in use
        self.chip.setSizePolicy(keep)
        layout.addWidget(picture)
        layout.addWidget(name, 1)
        layout.addWidget(self.chip, 0, Qt.AlignmentFlag.AlignHCenter)
        self.setToolTip(variant.name)
        self.setAccessibleName(variant.name)
        self.set_state(current=False, picked=False)

    def set_state(self, current: bool, picked: bool) -> None:
        self.chip.setVisible(current)
        self.setProperty("picked", "true" if picked else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def event(self, event) -> bool:
        if event.type() in (event.Type.HoverEnter, event.Type.HoverLeave):
            self.setProperty("hover", "true" if event.type() == event.Type.HoverEnter else "false")
            self.style().unpolish(self)
            self.style().polish(self)
        return super().event(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.variant.id)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit(self.variant.id)
            return
        super().keyPressEvent(event)


class MascotWindow(QDialog):
    """Modal, resizable. ``chosen`` is the variant id to apply once the window is accepted, else ``None``
    (Annuler, Échap and the title-bar ✕ never change anything)."""

    def __init__(
        self,
        app: AppEntry,
        variants: list[MascotVariant],
        current: str,
        hint: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Thème de la mascotte")
        self.setModal(True)
        self.resize(540, 560)
        self.setMinimumSize(440, 440)
        self.app = app
        self.variants = {variant.id: variant for variant in variants}
        self.current = current if current in self.variants else official_id(app.id)
        self.picked = self.current
        self.chosen: str | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)
        title = Label(f"Thème de la mascotte — {app.display_name}")
        title.setObjectName("section")
        title.setWordWrap(True)
        intro = Label(
            "Choisissez l'apparence du logo en haut de la barre latérale. L'icône de ReefKit dans Windows et dans "
            "la zone de notification ne change pas."
            if app.id == LAUNCHER_ID
            else "Choisissez l'apparence de cette mascotte dans ReefKit. L'application elle-même n'est pas modifiée."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(intro)

        preview = QHBoxLayout()
        preview.setSpacing(16)
        self.preview = Label(alignment=Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(PREVIEW, PREVIEW)
        side = QVBoxLayout()
        self.preview_name = Label()
        self.preview_name.setObjectName("fieldValue")
        self.preview_name.setWordWrap(True)
        self.preview_state = Label()
        self.preview_state.setObjectName("muted")
        self.preview_state.setWordWrap(True)
        side.addStretch()
        side.addWidget(self.preview_name)
        side.addWidget(self.preview_state)
        side.addStretch()
        preview.addWidget(self.preview)
        preview.addLayout(side, 1)
        root.addLayout(preview)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        host = QWidget()
        grid = FlowLayout(host, spacing=12)
        grid.setContentsMargins(2, 4, 2, 4)
        self.cards: dict[str, MascotCard] = {}
        for variant in variants:
            card = MascotCard(app, variant)
            card.clicked.connect(self._pick)
            grid.addWidget(card)
            self.cards[variant.id] = card
        scroll.setWidget(host)
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        root.addWidget(scroll, 1)
        if hint:  # that something else exists, never what
            more = Label("D'autres mascottes se cachent peut-être dans le récif…")
            more.setObjectName("muted")
            more.setWordWrap(True)
            root.addWidget(more)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.official_button = button("Revenir à l'officielle")
        self.official_button.setToolTip("Revenir à la mascotte officielle")
        self.official_button.clicked.connect(self._official)
        cancel = button("Annuler")
        cancel.clicked.connect(self.reject)
        self.apply_button = button("Appliquer", "accent")
        self.apply_button.setDefault(True)
        self.apply_button.clicked.connect(self._apply)
        row.addWidget(self.official_button)
        row.addStretch()
        row.addWidget(cancel)
        row.addWidget(self.apply_button)
        root.addLayout(row)
        self._refresh()

    def _pick(self, variant_id: str) -> None:
        if variant_id in self.variants:
            self.picked = variant_id
            self._refresh()

    def _refresh(self) -> None:
        variant = self.variants[self.picked]
        for variant_id, card in self.cards.items():
            card.set_state(current=variant_id == self.current, picked=variant_id == self.picked)
        self.preview.setPixmap(app_pixmap(self.app, PREVIEW, icon=variant.icon))
        self.preview_name.setText(variant.name)
        self.preview_state.setText(
            "Mascotte actuellement utilisée." if self.picked == self.current else "Aperçu : cliquez sur « Appliquer »."
        )
        self.apply_button.setEnabled(self.picked != self.current)
        self.official_button.setEnabled(self.current != official_id(self.app.id))

    def _apply(self) -> None:
        self.chosen = self.picked
        self.accept()

    def _official(self) -> None:
        self.chosen = official_id(self.app.id)
        self.accept()


def choose(controller, app_id: str, parent: QWidget | None = None) -> None:
    """« Thème de la mascotte » for one owner (an application, or ReefKit's own logo): the gallery, then the choice."""
    owner = controller.mascot_owner(app_id)
    if owner is None:
        return
    window = MascotWindow(
        owner,
        controller.mascot_variants(app_id),
        controller.mascot_of(owner).id,
        hint=controller.has_hidden_mascots(app_id),
        parent=parent,
    )
    if window.exec() == MascotWindow.DialogCode.Accepted and window.chosen:
        controller.set_mascot(app_id, window.chosen)
    window.deleteLater()
