"""Buzz bridge.

Buzz (the desktop Whisper app) has no stable command-line dictation API, so
Ember does not try to drive it. What it does instead:

* detects an installed Buzz and lets the user open it from the settings panel,
* reuses the Whisper model files Buzz already downloaded when they are in the
  standard location, so the same weights are not fetched twice,
* otherwise runs faster-whisper, which is the same Whisper family with a
  faster CTranslate2 runtime.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from ..logging_setup import get_logger

log = get_logger("buzz")

BUZZ_DIRS = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Buzz",
    Path(os.environ.get("PROGRAMFILES", "")) / "Buzz",
]


def find_buzz() -> Path | None:
    for d in BUZZ_DIRS:
        exe = d / "Buzz.exe"
        if exe.is_file():
            return exe
    return None


def is_installed() -> bool:
    return find_buzz() is not None


def open_buzz() -> tuple[bool, str]:
    exe = find_buzz()
    if not exe:
        return False, "Buzz is not installed in the usual location."
    try:
        subprocess.Popen([str(exe)], creationflags=0x00000008)
        return True, f"Opened {exe}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def buzz_models_dir() -> Path | None:
    candidate = Path(os.environ.get("USERPROFILE", "")) / ".cache" / "whisper"
    return candidate if candidate.is_dir() else None


def status_line() -> str:
    exe = find_buzz()
    if exe:
        return f"Buzz detected at {exe}. Ember transcribes with faster-whisper (same Whisper models)."
    return "Buzz not detected. Ember uses faster-whisper for local speech-to-text."
