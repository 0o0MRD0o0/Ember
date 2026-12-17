"""Custom widgets: animated switch, chat bubbles, composer, level meter."""
from __future__ import annotations

import html
import re
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QPropertyAnimation,
    QRectF,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from . import theme


class Switch(QAbstractButton):
    """Pill switch with an animated knob. Used for every on/off toggle."""

    def __init__(self, checked: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(42, 23)
        self._pos = 1.0 if checked else 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.InOutCubic)
        self.toggled.connect(self._animate)

    def _get_knob(self) -> float:
        return self._pos

    def _set_knob(self, value: float) -> None:
        self._pos = value
        self.update()

    knob = Property(float, _get_knob, _set_knob)

    def _animate(self, on: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        track = QColor(theme.ACCENT) if self.isChecked() else QColor("#3a4152")
        if not self.isEnabled():
            track = QColor("#2a2f3b")
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(0, 0, w, h), h / 2, h / 2)

        knob_d = h - 5
        x = 2.5 + self._pos * (w - knob_d - 5)
        p.setBrush(QColor("#ffffff") if self.isEnabled() else QColor("#6b7280"))
        p.drawEllipse(QRectF(x, 2.5, knob_d, knob_d))


class LevelMeter(QWidget):
    """Twelve bars driven by microphone RMS."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(46, 18)
        self._level = 0.0

    def set_level(self, value: float) -> None:
        self._level = max(0.0, min(1.0, value))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bars = 12
        gap = 2
        bw = (self.width() - gap * (bars - 1)) / bars
        lit = int(self._level * bars)
        for i in range(bars):
            h = 4 + (i % 4) * 3
            colour = QColor(theme.GREEN) if i < lit else QColor("#333a4a")
            p.setBrush(colour)
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(
                QRectF(i * (bw + gap), (self.height() - h) / 2, bw, h), 1.5, 1.5
            )


class ChatBubble(QFrame):
    """One message. Assistant bubbles are left aligned, user bubbles right."""

    def __init__(
        self,
        role: str,
        text: str = "",
        image_path: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.role = role
        self._raw = ""
        self.setObjectName("BubbleUser" if role == "user" else "BubbleBot")
        self.setMaximumWidth(780)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 10, 14, 11)
        outer.setSpacing(5)

        head = QHBoxLayout()
        head.setSpacing(8)
        who = QLabel("You" if role == "user" else "Ember")
        who.setStyleSheet(
            f"color:{theme.ACCENT if role == 'user' else theme.BLUE};"
            "font-size:8.5pt;font-weight:600;"
        )
        stamp = QLabel(datetime.now().strftime("%H:%M"))
        stamp.setStyleSheet(f"color:{theme.MUTED};font-size:8pt;")
        head.addWidget(who)
        head.addWidget(stamp)
        head.addStretch(1)
        outer.addLayout(head)

        if image_path and Path(image_path).is_file():
            thumb = QLabel()
            pix = QPixmap(image_path)
            if not pix.isNull():
                thumb.setPixmap(
                    pix.scaled(260, 180, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )
                thumb.setStyleSheet("border-radius:6px;")
                outer.addWidget(thumb)

        self.body = QLabel()
        self.body.setWordWrap(True)
        self.body.setTextFormat(Qt.RichText)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        self.body.setOpenExternalLinks(True)
        self.body.setStyleSheet("font-size:10pt;line-height:150%;")
        outer.addWidget(self.body)
        self.set_text(text)

    def set_text(self, text: str) -> None:
        self._raw = text or ""
        self.body.setText(md_to_html(self._raw) if self._raw else "")

    @property
    def text(self) -> str:
        return self._raw


class ImageChip(QFrame):
    """Thumbnail strip shown above the composer when an image is attached."""

    removed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.setVisible(False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(10)

        self.thumb = QLabel()
        self.thumb.setFixedSize(46, 46)
        self.thumb.setStyleSheet("border-radius:6px;background:#0d0f14;")
        self.thumb.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.thumb)

        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        self.name = QLabel("")
        self.name.setStyleSheet("font-size:9pt;")
        self.meta = QLabel("")
        self.meta.setStyleSheet(f"color:{theme.MUTED};font-size:8pt;")
        text_col.addWidget(self.name)
        text_col.addWidget(self.meta)
        lay.addLayout(text_col, 1)

        close = QPushButton("✕")
        close.setObjectName("Ghost")
        close.setFixedSize(26, 26)
        close.setCursor(Qt.PointingHandCursor)
        close.clicked.connect(self.removed.emit)
        lay.addWidget(close)

    def set_image(self, path: str) -> None:
        pix = QPixmap(path)
        if pix.isNull():
            self.thumb.setText("?")
        else:
            self.thumb.setPixmap(
                pix.scaled(46, 46, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            )
        p = Path(path)
        self.name.setText(p.name)
        try:
            kb = p.stat().st_size / 1024
            self.meta.setText(f"{kb:.0f} KB · attached to next message")
        except OSError:
            self.meta.setText("attached to next message")
        self.setVisible(True)

    def clear(self) -> None:
        self.setVisible(False)
        self.thumb.clear()
        self.name.setText("")


class Composer(QTextEdit):
    """Enter sends, Shift+Enter breaks the line, Ctrl+V accepts images."""

    submitted = Signal()
    image_pasted = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setPlaceholderText("Ask Ember anything…")
        self.setAcceptRichText(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setFixedHeight(46)
        self.textChanged.connect(self._autosize)

    def _autosize(self) -> None:
        doc_h = self.document().size().height()
        target = int(max(46, min(150, doc_h + 22)))
        if target != self.height():
            self.setFixedHeight(target)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (
            event.modifiers() & Qt.ShiftModifier
        ):
            event.accept()
            self.submitted.emit()
            return
        super().keyPressEvent(event)

    def insertFromMimeData(self, source) -> None:  # noqa: N802
        if source.hasImage():
            image = source.imageData()
            if image is not None:
                from PySide6.QtCore import QStandardPaths
                import os
                import uuid

                folder = Path(
                    QStandardPaths.writableLocation(QStandardPaths.TempLocation)
                ) / "ember_paste"
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / f"paste_{uuid.uuid4().hex[:8]}.png"
                image.save(str(path), "PNG")
                self.image_pasted.emit(str(path))
                return
        super().insertFromMimeData(source)


# ------------------------------------------------------------------ markdown
_CODE_BLOCK = re.compile(r"```(\w*)\n?(.*?)```", re.S)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_ITALIC = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_HEADING = re.compile(r"^#{1,4}\s+(.+)$", re.M)
_BULLET = re.compile(r"^\s*[-•]\s+(.+)$", re.M)
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")


def md_to_html(text: str) -> str:
    """Small, predictable markdown subset. Keeps chat readable without a dependency."""
    if not text:
        return ""

    blocks: list[str] = []

    def stash(match: re.Match) -> str:
        code = html.escape(match.group(2).rstrip())
        blocks.append(
            "<pre style='background:#12151c;border:1px solid #2a3040;border-radius:8px;"
            "padding:8px;font-family:Consolas,monospace;font-size:9pt;"
            "white-space:pre-wrap;'>" + code + "</pre>"
        )
        return f"\x00{len(blocks) - 1}\x00"

    escaped = _CODE_BLOCK.sub(stash, text)
    escaped = html.escape(escaped)
    escaped = _LINK.sub(r'<a href="\2" style="color:#59c2ff;">\1</a>', escaped)
    escaped = _BOLD.sub(r"<b>\1</b>", escaped)
    escaped = _ITALIC.sub(r"<i>\1</i>", escaped)
    escaped = _HEADING.sub(r"<div style='font-size:11pt;font-weight:600;margin:6px 0 2px;'>\1</div>", escaped)
    escaped = _BULLET.sub(r"&nbsp;&nbsp;•&nbsp;\1", escaped)
    escaped = _INLINE_CODE.sub(
        r"<code style='background:#12151c;padding:1px 4px;border-radius:4px;"
        r"font-family:Consolas,monospace;font-size:9pt;'>\1</code>",
        escaped,
    )
    escaped = escaped.replace("\n", "<br>")
    for i, block in enumerate(blocks):
        escaped = escaped.replace(f"\x00{i}\x00", block)
    return escaped
