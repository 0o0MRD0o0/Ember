"""Ember entry point.

    python main.py            launch the desktop app
    python main.py --check    headless self-check (imports, backends, models)
    python main.py --smoke    build the window offscreen and exit
"""
from __future__ import annotations

import os
import sys
import traceback


def _bootstrap() -> None:
    from app.config import CONFIG  # noqa: F401
    from app.logging_setup import setup_logging
    from app.paths import ensure_dirs

    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    ensure_dirs()
    setup_logging()


def run_check() -> int:
    from app.llm import catalog
    from app.llm.engine import Engine
    from app.paths import MODELS_DIR, ROOT

    print(f"root       : {ROOT}")
    print(f"python     : {sys.version.split()[0]}")
    engine = Engine()
    models = engine.available_models()
    print(f"models     : {len(models)}")
    for m in models:
        flag = "ready" if m["downloaded"] else "missing"
        print(f"  - {m['label']:<48} {m['size_gb']:>5.2f} GB  {flag}")
    print(f"ollama     : {'running' if engine.ollama.is_available() else 'not running'}")
    print(f"active     : {engine.default_model_id()}")
    print(f"models dir : {MODELS_DIR}")
    print(f"catalog    : {len(catalog.CATALOG)} entries")
    return 0


def run_smoke() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from app.ui import theme
    from app.ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setStyleSheet(theme.STYLESHEET)
    win = MainWindow()
    win.show()
    QTimer.singleShot(1500, app.quit)
    app.exec()
    win.close()
    print("smoke: window constructed and closed cleanly")
    return 0


def main() -> int:
    _bootstrap()

    if "--check" in sys.argv:
        return run_check()
    if "--smoke" in sys.argv:
        return run_smoke()

    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication, QMessageBox

    from app.ui import theme
    from app.ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Ember")
    app.setApplicationDisplayName("Ember")
    app.setStyleSheet(theme.STYLESHEET)
    app.setFont(QFont("Segoe UI", 10))

    def excepthook(exc_type, exc_value, exc_tb):
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        from app.logging_setup import get_logger

        get_logger("crash").error("unhandled: %s", text)
        QMessageBox.critical(None, "Ember hit an error", text[-1500:])

    sys.excepthook = excepthook

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
