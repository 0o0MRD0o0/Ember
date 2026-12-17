"""Headless backend test: load the GGUF on the GPU, stream a reply, report VRAM."""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import CONFIG  # noqa: E402
from app.llm.engine import Engine  # noqa: E402
from app.llm.prompts import build_system_prompt  # noqa: E402
from app.paths import MODELS_DIR  # noqa: E402
from app.tools import system  # noqa: E402


def vram() -> str:
    s = system.system_status()
    gpu = s.get("gpu")
    if not gpu:
        return "gpu: n/a"
    return f"vram {gpu['vram_used_mb']}/{gpu['vram_total_mb']} MB"


def main() -> int:
    model_id = sys.argv[1] if len(sys.argv) > 1 else "qwen2.5-7b-q4km"
    engine = Engine()
    info = engine.describe(model_id)
    print(f"model: {info['label']} ({info['size_gb']} GB) backend={info['backend']}")
    print("before:", vram())

    started = time.monotonic()
    loaded = engine.ensure_loaded(model_id, on_status=lambda s: print("  ", s))
    print(f"loaded in {time.monotonic() - started:.1f}s  offload={loaded.get('offload', '')}")
    print("after :", vram())

    chunks: list[str] = []
    events: list[str] = []
    text = engine.chat(
        model_id=model_id,
        messages=[{"role": "user", "content": "In one short sentence, say what you are."}],
        system_prompt=build_system_prompt(),
        on_event=lambda e: events.append(e.get("type", "")) or (chunks.append(e.get("text", "")) if e.get("type") == "token" else None),
        stop_flag=threading.Event(),
        tools_enabled=True,
    )
    print("reply:", text.strip()[:300])
    print("tokens streamed:", len(chunks), "events:", sorted(set(events)))
    print("final :", vram())
    engine.unload()
    print("unloaded")
    return 0 if text.strip() else 1


if __name__ == "__main__":
    raise SystemExit(main())
