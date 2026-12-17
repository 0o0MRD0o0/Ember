"""Ollama backend — uses the daemon already installed on this machine.

Two reasons it exists: it is a second GPU-accelerated path that needs no
download from Ember, and it is the fastest way to get a vision model running.
"""
from __future__ import annotations

import base64
import json
import threading
from pathlib import Path
from typing import Iterator

import requests

from ..logging_setup import get_logger
from .llama_server import BackendError

log = get_logger("ollama")

DEFAULT_HOST = "http://127.0.0.1:11434"


class OllamaBackend:
    name = "ollama"

    def __init__(self, host: str = DEFAULT_HOST) -> None:
        self.host = host.rstrip("/")
        self._lock = threading.Lock()
        self._cache: list[dict] | None = None
        self._cache_at = 0.0

    # ------------------------------------------------------------ probing
    def is_available(self) -> bool:
        try:
            r = requests.get(f"{self.host}/api/version", timeout=0.6)
            return r.status_code == 200
        except requests.RequestException:
            return False

    def list_models(self, max_age: float = 10.0) -> list[dict]:
        import time

        now = time.monotonic()
        with self._lock:
            if self._cache is not None and now - self._cache_at < max_age:
                return self._cache
        out: list[dict] = []
        try:
            r = requests.get(f"{self.host}/api/tags", timeout=0.8)
            r.raise_for_status()
            for m in r.json().get("models", []):
                details = m.get("details") or {}
                out.append(
                    {
                        "id": f"ollama:{m['name']}",
                        "name": m["name"],
                        "size_gb": round(m.get("size", 0) / (1024 ** 3), 2),
                        "family": details.get("family", ""),
                        "params": details.get("parameter_size", ""),
                        "quant": details.get("quantization_level", ""),
                    }
                )
            out.sort(key=lambda x: x["name"])
        except Exception as exc:  # noqa: BLE001 - Ollama is optional
            log.debug("ollama list unavailable: %s", exc)
        with self._lock:
            self._cache = out
            self._cache_at = now
        return out

    def loaded(self) -> list[dict]:
        try:
            r = requests.get(f"{self.host}/api/ps", timeout=4)
            r.raise_for_status()
            return r.json().get("models", [])
        except Exception:  # noqa: BLE001
            return []

    def unload(self, model: str) -> None:
        try:
            requests.post(
                f"{self.host}/api/generate",
                json={"model": model, "keep_alive": 0},
                timeout=10,
            )
        except Exception:  # noqa: BLE001
            pass

    def unload_all(self) -> None:
        """Free the VRAM Ollama holds before llama.cpp loads a different model."""
        for m in self.loaded():
            name = m.get("name") or m.get("model")
            if name:
                self.unload(name)

    # --------------------------------------------------------------- chat
    def chat_stream(
        self,
        model: str,
        messages: list[dict],
        tools: list[dict] | None,
        temperature: float,
        max_tokens: int,
        top_p: float = 0.9,
        stop_flag: threading.Event | None = None,
    ) -> Iterator[dict]:
        payload: dict = {
            "model": model,
            "messages": _to_ollama(messages),
            "stream": True,
            "options": {"temperature": temperature, "top_p": top_p, "num_predict": max_tokens},
        }
        if tools:
            payload["tools"] = tools

        try:
            with requests.post(
                f"{self.host}/api/chat", json=payload, stream=True, timeout=(10, 600)
            ) as r:
                if r.status_code != 200:
                    raise BackendError(f"Ollama error {r.status_code}: {r.text[:400]}")
                for raw in r.iter_lines(decode_unicode=True):
                    if stop_flag is not None and stop_flag.is_set():
                        break
                    if not raw:
                        continue
                    try:
                        obj = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if obj.get("error"):
                        raise BackendError(str(obj["error"]))

                    msg = obj.get("message") or {}
                    piece = msg.get("content")
                    if piece:
                        yield {"type": "token", "text": piece}

                    calls = msg.get("tool_calls") or []
                    if calls:
                        parsed = []
                        for i, c in enumerate(calls):
                            fn = c.get("function") or {}
                            args = fn.get("arguments")
                            if isinstance(args, dict):
                                args = json.dumps(args)
                            parsed.append(
                                {
                                    "id": c.get("id") or f"call_{i}",
                                    "name": fn.get("name", ""),
                                    "arguments": args or "{}",
                                }
                            )
                        yield {"type": "tool_calls", "calls": parsed}

                    if obj.get("done"):
                        break
        except requests.ConnectionError as exc:
            raise BackendError(
                "Ollama is not responding on 127.0.0.1:11434. Start the Ollama app and retry."
            ) from exc

        yield {"type": "done"}


def _to_ollama(messages: list[dict]) -> list[dict]:
    """Translate the internal OpenAI-shaped history into Ollama's shape."""
    out = []
    for m in messages:
        role = m.get("role", "user")
        item: dict = {"role": role, "content": m.get("content") or ""}

        if m.get("images"):
            item["images"] = [b64_payload(i) for i in m["images"]]

        if role == "tool":
            if m.get("tool_name") or m.get("name"):
                item["tool_name"] = m.get("tool_name") or m.get("name")
            out.append(item)
            continue

        if role == "assistant" and m.get("tool_calls"):
            calls = []
            for tc in m["tool_calls"]:
                fn = tc.get("function") or {}
                args = fn.get("arguments") or "{}"
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                calls.append({"function": {"name": fn.get("name", ""), "arguments": args}})
            item["tool_calls"] = calls

        # OpenAI-style content parts -> flat text for Ollama
        content = item["content"]
        if isinstance(content, list):
            texts, images = [], []
            for part in content:
                if part.get("type") == "text":
                    texts.append(part.get("text", ""))
                elif part.get("type") == "image_url":
                    url = (part.get("image_url") or {}).get("url", "")
                    if url:
                        images.append(b64_payload(url))
            item["content"] = "\n".join(texts)
            if images:
                item["images"] = images

        out.append(item)
    return out


def b64_payload(value: str) -> str:
    """Accept a data URL, a bare base64 string, or a file path; return bare base64."""
    if not value:
        return ""
    if value.startswith("data:"):
        return value.split(",", 1)[-1]
    if len(value) < 512:  # only short strings can be paths; long ones are base64
        try:
            p = Path(value)
            if p.is_file():
                return base64.b64encode(p.read_bytes()).decode("ascii")
        except OSError:
            pass
    return value
