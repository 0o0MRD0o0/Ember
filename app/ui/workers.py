"""Background threads: chat streaming, speech-to-text, downloads, GPU telemetry."""
from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QThread, Signal

from ..llm import catalog
from ..llm.downloader import DownloadCancelled, download_file
from ..llm.engine import Engine
from ..logging_setup import get_logger

log = get_logger("workers")


class ChatWorker(QThread):
    token = Signal(str)
    event = Signal(dict)
    done = Signal(str)
    failed = Signal(str)

    def __init__(
        self,
        engine: Engine,
        model_id: str,
        messages: list[dict],
        system_prompt: str,
        tools_enabled: bool,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.model_id = model_id
        self.messages = messages
        self.system_prompt = system_prompt
        self.tools_enabled = tools_enabled
        self.stop_flag = threading.Event()

    def run(self) -> None:
        try:
            text = self.engine.chat(
                model_id=self.model_id,
                messages=self.messages,
                system_prompt=self.system_prompt,
                on_event=self._on_event,
                stop_flag=self.stop_flag,
                tools_enabled=self.tools_enabled,
            )
            self.done.emit(text)
        except Exception as exc:  # noqa: BLE001
            log.exception("chat worker failed")
            self.failed.emit(str(exc))

    def _on_event(self, event: dict) -> None:
        if event.get("type") == "token":
            self.token.emit(event.get("text", ""))
        else:
            self.event.emit(event)

    def stop(self) -> None:
        self.stop_flag.set()


class SttWorker(QThread):
    text_ready = Signal(str)
    failed = Signal(str)
    status = Signal(str)

    def __init__(self, engine, audio: np.ndarray, language: str = "en", parent=None) -> None:
        super().__init__(parent)
        self.engine = engine
        self.audio = audio
        self.language = language

    def run(self) -> None:
        try:
            self.status.emit("Transcribing…")
            self.engine.load(status_cb=self.status.emit)
            text = self.engine.transcribe(self.audio, self.language)
            self.text_ready.emit(text)
        except Exception as exc:  # noqa: BLE001
            log.exception("stt failed")
            self.failed.emit(str(exc))


class DownloadWorker(QThread):
    progress = Signal(int, int)          # bytes done, total
    status = Signal(str)
    finished_path = Signal(str)
    failed = Signal(str)

    def __init__(self, entry: catalog.ModelEntry, parent=None) -> None:
        super().__init__(parent)
        self.entry = entry
        self.cancel_flag = threading.Event()

    def run(self) -> None:
        try:
            from ..paths import MODELS_DIR

            self.status.emit(f"Downloading {self.entry.label}…")
            dest = MODELS_DIR / self.entry.filename
            download_file(
                self.entry.url, dest, progress=self._progress, cancel=self.cancel_flag
            )
            if self.entry.mmproj_file:
                self.status.emit("Downloading the vision projector…")
                download_file(
                    self.entry.mmproj_url,
                    MODELS_DIR / self.entry.mmproj_file,
                    progress=self._progress,
                    cancel=self.cancel_flag,
                )
            self.finished_path.emit(str(dest))
        except DownloadCancelled:
            self.failed.emit("Download cancelled.")
        except Exception as exc:  # noqa: BLE001
            log.exception("download failed")
            self.failed.emit(str(exc))

    def _progress(self, done: int, total: int) -> None:
        self.progress.emit(int(done), int(total))

    def cancel(self) -> None:
        self.cancel_flag.set()


class GpuPoller(QThread):
    sample = Signal(dict)

    def __init__(self, interval: float = 4.0, parent=None) -> None:
        super().__init__(parent)
        self.interval = interval
        self._stop = threading.Event()

    def run(self) -> None:
        while not self._stop.is_set():
            self.sample.emit(_read_gpu())
            self._stop.wait(self.interval)

    def stop(self) -> None:
        self._stop.set()


def _read_gpu() -> dict:
    import subprocess

    try:
        r = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.used,memory.total,utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=0x08000000,
        )
        first = r.stdout.strip().splitlines()[0]
        used, total, util, temp = [x.strip() for x in first.split(",")]
        return {
            "ok": True,
            "used_mb": int(used),
            "total_mb": int(total),
            "util": int(util),
            "temp": int(temp),
        }
    except Exception:  # noqa: BLE001
        return {"ok": False}


class ConfirmBridge(QObject):
    """Lets a worker thread ask the UI to confirm a destructive action."""

    requested = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._event = threading.Event()
        self._result: tuple[bool, bool] | None = None

    def confirm(self, request) -> tuple[bool, bool] | None:
        self._event.clear()
        self._result = None
        self.requested.emit(request)
        if not self._event.wait(timeout=600):
            return (False, False)
        return self._result or (False, False)

    def resolve(self, approved: bool, permanent: bool) -> None:
        self._result = (approved, permanent)
        self._event.set()


class UninstallBridge(QObject):
    """Lets a worker thread ask the UI to confirm uninstalling a program."""

    requested = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._event = threading.Event()
        self._result: bool | None = None

    def confirm(self, plan: dict) -> bool:
        self._event.clear()
        self._result = None
        self.requested.emit(plan)
        if not self._event.wait(timeout=600):
            return False
        return bool(self._result)

    def resolve(self, approved: bool) -> None:
        self._result = bool(approved)
        self._event.set()
