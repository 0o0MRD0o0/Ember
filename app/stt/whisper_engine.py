"""faster-whisper wrapper. Runs on CPU int8 by default so the GPU stays with the LLM.

If CUDA is selected and the CUDA runtime libraries (cuBLAS/cuDNN) are missing or
the GPU rejects the inference, transcription falls back to CPU int8 automatically
instead of failing silently.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import numpy as np

from ..logging_setup import get_logger
from ..paths import MODELS_DIR, ROOT

log = get_logger("whisper")

WHISPER_DIR = MODELS_DIR / "whisper"


class WhisperEngine:
    def __init__(
        self,
        model_size: str = "base.en",
        device: str = "cpu",
        compute_type: str = "int8",
        language: str = "en",
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.language = language or None
        self._model = None
        self._active_device = device
        self._active_compute = compute_type
        self._lock = threading.Lock()
        self._loading = False
        self._dll_handles: list[object] = []
        self.last_error = ""

    @property
    def ready(self) -> bool:
        return self._model is not None

    def _prepare_cuda_dlls(self, device: str) -> None:
        """Point Windows at the CUDA 12 runtime shipped with llama.cpp and ctranslate2.

        CTranslate2 loads cuBLAS/cuDNN lazily at encode time; without cublas64_12.dll
        on the DLL search path Whisper loads fine and then throws
        ``Library cublas64_12.dll is not found`` on the first transcription.
        """
        if not str(device).lower().startswith("cuda"):
            return
        candidates: list[Path] = [ROOT / "runtime" / "llama"]
        try:
            import ctranslate2

            candidates.append(Path(ctranslate2.__file__).resolve().parent)
        except Exception:  # noqa: BLE001
            pass
        for folder in candidates:
            if not folder.is_dir():
                continue
            text = str(folder)
            if text not in os.environ.get("PATH", ""):
                os.environ["PATH"] = text + os.pathsep + os.environ.get("PATH", "")
            try:
                self._dll_handles.append(os.add_dll_directory(text))
            except (AttributeError, OSError):
                pass

    def _build_model(self, device: str, compute_type: str):
        from faster_whisper import WhisperModel

        self._prepare_cuda_dlls(device)
        WHISPER_DIR.mkdir(parents=True, exist_ok=True)
        return WhisperModel(
            self.model_size,
            device=device,
            compute_type=compute_type,
            download_root=str(WHISPER_DIR),
            cpu_threads=max(2, min(8, (os_cpu_count() or 4) - 1)),
        )

    def load(self, status_cb=None) -> None:
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            self._loading = True
            if status_cb:
                status_cb(f"Loading speech model '{self.model_size}' (first run downloads it)...")
            try:
                try:
                    self._model = self._build_model(self.device, self.compute_type)
                    self._active_device = self.device
                    self._active_compute = self.compute_type
                except Exception as exc:  # noqa: BLE001
                    if not str(self.device).lower().startswith("cuda"):
                        raise
                    log.warning(
                        "whisper load on %s/%s failed (%s); falling back to CPU int8",
                        self.device,
                        self.compute_type,
                        exc,
                    )
                    self._model = self._build_model("cpu", "int8")
                    self._active_device = "cpu"
                    self._active_compute = "int8"
                log.info(
                    "whisper %s ready on %s/%s",
                    self.model_size,
                    self._active_device,
                    self._active_compute,
                )
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                log.exception("whisper load failed")
                raise
            finally:
                self._loading = False

    def _transcribe_once(self, audio: np.ndarray, language: str | None) -> str:
        segments, _info = self._model.transcribe(
            audio,
            language=language,
            beam_size=1,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 400},
            condition_on_previous_text=False,
            without_timestamps=True,
        )
        return " ".join(seg.text.strip() for seg in segments).strip()

    def transcribe(self, audio: np.ndarray, language: str | None = None) -> str:
        if self._model is None:
            self.load()
        if audio.size == 0:
            return ""
        started = time.monotonic()
        lang = language if language is not None else self.language
        lang = lang or None
        if lang is None and self.model_size.endswith(".en"):
            lang = "en"  # English-only checkpoints reject auto-detect

        try:
            text = self._transcribe_once(audio, lang)
        except Exception as exc:  # noqa: BLE001
            if not str(self._active_device).lower().startswith("cuda"):
                raise
            log.warning("CUDA transcription failed (%s); retrying on CPU int8", exc)
            with self._lock:
                if str(self._active_device).lower().startswith("cuda"):
                    self._model = self._build_model("cpu", "int8")
                    self._active_device = "cpu"
                    self._active_compute = "int8"
                    log.info("whisper %s now running on cpu/int8", self.model_size)
            text = self._transcribe_once(audio, lang)

        log.info(
            "transcribed %.1fs audio in %.2fs on %s/%s: %r",
            audio.size / 16000.0,
            time.monotonic() - started,
            self._active_device,
            self._active_compute,
            text[:120],
        )
        return text


def os_cpu_count() -> int:
    return os.cpu_count() or 4
