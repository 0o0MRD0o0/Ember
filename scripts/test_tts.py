"""Neural TTS verification.

1. Renders text with the Microsoft Neural engine (edge-tts) at a chosen rate/pitch.
2. Decodes the MP3 with miniaudio, resamples to 16 kHz, transcribes with Whisper and
   checks the words came through — proving the audio is real speech.
3. Plays a short line through the real playback path (sounddevice) at low volume.
4. Forces a neural failure and confirms it falls back to Windows SAPI without crashing.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.stt.whisper_engine import WhisperEngine  # noqa: E402
from app.tts.engine import EDGE_DEFAULT_VOICE, SpeakJob, TTSEngine  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "logs" / "tts_neural_test.mp3"
TEXT = "Neural voices sound human and clear. Ember can now speak with a natural voice."


def main() -> int:
    print("== render with Microsoft Neural voice:", EDGE_DEFAULT_VOICE)
    tts = TTSEngine(
        enabled=True, rate=190, volume=0.05, engine="edge", edge_voice=EDGE_DEFAULT_VOICE, pitch=0
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    tts._edge_save(TEXT, EDGE_DEFAULT_VOICE, OUT, rate_pct=6, volume_pct=0, pitch_hz=0)
    elapsed = time.monotonic() - t0
    size = OUT.stat().st_size
    print(f"rendered {size/1024:.1f} KB in {elapsed:.2f}s")
    assert size > 10_000, "neural audio is implausibly small"

    import miniaudio

    decoded = miniaudio.decode_file(str(OUT), output_format=miniaudio.SampleFormat.SIGNED16)
    raw = np.frombuffer(decoded.samples, dtype=np.int16).astype(np.float32) / 32768.0
    if decoded.nchannels > 1:
        raw = raw.reshape(-1, decoded.nchannels).mean(axis=1)
    duration = len(raw) / decoded.sample_rate
    print(f"decoded: {decoded.sample_rate} Hz, {decoded.nchannels} ch, {duration:.1f}s")
    assert duration > 1.5, "audio duration too short"

    # resample 44.1k -> 16k for Whisper
    n = int(len(raw) * 16000 / decoded.sample_rate)
    x_old = np.linspace(0, 1, len(raw), endpoint=False)
    x_new = np.linspace(0, 1, n, endpoint=False)
    audio16 = np.interp(x_new, x_old, raw).astype(np.float32)

    print("\n== Whisper round-trip on the neural audio")
    whisper = WhisperEngine(model_size="base.en", device="cpu", compute_type="int8")
    whisper.load(status_cb=lambda s: print("  ", s))
    t1 = time.monotonic()
    transcript = whisper.transcribe(audio16, "en")
    print(f"transcribed in {time.monotonic() - t1:.2f}s -> {transcript!r}")
    words = set(transcript.lower().replace(".", " ").split())
    hits = sum(1 for w in ("neural", "human", "natural", "voice") if w in words)
    print(f"keyword hits: {hits}/4")
    assert hits >= 2, "transcript did not match the synthesized sentence"

    print("\n== playback path via sounddevice (low volume)")
    engine = TTSEngine(
        enabled=True, rate=190, volume=0.05, engine="edge", edge_voice=EDGE_DEFAULT_VOICE
    )
    t2 = time.monotonic()
    engine._say_edge(SpeakJob("Playback check.", 190, 5, 0))
    print(f"played and returned in {time.monotonic() - t2:.2f}s")
    assert not engine.last_error

    print("\n== queue + stop path")
    engine.start()
    engine.speak("This sentence is queued and then interrupted.")
    time.sleep(0.4)
    engine.stop_speaking()
    time.sleep(0.4)
    engine.shutdown()
    print("queue/stop: no crash")

    print("\n== forced neural failure -> SAPI fallback")
    fallback = TTSEngine(enabled=True, rate=180, volume=0.0, engine="edge", edge_voice=EDGE_DEFAULT_VOICE)

    def boom(*_args, **_kwargs):
        raise RuntimeError("simulated offline")

    fallback._edge_save = boom  # type: ignore[method-assign]
    fallback.start()
    fallback.speak("Fallback works.")
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and not fallback.last_error:
        time.sleep(0.05)
    time.sleep(0.5)
    fallback.shutdown()
    assert fallback.last_error, "fallback path was not triggered"
    assert fallback._mode in ("sapi", "pyttsx3"), f"unexpected fallback mode {fallback._mode}"
    print(f"fallback triggered ({fallback.last_error}); mode = {fallback._mode}")

    print("\nTTS NEURAL OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
