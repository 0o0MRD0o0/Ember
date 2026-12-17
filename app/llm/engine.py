"""Unified chat engine: model resolution, load lifecycle, streaming and the tool loop."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Callable

from ..config import CONFIG
from ..logging_setup import get_logger
from ..paths import MODELS_DIR
from ..tools import registry
from ..tools.registry import ToolContext
from . import catalog, claims
from .llama_server import BackendError, LlamaServer
from .ollama_backend import OllamaBackend

log = get_logger("engine")

MAX_TOOL_STEPS = 10
EventCb = Callable[[dict], None]

_VL_TOOL_TEMPLATE = Path(__file__).resolve().parent / "templates" / "qwen25_vl_tools.jinja"


def _chat_template_for(model_path: Path) -> Path | None:
    """Qwen2.5-VL GGUFs carry a chat template with no tool support, so llama-server
    ignores the `tools` field and the model can never call one. The bundled template
    keeps the VL image/video tokens and adds Qwen2.5's native tool-call format."""
    name = model_path.name.lower()
    if "qwen2.5-vl" in name and _VL_TOOL_TEMPLATE.is_file():
        return _VL_TOOL_TEMPLATE
    return None


class ModelNotReady(RuntimeError):
    def __init__(self, message: str, entry: catalog.ModelEntry | None = None) -> None:
        super().__init__(message)
        self.entry = entry


class Engine:
    def __init__(self) -> None:
        self.server = LlamaServer()
        self.ollama = OllamaBackend()
        self.confirm_delete: Callable | None = None
        self.confirm_uninstall: Callable | None = None
        self._loaded_signature: tuple | None = None

    # ------------------------------------------------------------ models
    def available_models(self) -> list[dict]:
        out: list[dict] = []
        for entry in catalog.CATALOG:
            out.append(
                {
                    "id": entry.id,
                    "label": entry.label,
                    "backend": "llamacpp",
                    "downloaded": catalog.file_ready(entry, MODELS_DIR),
                    "size_gb": entry.total_gb,
                    "vision": entry.vision and catalog.mmproj_ready(entry, MODELS_DIR),
                    "note": entry.note,
                    "entry": entry,
                }
            )
        for m in self.ollama.list_models():
            out.append(
                {
                    "id": m["id"],
                    "label": f"{m['name']}  ·  Ollama",
                    "backend": "ollama",
                    "downloaded": True,
                    "size_gb": m["size_gb"],
                    "vision": any(k in m["name"].lower() for k in ("llava", "vl", "vision", "moondream", "minicpm-v")),
                    "note": f"{m.get('params', '')} {m.get('quant', '')}".strip(),
                    "entry": None,
                }
            )
        # custom GGUF files sitting in models/
        known = {e.filename for e in catalog.CATALOG}
        for path in sorted(MODELS_DIR.glob("*.gguf")):
            if path.name in known or path.name.lower().startswith("mmproj"):
                continue
            out.append(
                {
                    "id": f"gguf:{path}",
                    "label": f"{path.stem}  ·  local file",
                    "backend": "llamacpp",
                    "downloaded": True,
                    "size_gb": round(path.stat().st_size / 1024 ** 3, 2),
                    "vision": self._has_mmproj(path),
                    "note": str(path),
                    "entry": None,
                }
            )
        return out

    @staticmethod
    def _has_mmproj(path: Path) -> bool:
        for candidate in path.parent.glob("mmproj*"):
            return True
        return False

    def default_model_id(self) -> str:
        saved = CONFIG.get("model_id") or ""
        models = self.available_models()
        ids = {m["id"] for m in models if m["downloaded"]}
        if saved in ids:
            return saved
        # Saved id is empty or points at something that is no longer there: respect the
        # backend preference from Settings (auto = local GGUF first, then Ollama).
        pref = str(CONFIG.get("backend", "auto")).lower()
        ollama_ids = [m["id"] for m in models if m["backend"] == "ollama"]
        local_ids = [
            entry.id for entry in catalog.CATALOG
            if not entry.vision and catalog.file_ready(entry, MODELS_DIR)
        ]
        if pref == "ollama" and ollama_ids:
            return ollama_ids[0]
        if pref == "llamacpp":
            if local_ids:
                return local_ids[0]
            if ollama_ids:
                return ollama_ids[0]
        else:  # auto
            if local_ids:
                return local_ids[0]
            if ollama_ids:
                return ollama_ids[0]
        return saved or (catalog.CATALOG[0].id if catalog.CATALOG else "")

    def describe(self, model_id: str) -> dict:
        for m in self.available_models():
            if m["id"] == model_id:
                return m
        return {"id": model_id, "label": model_id, "backend": "llamacpp", "downloaded": False, "vision": False}

    # ------------------------------------------------------------- loading
    def ensure_loaded(self, model_id: str, on_status: Callable[[str], None] | None = None) -> dict:
        info = self.describe(model_id)
        if info["backend"] == "ollama":
            if not self.ollama.is_available():
                raise ModelNotReady("Ollama is not running. Start it, or switch to a GGUF model.")
            self.server.stop()
            self._loaded_signature = ("ollama", model_id)
            return info

        entry = info.get("entry")
        if info["id"].startswith("gguf:"):
            path = Path(info["id"][5:])
            mmproj = self._find_mmproj(path)
            vision = bool(mmproj)
            label = path.stem
        elif entry is not None:
            path = MODELS_DIR / entry.filename
            if not catalog.file_ready(entry, MODELS_DIR):
                raise ModelNotReady(
                    f"{entry.label} is not downloaded yet. Open Manage models and fetch it "
                    f"({entry.total_gb:.1f} GB).",
                    entry,
                )
            mmproj = MODELS_DIR / entry.mmproj_file if entry.mmproj_file else None
            vision = entry.vision and catalog.mmproj_ready(entry, MODELS_DIR)
            label = entry.label
        else:
            raise ModelNotReady(f"Unknown model id: {model_id}")

        context = int(CONFIG.get("context", 4096))
        gpu_layers = int(CONFIG.get("gpu_layers", 99))
        template = _chat_template_for(path)
        signature = (
            str(path),
            str(mmproj) if mmproj else "",
            str(template) if template else "",
            context,
            gpu_layers,
        )
        if self.server.is_running() and self._loaded_signature == signature:
            return {**info, "vision": vision}

        if on_status:
            on_status(f"Loading {label} onto the GPU…")
        if self.ollama.is_available() and self.ollama.loaded():
            self.ollama.unload_all()  # free VRAM held by Ollama before llama.cpp allocates
        state = self.server.start(
            path,
            context=context,
            gpu_layers=gpu_layers,
            mmproj_path=mmproj if (mmproj and mmproj.is_file()) else None,
            chat_template_path=template,
        )
        self._loaded_signature = signature
        return {
            **info,
            "vision": vision,
            "offload": state.gpu_offload,
            "label": label,
        }

    def _find_mmproj(self, model_path: Path) -> Path | None:
        for p in sorted(model_path.parent.glob("mmproj*.gguf")):
            return p
        return None

    def unload(self) -> None:
        self.server.stop()
        self._loaded_signature = None

    # ---------------------------------------------------------------- chat
    def chat(
        self,
        model_id: str,
        messages: list[dict],
        system_prompt: str,
        on_event: EventCb,
        stop_flag: threading.Event,
        tools_enabled: bool = True,
    ) -> str:
        info = self.ensure_loaded(model_id, on_status=lambda s: on_event({"type": "status", "text": s}))
        backend = info["backend"]
        tools_active = bool(CONFIG.get("actions_enabled")) and tools_enabled
        context = ToolContext(
            actions_enabled=tools_active,
            confirm_delete=self.confirm_delete,
            confirm_uninstall=self.confirm_uninstall,
            on_event=lambda kind, text: on_event({"type": "activity", "kind": kind, "text": text}),
            web_results=int(CONFIG.get("web_results", 5)),
        )

        convo: list[dict] = [{"role": "system", "content": system_prompt}] + claims.sanitize_messages(
            messages, tools_enabled=tools_active
        )
        temperature = float(CONFIG.get("temperature", 0.7))
        top_p = float(CONFIG.get("top_p", 0.9))
        max_tokens = int(CONFIG.get("max_tokens", 1024))

        final_text = ""
        destructive_ok: list[str] = []
        destructive_error = ""
        retried_claim = False
        retried_refusal = False
        for step in range(MAX_TOOL_STEPS):
            text_parts: list[str] = []
            calls: list[dict] = []
            started = time.monotonic()
            first_token_at: float | None = None
            token_count = 0

            stream = (
                self.ollama.chat_stream(
                    info["id"][7:], convo, registry.schemas(tools_enabled),
                    temperature, max_tokens, top_p, stop_flag,
                )
                if backend == "ollama"
                else self.server.chat_stream(
                    _to_openai(convo), registry.schemas(tools_enabled),
                    temperature, max_tokens, top_p, stop_flag,
                )
            )

            for event in stream:
                if stop_flag.is_set():
                    break
                if event["type"] == "token":
                    if first_token_at is None:
                        first_token_at = time.monotonic()
                    token_count += 1
                    text_parts.append(event["text"])
                    on_event({"type": "token", "text": event["text"]})
                elif event["type"] == "tool_calls":
                    calls = event["calls"]

            text = "".join(text_parts)
            elapsed = max(0.001, time.monotonic() - started)
            if token_count:
                on_event(
                    {
                        "type": "stats",
                        "tokens": token_count,
                        "seconds": elapsed,
                        "tps": token_count / elapsed,
                    }
                )

            if not calls:
                if claims.claims_destructive_success(text) and not destructive_ok:
                    if destructive_error:
                        # Tool ran but failed / user cancelled — never echo a success claim.
                        on_event(
                            {
                                "type": "activity",
                                "kind": "error",
                                "text": "Reply claimed success but the tool did not succeed — replaced with the real outcome.",
                            }
                        )
                        final_text = (
                            "That didn't complete, so nothing was uninstalled or deleted. "
                            f"What the tool reported: {destructive_error}"
                        )
                        break
                    if not retried_claim and step < MAX_TOOL_STEPS - 1:
                        retried_claim = True
                        on_event(
                            {
                                "type": "activity",
                                "kind": "error",
                                "text": "Reply claimed an action with no tool call — asking the model to actually run it.",
                            }
                        )
                        convo.append(
                            {
                                "role": "user",
                                "content": (
                                    "[Automatic tool check: no uninstall or delete tool has run or "
                                    "succeeded in this turn, so nothing was uninstalled or deleted. "
                                    "Do NOT claim anything was removed. If the user asked you to remove "
                                    "or uninstall something, call the right tool now: uninstall_app for "
                                    "an installed program (the user confirms in a dialog). If the "
                                    "request is unclear or they only asked a question, say plainly "
                                    "that nothing was done, then answer or ask.]"
                                ),
                            }
                        )
                        continue
                    on_event(
                        {
                            "type": "activity",
                            "kind": "error",
                            "text": "Reply claimed success with no tool call — replaced with an honest reply.",
                        }
                    )
                    final_text = (
                        "Nothing was uninstalled or deleted — I couldn't confirm that any action "
                        "actually ran. Give me the exact program name and I'll open the uninstall "
                        "confirmation dialog."
                    )
                    break
                if (
                    tools_active
                    and claims.claims_capability_refusal(text)
                ):
                    if not retried_refusal and step < MAX_TOOL_STEPS - 1:
                        retried_refusal = True
                        on_event(
                            {
                                "type": "activity",
                                "kind": "error",
                                "text": "Reply refused PC actions but tools are enabled — reminding the model.",
                            }
                        )
                        convo.append(
                            {
                                "role": "user",
                                "content": (
                                    "[Automatic tool check: System actions are ENABLED and the tools "
                                    "are available in this conversation (open_app, open_url, "
                                    "web_search, run_command, write_file, read_file, download_file "
                                    "and more). You can act on this PC. Do not say you lack the "
                                    "ability. If the user asked you to open, search, download, build, "
                                    "change or delete something, call the matching tool now. If they "
                                    "only asked a question, answer it.]"
                                ),
                            }
                        )
                        continue
                    on_event(
                        {
                            "type": "activity",
                            "kind": "error",
                            "text": "Reply kept refusing PC actions with tools enabled — replaced with an honest reply.",
                        }
                    )
                    final_text = (
                        "I couldn't get the local model to issue the tool call for that. Try again "
                        "with the exact app name or request, for example \"Open Firefox\"."
                    )
                    break
                final_text = text
                if step == MAX_TOOL_STEPS - 1 and not text:
                    final_text = "I stopped after several tool steps. Ask me again with a narrower request."
                break

            # record the assistant's tool request, run it, feed results back
            convo.append(
                {
                    "role": "assistant",
                    "content": text,
                    "tool_calls": [
                        {
                            "id": c["id"],
                            "type": "function",
                            "function": {"name": c["name"], "arguments": c["arguments"]},
                        }
                        for c in calls
                    ],
                }
            )

            for call in calls:
                label = registry.TOOL_LABELS.get(call["name"], call["name"])
                on_event({"type": "tool_start", "name": call["name"], "label": label})
                result = registry.execute(call["name"], call["arguments"], context)
                if call["name"] in claims.DESTRUCTIVE_TOOLS:
                    if result.get("ok"):
                        destructive_ok.append(call["name"])
                    else:
                        destructive_error = str(result.get("error") or "the tool failed")
                on_event(
                    {
                        "type": "tool_result",
                        "name": call["name"],
                        "label": label,
                        "ok": bool(result.get("ok")),
                        "text": _short(result),
                    }
                )
                convo.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "name": call["name"],
                        "content": registry.result_for_model(result),
                    }
                )

            if step == MAX_TOOL_STEPS - 1:
                final_text = text or "I stopped after several tool steps. Ask me again with a narrower request."
                break

        return final_text


def _to_openai(messages: list[dict]) -> list[dict]:
    """Add image parts where present; llama.cpp wants OpenAI content arrays."""
    out = []
    for m in messages:
        images = m.get("images") or []
        if images and m.get("role") == "user":
            parts = [{"type": "text", "text": m.get("content") or ""}]
            for img in images:
                url = img if img.startswith("data:") else f"data:image/png;base64,{img}"
                parts.append({"type": "image_url", "image_url": {"url": url}})
            out.append({"role": "user", "content": parts})
        else:
            item = {"role": m["role"], "content": m.get("content") or ""}
            for key in ("tool_calls", "tool_call_id", "name"):
                if m.get(key):
                    item[key] = m[key]
            out.append(item)
    return out


def _short(result: dict) -> str:
    if result.get("ok"):
        for key in ("opened", "launched", "deleted"):
            if result.get(key):
                value = result[key]
                return f"{value}" if isinstance(value, str) else f"{len(value)} item(s)"
        if "count" in result:
            return f"{result['count']} result(s)"
        if "exit_code" in result:
            return f"exit {result['exit_code']}"
        if result.get("url") and result.get("path"):
            return f"downloaded {result.get('size', '')} -> {result['path']}"
        if "content" in result:
            return f"read {result.get('path', '')}"
        if "path" in result and "bytes" in result:
            return f"wrote {result['path']}"
        return "ok"
    return str(result.get("error", "failed"))[:200]
