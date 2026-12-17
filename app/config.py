"""Persistent user settings. Plain JSON so it is editable by hand."""
from __future__ import annotations

import copy
import json
import threading
from typing import Any

from .paths import CONFIG_PATH, ensure_dirs

DEFAULTS: dict[str, Any] = {
    "stt_enabled": True,
    "stt_model": "base.en",          # tiny.en | base.en | small.en | medium.en
    "stt_device": "cpu",             # cpu is deliberate: the GPU is reserved for the LLM
    "stt_compute_type": "int8",
    "stt_language": "en",
    "tts_enabled": True,
    "tts_rate": 180,
    "tts_volume": 1.0,
    "tts_voice": "",                 # empty = system default SAPI voice
    "tts_engine": "edge",            # edge = natural neural voice (online); sapi = offline
    "tts_edge_voice": "en-US-AriaNeural",
    "tts_pitch": 0,                  # Hz offset for the neural voice, -50..50
    "actions_enabled": True,         # master switch for tools / system actions
    "confirm_deletes": True,         # never turn this off from the app; hard-gated in tools
    "backend": "auto",               # auto | llamacpp | ollama
    "model_id": "",                  # active model id (see llm/catalog.py)
    "temperature": 0.7,
    "top_p": 0.9,
    "max_tokens": 1024,
    "context": 4096,
    "gpu_layers": 99,
    "system_prompt": "",
    "theme": "dark",
    "window": {"w": 1180, "h": 780},
    "mic_device": -1,
    "web_results": 5,
    "weather_units": "metric",
}


class Config:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._data: dict[str, Any] = copy.deepcopy(DEFAULTS)
        self.load()

    # ---------------------------------------------------------------- io
    def load(self) -> None:
        ensure_dirs()
        if CONFIG_PATH.exists():
            try:
                raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._data = _merge(copy.deepcopy(DEFAULTS), raw)
            except Exception:
                pass  # corrupt config never blocks launch; defaults win

    def save(self) -> None:
        with self._lock:
            ensure_dirs()
            tmp = CONFIG_PATH.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            tmp.replace(CONFIG_PATH)

    # ------------------------------------------------------------- access
    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def set(self, key: str, value: Any, save: bool = True) -> None:
        with self._lock:
            self._data[key] = value
        if save:
            self.save()

    def update(self, mapping: dict[str, Any], save: bool = True) -> None:
        with self._lock:
            self._data.update(mapping)
        if save:
            self.save()

    def as_dict(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)


def _merge(base: dict, override: dict) -> dict:
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k] = _merge(base[k], v)
        else:
            base[k] = v
    return base


CONFIG = Config()
