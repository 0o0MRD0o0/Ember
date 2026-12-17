"""Owns the bundled llama.cpp server process (CUDA build) and talks to it over HTTP.

The GTX 1080 is Pascal (SM 6.1): flash-attention kernels do not exist for it, so
`-fa off` is passed explicitly instead of letting the runtime pick and fail.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

import requests

from ..logging_setup import get_logger
from ..paths import LLAMA_DIR, LOGS_DIR, MODELS_DIR

log = get_logger("llama")

CREATE_NO_WINDOW = 0x08000000
SERVER_LOG = LOGS_DIR / "llama-server.log"


class BackendError(RuntimeError):
    pass


def find_server_exe() -> Path | None:
    candidates = [
        LLAMA_DIR / "llama-server.exe",
        LLAMA_DIR / "build" / "bin" / "llama-server.exe",
    ]
    candidates += sorted(LLAMA_DIR.glob("**/llama-server.exe"))
    for c in candidates:
        if c.is_file():
            return c
    return None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@dataclass
class ServerState:
    running: bool = False
    model_path: str = ""
    mmproj_path: str = ""
    chat_template_path: str = ""
    port: int = 0
    gpu_offload: str = ""
    error: str = ""


class LlamaServer:
    """One process at a time. Swap = stop, then start with the new weights."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._state = ServerState()
        self._lock = threading.RLock()
        self._log_fh = None

    # ------------------------------------------------------------- status
    @property
    def state(self) -> ServerState:
        return self._state

    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._state.port}"

    def is_running(self) -> bool:
        return bool(self._proc and self._proc.poll() is None)

    # ------------------------------------------------------------ control
    def start(
        self,
        model_path: Path,
        context: int = 4096,
        gpu_layers: int = 99,
        mmproj_path: Path | None = None,
        chat_template_path: Path | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> ServerState:
        with self._lock:
            tpl = (
                str(chat_template_path)
                if chat_template_path is not None and Path(chat_template_path).is_file()
                else ""
            )
            if self.is_running() and str(model_path) == self._state.model_path:
                if (mmproj_path is None or str(mmproj_path) == self._state.mmproj_path) and (
                    tpl == self._state.chat_template_path
                ):
                    return self._state
            self.stop()

            exe = find_server_exe()
            if exe is None:
                raise BackendError(
                    "llama-server.exe is missing. Run install.ps1 (it downloads the CUDA build)."
                )
            if not model_path.is_file():
                raise BackendError(f"Model file not found: {model_path}")

            port = _free_port()
            threads = max(4, min(12, (os.cpu_count() or 8) - 2))
            cmd = [
                str(exe),
                "-m", str(model_path),
                "-c", str(int(context)),
                "-ngl", str(int(gpu_layers)),
                "-fa", "off",              # Pascal: no flash-attention kernels
                "--host", "127.0.0.1",
                "--port", str(port),
                "--jinja",                 # required for Qwen tool-calling templates
                "--threads", str(threads),
                "--no-warmup",
                "-np", "1",                # one slot: no extra KV reservation
            ]
            if mmproj_path and Path(mmproj_path).is_file():
                cmd += ["--mmproj", str(mmproj_path)]
            if tpl:
                # Some GGUFs (Qwen2.5-VL) ship a template without tool support, so the
                # server ignores the `tools` field; a bundled template restores it.
                cmd += ["--chat-template-file", tpl]

            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            self._log_fh = open(SERVER_LOG, "w", encoding="utf-8", errors="replace")
            self._log_fh.write(" ".join(cmd) + "\n")
            self._log_fh.flush()

            log.info("starting llama-server: %s", " ".join(cmd))
            self._proc = subprocess.Popen(
                cmd,
                cwd=str(exe.parent),
                stdout=self._log_fh,
                stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW,
            )
            self._state = ServerState(
                running=False,
                model_path=str(model_path),
                mmproj_path=str(mmproj_path) if mmproj_path else "",
                chat_template_path=tpl,
                port=port,
            )

            deadline = time.time() + 300
            url = f"{self.base_url()}/health"
            while time.time() < deadline:
                if self._proc.poll() is not None:
                    tail = self.log_tail(40)
                    self._state.error = _explain_failure(tail)
                    raise BackendError(self._state.error)
                try:
                    r = requests.get(url, timeout=2)
                    if r.status_code == 200 and "ok" in r.text.lower():
                        break
                except requests.RequestException:
                    pass
                time.sleep(0.4)
            else:
                self.stop()
                raise BackendError("The model server did not become ready in 5 minutes.")

            self._state.running = True
            self._state.gpu_offload = _detect_offload(self.log_tail(200))
            if on_log:
                on_log(f"Model loaded. {self._state.gpu_offload or 'offload unknown'}")
            log.info("llama-server ready on port %s (%s)", port, self._state.gpu_offload)
            return self._state

    def stop(self) -> None:
        with self._lock:
            if self._proc is not None:
                try:
                    if self._proc.poll() is None:
                        self._proc.terminate()
                        try:
                            self._proc.wait(timeout=8)
                        except subprocess.TimeoutExpired:
                            self._proc.kill()
                except Exception:  # noqa: BLE001
                    pass
                self._proc = None
            if self._log_fh is not None:
                try:
                    self._log_fh.close()
                except Exception:  # noqa: BLE001
                    pass
                self._log_fh = None
            self._state.running = False

    # ---------------------------------------------------------------- log
    def log_tail(self, lines: int = 40) -> str:
        try:
            text = SERVER_LOG.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join(text[-lines:])
        except Exception:  # noqa: BLE001
            return ""

    # --------------------------------------------------------------- chat
    def chat_stream(
        self,
        messages: list[dict],
        tools: list[dict] | None,
        temperature: float,
        max_tokens: int,
        top_p: float = 0.9,
        stop_flag: threading.Event | None = None,
    ) -> Iterator[dict]:
        """Yield events: {'type': 'token'|'tool_call'|'done', ...}."""
        if not self.is_running():
            raise BackendError("No model is loaded.")

        payload: dict = {
            "model": "local",
            "messages": messages,
            "stream": True,
            "temperature": temperature,
            "top_p": top_p,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        url = f"{self.base_url()}/v1/chat/completions"
        with requests.post(url, json=payload, stream=True, timeout=(10, 600)) as r:
            if r.status_code != 200:
                detail = r.text[:600]
                raise BackendError(f"Server rejected the request ({r.status_code}): {detail}")

            pending: dict[int, dict] = {}
            for raw in r.iter_lines(decode_unicode=True):
                if stop_flag is not None and stop_flag.is_set():
                    break
                if not raw or not raw.startswith("data:"):
                    continue
                data = raw[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue

                choice = (chunk.get("choices") or [{}])[0]
                delta = choice.get("delta") or {}

                piece = delta.get("content")
                if piece:
                    yield {"type": "token", "text": piece}

                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index", 0))
                    slot = pending.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] = fn["name"]
                    if fn.get("arguments"):
                        slot["arguments"] += fn["arguments"]

                if choice.get("finish_reason"):
                    yield {"type": "finish", "reason": choice["finish_reason"]}

            if pending:
                calls = []
                for idx in sorted(pending):
                    slot = pending[idx]
                    calls.append(
                        {
                            "id": slot["id"] or f"call_{idx}",
                            "name": slot["name"],
                            "arguments": slot["arguments"] or "{}",
                        }
                    )
                yield {"type": "tool_calls", "calls": calls}
            yield {"type": "done"}


def _detect_offload(log_text: str) -> str:
    for line in reversed(log_text.splitlines()):
        low = line.lower()
        if "offloaded" in low and "layers to gpu" in low:
            return line.split("load_tensors:")[-1].strip()
        if "using device" in low and "cuda" in low:
            return line.strip()
    return ""


def _explain_failure(tail: str) -> str:
    low = tail.lower()
    if "out of memory" in low or "cuda error" in low and "memory" in low:
        return (
            "The GPU ran out of memory while loading this model. Pick a smaller "
            "quantization, lower the context to 2048, or close other GPU apps."
        )
    if "unknown model architecture" in low:
        return "This GGUF uses an architecture this llama.cpp build does not support."
    if "failed to load model" in low:
        return "llama.cpp could not load the file. It may be corrupt or incomplete."
    if "cuda" in low and ("no device" in low or "failed" in low):
        return (
            "CUDA initialization failed. The driver may be too old, or the CUDA runtime "
            "DLLs are missing from runtime/llama."
        )
    return "The model server exited during load. Last lines:\n" + "\n".join(tail.splitlines()[-8:])


def model_path_for(filename: str) -> Path:
    return MODELS_DIR / filename
