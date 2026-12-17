"""Full UI-flow integration test, run offscreen.

Exercises: send text -> model loads -> tool call -> streamed reply -> TTS hook ->
switch model -> attach image -> vision reply -> speech transcript insertion.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

from PIL import Image, ImageDraw  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import app.ui.main_window as main_window_module  # noqa: E402
from app.config import CONFIG  # noqa: E402
from app.ui import theme  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402

IMG = Path(__file__).resolve().parent.parent / "logs" / "ui_test_image.png"


def make_image() -> str:
    img = Image.new("RGB", (480, 320), (245, 245, 250))
    d = ImageDraw.Draw(img)
    d.ellipse((30, 40, 170, 180), fill=(210, 45, 45))
    d.rectangle((250, 60, 430, 190), fill=(40, 95, 215))
    d.text((60, 250), "HELLO 7", fill=(10, 10, 10))
    img.save(IMG)
    return str(IMG)


def pump(app: QApplication, window: MainWindow, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if window.chat_worker is None and window.btn_send.isEnabled():
            return True
        time.sleep(0.02)
    return False


def last_bubble_text(window: MainWindow) -> str:
    found = ""

    def walk(layout):
        nonlocal found
        for i in range(layout.count()):
            item = layout.itemAt(i)
            if item.widget() is not None:
                w = item.widget()
                if hasattr(w, "role") and hasattr(w, "body"):
                    found = w.text
            elif item.layout() is not None:
                walk(item.layout())

    walk(window.chat_layout)
    return found


def run() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(theme.STYLESHEET)
    window = MainWindow()
    window.tts.volume = 0.0  # exercise the SAPI path silently
    window.show()
    app.processEvents()

    # 1) text -> tool -> reply ------------------------------------------------
    idx = window.model_combo.findData("qwen2.5-7b-q4km")
    if idx >= 0:
        window.model_combo.setCurrentIndex(idx)
    window.composer.setPlainText("Use your clock tool and tell me the exact current time.")
    window._on_send()
    if not pump(app, window, 300):
        print("FAIL: text turn timed out")
        return 1
    reply1 = last_bubble_text(window)
    activity = window.activity.toPlainText()
    print("turn 1 reply:", reply1.strip()[:220].replace("\n", " "))
    print("turn 1 tool used:", "Clock" in activity)
    assert reply1.strip(), "empty reply"
    assert "Clock" in activity, "model did not call the clock tool"
    assert window.composer.toPlainText() == ""

    # 2) vision turn ----------------------------------------------------------
    path = make_image()
    idx = window.model_combo.findData("qwen2.5-vl-3b-q4km")
    assert idx >= 0, "vision model missing from picker"
    window.model_combo.setCurrentIndex(idx)
    window._attach_image(path)
    assert window.image_chip.isVisible(), "image chip did not appear"
    window.composer.setPlainText("What shapes and text are in this image? One sentence.")
    window._on_send()
    if not pump(app, window, 300):
        print("FAIL: vision turn timed out")
        return 1
    reply2 = last_bubble_text(window)
    print("turn 2 reply:", reply2.strip()[:220].replace("\n", " "))
    assert reply2.strip() and "circle" in reply2.lower(), "vision reply did not mention the circle"
    assert not window.image_chip.isVisible(), "image chip did not clear after send"

    # 3) transcript insertion -------------------------------------------------
    window._on_transcribed("spoken words landed here")
    assert "spoken words landed here" in window.composer.toPlainText()
    print("transcript insertion: ok")

    window.close()
    app.processEvents()
    print("UI FLOW OK")
    return 0


def main() -> int:
    # Never let the UI test append its clock/vision turns to the operator's
    # live data/history.json — point the window at a throwaway history file.
    temp_dir = Path(tempfile.mkdtemp(prefix="ember_ui_flow_"))
    original_history_path = main_window_module.HISTORY_PATH
    main_window_module.HISTORY_PATH = temp_dir / "history.json"
    try:
        return run()
    finally:
        main_window_module.HISTORY_PATH = original_history_path
        shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
