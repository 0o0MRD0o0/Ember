"""Filesystem layout for Ember. Single source of truth for every path."""
from __future__ import annotations

import sys
from pathlib import Path


def app_root() -> Path:
    if getattr(sys, "frozen", False):  # pyinstaller build
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


ROOT: Path = app_root()
MODELS_DIR: Path = ROOT / "models"
RUNTIME_DIR: Path = ROOT / "runtime"
LLAMA_DIR: Path = RUNTIME_DIR / "llama"
LOGS_DIR: Path = ROOT / "logs"
DATA_DIR: Path = ROOT / "data"
CONFIG_PATH: Path = ROOT / "config.json"
HISTORY_PATH: Path = DATA_DIR / "history.json"
LOG_PATH: Path = LOGS_DIR / "ember.log"
VENV_PYTHON: Path = ROOT / ".venv" / "Scripts" / "python.exe"


def ensure_dirs() -> None:
    for d in (MODELS_DIR, RUNTIME_DIR, LLAMA_DIR, LOGS_DIR, DATA_DIR):
        d.mkdir(parents=True, exist_ok=True)


def human_size(num_bytes: float) -> str:
    n = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024.0 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} TB"
