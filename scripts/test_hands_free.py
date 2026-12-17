"""Hands-free microphone tests (headless, no audio hardware needed).

1. Recorder VAD: speech + 1 s silence closes one utterance; pre-roll kept,
   trailing silence trimmed; short bursts and muted input are discarded.
2. MainWindow state machine: one mic click arms listening, a finished utterance
   transcribes automatically into the composer, listening resumes, Ember's own
   thinking/speech mutes the VAD, and a second click stops everything.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
from PySide6.QtCore import QObject, QThread, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import app.ui.main_window as main_window_module  # noqa: E402
from app.stt.recorder import Recorder  # noqa: E402
from app.ui import theme  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402

BLOCK = 1024
SILENT = np.zeros(BLOCK, dtype=np.float32)
TONE = (0.2 * np.sin(2 * np.pi * 440 * np.arange(BLOCK) / 16000)).astype(np.float32)
TRANSCRIPT = "mic test phrase"


def test_recorder_vad() -> None:
    rec = Recorder()
    got: list[np.ndarray] = []
    rec._utterance_cb = got.append  # drive the detector directly, no sound device

    for _ in range(4):
        rec._feed_vad(SILENT)
    for _ in range(12):  # ~0.77 s of speech
        rec._feed_vad(TONE)
    assert not got, "utterance closed while speech was still active"
    for _ in range(8):  # 0.51 s of silence: below the 1 s hang
        rec._feed_vad(SILENT)
    assert not got, "utterance closed before the silence hang elapsed"
    for _ in range(8):  # now past 1 s of silence
        rec._feed_vad(SILENT)
    assert len(got) == 1, f"expected 1 utterance, got {len(got)}"
    audio = got[0]
    assert 16000 <= audio.size <= 21000, f"unexpected utterance length {audio.size}"
    assert float(np.max(np.abs(audio))) >= 0.15, "speech was lost from the utterance"

    # A single 64 ms click is below the minimum voiced duration and is discarded.
    got.clear()
    rec._feed_vad(TONE)
    for _ in range(20):
        rec._feed_vad(SILENT)
    assert not got, "short click was transcribed as speech"

    # Two utterances in a row both close independently.
    for _ in range(4):
        rec._feed_vad(SILENT)
    for _ in range(10):
        rec._feed_vad(TONE)
    for _ in range(16):
        rec._feed_vad(SILENT)
    for _ in range(10):
        rec._feed_vad(TONE)
    for _ in range(16):
        rec._feed_vad(SILENT)
    assert len(got) == 2, f"expected 2 utterances, got {len(got)}"

    # Muted input is ignored, and unmuting starts clean.
    got.clear()
    rec.set_muted(True)
    for _ in range(10):
        rec._feed_vad(TONE)
    for _ in range(20):
        rec._feed_vad(SILENT)
    assert not got, "muted input produced an utterance"
    rec.set_muted(False)
    for _ in range(4):
        rec._feed_vad(SILENT)
    for _ in range(10):
        rec._feed_vad(TONE)
    for _ in range(16):
        rec._feed_vad(SILENT)
    assert len(got) == 1, "input after unmute was not detected"
    print("recorder VAD: ok")


class FakeRecorder:
    def __init__(self) -> None:
        self.recording = False
        self.muted = False
        self.peak_signal = 0.2
        self.samples_captured = 16000
        self.on_utterance = None
        self.started = 0
        self.cancelled = 0

    def start(self, device=None, level_cb=None, on_utterance=None) -> None:
        self.recording = True
        self.muted = False
        self.started += 1
        self.on_utterance = on_utterance

    def stop(self) -> np.ndarray:
        self.recording = False
        return np.zeros(0, dtype=np.float32)

    def cancel(self) -> None:
        self.recording = False
        self.muted = False
        self.on_utterance = None
        self.cancelled += 1

    def set_muted(self, muted: bool) -> None:
        self.muted = muted


class FakeSttWorker(QThread):
    status = Signal(str)
    text_ready = Signal(str)
    failed = Signal(str)

    def __init__(self, engine, audio, language: str = "en", parent=None) -> None:
        super().__init__(parent)
        self.engine = engine
        self.audio = audio
        self.language = language

    def run(self) -> None:
        self.status.emit("Transcribing…")
        self.text_ready.emit(TRANSCRIPT)


class FakeChatWorker(QObject):
    token = Signal(str)
    event = Signal(dict)
    done = Signal(str)
    failed = Signal(str)

    instances: list["FakeChatWorker"] = []

    def __init__(
        self,
        engine,
        model_id,
        messages,
        system_prompt,
        tools_enabled,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.model_id = model_id
        self.messages = messages
        self.system_prompt = system_prompt
        self.tools_enabled = tools_enabled
        self.running = True
        self.stopped = False
        FakeChatWorker.instances.append(self)

    def start(self) -> None:
        self.running = True

    def isRunning(self) -> bool:  # noqa: N802
        return self.running

    def stop(self) -> None:
        self.stopped = True
        self.running = False

    def wait(self, _ms: int = 0) -> bool:
        self.running = False
        return True


def pump_until(app: QApplication, predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_window_state_machine() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(theme.STYLESHEET)
    window = MainWindow()
    window.show()
    app.processEvents()

    fake = FakeRecorder()
    window.recorder = fake
    orig_worker = main_window_module.SttWorker
    orig_chat_worker = main_window_module.ChatWorker
    orig_describe = window.engine.describe
    orig_tts_enabled = window.tts.enabled
    main_window_module.SttWorker = FakeSttWorker
    main_window_module.ChatWorker = FakeChatWorker
    FakeChatWorker.instances.clear()
    window.engine.describe = lambda model_id: {
        "downloaded": True,
        "label": "mock",
        "backend": "mock",
        "size_gb": 0.0,
        "vision": True,
    }
    window.tts.enabled = False  # no real audio in the headless test
    try:
        assert not window.btn_mic.isChecked()
        assert window.btn_mic.toolTip() == main_window_module.MIC_IDLE_TIP

        # One click arms continuous hands-free listening.
        window.btn_mic.setChecked(True)
        assert window._handsfree and window.btn_mic.isChecked()
        assert fake.recording and fake.started == 1
        assert fake.on_utterance is not None, "recorder was not started with VAD callback"
        assert window.btn_mic.toolTip() == main_window_module.MIC_ON_TIP
        assert window._listen_timer.isActive()
        assert window.mic_status.text() == "listening — speak now"
        assert "speak" in window.status_label.text().lower()

        # VAD closes on silence -> transcript is auto-sent to chat for a reply.
        # Emit from a worker thread like the PortAudio callback does in production.
        audio = np.full(16000, 0.05, dtype=np.float32)
        emitter = threading.Thread(target=fake.on_utterance, args=(audio,))
        emitter.start()
        emitter.join(2.0)
        assert pump_until(app, lambda: bool(FakeChatWorker.instances)), (
            "transcript was not sent to chat automatically"
        )
        chat = FakeChatWorker.instances[0]
        assert window.chat_worker is chat
        assert window.history[-1] == {"role": "user", "content": TRANSCRIPT}
        assert chat.messages[-1]["content"] == TRANSCRIPT
        assert window.composer.toPlainText() == "", "composer should clear after auto-send"
        assert fake.muted, "mic must pause while Ember answers"
        assert "thinking" in window.mic_status.text()
        assert window.btn_mic.isChecked(), "mic should stay armed for the next sentence"

        # Reply finishes -> listening resumes automatically for the next sentence.
        chat.done.emit("mock reply")
        app.processEvents()
        assert window.chat_worker is None
        assert window.history[-1]["role"] == "assistant"
        assert window.history[-1]["content"] == "mock reply"
        assert not fake.muted, "listening did not resume after the reply"
        assert window.mic_status.text() == "listening — speak now"
        assert window.btn_mic.isChecked()
        assert "speak" in window.status_label.text().lower()

        # Ember speaking pauses the VAD; finishing resumes it.
        with window.tts._pending_lock:
            window.tts._pending = 1
        window._apply_listen_gate()
        assert fake.muted and "speaking" in window.mic_status.text()
        with window.tts._pending_lock:
            window.tts._pending = 0
        window._apply_listen_gate()
        assert not fake.muted and window.mic_status.text() == "listening — speak now"

        # Ember thinking (chat worker active) also pauses; failure/done resumes.
        window.chat_worker = object()  # only identity is checked by the gate
        window._apply_listen_gate()
        assert fake.muted and "thinking" in window.mic_status.text()
        window.chat_worker = None
        window._apply_listen_gate()
        assert not fake.muted and window.mic_status.text() == "listening — speak now"

        # Dead-endpoint warning survives the 120 ms gate tick.
        fake.peak_signal = 0.0
        fake.samples_captured = 0
        window._check_mic_alive()
        assert window.mic_status.text() == "no audio from device"
        window._apply_listen_gate()
        assert window.mic_status.text() == "no audio from device"
        fake.peak_signal = 0.2
        fake.samples_captured = 16000

        # Second click stops listening for good.
        window.btn_mic.setChecked(False)
        assert not window._handsfree
        assert not fake.recording
        assert not window._listen_timer.isActive()
        assert window.btn_mic.toolTip() == main_window_module.MIC_IDLE_TIP
        assert window.mic_status.text() == "mic idle"
        assert "Microphone off" in window.status_label.text()

        # Ctrl+M toggles the same state.
        window._toggle_mic()
        assert window._handsfree and window.btn_mic.isChecked() and fake.started == 2
        window._toggle_mic()
        assert not window._handsfree and not window.btn_mic.isChecked()
    finally:
        main_window_module.SttWorker = orig_worker
        main_window_module.ChatWorker = orig_chat_worker
        window.engine.describe = orig_describe
        window.tts.enabled = orig_tts_enabled
        window.recorder = Recorder()
        window.close()
        app.processEvents()
    print("window hands-free state machine: ok")


def main() -> int:
    temp_dir = Path(tempfile.mkdtemp(prefix="ember_hands_free_"))
    original_history_path = main_window_module.HISTORY_PATH
    main_window_module.HISTORY_PATH = temp_dir / "history.json"
    try:
        test_recorder_vad()
        test_window_state_machine()
    finally:
        main_window_module.HISTORY_PATH = original_history_path
        shutil.rmtree(temp_dir, ignore_errors=True)
    print("HANDS FREE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
