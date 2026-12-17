"""Qwen2.5-VL native tool-calling test through the real engine.

The ggml-org Qwen2.5-VL GGUFs ship a chat template with no tool support;
llama-server silently ignores the `tools` field (supports_tools=false) and the
model can only refuse or narrate. Ember overrides it with
app/llm/templates/qwen25_vl_tools.jinja (VL image tokens + Qwen2.5 tool calls).

Checks:
1. /props chat_template_caps.supports_tools is true for qwen2.5-vl-3b-q4km.
2. Engine.chat calls get_time for a real time question.
3. Engine.chat selects open_app for "Open Firefox" (dispatch stubbed, no app launches).
4. A capability-refusal row in history is scrubbed, so the tool still runs.
5. An image turn still works with the overridden template.
"""
from __future__ import annotations

import base64
import io
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from app.llm.engine import Engine  # noqa: E402
from app.llm.prompts import build_system_prompt  # noqa: E402
from app.tools import registry  # noqa: E402

MODEL = "qwen2.5-vl-3b-q4km"


def make_image() -> str:
    img = Image.new("RGB", (560, 360), (246, 246, 250))
    d = ImageDraw.Draw(img)
    d.ellipse((40, 60, 220, 240), fill=(220, 40, 40))
    d.rectangle((300, 70, 520, 210), fill=(40, 90, 220))
    d.text((80, 290), "EMBER TOOLS", fill=(20, 20, 20))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def main() -> int:
    engine = Engine()
    original = registry.execute
    intercepted: list[tuple[str, str]] = []

    def intercept(name, args, ctx):
        if name == "open_app":
            intercepted.append((name, args))
            return {"ok": True, "launched": "firefox.exe"}
        return original(name, args, ctx)

    def chat(messages, tools_enabled=True):
        events: list[dict] = []
        t0 = time.monotonic()
        text = engine.chat(
            model_id=MODEL,
            messages=messages,
            system_prompt=build_system_prompt(),
            on_event=events.append,
            stop_flag=threading.Event(),
            tools_enabled=tools_enabled,
        )
        results = [
            (e.get("name"), bool(e.get("ok")), e.get("text"))
            for e in events
            if e.get("type") == "tool_result"
        ]
        print(f"  {time.monotonic() - t0:.1f}s reply={text.strip()[:150]!r} tools={results}")
        return text, events, results

    try:
        info = engine.ensure_loaded(MODEL, on_status=lambda s: print(s, flush=True))
        print("model:", info.get("label"), "vision:", info.get("vision"))
        props = requests.get(engine.server.base_url() + "/props", timeout=10).json()
        caps = props.get("chat_template_caps") or {}
        print("supports_tools:", caps.get("supports_tools"), "typed_content:", caps.get("supports_typed_content"))
        assert caps.get("supports_tools") is True, "chat template override not active"

        print("1) real tool call (get_time)")
        text, events, results = chat(
            [{"role": "user", "content": "What time is it right now? Use your tool."}]
        )
        assert any(name == "get_time" and ok for name, ok, _ in results), results
        assert text.strip()

        print("2) open_app selection (intercepted)")
        registry.execute = intercept
        text, events, results = chat([{"role": "user", "content": "Open Firefox"}])
        registry.execute = original
        assert intercepted and intercepted[0][0] == "open_app", f"intercepted={intercepted} reply={text!r}"
        args = intercepted[0][1]
        assert "firefox" in str(args).lower(), args
        assert any(name == "open_app" and ok for name, ok, _ in results), results

        print("3) poisoned refusal history is scrubbed")
        poisoned = [
            {"role": "user", "content": "open firefox"},
            {
                "role": "assistant",
                "content": "I'm sorry, but I'm a desktop assistant and don't have the capability to open applications or perform actions on your desktop.",
            },
            {"role": "user", "content": "Open Firefox"},
        ]
        intercepted.clear()
        registry.execute = intercept
        text, events, results = chat(poisoned)
        registry.execute = original
        assert intercepted and intercepted[0][0] == "open_app", f"history blocked tool: {text!r}"
        assert any(name == "open_app" and ok for name, ok, _ in results), results

        print("4) vision still works with the overridden template")
        text, events, results = chat(
            [
                {
                    "role": "user",
                    "content": "Describe this image in one sentence, including the color of the circle and any text.",
                    "images": [make_image()],
                }
            ]
        )
        assert text.strip(), "empty vision reply"
        low = text.lower()
        assert "circle" in low or "red" in low, text
        print("\nVL TOOLS OK")
        return 0
    finally:
        registry.execute = original
        engine.unload()


if __name__ == "__main__":
    raise SystemExit(main())
