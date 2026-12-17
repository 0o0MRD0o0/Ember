"""End-to-end tool-calling test through the real engine."""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.llm.engine import Engine  # noqa: E402
from app.llm.prompts import build_system_prompt  # noqa: E402


def main() -> int:
    model_id = sys.argv[1] if len(sys.argv) > 1 else "qwen2.5-7b-q4km"
    prompts = sys.argv[2:] or [
        "What time is it right now? Use your tool.",
        "What's the weather in London? One sentence.",
    ]
    engine = Engine()
    ok = True
    for prompt in prompts:
        print(f"\n>>> {prompt}")
        trace: list[str] = []

        def on_event(e: dict) -> None:
            t = e.get("type")
            if t == "tool_start":
                trace.append(f"tool_start:{e.get('name')}")
            elif t == "tool_result":
                trace.append(f"tool_result:{e.get('label')}:{'ok' if e.get('ok') else 'fail'}")
            elif t == "activity":
                trace.append(f"activity:{e.get('kind')}:{e.get('text')[:80]}")

        t0 = time.monotonic()
        started = {"first": None}

        def wrapped(e: dict) -> None:
            if e.get("type") == "token" and started["first"] is None:
                started["first"] = time.monotonic() - t0
            on_event(e)

        text = engine.chat(
            model_id=model_id,
            messages=[{"role": "user", "content": prompt}],
            system_prompt=build_system_prompt(),
            on_event=wrapped,
            stop_flag=threading.Event(),
            tools_enabled=True,
        )
        print("trace:", " | ".join(trace) or "(no tools called)")
        print(f"first token: {started['first']:.1f}s  total: {time.monotonic() - t0:.1f}s")
        print("reply:", text.strip()[:400])
        if not text.strip():
            ok = False
    engine.unload()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
