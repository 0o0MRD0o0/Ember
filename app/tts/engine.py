"""Local / neural text-to-speech.

Two engines share one worker thread and one queue:

- ``edge`` — Microsoft Neural voices through the edge-tts service. This is the
  natural, human-sounding path. It needs an internet connection for the audio
  and falls back to SAPI automatically if the request fails.
- ``sapi`` — Windows SAPI5 (the offline, robotic classic). Always available.

Everything else in Ember stays local; only the neural voice request leaves the
machine, and only while it is speaking.
"""
from __future__ import annotations

import asyncio
import os
import queue
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from ..logging_setup import get_logger

log = get_logger("tts")

SVSFAsync = 1
SVSFPurgeBeforeSpeak = 2
SVSFlagsAsyncPurge = SVSFAsync | SVSFPurgeBeforeSpeak

EDGE_DEFAULT_VOICE = "en-US-AriaNeural"

# Curated English neural voices. (id, label shown in Settings)
EDGE_VOICES: tuple[tuple[str, str], ...] = (
    ("en-US-AriaNeural", "Aria — US female, warm"),
    ("en-US-JennyNeural", "Jenny — US female, friendly"),
    ("en-US-AvaNeural", "Ava — US female, bright"),
    ("en-US-EmmaNeural", "Emma — US female, soft"),
    ("en-US-GuyNeural", "Guy — US male, deep"),
    ("en-US-AndrewNeural", "Andrew — US male, natural"),
    ("en-US-ChristopherNeural", "Christopher — US male, calm"),
    ("en-US-EricNeural", "Eric — US male, clear"),
    ("en-US-BrianNeural", "Brian — US male, casual"),
    ("en-GB-SoniaNeural", "Sonia — UK female"),
    ("en-GB-LibbyNeural", "Libby — UK female, young"),
    ("en-GB-RyanNeural", "Ryan — UK male"),
    ("en-AU-NatashaNeural", "Natasha — Australian female"),
    ("en-AU-WilliamNeural", "William — Australian male"),
    ("en-CA-ClaraNeural", "Clara — Canadian female"),
    ("en-CA-LiamNeural", "Liam — Canadian male"),
    ("en-IE-EmilyNeural", "Emily — Irish female"),
    ("en-IN-NeerjaNeural", "Neerja — Indian female"),
)


@dataclass
class SpeakJob:
    text: str
    rate: int
    volume: int
    pitch: int = 0


class TTSEngine:
    def __init__(
        self,
        enabled: bool = True,
        rate: int = 180,
        volume: float = 1.0,
        voice: str = "",
        engine: str = "edge",
        edge_voice: str = EDGE_DEFAULT_VOICE,
        pitch: int = 0,
    ) -> None:
        self.enabled = enabled
        self.rate = rate              # words per minute, roughly 80..320
        self.volume = volume          # 0.0 .. 1.0
        self.voice_hint = voice       # SAPI voice description
        self.engine = engine          # "edge" (natural, online) or "sapi" (offline)
        self.edge_voice = edge_voice or EDGE_DEFAULT_VOICE
        self.pitch = pitch            # Hz offset for neural voices, -50..50
        self._queue: queue.Queue[SpeakJob | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stop_current = threading.Event()
        self._shutdown = threading.Event()
        self._pending = 0                       # queued + currently speaking jobs
        self._pending_lock = threading.Lock()
        self._voice = None
        self._default_voice = None
        self._applied_voice: str | None = None
        self._mode = "none"
        self.last_error = ""

    # ------------------------------------------------------------ control
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._shutdown.clear()
        self._thread = threading.Thread(target=self._worker, name="tts", daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self._shutdown.set()
        self.stop_speaking()
        self._queue.put(None)

    @property
    def busy(self) -> bool:
        """True while an utterance is queued, synthesising or playing."""
        with self._pending_lock:
            return self._pending > 0

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        if not enabled:
            self.stop_speaking()

    def stop_speaking(self) -> None:
        self._stop_current.set()
        dropped = 0
        while True:
            try:
                job = self._queue.get_nowait()
            except queue.Empty:
                break
            if job is not None:
                dropped += 1
        if dropped:
            with self._pending_lock:
                self._pending = max(0, self._pending - dropped)
        try:
            import sounddevice as sd

            sd.stop()
        except Exception:  # noqa: BLE001 - stopping must never raise
            pass

    def speak(self, text: str) -> None:
        clean = _clean_for_speech(text)
        if not self.enabled or not clean:
            return
        self.start()
        self.stop_speaking()
        self._stop_current.clear()
        with self._pending_lock:
            self._pending += 1
        self._queue.put(
            SpeakJob(
                clean,
                int(self.rate),
                int(max(0, min(100, self.volume * 100))),
                int(max(-50, min(50, self.pitch))),
            )
        )

    def available_voices(self) -> list[str]:
        """Windows SAPI voices (offline engine)."""
        try:
            import win32com.client

            voice = win32com.client.Dispatch("SAPI.SpVoice")
            return [v.GetDescription() for v in voice.GetVoices()]
        except Exception:  # noqa: BLE001
            return []

    # ------------------------------------------------------------- worker
    def _worker(self) -> None:
        try:
            self._init_sapi()
        except Exception as exc:  # noqa: BLE001
            log.warning("SAPI init failed (%s); trying pyttsx3", exc)
            try:
                self._init_pyttsx3()
            except Exception as exc2:  # noqa: BLE001
                log.error("no TTS backend available: %s", exc2)
                self._mode = "none"

        while not self._shutdown.is_set():
            try:
                job = self._queue.get(timeout=0.4)
            except queue.Empty:
                continue
            if job is None:
                break
            try:
                self._say(job)
            except Exception as exc:  # noqa: BLE001
                log.warning("speak failed: %s", exc)
            finally:
                with self._pending_lock:
                    self._pending = max(0, self._pending - 1)

    def _init_sapi(self) -> None:
        import win32com.client

        self._voice = win32com.client.Dispatch("SAPI.SpVoice")
        self._default_voice = self._voice.Voice  # SAPI's own default token
        self._applied_voice = ""
        if self.voice_hint:
            for v in self._voice.GetVoices():
                if self.voice_hint.lower() in v.GetDescription().lower():
                    self._voice.Voice = v
                    self._applied_voice = self.voice_hint
                    break
        self._mode = "sapi"
        log.info("TTS ready via SAPI")

    def _apply_sapi_voice(self) -> None:
        """Pick up voice changes made in Settings without restarting the worker."""
        if self._applied_voice == self.voice_hint:
            return
        if not self.voice_hint:
            self._voice.Voice = self._default_voice
            self._applied_voice = ""
            return
        for v in self._voice.GetVoices():
            if self.voice_hint.lower() in v.GetDescription().lower():
                self._voice.Voice = v
                break
        self._applied_voice = self.voice_hint

    def _init_pyttsx3(self) -> None:
        import pyttsx3

        self._voice = pyttsx3.init()
        self._mode = "pyttsx3"
        log.info("TTS ready via pyttsx3")

    def _say(self, job: SpeakJob) -> None:
        if str(self.engine).lower() == "edge":
            try:
                self._say_edge(job)
                return
            except Exception as exc:  # noqa: BLE001 - offline fallback must work
                self.last_error = str(exc)
                log.warning("neural TTS failed (%s); falling back to SAPI", exc)
        self._say_sapi(job)

    # --------------------------------------------------------------- sapi
    def _say_sapi(self, job: SpeakJob) -> None:
        if self._mode == "sapi":
            self._apply_sapi_voice()
            self._voice.Rate = max(-10, min(10, int((job.rate - 180) / 20)))
            self._voice.Volume = job.volume
            self._voice.Speak(job.text, SVSFAsync)
            # poll so a new reply can cut this one off
            while not self._shutdown.is_set():
                if self._stop_current.is_set():
                    self._voice.Speak("", SVSFlagsAsyncPurge)
                    break
                try:
                    state = self._voice.Status.RunningState  # 2 = running, 1 = done
                except Exception:  # noqa: BLE001
                    break
                if state == 1:
                    break
                time.sleep(0.05)
        elif self._mode == "pyttsx3":
            self._voice.setProperty("rate", job.rate)
            self._voice.setProperty("volume", max(0.0, min(1.0, job.volume / 100)))
            self._voice.say(job.text)
            self._voice.runAndWait()

    # --------------------------------------------------------------- edge
    def _say_edge(self, job: SpeakJob) -> None:
        import miniaudio
        import numpy as np
        import sounddevice as sd

        fd, temp_name = tempfile.mkstemp(prefix="ember_tts_", suffix=".mp3")
        os.close(fd)
        path = Path(temp_name)
        try:
            rate_pct = max(-50, min(100, int(round((job.rate - 180) / 180 * 100))))
            volume_pct = max(-100, min(0, int(round((job.volume / 100.0 - 1.0) * 100))))
            pitch_hz = max(-50, min(50, int(job.pitch)))
            self._edge_save(job.text, self.edge_voice, path, rate_pct, volume_pct, pitch_hz)
            if self._stop_current.is_set() or self._shutdown.is_set():
                return

            decoded = miniaudio.decode_file(
                str(path), output_format=miniaudio.SampleFormat.SIGNED16
            )
            samples = np.frombuffer(decoded.samples, dtype=np.int16)
            if decoded.nchannels > 1:
                samples = samples.reshape(-1, decoded.nchannels)

            sd.play(samples, decoded.sample_rate, blocking=False)
            stream = sd.get_stream()
            while stream is not None and stream.active:
                if self._stop_current.is_set() or self._shutdown.is_set():
                    sd.stop()
                    break
                time.sleep(0.05)
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def _edge_save(
        self,
        text: str,
        voice: str,
        path: Path,
        rate_pct: int,
        volume_pct: int,
        pitch_hz: int,
    ) -> None:
        import edge_tts

        async def render() -> None:
            communicate = edge_tts.Communicate(
                text,
                voice or EDGE_DEFAULT_VOICE,
                rate=f"{rate_pct:+d}%",
                volume=f"{volume_pct:+d}%",
                pitch=f"{pitch_hz:+d}Hz",
            )
            await communicate.save(str(path))

        asyncio.run(render())


def _clean_for_speech(text: str) -> str:
    import re

    if not text:
        return ""
    out = text
    out = re.sub(r"```.*?```", " code block. ", out, flags=re.S)
    out = re.sub(r"[*_`#>]+", "", out)
    out = re.sub(r"\[(.*?)\]\((.*?)\)", r"\1", out)
    out = re.sub(r"\s+", " ", out)
    return out.strip()[:3000]
