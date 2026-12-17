"""Microphone capture at 16 kHz mono, with a live level and hands-free VAD."""
from __future__ import annotations

import threading
from collections import deque
from typing import Callable

import numpy as np
import sounddevice as sd

from ..logging_setup import get_logger

log = get_logger("recorder")

SAMPLE_RATE = 16000
# Peak below 4 int16 LSBs (~0.00012 full scale) is dither / digital silence, not a live mic.
SILENCE_PEAK_THRESHOLD = 4.0 / 32768.0

# Hands-free endpointing. Speech RMS is normally 0.02-0.15 with a headset mic;
# 0.008 (-42 dBFS) clears room tone and keyboard clicks without clipping quiet speech.
VOICE_RMS_THRESHOLD = 0.008
# Silence after the last voiced block that closes an utterance (auto-stop).
VOICE_HANG_SECONDS = 1.0
# Audio kept before speech onset so the first syllable is not clipped.
VOICE_PREROLL_SECONDS = 0.25
# Shorter bursts (taps, pops, keyboard clicks) are discarded instead of transcribed.
VOICE_MIN_VOICED_SECONDS = 0.16
# Hard cap so a noisy room cannot hold one utterance open forever.
VOICE_MAX_UTTERANCE_SECONDS = 20.0
# Trailing silence kept after the last voiced block for Whisper context.
VOICE_TAIL_PAD_SECONDS = 0.15


class RecorderError(RuntimeError):
    pass


class Recorder:
    def __init__(self, samplerate: int = SAMPLE_RATE) -> None:
        self.samplerate = samplerate
        self._stream: sd.InputStream | None = None
        self._frames: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._recording = False
        self._level_cb: Callable[[float], None] | None = None
        self._utterance_cb: Callable[[np.ndarray], None] | None = None
        self._muted = False
        self.samples_captured = 0
        self.peak_signal = 0.0
        # VAD state, touched by the audio callback under _lock.
        self._vad_active = False
        self._vad_frames: list[np.ndarray] = []
        self._vad_preroll: deque[np.ndarray] = deque()
        self._vad_preroll_samples = 0
        self._vad_total_samples = 0
        self._vad_voiced_samples = 0
        self._vad_silence_samples = 0

    @property
    def recording(self) -> bool:
        return self._recording

    @property
    def muted(self) -> bool:
        return self._muted

    @staticmethod
    def devices() -> list[dict]:
        """Input devices PortAudio can open, one row per physical microphone.

        Windows exposes the same mic through MME, DirectSound, WASAPI and WDM-KS.
        Keep the first-listed (default host API) index so the 16 kHz voice format
        opens, drop the pseudo mapper entries and WDM-KS duplicates, and show the
        fullest device name of the group.
        """
        out: list[dict] = []
        groups: dict[str, int] = {}
        pseudo = {"microsoft sound mapper - input", "primary sound capture driver"}
        try:
            default_in = sd.default.device[0]
            try:
                hostapis = sd.query_hostapis()
            except Exception:  # noqa: BLE001
                hostapis = ()
            for idx, dev in enumerate(sd.query_devices()):
                if dev.get("max_input_channels", 0) <= 0:
                    continue
                name = (dev.get("name") or "").strip()
                low = name.lower()
                if not low or low in pseudo:
                    continue
                host_id = dev.get("hostapi", -1)
                host = hostapis[host_id]["name"] if 0 <= host_id < len(hostapis) else ""
                if host == "Windows WDM-KS":
                    continue
                key = "".join(ch for ch in low if ch.isalnum())
                if key in groups:
                    kept = out[groups[key]]
                    if len(name) > len(kept["name"]):
                        kept["name"] = name
                    if idx == default_in:
                        kept["default"] = True
                    continue
                groups[key] = len(out)
                out.append(
                    {
                        "index": idx,
                        "name": name,
                        "channels": dev["max_input_channels"],
                        "default": idx == default_in,
                        "hostapi": host,
                    }
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("device query failed: %s", exc)
        return out

    def set_muted(self, muted: bool) -> None:
        """Temporarily ignore input (used while Ember thinks or speaks).

        Any in-progress utterance is dropped and the VAD starts fresh on unmute,
        so Ember never transcribes its own voice or half-heard TTS.
        """
        with self._lock:
            if self._muted == muted:
                return
            self._muted = muted
            self._reset_vad_locked()

    def _reset_vad_locked(self) -> None:
        self._vad_active = False
        self._vad_frames = []
        self._vad_preroll.clear()
        self._vad_preroll_samples = 0
        self._vad_total_samples = 0
        self._vad_voiced_samples = 0
        self._vad_silence_samples = 0

    def start(
        self,
        device: int | None = None,
        level_cb: Callable[[float], None] | None = None,
        on_utterance: Callable[[np.ndarray], None] | None = None,
    ) -> None:
        """Open the mic.

        With ``on_utterance`` the recorder runs hands-free: it watches for speech,
        closes the utterance after ``VOICE_HANG_SECONDS`` of silence, and invokes
        ``on_utterance(audio)`` on the audio thread. Without it, the old manual
        behaviour is kept and ``stop()`` returns everything captured.
        """
        if self._recording:
            return
        with self._lock:
            self._frames = []
            self.samples_captured = 0
            self.peak_signal = 0.0
            self._muted = False
            self._reset_vad_locked()
        self._level_cb = level_cb
        self._utterance_cb = on_utterance
        self._recording = True
        manual = on_utterance is None

        def callback(indata, frames, time_info, status):  # noqa: ANN001
            if status:
                log.debug("input status: %s", status)
            block = indata.copy()
            flat = block.reshape(-1)
            peak = float(np.max(np.abs(flat))) if flat.size else 0.0
            with self._lock:
                self.samples_captured += int(flat.shape[0])
                if peak > self.peak_signal:
                    self.peak_signal = peak
                if manual:
                    self._frames.append(block)
            if self._level_cb:
                rms = float(np.sqrt(np.mean(np.square(flat))) + 1e-9)
                self._level_cb(min(1.0, rms * 12.0))
            if not manual:
                self._feed_vad(flat)

        try:
            self._stream = sd.InputStream(
                samplerate=self.samplerate,
                channels=1,
                dtype="float32",
                device=None if device in (None, -1) else int(device),
                blocksize=1024,
                callback=callback,
            )
            self._stream.start()
        except Exception as exc:  # noqa: BLE001
            self._recording = False
            self._utterance_cb = None
            raise RecorderError(
                f"Could not open the microphone ({exc}). Check Windows privacy settings "
                f"for microphone access."
            ) from exc

    def _feed_vad(self, flat: np.ndarray) -> None:
        """Block-level endpointing: speech onset -> 1 s trailing silence -> utterance."""
        n = int(flat.shape[0])
        if n == 0:
            return
        rms = float(np.sqrt(np.mean(np.square(flat))) + 1e-9)
        voiced = rms >= VOICE_RMS_THRESHOLD
        max_preroll = int(self.samplerate * VOICE_PREROLL_SECONDS)
        hang = int(self.samplerate * VOICE_HANG_SECONDS)
        max_total = int(self.samplerate * VOICE_MAX_UTTERANCE_SECONDS)
        min_voiced = int(self.samplerate * VOICE_MIN_VOICED_SECONDS)
        tail_pad = int(self.samplerate * VOICE_TAIL_PAD_SECONDS)

        finished_frames: list[np.ndarray] | None = None
        drop_samples = 0

        with self._lock:
            if self._muted:
                if self._vad_active or self._vad_preroll:
                    self._reset_vad_locked()
                return

            if not self._vad_active:
                if not voiced:
                    self._vad_preroll.append(flat)
                    self._vad_preroll_samples += n
                    while self._vad_preroll_samples > max_preroll and self._vad_preroll:
                        old = self._vad_preroll.popleft()
                        self._vad_preroll_samples -= int(old.shape[0])
                    return
                self._vad_active = True
                self._vad_frames = list(self._vad_preroll)
                self._vad_total_samples = self._vad_preroll_samples
                self._vad_preroll.clear()
                self._vad_preroll_samples = 0
                self._vad_voiced_samples = 0
                self._vad_silence_samples = 0

            self._vad_frames.append(flat)
            self._vad_total_samples += n
            if voiced:
                self._vad_voiced_samples += n
                self._vad_silence_samples = 0
            else:
                self._vad_silence_samples += n

            if self._vad_silence_samples >= hang or self._vad_total_samples >= max_total:
                if self._vad_voiced_samples >= min_voiced:
                    finished_frames = self._vad_frames
                    drop_samples = max(0, self._vad_silence_samples - tail_pad)
                self._reset_vad_locked()

        if finished_frames is None or self._utterance_cb is None:
            return
        audio = np.concatenate(finished_frames).astype(np.float32)
        if drop_samples > 0:
            audio = audio[: max(1, audio.size - drop_samples)]
        try:
            self._utterance_cb(audio)
        except Exception:  # noqa: BLE001
            log.exception("utterance callback failed")

    def stop(self) -> np.ndarray:
        self._recording = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:  # noqa: BLE001
                pass
            self._stream = None

        with self._lock:
            frames = self._frames
            self._frames = []
            self._muted = False
            self._reset_vad_locked()

        if not frames:
            return np.zeros(0, dtype=np.float32)
        audio = np.concatenate([f.reshape(-1) for f in frames]).astype(np.float32)
        return trim_silence(audio, self.samplerate)

    def cancel(self) -> None:
        self._recording = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:  # noqa: BLE001
                pass
            self._stream = None
        with self._lock:
            self._frames = []
            self._muted = False
            self._reset_vad_locked()


def trim_silence(audio: np.ndarray, samplerate: int, threshold: float = 0.012) -> np.ndarray:
    if audio.size == 0:
        return audio
    window = max(1, int(samplerate * 0.02))
    energy = np.abs(audio)
    # crude envelope: first/last sample above threshold, padded by 150 ms
    above = np.where(energy > threshold)[0]
    if above.size == 0:
        return audio
    pad = int(samplerate * 0.15)
    start = max(0, int(above[0]) - pad)
    end = min(audio.size, int(above[-1]) + pad)
    if end - start < samplerate * 0.2:
        return audio
    return audio[start:end]
