"""The card shown when a code unlocks a mascot: the portfolio's « Shrimpy Collector » card, drawn in Qt.

Same pieces as on the site (``collector.css``): the card background and a border in the rarity's color, the brand,
the picture, a rarity chip and a collection chip, the name, the description in italics between quotes and one
button. Here the button, « Voir le projet », asks ReefKit to show the application's own page. The texts, the
rarity and the picture come from the reward's ``card`` in the registry of secrets; the names and colors of the
rarities are the site's.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QHideEvent,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QDialog,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from reefkit_launcher.core.catalog import AppEntry
from reefkit_launcher.core.reef_secrets import Reward
from reefkit_launcher.paths import asset
from reefkit_launcher.ui import theme
from reefkit_launcher.ui.widgets import Label, app_pixmap

RARITIES = {  # id -> (name, color), as in the site's ``config.js``
    "common": ("Commun", "#ffffff"),
    "rare": ("Rare", "#2975da"),
    "epic": ("Épique", "#8f26d4"),
    "legendary": ("Légendaire", "#ffe17a"),
    "unique": ("Unique", "#ff4545"),
}

WIDTH = 380
ART = 170
RADIUS = 16
BACKGROUND = "#064784"


def _shadow(widget: QWidget, dy: int, blur: int, color: str) -> None:
    effect = QGraphicsDropShadowEffect(widget)
    effect.setOffset(0, dy)
    effect.setBlurRadius(blur)
    effect.setColor(QColor(color))
    widget.setGraphicsEffect(effect)


class _CloseButton(QPushButton):
    """The round « × » of the card."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(44, 44)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Fermer la carte")
        self.setAccessibleName("Fermer la carte")

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        hot = self.underMouse() or self.hasFocus()
        painter.setBrush(QColor("#8c1829") if hot else QColor(0, 25, 45, 112))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(self.rect())
        painter.setPen(QPen(QColor("white"), 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(17, 17), QPointF(27, 27))
        painter.drawLine(QPointF(27, 17), QPointF(17, 27))


class _RarityChip(QLabel):
    """Rarity name behind a small dot of its color, like the site's ``::before``."""

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor(self.property("rarityColor")))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(15.5, self.height() / 2), 3.5, 3.5)


class UnlockCard(QDialog):
    """Modal and frameless, closed by its ×, Échap or its button (which asks for the application's page in ReefKit)."""

    project_requested = Signal(str)  # app id: « Voir le projet »

    def __init__(self, reward: Reward, app: AppEntry, parent: QWidget | None = None, project: bool = True) -> None:
        super().__init__(parent)
        card = reward.card
        if card is None:
            raise ValueError("this reward has no card")
        self.setObjectName("unlockCard")
        self.setModal(True)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(WIDTH)
        self.rarity = card.rarity
        self.color = card.color or RARITIES[card.rarity][1]
        self.app_id = app.id
        self._dim: QWidget | None = None
        self._background = QPixmap(str(asset("cards", "card-background.jpg")))
        self.setStyleSheet(self._style())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 60, 28, 46)  # 30 + the space the × takes, as on the site
        layout.setSpacing(0)
        brand = Label("Shrimpy Collector".upper())
        brand.setObjectName("cardBrand")
        brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        _shadow(brand, 2, 4, "#00192d")
        layout.addWidget(brand)

        art = Label()
        art.setFixedSize(ART, ART)
        art.setPixmap(self._art(card.image, app, reward.icon))
        art.setToolTip(card.title)
        art.setAccessibleName(card.title)
        _shadow(art, 8, 12, "#00192d80")
        layout.addSpacing(20)
        layout.addWidget(art, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(20)

        tags = QHBoxLayout()
        tags.setSpacing(8)
        tags.addStretch()
        rarity = _RarityChip(RARITIES[card.rarity][0])
        rarity.setObjectName("cardRarity")
        rarity.setProperty("rarityColor", self.color)
        collection = Label(f"Collection {card.collection}")
        collection.setObjectName("cardCollection")
        tags.addWidget(rarity)
        tags.addWidget(collection)
        tags.addStretch()
        layout.addLayout(tags)

        layout.addSpacing(18)
        title = Label(card.title)
        title.setObjectName("cardTitle")
        title.setWordWrap(True)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        _shadow(title, 2, 5, "#00192d")
        layout.addWidget(title)
        layout.addSpacing(18)

        description = Label(f"« {card.description} »")
        description.setObjectName("cardDescription")
        description.setWordWrap(True)
        description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(description)

        self.cta = QPushButton("Voir le projet", self)  # ReefKit's own mascot has no project page: no button
        self.cta.setObjectName("cardCta")
        self.cta.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cta.clicked.connect(self._show_project)
        if project:
            layout.addSpacing(24)
            layout.addWidget(self.cta)
        else:
            self.cta.hide()

        self.close_button = _CloseButton(self)
        self.close_button.move(WIDTH - 44 - 12, 12)
        self.close_button.clicked.connect(self.reject)
        self.close_button.setFocus()

    def _style(self) -> str:
        family, color = theme.title_family(), self.color
        return f"""
QDialog#unlockCard {{ background: transparent; }}
QLabel {{ background: transparent; color: white; }}
QLabel#cardBrand {{ font-family: "{family}"; font-size: 13px; font-weight: bold; letter-spacing: 2px; }}
QLabel#cardRarity, QLabel#cardCollection {{ background: rgba(0, 25, 45, 217);
    border: 1px solid rgba(139, 199, 239, 96); border-radius: 11px; padding: 3px 10px; font-size: 12px;
    color: #e1efff; }}
QLabel#cardRarity {{ color: {color}; font-weight: bold; padding-left: 24px; }}
QLabel#cardTitle {{ font-family: "{family}"; font-size: 29px; font-weight: bold; color: {color}; }}
QLabel#cardDescription {{ background: rgba(0, 25, 45, 207); border-radius: 8px; padding: 15px 16px;
    font-size: 15px; font-style: italic; }}
QPushButton#cardCta {{ color: white; background: #002c4e; border: 1px solid {color}; border-radius: 8px;
    min-height: 44px; padding: 0 19px; font-size: 14px; font-weight: 600; }}
QPushButton#cardCta:hover, QPushButton#cardCta:focus {{ color: #00192d; background: #d1f3ff; }}
"""

    def _art(self, image: str, app: AppEntry, icon: str) -> QPixmap:
        scale = max(1.0, self.devicePixelRatioF())
        side = round(ART * scale)
        source = QPixmap(str(asset("cards", image))) if image else QPixmap()
        if source.isNull():  # no card picture (a mascot from a later registry): the mascot itself
            source = app_pixmap(app, side * 2, icon=icon or None)
        pixmap = source.scaled(
            side, side, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        pixmap.setDevicePixelRatio(scale)
        return pixmap

    def _show_project(self) -> None:
        self.project_requested.emit(self.app_id)  # before closing: a queued card must not open after it
        self.accept()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = 2 if self.rarity == "common" else 3  # a rarer card has a thicker border
        outer = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(outer.adjusted(1, 1, -1, -1), RADIUS, RADIUS)
        painter.setClipPath(shape)
        if self._background.isNull():
            painter.fillPath(shape, QColor(BACKGROUND))
        else:
            painter.drawPixmap(self.rect(), self._background)
        veil = QLinearGradient(0, 0, 0, outer.height())
        veil.setColorAt(0, QColor(0, 25, 45, 21))
        veil.setColorAt(1, QColor(0, 25, 45, 64))
        painter.fillPath(shape, veil)
        painter.setClipping(False)
        painter.setPen(QPen(QColor(self.color), width))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(outer.adjusted(width / 2, width / 2, -width / 2, -width / 2), RADIUS, RADIUS)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.setFixedHeight(self.layout().totalHeightForWidth(WIDTH))  # as tall as its texts need, not more
        host = self.parentWidget().window() if self.parentWidget() else None
        if host is not None and self._dim is None:  # the site darkens the page behind its card
            self._dim = QWidget(host)
            self._dim.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
            self._dim.setStyleSheet("background: rgba(0, 16, 27, 201);")
            self._dim.setGeometry(host.rect())
            self._dim.show()
            self._dim.raise_()
        self.close_button.setFocus()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        if self._dim is not None:
            self._dim.deleteLater()
            self._dim = None
