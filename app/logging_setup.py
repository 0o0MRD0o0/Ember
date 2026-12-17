"""One rotating log file + stderr. Everything the app does lands here."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from .paths import LOG_PATH, ensure_dirs

_CONFIGURED = False


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    global _CONFIGURED
    if _CONFIGURED:
        return logging.getLogger("ember")
    ensure_dirs()

    log = logging.getLogger("ember")
    log.setLevel(level)
    log.propagate = False

    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")

    fh = RotatingFileHandler(LOG_PATH, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(fh)

    if sys.stderr is not None:  # pythonw has no stderr
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(fmt)
        log.addHandler(sh)

    _CONFIGURED = True
    return log


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"ember.{name}")
