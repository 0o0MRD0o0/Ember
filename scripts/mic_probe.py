"""Standalone microphone probe: does the OS actually deliver audio frames?

Usage:
    .venv\\Scripts\\python.exe scripts\\mic_probe.py            # default input, 3 s
    .venv\\Scripts\\python.exe scripts\\mic_probe.py 1 3        # device index 1, 3 s
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.stt.recorder import SILENCE_PEAK_THRESHOLD, Recorder  # noqa: E402


def main() -> int:
    index = int(sys.argv[1]) if len(sys.argv) > 1 else -1
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 3.0

    devices = Recorder.devices()
    print("input devices:")
    for d in devices:
        print(f"  [{d['index']:>2}] {d['name']}{'  (default)' if d['default'] else ''}")

    rec = Recorder()
    frames = {"n": 0, "peak": 0.0}

    def on_level(level: float) -> None:
        frames["n"] += 1
        frames["peak"] = max(frames["peak"], level)

    target = next((d for d in devices if d["index"] == index), None)
    print(f"\nopening: {target['name'] if target else 'system default'} for {seconds:.1f}s")
    try:
        rec.start(device=index, level_cb=on_level)
    except Exception as exc:  # noqa: BLE001
        print(f"OPEN FAILED: {exc}")
        return 2

    time.sleep(seconds)
    captured = rec.samples_captured
    audio = rec.stop()

    print(f"callbacks: {frames['n']}  samples from device: {captured}  kept: {audio.size}")
    if audio.size:
        print(
            f"peak: {float(np.max(np.abs(audio))):.4f}  "
            f"rms: {float(np.sqrt(np.mean(np.square(audio)))):.5f}"
        )

    if captured == 0:
        print("\nVERDICT: the endpoint opened but delivered ZERO frames.")
        print("The device/USB layer is not sending capture data; nothing at the app layer can fix that.")
        print("Try: replug the device in another USB port, check its inline mute button,")
        print("Windows Sound Settings -> Input (does the test bar move?), or choose another microphone.")
        return 1
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if peak < SILENCE_PEAK_THRESHOLD:
        print("\nVERDICT: frames are arriving but they are digital silence (only 1-2 LSB dither).")
        print("The mic capsule is muted or not picking up sound (inline mute switch, USB mic bias,")
        print("or a dead mic capsule). Test the headset on a phone; if it is also silent there,")
        print("it is a hardware fault. On PC, try another USB port/adapter and check inline controls.")
        return 1
    print("\nVERDICT: audio frames are flowing. The mic works.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
