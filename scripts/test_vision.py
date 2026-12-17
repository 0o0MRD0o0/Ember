"""Vision test: render a synthetic image, send it to Qwen2.5-VL, report the answer."""
from __future__ import annotations

import base64
import io
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw  # noqa: E402

from app.llm.engine import Engine  # noqa: E402
from app.llm.prompts import build_system_prompt  # noqa: E402


def make_image() -> str:
    img = Image.new("RGB", (640, 420), (246, 246, 250))
    d = ImageDraw.Draw(img)
    d.ellipse((40, 60, 240, 260), fill=(220, 40, 40))
    d.rectangle((320, 70, 580, 220), fill=(40, 90, 220))
    d.rectangle((60, 300, 580, 370), fill=(250, 220, 40))
    d.text((80, 330), "EMBER TEST 42", fill=(20, 20, 20))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def main() -> int:
    model_id = sys.argv[1] if len(sys.argv) > 1 else "qwen2.5-vl-3b-q4km"
    engine = Engine()
    info = engine.describe(model_id)
    print("model:", info["label"], "vision:", info["vision"], "downloaded:", info["downloaded"])
    if not info["vision"]:
        print("FAIL: engine does not flag this model as vision-capable")
        return 1
    t0 = time.monotonic()
    text = engine.chat(
        model_id=model_id,
        messages=[
            {
                "role": "user",
                "content": "Describe this image in one sentence, including any text you can read.",
                "images": [make_image()],
            }
        ],
        system_prompt=build_system_prompt(),
        on_event=lambda e: None,
        stop_flag=threading.Event(),
        tools_enabled=False,
    )
    print(f"elapsed {time.monotonic() - t0:.1f}s")
    print("reply:", text.strip())
    engine.unload()
    return 0 if text.strip() else 1


if __name__ == "__main__":
    raise SystemExit(main())
