"""Render every Settings tab to PNG using the real Windows platform so fonts and
layout can be inspected. Writes logs/settings_voice.png (top), settings_voice_tts.png
(Voice tab scrolled to the text-to-speech section), settings_model.png,
settings_safety.png, settings_advanced.png.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# Do NOT force offscreen: this script validates real Windows font rendering.

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ui import theme  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.settings_dialog import SettingsDialog  # noqa: E402

OUT_DIR = Path(__file__).resolve().parent.parent / "logs"


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(theme.STYLESHEET)
    app.setFont(QFont("Segoe UI", 10))
    window = MainWindow()
    window.tts.volume = 0.0

    dialog = SettingsDialog(window)
    dialog.resize(760, 820)
    shots: list[tuple[object, str, bool]] = [
        (dialog.tab_voice, "voice", False),
        (dialog.tab_voice, "voice_tts", True),
        (dialog.tab_model, "model", False),
        (dialog.tab_safety, "safety", False),
        (dialog.tab_advanced, "advanced", False),
    ]
    state = {"i": 0}

    def tick() -> None:
        i = state["i"]
        if i >= len(shots):
            dialog.reject()
            window.close()
            app.quit()
            return
        widget, name, scroll_bottom = shots[i]
        dialog.tabs.setCurrentWidget(widget)  # type: ignore[arg-type]

        def capture(idx: int = i, nm: str = name, bottom: bool = scroll_bottom) -> None:
            if bottom and hasattr(widget, "verticalScrollBar"):
                bar = widget.verticalScrollBar()  # type: ignore[union-attr]
                bar.setValue(bar.maximum())
                dialog.repaint()
                app.processEvents()
            out = OUT_DIR / f"settings_{nm}.png"
            pix = dialog.grab()
            pix.save(str(out), "PNG")
            print("saved", out, pix.width(), "x", pix.height())
            state["i"] = idx + 1
            tick()

        QTimer.singleShot(450, capture)

    dialog.show()
    app.processEvents()
    QTimer.singleShot(300, tick)
    app.exec()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
