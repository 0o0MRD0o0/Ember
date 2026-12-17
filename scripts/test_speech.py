"""Speech pipeline test without a human at the mic.

1. Synthesises a sentence to WAV with SAPI (also proves TTS works).
2. Reads it back, resamples to 16 kHz mono float32 like the recorder produces.
3. Transcribes it with faster-whisper (downloads base.en on first run).
4. Lists microphone devices.
"""
from __future__ import annotations

import sys
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.stt.recorder import Recorder  # noqa: E402
from app.stt.whisper_engine import WhisperEngine  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "logs" / "tts_test.wav"
SENTENCE = "What is the weather in London today?"


def synth(text: str, path: Path) -> None:
    import win32com.client

    stream = win32com.client.Dispatch("SAPI.SpFileStream")
    stream.Open(str(path), 3)  # SSFMCreateForWrite
    voice = win32com.client.Dispatch("SAPI.SpVoice")
    voice.AudioOutputStream = stream
    voice.Speak(text, 0)
    stream.Close()


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as w:
        rate = w.getframerate()
        channels = w.getnchannels()
        width = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    assert width == 2, f"unexpected sample width {width}"
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, rate


def resample(audio: np.ndarray, src: int, dst: int = 16000) -> np.ndarray:
    if src == dst:
        return audio
    n = int(len(audio) * dst / src)
    x_old = np.linspace(0, 1, len(audio), endpoint=False)
    x_new = np.linspace(0, 1, n, endpoint=False)
    return np.interp(x_new, x_old, audio).astype(np.float32)


def main() -> int:
    print("== SAPI TTS -> WAV")
    t0 = time.monotonic()
    synth(SENTENCE, OUT)
    size = OUT.stat().st_size
    print(f"synthesised {size} bytes in {time.monotonic() - t0:.2f}s")
    assert size > 20_000, "TTS output is implausibly small"

    print("\n== faster-whisper")
    audio, rate = read_wav(OUT)
    audio = resample(audio, rate)
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    print(f"wav: {len(audio)} samples @16k, peak {peak:.2f}, {len(audio) / 16000:.1f}s")

    engine = WhisperEngine(model_size="base.en", device="cpu", compute_type="int8")
    t1 = time.monotonic()
    engine.load(status_cb=lambda s: print("  ", s))
    print(f"model ready in {time.monotonic() - t1:.1f}s")
    t2 = time.monotonic()
    text = engine.transcribe(audio.astype(np.float32), "en")
    print(f"transcribed in {time.monotonic() - t2:.2f}s -> {text!r}")
    assert text.strip(), "transcript was empty"
    words = set(text.lower().replace("?", "").split())
    hit = sum(1 for w in ("weather", "london") if w in words)
    print(f"keyword hits: {hit}/2")

    print("\n== microphone devices")
    devices = Recorder.devices()
    for d in devices[:8]:
        print(f"  [{d['index']}] {d['name']}  channels={d['channels']} default={d['default']}")
    print(f"  total input devices: {len(devices)}")
    return 0 if hit >= 1 else 1


if __name__ == "__main__":
    raise SystemExit(main())
