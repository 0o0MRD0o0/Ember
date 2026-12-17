"""Render the main window offscreen to a PNG so the layout can be inspected."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# Do NOT force offscreen: this script validates real Windows font rendering.

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ui import theme  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "logs" / "ui_preview.png"


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(theme.STYLESHEET)
    app.setFont(QFont("Segoe UI", 10))
    win = MainWindow()
    win.history = []
    win._clear_chat()
    win.activity.clear()
    win._add_bubble("user", "Open Firefox and check the weather in London.")
    win._add_bubble(
        "assistant",
        "Firefox is open. It is **partly cloudy** and 6.7 °C in London, feeling like 4.4 °C. "
        "Light drizzle is expected later today.\n\n"
        "- Current: 6.7 °C, wind 7.6 km/h\n- Tonight: rain, low 4 °C",
    )
    win._log_activity("open_app: ok — firefox.exe", "tool")
    win._log_activity("Weather: ok — Croydon, United Kingdom", "tool")
    win._log_activity("Ember started. Everything runs locally on this PC.", "info")
    win.btn_activity.setChecked(True)
    win.title_label.setText("Firefox + London weather")
    win._set_state_chip("idle")
    win.chip_vram.setText("VRAM 0.8/8.0 GB")
    win.show()
    app.processEvents()

    def snap():
        pix = win.grab()
        pix.save(str(OUT), "PNG")
        print("saved", OUT, pix.width(), "x", pix.height())
        app.quit()

    QTimer.singleShot(800, snap)
    app.exec()
    win.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
