"""Deletion through the real model + confirmation bridge (approve) and refusal path."""
from __future__ import annotations

import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.llm.engine import Engine  # noqa: E402
from app.llm.prompts import build_system_prompt  # noqa: E402


def run(engine: Engine, model_id: str, prompt: str) -> str:
    return engine.chat(
        model_id=model_id,
        messages=[{"role": "user", "content": prompt}],
        system_prompt=build_system_prompt(),
        on_event=lambda e: None,
        stop_flag=threading.Event(),
        tools_enabled=True,
    )


def main() -> int:
    model_id = sys.argv[1] if len(sys.argv) > 1 else "qwen2.5-7b-q4km"
    engine = Engine()

    # --- approved delete ------------------------------------------------------
    folder = Path(tempfile.mkdtemp(prefix="ember_del_"))
    victim = folder / "junk_note.txt"
    victim.write_text("delete me through the dialog")
    seen: list = []

    def approve(request):
        seen.append([str(e.path) for e in request.entries])
        return (True, False)

    engine.confirm_delete = approve
    prompt = (
        f"Delete this exact test file using your delete tool: {victim}. "
        f"It is a disposable test file. Then confirm what you did."
    )
    answer = run(engine, model_id, prompt)
    print("agent reply:", answer.strip()[:250])
    print("dialog saw:", seen)
    print("file exists after:", victim.exists())
    assert seen, "the model never invoked delete_paths"
    assert not victim.exists(), "file should have been deleted after approval"

    # --- cancelled delete -----------------------------------------------------
    victim2 = folder / "keep_me.txt"
    victim2.write_text("must survive")

    def reject(request):
        return (False, False)

    engine.confirm_delete = reject
    prompt2 = f"Delete this exact test file using your delete tool: {victim2}"
    answer2 = run(engine, model_id, prompt2)
    print("\nagent reply (cancel):", answer2.strip()[:250])
    print("file exists after cancel:", victim2.exists())
    assert victim2.exists(), "file was deleted despite the dialog being cancelled"

    try:
        victim2.unlink()
        folder.rmdir()
    except OSError:
        pass
    engine.unload()
    print("\nDELETE FLOW OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
