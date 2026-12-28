"""ReefKit visual charter for the launcher.

Source of truth: ``assets/design/reef_tokens.json``, a verbatim copy of
``Reefkit/reef-design/design-tokens.json`` (Reef Design System v0.2, formerly
*Reef-Design-System-2026-10-13-v0.2*; the same copy Narwhave ships). Values the official file does not
define come from Shrimp'It / Narwhave code and are listed in ``EXTENSIONS`` with their provenance.
Never edit the JSON copy by hand: replace it with a newer official export.
"""

from __future__ import annotations

import json
import logging
from functools import cache

from PySide6.QtGui import QColor, QFont, QFontDatabase

from reefkit_launcher.paths import asset

log = logging.getLogger(__name__)

_RAW = json.loads(asset("design", "reef_tokens.json").read_text(encoding="utf-8"))
TOKENS_VERSION: str = _RAW["metadata"]["version"]
OFFICIAL: dict[str, str] = {name: entry["qss"] for name, entry in _RAW["colors"].items()}
DECOR: dict[str, str] = {name: entry["value"].lower() for name, entry in _RAW["illustrationCandidates"].items()}
DIMENSIONS: dict[str, object] = {name: entry["value"] for name, entry in _RAW["dimensions"].items()}
TYPOGRAPHY: dict[str, dict] = {k: v for k, v in _RAW["typography"].items() if k != "overrides"}

EXTENSIONS: dict[str, tuple[str, str]] = {
    "danger.background": ("#782b38", "Shrimp'It gui/theme.py removeImages"),
    "danger.border": ("#a34452", "Shrimp'It gui/theme.py removeImages"),
    "danger.hover.background": ("#b33542", "Shrimp'It gui/theme.py removeImages:hover"),
    "danger.hover.border": ("#d65b66", "Shrimp'It gui/theme.py removeImages:hover"),
    "danger.pressed": ("#5e202b", "Shrimp'It gui/theme.py removeImages:pressed"),
    "danger.text": ("#ffffff", "Shrimp'It gui/theme.py removeImages"),
    "warning.background": ("rgba(94, 32, 43, 225)", "Shrimp'It gui/theme.py QLabel#warning"),
    "warning.text": ("#ffe3e7", "Shrimp'It gui/theme.py QLabel#warning"),
    "menu.background": ("#09243d", "Shrimp'It gui/theme.py QComboBox QAbstractItemView"),
    "scrollbar.track": ("#061d30", "Shrimp'It gui/theme.py QScrollBar"),
    "button.pressed.background": ("#061d30", "Narwhave: pressed = surface.dialog (v0.2 has no pressed state)"),
    "button.primary.text": ("#001a2a", "Narwhave buttons.qss: dark text on the primary gradient (contrast)"),
    "metal.rule": (
        "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #a33f0e, stop:0.5 #cd8115, stop:1 #a33f0e)",
        "Narwhave: ornament from decor metal.copper and metal.brass",
    ),
}
if OFFICIAL.keys() & EXTENSIONS.keys():
    raise RuntimeError("an extension redefines an official token")
COLORS: dict[str, str] = {**OFFICIAL, **{name: value for name, (value, _) in EXTENSIONS.items()}}
COLORS.update({f"decor.{name}": value for name, value in DECOR.items()})

BODY_FONT = TYPOGRAPHY["body"]["family"]
BODY_SIZE = int(TYPOGRAPHY["body"]["size"])
TITLE_FALLBACK = TYPOGRAPHY["title"]["fallback"]
RADIUS_BUTTON = int(DIMENSIONS["radius.button"])
RADIUS_PANEL = int(DIMENSIONS["radius.panel"])
RADIUS_INPUT = int(DIMENSIONS["radius.input"])
PANEL_MARGINS: tuple[int, int, int, int] = tuple(DIMENSIONS["panel.padding"])  # type: ignore[arg-type]
PANEL_SPACING = int(DIMENSIONS["panel.spacing"])
NAV_HEIGHT = int(DIMENSIONS["navigation.height"])
SIDEBAR_WIDTH = int(DIMENSIONS["sidebar.collapsed"]) + 28  # icon rail: collapsed width + room for the badge


def color(name: str) -> QColor:
    value = COLORS[name]
    if value.startswith("rgba("):
        r, g, b, a = (int(part) for part in value[5:-1].split(","))
        return QColor(r, g, b, a)
    return QColor(value)


@cache
def title_family() -> str:
    """Chakra Petch Bold (SIL OFL, bundled), else the charter fallback."""
    font_id = QFontDatabase.addApplicationFont(str(asset("fonts", "chakra-petch-bold.ttf")))
    families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
    if not families:
        log.warning("theme.font_missing family=Chakra Petch fallback=%s", TITLE_FALLBACK)
        return TITLE_FALLBACK
    return families[0]


def title_font(size: int) -> QFont:
    font = QFont(title_family())
    font.setPixelSize(size)
    font.setBold(True)
    return font


def stylesheet() -> str:
    c = COLORS
    title = title_family()
    return f"""
* {{ font-family: "{BODY_FONT}"; }}
QWidget {{ color: {c["text.primary"]}; font-size: {BODY_SIZE}px; }}
QMainWindow, QWidget#root {{ background: {c["surface.window"]}; }}
QToolTip {{ background: {c["tooltip.background"]}; color: {c["tooltip.text"]};
    border: 1px solid {c["tooltip.border"]}; padding: 5px 8px; }}

QFrame#sidebar {{ background: {c["surface.status"]}; border-right: 1px solid {c["border.panel"]}; }}
QLabel#brand {{ font-family: "{title}"; font-size: 17px; color: {c["text.accent"]}; }}
QPushButton#group, QPushButton#sectionToggle, QPushButton#sectionToggle:checked {{ background: transparent;
    border: 1px solid transparent; padding: 3px 0; text-align: left; font-weight: bold; color: {c["text.primary"]}; }}
QPushButton#sectionToggle, QPushButton#sectionToggle:checked {{ font-size: {TYPOGRAPHY["section"]["size"]}px;
    font-weight: 600; }}
QPushButton#group:hover, QPushButton#sectionToggle:hover {{ color: {c["text.accent"]}; }}
QPushButton#group:focus, QPushButton#sectionToggle:focus {{ border: 1px solid {c["border.focus"]}; }}
QFrame#metalRule {{ background: {c["metal.rule"]}; min-height: 2px; max-height: 2px; border: none; }}
QToolButton#rail {{ background: transparent; border: 1px solid transparent; border-radius: {RADIUS_BUTTON}px;
    padding: 4px; }}
QToolButton#rail:hover {{ background: {c["navigation.hover.background"]}; }}
QToolButton#rail:checked {{ background: {c["navigation.selected.background"]};
    border: 1px solid {c["navigation.selected.border"]}; }}
QToolButton#rail:focus {{ border: 1px solid {c["border.focus"]}; }}
QToolButton#historyButton {{ background: {c["button.default.background"]};
    border: 1px solid {c["button.default.border"]}; border-radius: {RADIUS_BUTTON}px;
    color: {c["text.primary"]}; font-size: 16px; font-weight: 600; padding: 2px; }}
QToolButton#historyButton:hover {{ background: {c["button.hover.background"]};
    border-color: {c["button.hover.border"]}; }}
QToolButton#historyButton:disabled {{ background: transparent; border-color: {c["button.disabled.border"]};
    color: {c["text.disabled"]}; }}

QFrame#panel {{ background: {c["surface.panel"]}; border: 1px solid {c["border.panel"]};
    border-radius: {RADIUS_PANEL}px; }}
QFrame#tile {{ background: {c["surface.panel"]}; border: 1px solid {c["border.panel"]};
    border-radius: {RADIUS_PANEL}px; }}
QFrame#tile[hover="true"] {{ background: {c["navigation.hover.background"]};
    border: 1px solid {c["button.hover.border"]}; }}
QFrame#tile:focus {{ border: 1px solid {c["border.focus"]}; }}
QLabel#tileName {{ font-family: "{title}"; font-size: 17px; }}
QLabel#tileName[installed="false"] {{ color: {c["text.secondary"]}; }}
QFrame#tile[greyed="true"] {{ border-style: dashed; }}
QFrame#tile[greyed="true"][hover="true"] {{ background: {c["navigation.hover.background"]};
    border: 1px dashed {c["button.hover.border"]}; }}
QFrame#tile[picked="true"] {{ background: {c["navigation.selected.background"]};
    border: 1px solid {c["navigation.selected.border"]}; }}

QLabel#pageTitle {{ font-family: "{title}"; font-size: {TYPOGRAPHY["title"]["size"]}px; }}
QLabel#heroTitle {{ font-family: "{title}"; font-size: 40px; }}
QLabel#section {{ font-size: {TYPOGRAPHY["section"]["size"]}px; font-weight: 600; color: {c["text.primary"]}; }}
QLabel#muted {{ color: {c["text.secondary"]}; }}
QLabel#accent {{ color: {c["text.accent"]}; font-weight: 600; }}
QLabel#warning {{ background: {c["warning.background"]}; color: {c["warning.text"]}; border-radius: 7px;
    padding: 8px 10px; }}
QLabel#fieldLabel {{ color: {c["text.secondary"]}; }}
QLabel#fieldValue {{ color: {c["text.primary"]}; font-weight: 600; }}

QLabel#chip {{ border-radius: 9px; padding: 2px 9px; font-size: 12px; font-weight: 600;
    background: {c["surface.input"]}; color: {c["text.status"]}; border: 1px solid {c["border.input"]}; }}
QLabel#chip[tone="ok"] {{ color: {c["selection.list.text"]}; border-color: {c["navigation.selected.border"]}; }}
QLabel#chip[tone="update"] {{ background: {c["button.action.background"]}; color: {c["button.action.text"]};
    border-color: {c["button.action.border"]}; }}
QLabel#chip[tone="new"] {{ background: {c["decor.metal.brass"]}; color: {c["button.action.text"]};
    border-color: {c["decor.metal.highlight"]}; }}
QLabel#chip[tone="error"] {{ background: {c["danger.background"]}; color: {c["danger.text"]};
    border-color: {c["danger.border"]}; }}
QLabel#chip[tone="dev"] {{ color: {c["text.secondary"]}; border-style: dashed; }}
QLabel#chip[tone="test"] {{ color: {c["decor.metal.brass"]}; border-color: {c["decor.metal.brass"]}; }}
QLabel#chip[tone="busy"] {{ color: {c["text.accent"]}; border-color: {c["progress.fill"]}; }}

QPushButton#helpBubble {{ border-radius: 10px; padding: 0; font-size: 12px; font-weight: 700;
    background: {c["surface.input"]}; color: {c["text.status"]}; border: 1px solid {c["border.input"]}; }}
QPushButton#helpBubble:hover {{ background: {c["button.hover.background"]}; border-color: {c["button.hover.border"]}; }}
QPushButton#favoriteStar {{ background: transparent; border: 1px solid transparent; border-radius: 13px; padding: 0; }}
QPushButton#favoriteStar:hover {{ background: {c["button.hover.background"]};
    border-color: {c["button.hover.border"]}; }}
QPushButton#favoriteStar:focus {{ border-color: {c["border.focus"]}; }}
QFrame#helpPopup {{ background: {c["menu.background"]}; border: 1px solid {c["border.panel"]};
    border-radius: {RADIUS_PANEL}px; }}

QPushButton {{ background: {c["button.default.background"]}; border: 1px solid {c["button.default.border"]};
    border-radius: {RADIUS_BUTTON}px; padding: 9px 14px; color: {c["text.primary"]}; }}
QPushButton:hover {{ background: {c["button.hover.background"]}; border-color: {c["button.hover.border"]}; }}
QPushButton:pressed {{ background: {c["button.pressed.background"]}; }}
QPushButton:focus {{ border: 1px solid {c["border.focus"]}; }}
QPushButton:disabled {{ background: {c["button.disabled.background"]}; color: {c["text.disabled"]};
    border-color: {c["button.disabled.border"]}; }}
QPushButton:checked {{ background: {c["navigation.selected.background"]};
    border: 1px solid {c["navigation.selected.border"]}; color: {c["navigation.selected.text"]}; font-weight: 600; }}
QPushButton#primary {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {c["button.primary.start"]},
    stop:1 {c["button.primary.end"]}); border: 1px solid {c["button.primary.border"]};
    color: {c["button.primary.text"]}; font-weight: 700; padding: 12px 26px; font-size: 16px; }}
QPushButton#primary:hover {{ background: {c["button.primary.hover"]}; }}
QPushButton#primary:pressed {{ background: {c["button.primary.end"]}; }}
QPushButton#primary:disabled {{ background: {c["button.disabled.background"]}; color: {c["text.disabled"]};
    border-color: {c["button.disabled.border"]}; }}
QPushButton#accent {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {c["button.primary.start"]},
    stop:1 {c["button.primary.end"]}); border: 1px solid {c["button.primary.border"]};
    color: {c["button.primary.text"]}; font-weight: 700; }}
QPushButton#accent:hover {{ background: {c["button.primary.hover"]}; }}
QPushButton#accent:pressed {{ background: {c["button.primary.end"]}; }}
QPushButton#accent:focus {{ border: 2px solid {c["border.focus"]}; }}
QPushButton#accent:disabled {{ background: {c["button.disabled.background"]}; color: {c["text.disabled"]};
    border-color: {c["button.disabled.border"]}; }}
QPushButton#secondary {{ background: transparent; border: 1px solid {c["button.default.border"]};
    color: {c["text.primary"]}; }}
QPushButton#secondary:hover {{ background: {c["button.hover.background"]}; border-color: {c["button.hover.border"]}; }}
QPushButton#secondary:disabled {{ color: {c["text.disabled"]}; border-color: {c["button.disabled.border"]}; }}
QPushButton#closeInstances {{ background: {c["danger.background"]}; border: 1px solid {c["danger.border"]};
    color: {c["danger.text"]}; font-size: 22px; font-weight: 700; padding: 0; }}
QPushButton#closeInstances:hover {{ background: {c["danger.hover.background"]};
    border-color: {c["danger.hover.border"]}; }}
QPushButton#manage {{ background: transparent; border: 1px solid {c["button.default.border"]};
    color: {c["text.primary"]}; font-size: 20px; font-weight: 700; padding: 0; }}
QPushButton#manage:hover {{ background: {c["button.hover.background"]}; border-color: {c["button.hover.border"]}; }}
QPushButton#manage:focus {{ border: 1px solid {c["border.focus"]}; }}
QPushButton#manage:pressed {{ background: {c["button.pressed.background"]}; }}
QPushButton#manage:disabled {{ color: {c["text.disabled"]}; border-color: {c["button.disabled.border"]}; }}
QMenu#manageMenu::item {{ padding: 8px 22px 8px 12px; }}
QMenu#manageMenu::icon {{ padding-left: 8px; }}
QPushButton#menuDanger:focus {{ background: {c["danger.background"]}; color: {c["danger.text"]}; }}
QFrame#dropIndicator {{ background: {c["text.accent"]}; border-radius: 1px; }}
QListWidget#versionList {{ background: {c["surface.panel"]}; border: 1px solid {c["border.panel"]};
    border-radius: {RADIUS_PANEL}px; padding: 4px; }}
QListWidget#versionList::item {{ padding: 7px 8px; border-radius: 6px; }}
QListWidget#versionList::item:selected {{ background: {c["navigation.selected.background"]};
    color: {c["navigation.selected.text"]}; border: 1px solid {c["navigation.selected.border"]}; }}
QPushButton#danger {{ background: {c["danger.hover.background"]}; border: 1px solid {c["danger.hover.border"]};
    color: {c["danger.text"]}; }}
QPushButton#danger:hover {{ background: {c["danger.hover.border"]}; }}
QPushButton#danger:pressed {{ background: {c["danger.background"]}; }}
QPushButton#danger:disabled {{ background: {c["button.disabled.background"]}; color: {c["text.disabled"]};
    border-color: {c["button.disabled.border"]}; }}
QPushButton#link {{ background: transparent; border: none; color: {c["text.accent"]}; padding: 2px 0;
    text-align: left; }}
QPushButton#link:hover {{ text-decoration: underline; }}
/* A link that folds a section open stays a link: the selected style would clip its text. */
QPushButton#link:checked {{ background: transparent; border: none; color: {c["text.accent"]}; font-weight: normal; }}

QLineEdit {{ background: {c["surface.input"]}; border: 1px solid {c["border.input"]};
    border-radius: {RADIUS_INPUT}px; padding: 8px 11px; selection-background-color: {c["selection.input"]}; }}
QLineEdit:focus {{ border-color: {c["border.focus"]}; }}
QLineEdit:disabled {{ color: {c["text.inputDisabled"]}; }}
QCheckBox {{ spacing: 10px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 1px solid {c["border.input"]};
    background: {c["surface.input"]}; }}
QCheckBox::indicator:hover {{ border-color: {c["button.hover.border"]}; }}
QCheckBox::indicator:checked {{ background: {c["progress.fill"]}; border-color: {c["border.focus"]};
    image: url("{asset("icons", "check.png").as_posix()}"); }}
QCheckBox::indicator:focus {{ width: 16px; height: 16px; border: 2px solid {c["border.focus"]}; }}
QCheckBox::indicator:checked:focus {{ border-color: {c["text.primary"]}; }}
QCheckBox::indicator:disabled {{ background: {c["button.disabled.background"]};
    border-color: {c["button.disabled.border"]}; }}
QCheckBox::indicator:checked:disabled {{ background: {c["text.disabled"]}; }}
QCheckBox:disabled {{ color: {c["text.disabled"]}; }}
QSlider::groove:horizontal {{ height: 6px; border-radius: 3px; background: {c["progress.track"]}; }}
QSlider::sub-page:horizontal {{ border-radius: 3px; background: {c["progress.fill"]}; }}
QSlider::handle:horizontal {{ width: 16px; margin: -6px 0; border-radius: 8px; background: {c["text.primary"]};
    border: 1px solid {c["border.focus"]}; }}
QSlider::handle:horizontal:focus {{ border: 2px solid {c["border.focus"]}; }}
QSlider::sub-page:horizontal:disabled {{ background: {c["text.disabled"]}; }}
QSlider::handle:horizontal:disabled {{ background: {c["button.disabled.background"]};
    border-color: {c["button.disabled.border"]}; }}

QProgressBar {{ background: {c["progress.track"]}; border: 1px solid {c["border.input"]}; border-radius: 7px;
    min-height: 13px; max-height: 13px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {c["progress.fill"]}; border-radius: 6px; }}

QTextBrowser {{ background: {c["surface.preview"]}; border: 1px solid {c["border.panel"]};
    border-radius: 11px; padding: 10px 12px; selection-background-color: {c["selection.input"]}; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: {c["scrollbar.track"]}; width: 10px; margin: 0; border-radius: 4px; }}
QScrollBar::handle:vertical {{ background: {c["scrollbar.handle"]}; border-radius: 4px; min-height: 30px; }}
QScrollBar:horizontal {{ background: {c["scrollbar.track"]}; height: 10px; margin: 0; border-radius: 4px; }}
QScrollBar::handle:horizontal {{ background: {c["scrollbar.handle"]}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QMenu {{ background: {c["menu.background"]}; border: 1px solid {c["border.panel"]}; padding: 4px; }}
QMenu::item {{ padding: 6px 22px; }}
QMenu::item:selected {{ background: {c["selection.menu"]}; }}
QMenu::item:disabled {{ color: {c["text.disabled"]}; }}
QPushButton#menuDanger {{ background: transparent; border: none; border-radius: 0; color: {c["danger.hover.border"]};
    padding: 6px 22px; text-align: left; font-weight: 600; }}
QPushButton#menuDanger:hover {{ background: {c["danger.background"]}; color: {c["danger.text"]}; }}
QPushButton#menuDanger:disabled {{ color: {c["text.disabled"]}; background: transparent; }}
QMenu::separator {{ height: 1px; background: {c["border.panel"]}; margin: 4px 8px; }}
QMessageBox, QDialog {{ background: {c["surface.dialog"]}; }}
"""
