"""Release notes viewer: GitHub Markdown rendered by Qt, without HTML, remote resources or scripts."""

from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QTextDocument
from PySide6.QtWidgets import QTextBrowser, QWidget

SAFE_SCHEMES = ("https",)


class MarkdownView(QTextBrowser):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.anchorClicked.connect(self._open)
        self.setReadOnly(True)
        self._text: str | None = None

    def set_markdown(self, text: str) -> None:
        if text == self._text:
            return
        self._text = text
        # MarkdownNoHTML: raw HTML in a release body is shown as text, never interpreted.
        features = QTextDocument.MarkdownFeature.MarkdownDialectGitHub | QTextDocument.MarkdownFeature.MarkdownNoHTML
        document = QTextDocument(self)
        document.setMarkdown(text, features)
        self.setDocument(document)

    def loadResource(self, kind: int, url: QUrl) -> object:
        """Images and other resources referenced by the notes are never fetched."""
        return None

    @staticmethod
    def _open(url: QUrl) -> None:
        if url.scheme().lower() in SAFE_SCHEMES:
            QDesktopServices.openUrl(url)
