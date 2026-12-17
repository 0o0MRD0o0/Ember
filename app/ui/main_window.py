"""Main window: sidebar toggles, chat, activity log, composer, status."""
from __future__ import annotations

import base64
import json
import os
import platform
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QPainter, QPixmap, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..config import CONFIG
from ..llm.engine import Engine
from ..llm.prompts import build_system_prompt
from ..logging_setup import get_logger
from ..paths import HISTORY_PATH, human_size
from ..stt import buzz_bridge
from ..stt.recorder import SILENCE_PEAK_THRESHOLD, Recorder, RecorderError
from ..stt.whisper_engine import WhisperEngine
from ..tools.files import DeleteRequest
from ..tts.engine import TTSEngine
from . import theme
from .dialogs import DeleteConfirmDialog, ModelManagerDialog, UninstallConfirmDialog
from .settings_dialog import SettingsDialog
from .widgets import ChatBubble, Composer, ImageChip, LevelMeter, Switch, md_to_html
from .workers import ChatWorker, ConfirmBridge, GpuPoller, SttWorker, UninstallBridge

log = get_logger("ui")

APP_TITLE = "Ember — Local Desktop Assistant"
MIC_IDLE_TIP = "Hands-free mic — click once, speak, and Ember sends it for a reply (Ctrl+M)"
MIC_ON_TIP = "Listening hands-free — speak and it sends automatically; click to stop (Ctrl+M)"
LISTEN_STATUS = "Listening — speak, then pause; Ember sends it automatically. Click the mic to stop."


class LevelBridge(QObject):
    level = Signal(float)


class UtteranceBridge(QObject):
    """Carries a finished speech segment from the audio thread to the UI thread."""

    utterance = Signal(object)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(_make_icon())
        self.resize(
            int(CONFIG.get("window", {}).get("w", 1180)),
            int(CONFIG.get("window", {}).get("h", 780)),
        )
        self.setMinimumSize(940, 620)

        self.engine = Engine()
        self.confirm_bridge = ConfirmBridge(self)
        self.engine.confirm_delete = self.confirm_bridge.confirm
        self.confirm_bridge.requested.connect(self._on_confirm_requested)
        self.uninstall_bridge = UninstallBridge(self)
        self.engine.confirm_uninstall = self.uninstall_bridge.confirm
        self.uninstall_bridge.requested.connect(self._on_uninstall_requested)

        self.tts = TTSEngine(
            enabled=bool(CONFIG.get("tts_enabled")),
            rate=int(CONFIG.get("tts_rate", 180)),
            volume=float(CONFIG.get("tts_volume", 1.0)),
            voice=str(CONFIG.get("tts_voice", "")),
            engine=str(CONFIG.get("tts_engine", "edge")),
            edge_voice=str(CONFIG.get("tts_edge_voice", "en-US-AriaNeural")),
            pitch=int(CONFIG.get("tts_pitch", 0)),
        )
        self.recorder = Recorder()
        self.whisper = WhisperEngine(
            model_size=str(CONFIG.get("stt_model", "base.en")),
            device=str(CONFIG.get("stt_device", "cpu")),
            compute_type=str(CONFIG.get("stt_compute_type", "int8")),
            language=str(CONFIG.get("stt_language", "en")),
        )

        self.history: list[dict] = []
        self.pending_image: str | None = None
        self.chat_worker: ChatWorker | None = None
        self.stt_worker: SttWorker | None = None
        self.model_manager: ModelManagerDialog | None = None
        self._stream_buffer = ""
        self._stream_bubble: ChatBubble | None = None
        self._stopped_by_user = False
        self._turn_tools_ok: list[str] = []
        self._handsfree = False
        self._transcribing = False
        self._listen_generation = 0
        self._mic_warning = ""
        self._recording_label = "Microphone"
        self._render_timer = QTimer(self)
        self._render_timer.setInterval(60)
        self._render_timer.timeout.connect(self._flush_stream)

        self._listen_timer = QTimer(self)
        self._listen_timer.setInterval(120)
        self._listen_timer.timeout.connect(self._apply_listen_gate)

        self._level_bridge = LevelBridge()
        self._level_bridge.level.connect(self._on_level)
        self._utterance_bridge = UtteranceBridge()
        self._utterance_bridge.utterance.connect(self._on_utterance)

        self._build_ui()
        self._restore_history()
        self._refresh_models()

        self.gpu = GpuPoller(parent=self)
        self.gpu.sample.connect(self._on_gpu)
        self.gpu.start()

        self.tts.start()
        self._log_activity("Ember started. Everything runs locally on this PC.", "info")
        self._log_activity(buzz_bridge.status_line(), "info")
        self._set_status("Ready")

    # ------------------------------------------------------------------ ui
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_sidebar())

        main = QWidget()
        main_lay = QVBoxLayout(main)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(0)
        main_lay.addWidget(self._build_topbar())
        main_lay.addWidget(self._build_chat(), 1)
        main_lay.addWidget(self._build_activity())
        main_lay.addWidget(self._build_composer())
        main_lay.addWidget(self._build_statusbar())
        outer.addWidget(main, 1)

        QShortcut(QKeySequence("Ctrl+M"), self, activated=self._toggle_mic)
        QShortcut(QKeySequence("Ctrl+,"), self, activated=self._open_settings)
        QShortcut(QKeySequence("Ctrl+L"), self, activated=self._clear_chat)

    def _build_sidebar(self) -> QWidget:
        side = QWidget()
        side.setObjectName("Sidebar")
        side.setFixedWidth(272)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(18, 20, 18, 16)
        lay.setSpacing(12)

        brand = QLabel("Ember")
        brand.setObjectName("Brand")
        sub = QLabel("local desktop assistant")
        sub.setObjectName("BrandSub")
        lay.addWidget(brand)
        lay.addWidget(sub)
        lay.addSpacing(6)

        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.chip_state = QLabel("idle")
        self.chip_state.setObjectName("Chip")
        self.chip_vram = QLabel("VRAM —")
        self.chip_vram.setObjectName("Chip")
        chips.addWidget(self.chip_state)
        chips.addWidget(self.chip_vram)
        chips.addStretch(1)
        lay.addLayout(chips)
        lay.addSpacing(8)

        lay.addWidget(_section("Voice"))
        self.sw_stt = Switch(bool(CONFIG.get("stt_enabled")))
        lay.addWidget(
            _toggle_row(
                "Voice input",
                "Microphone to text (Whisper)",
                self.sw_stt,
            )
        )

        self.sw_tts = Switch(bool(CONFIG.get("tts_enabled")))
        lay.addWidget(
            _toggle_row("Voice output", "Speak replies out loud", self.sw_tts)
        )

        mic_row = QHBoxLayout()
        mic_row.setSpacing(6)
        self.mic_combo = QComboBox()
        self.mic_combo.setToolTip("Microphone used for speech input")
        self._populate_mics()
        self.mic_combo.currentIndexChanged.connect(self._on_mic_combo_changed)
        mic_row.addWidget(self.mic_combo, 1)
        btn_mic_rescan = QPushButton("⟳")
        btn_mic_rescan.setToolTip("Rescan microphones (after plugging one in)")
        btn_mic_rescan.setFixedSize(34, 32)
        btn_mic_rescan.setCursor(Qt.PointingHandCursor)
        btn_mic_rescan.clicked.connect(self._rescan_mics)
        mic_row.addWidget(btn_mic_rescan)
        lay.addLayout(mic_row)

        level_row = QHBoxLayout()
        level_row.setSpacing(8)
        self.meter = LevelMeter()
        self.mic_status = QLabel("mic idle")
        self.mic_status.setStyleSheet(f"color:{theme.MUTED};font-size:8pt;")
        level_row.addWidget(self.meter)
        level_row.addWidget(self.mic_status, 1)
        lay.addLayout(level_row)

        lay.addSpacing(10)
        lay.addWidget(_section("Capabilities"))
        self.sw_actions = Switch(bool(CONFIG.get("actions_enabled")))
        lay.addWidget(
            _toggle_row(
                "System actions",
                "Apps, web, files, shell, downloads, deletes",
                self.sw_actions,
            )
        )

        lay.addSpacing(10)
        lay.addWidget(_section("Model"))
        self.model_combo = QComboBox()
        self.model_combo.setToolTip("Active local model")
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        lay.addWidget(self.model_combo)

        self.btn_models = QPushButton("Manage models…")
        self.btn_models.clicked.connect(self._open_models)
        lay.addWidget(self.btn_models)

        self.model_note = QLabel("")
        self.model_note.setWordWrap(True)
        self.model_note.setStyleSheet(f"color:{theme.MUTED};font-size:8pt;")
        lay.addWidget(self.model_note)

        lay.addStretch(1)
        divider = QFrame()
        divider.setObjectName("Divider")
        lay.addWidget(divider)
        lay.addSpacing(4)

        btn_settings = QPushButton("Settings")
        btn_settings.setObjectName("Ghost")
        btn_settings.clicked.connect(self._open_settings)
        lay.addWidget(btn_settings)

        btn_clear = QPushButton("New conversation")
        btn_clear.setObjectName("Ghost")
        btn_clear.clicked.connect(self._clear_chat)
        lay.addWidget(btn_clear)

        version = QLabel(f"v1.0  ·  {platform.machine()}")
        version.setStyleSheet(f"color:#5b6376;font-size:7.5pt;")
        lay.addWidget(version)

        self.sw_stt.toggled.connect(self._on_stt_toggled)
        self.sw_tts.toggled.connect(self._on_tts_toggled)
        self.sw_actions.toggled.connect(self._on_actions_toggled)
        return side

    def _build_topbar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("TopBar")
        bar.setFixedHeight(52)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(22, 0, 18, 0)
        lay.setSpacing(10)

        self.title_label = QLabel("New conversation")
        self.title_label.setStyleSheet("font-size:11pt;font-weight:600;")
        lay.addWidget(self.title_label)
        lay.addStretch(1)

        self.btn_activity = QPushButton("Activity")
        self.btn_activity.setObjectName("Ghost")
        self.btn_activity.setCheckable(True)
        self.btn_activity.toggled.connect(self._toggle_activity)
        lay.addWidget(self.btn_activity)

        self.btn_stop = QPushButton("Stop")
        self.btn_stop.setObjectName("Danger")
        self.btn_stop.setVisible(False)
        self.btn_stop.clicked.connect(self._stop_generation)
        lay.addWidget(self.btn_stop)

        self.top_status = QLabel("")
        self.top_status.setStyleSheet(f"color:{theme.MUTED};font-size:8.5pt;")
        lay.addWidget(self.top_status)
        return bar

    def _build_chat(self) -> QWidget:
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setObjectName("ChatScroll")
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setFrameShape(QFrame.NoFrame)
        self.chat_scroll.setStyleSheet(f"QScrollArea#ChatScroll {{ background: {theme.BG}; border: none; }}")
        self.chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QWidget()
        holder.setObjectName("ChatHolder")
        holder.setStyleSheet(f"QWidget#ChatHolder {{ background: {theme.BG}; }}")
        self.chat_layout = QVBoxLayout(holder)
        self.chat_layout.setContentsMargins(24, 20, 24, 12)
        self.chat_layout.setSpacing(10)
        self.chat_layout.addStretch(1)
        self.chat_scroll.setWidget(holder)
        return self.chat_scroll

    def _build_activity(self) -> QWidget:
        self.activity = QTextBrowser()
        self.activity.setObjectName("Activity")
        self.activity.setFixedHeight(128)
        self.activity.setVisible(False)
        self.activity.setOpenExternalLinks(False)
        return self.activity

    def _build_composer(self) -> QWidget:
        box = QWidget()
        box.setObjectName("Composer")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(22, 10, 22, 10)
        lay.setSpacing(8)

        self.image_chip = ImageChip()
        self.image_chip.removed.connect(self._clear_image)
        lay.addWidget(self.image_chip)

        row = QHBoxLayout()
        row.setSpacing(8)

        self.btn_attach = QPushButton("🖼")
        self.btn_attach.setToolTip("Attach an image (Ctrl+V also works)")
        self.btn_attach.setFixedSize(38, 38)
        self.btn_attach.setCursor(Qt.PointingHandCursor)
        self.btn_attach.clicked.connect(self._pick_image)
        row.addWidget(self.btn_attach)

        self.composer = Composer()
        self.composer.submitted.connect(self._on_send)
        self.composer.image_pasted.connect(self._attach_image)
        row.addWidget(self.composer, 1)

        self.btn_mic = QPushButton("🎙")
        self.btn_mic.setObjectName("Mic")
        self.btn_mic.setCheckable(True)
        self.btn_mic.setToolTip(MIC_IDLE_TIP)
        self.btn_mic.setCursor(Qt.PointingHandCursor)
        self.btn_mic.setEnabled(bool(CONFIG.get("stt_enabled")))
        self.btn_mic.toggled.connect(self._on_mic_toggled)
        row.addWidget(self.btn_mic)

        self.btn_send = QPushButton("Send")
        self.btn_send.setObjectName("Primary")
        self.btn_send.setFixedHeight(38)
        self.btn_send.setMinimumWidth(76)
        self.btn_send.setCursor(Qt.PointingHandCursor)
        self.btn_send.clicked.connect(self._on_send)
        row.addWidget(self.btn_send)
        lay.addLayout(row)
        return box

    def _build_statusbar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("StatusBar")
        bar.setFixedHeight(28)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(22, 0, 18, 0)
        self.status_label = QLabel("Ready")
        self.status_label.setStyleSheet(f"color:{theme.MUTED};font-size:8pt;")
        self.speed_label = QLabel("")
        self.speed_label.setStyleSheet(f"color:{theme.MUTED};font-size:8pt;")
        lay.addWidget(self.status_label)
        lay.addStretch(1)
        lay.addWidget(self.speed_label)
        return bar

    # ------------------------------------------------------------- helpers
    def _populate_mics(self) -> None:
        self.mic_combo.clear()
        self.mic_combo.addItem("Default microphone", -1)
        saved = int(CONFIG.get("mic_device", -1))
        for dev in Recorder.devices():
            label = dev["name"] + (" (default)" if dev["default"] else "")
            self.mic_combo.addItem(label, dev["index"])
            if dev["index"] == saved:
                self.mic_combo.setCurrentIndex(self.mic_combo.count() - 1)

    def _rescan_mics(self) -> None:
        if self.recorder.recording:
            return
        current = self.mic_combo.currentData()
        self._populate_mics()
        found = self.mic_combo.findData(current)
        if found >= 0:
            self.mic_combo.setCurrentIndex(found)
        self._set_status(f"{max(0, self.mic_combo.count() - 1)} microphone input(s) found")

    def _on_mic_combo_changed(self, _index: int) -> None:
        device = self.mic_combo.currentData()
        if device is None:
            return
        CONFIG.set("mic_device", int(device), save=False)
        if self._handsfree:
            self._restart_mic_stream()

    def _refresh_models(self) -> None:
        models = self.engine.available_models()
        active = self.engine.default_model_id()
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        for m in models:
            suffix = "" if m["downloaded"] else "  ·  not downloaded"
            self.model_combo.addItem(f"{m['label']}{suffix}", m["id"])
        if models:
            idx = next((i for i, m in enumerate(models) if m["id"] == active), 0)
            self.model_combo.setCurrentIndex(idx)
        self.model_combo.blockSignals(False)
        self._update_model_note()
        if models:
            self._on_model_changed(self.model_combo.currentIndex())

    def _update_model_note(self) -> None:
        model_id = self.model_combo.currentData()
        if not model_id:
            self.model_note.setText("")
            return
        info = self.engine.describe(model_id)
        if not info.get("downloaded"):
            self.model_note.setText(f"{info['label']} needs a download first.")
            return
        note = info.get("note") or ""
        self.model_note.setText(
            f"{info['size_gb']:.1f} GB · {info['backend']}"
            + (" · vision" if info.get("vision") else "")
            + (f"\n{note}" if note else "")
        )

    def _on_model_changed(self, _index: int) -> None:
        model_id = self.model_combo.currentData()
        if not model_id:
            return
        CONFIG.set("model_id", model_id, save=False)
        self._update_model_note()
        info = self.engine.describe(model_id)
        if not info.get("downloaded"):
            self._set_status("Model not downloaded — open Manage models")
        else:
            self._set_status("Ready — the model loads on your next message")
        if self.chat_worker and self.chat_worker.isRunning():
            self._set_status("Model change applies after this reply")

    # -------------------------------------------------------------- toggles
    def _on_stt_toggled(self, on: bool) -> None:
        CONFIG.set("stt_enabled", on, save=False)
        self.btn_mic.setEnabled(on)
        if not on and self.btn_mic.isChecked():
            self.btn_mic.setChecked(False)
        self.mic_status.setText("mic armed" if on else "mic off")
        self._set_status("Voice input on" if on else "Voice input off — typing only")

    def _on_tts_toggled(self, on: bool) -> None:
        CONFIG.set("tts_enabled", on, save=False)
        self.tts.set_enabled(on)
        self._set_status("Voice output on" if on else "Muted — text only")

    def _on_actions_toggled(self, on: bool) -> None:
        CONFIG.set("actions_enabled", on, save=False)
        self._log_activity(
            "System actions enabled." if on else "System actions disabled — tools are blocked.", "info"
        )
        self._set_status("System actions on" if on else "System actions off")

    def _on_mic_toggled(self, on: bool) -> None:
        if on:
            self._start_listening()
        else:
            self._stop_listening()

    def _toggle_mic(self) -> None:
        if not self.btn_mic.isEnabled():
            self._set_status("Voice input is off — flip the switch in the sidebar")
            return
        self.btn_mic.setChecked(not self.btn_mic.isChecked())

    def _open_mic_stream(self) -> None:
        self._recording_label = self.mic_combo.currentText() or "Microphone"
        self._mic_warning = ""
        self.recorder.start(
            device=self.mic_combo.currentData(),
            level_cb=self._level_bridge.level.emit,
            on_utterance=self._utterance_bridge.utterance.emit,
        )

    def _start_listening(self) -> None:
        """Mic click on: open the stream in hands-free VAD mode."""
        self._handsfree = True
        self._transcribing = self._transcribing or bool(
            self.stt_worker is not None and self.stt_worker.isRunning()
        )
        self._listen_generation += 1
        try:
            self.recorder.cancel()
            self._open_mic_stream()
        except RecorderError as exc:
            self._abort_listening(exc)
            return
        self.btn_mic.setText("🎙")
        self.btn_mic.setToolTip(MIC_ON_TIP)
        self.mic_status.setText("listening — speak now")
        self._set_status(LISTEN_STATUS)
        self._apply_listen_gate()
        self._listen_timer.start()
        gen = self._listen_generation
        QTimer.singleShot(2500, lambda: self._check_mic_alive(gen))

    def _restart_mic_stream(self) -> None:
        """Re-open the input after the device picker changed while armed."""
        if not self._handsfree:
            return
        self.recorder.cancel()
        self._listen_generation += 1
        try:
            self._open_mic_stream()
        except RecorderError as exc:
            self._abort_listening(exc)
            return
        self._apply_listen_gate()
        gen = self._listen_generation
        QTimer.singleShot(2500, lambda: self._check_mic_alive(gen))

    def _stop_listening(self) -> None:
        """Mic click off: close the stream and stop hands-free listening."""
        self._handsfree = False
        self._listen_generation += 1
        self._listen_timer.stop()
        self._mic_warning = ""
        self.btn_mic.setText("🎙")
        self.btn_mic.setToolTip(MIC_IDLE_TIP)
        self.recorder.cancel()
        self.meter.set_level(0.0)
        self.mic_status.setText("mic idle")
        self._set_status("Microphone off — type, or click the mic to listen again")

    def _abort_listening(self, exc: Exception) -> None:
        self._handsfree = False
        self._listen_generation += 1
        self._listen_timer.stop()
        self._mic_warning = ""
        self.btn_mic.blockSignals(True)
        self.btn_mic.setChecked(False)
        self.btn_mic.blockSignals(False)
        self.btn_mic.setText("🎙")
        self.btn_mic.setToolTip(MIC_IDLE_TIP)
        self.recorder.cancel()
        self.meter.set_level(0.0)
        self.mic_status.setText("mic idle")
        self._set_status(str(exc))
        self._log_activity(str(exc), "error")

    def _check_mic_alive(self, gen: int | None = None) -> None:
        """Windows opens dead USB endpoints without error; catch zero-frame and silent streams early."""
        if gen is not None and gen != self._listen_generation:
            return
        if not self.recorder.recording:
            return
        label = self._recording_label
        if self.recorder.samples_captured == 0:
            self._mic_warning = "no audio from device"
            self._set_status(
                f"{label} opened but sent no audio - replug the USB-C plug or pick "
                f"another input in the sidebar"
            )
            self._log_activity(
                f"{label} opened but delivered 0 samples in 2.5 s. The device endpoint "
                f"is not producing capture data.",
                "error",
            )
        elif self.recorder.peak_signal < SILENCE_PEAK_THRESHOLD:
            self._mic_warning = "mic sending silence"
            self._set_status(
                f"{label} is streaming only silence - check its inline mute switch, "
                f"replug the USB-C plug, or pick another input"
            )
            self._log_activity(
                f"{label} delivered {self.recorder.samples_captured} samples in 2.5 s but "
                f"peak was {self.recorder.peak_signal:.5f} (digital silence). The mic is "
                f"muted at the device/OS or its capsule is not picking up sound.",
                "error",
            )
        if self._mic_warning:
            self._apply_listen_gate()

    def _apply_listen_gate(self) -> None:
        """Pause VAD while Ember transcribes, thinks or speaks; resume it after."""
        if not self._handsfree:
            return
        busy = self._transcribing or self.chat_worker is not None or self.tts.busy
        was_muted = self.recorder.muted
        if busy:
            self.recorder.set_muted(True)
            if self._transcribing:
                text = "transcribing…"
            elif self.tts.busy:
                text = "paused — Ember is speaking"
            else:
                text = "paused — Ember is thinking"
        else:
            self.recorder.set_muted(False)
            text = self._mic_warning or "listening — speak now"
            if was_muted and not self._mic_warning:
                self._set_status(LISTEN_STATUS)
        if self.mic_status.text() != text:
            self.mic_status.setText(text)

    def _on_utterance(self, audio: np.ndarray) -> None:
        """VAD closed an utterance on silence; transcribe it without another click."""
        if not self._handsfree or self._transcribing:
            return
        if self.stt_worker is not None and self.stt_worker.isRunning():
            return
        if audio is None or getattr(audio, "size", 0) == 0:
            return
        self._mic_warning = ""
        self._transcribing = True
        self.recorder.set_muted(True)
        self._apply_listen_gate()
        self._log_activity(
            f"Heard {audio.size / 16000:.1f}s of speech — transcribing.", "stt"
        )
        self.stt_worker = SttWorker(
            self.whisper, audio, language=str(CONFIG.get("stt_language", "en")), parent=self
        )
        self.stt_worker.status.connect(self._set_status)
        self.stt_worker.text_ready.connect(self._on_transcribed)
        self.stt_worker.failed.connect(self._on_stt_failed)
        self.stt_worker.start()

    def _on_level(self, value: float) -> None:
        self.meter.set_level(value)

    def _on_transcribed(self, text: str) -> None:
        self._transcribing = False
        if self.stt_worker is not None:
            self.stt_worker.wait(1000)
            self.stt_worker = None
        clean = (text or "").strip()
        if clean:
            existing = self.composer.toPlainText().strip()
            self.composer.setPlainText((existing + " " + clean).strip())
            self.composer.moveCursor(QTextCursor.End)
            self.composer.setFocus()
            self._log_activity(f"Speech → “{clean[:120]}”", "stt")
        if clean and self._handsfree and self.chat_worker is None:
            # Hands-free conversation: send the transcript straight to the model.
            self._apply_listen_gate()
            self._on_send()
            return
        self._apply_listen_gate()
        if clean:
            self._set_status("Transcribed — press Enter to send")
        elif self._handsfree:
            self._set_status("Heard nothing usable — still listening")
        else:
            self._set_status("Heard nothing usable — try again")

    def _on_stt_failed(self, message: str) -> None:
        self._transcribing = False
        if self.stt_worker is not None:
            self.stt_worker.wait(1000)
            self.stt_worker = None
        self._apply_listen_gate()
        suffix = " — still listening" if self._handsfree else ""
        self._set_status(f"Speech failed: {message}{suffix}")
        self._log_activity(f"Speech to text failed: {message}", "error")

    # --------------------------------------------------------------- images
    def _pick_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Attach an image", str(Path.home()), "Images (*.png *.jpg *.jpeg *.webp *.bmp *.gif)"
        )
        if path:
            self._attach_image(path)

    def _vision_model_id(self) -> str | None:
        for m in self.engine.available_models():
            if m.get("vision") and m.get("downloaded"):
                return m["id"]
        return None

    def _ensure_vision_model(self) -> bool:
        """Switch to a downloaded vision model when the current one cannot see images."""
        model_id = self.model_combo.currentData() or self.engine.default_model_id()
        if self.engine.describe(model_id).get("vision"):
            return True
        vision = self._vision_model_id()
        if not vision:
            return False
        idx = self.model_combo.findData(vision)
        if idx < 0:
            self._refresh_models()
            idx = self.model_combo.findData(vision)
        if idx < 0:
            return False
        self.model_combo.setCurrentIndex(idx)  # fires _on_model_changed: saves model_id + note
        label = self.engine.describe(vision).get("label", vision)
        self._log_activity(f"Image needs vision — switched model to {label}", "info")
        return True

    def _attach_image(self, path: str) -> None:
        self.pending_image = path
        self.image_chip.set_image(path)
        if self._ensure_vision_model():
            label = self.engine.describe(self.model_combo.currentData() or "").get("label", "")
            self._set_status(f"Image attached: {Path(path).name}" + (f" — {label} will read it" if label else ""))
        else:
            self._set_status(
                "Image attached — no vision model is downloaded. Open Manage models → Qwen2.5-VL 3B."
            )

    def _clear_image(self) -> None:
        self.pending_image = None
        self.image_chip.clear()
        self._set_status("Image cleared")

    # ----------------------------------------------------------------- chat
    def _on_send(self) -> None:
        if self.chat_worker and self.chat_worker.isRunning():
            self._stop_generation()
            return

        text = self.composer.toPlainText().strip()
        image = self.pending_image
        if not text and not image:
            return

        if image and not self._ensure_vision_model():
            self._add_bubble(
                "assistant",
                "I need a vision model to read images. Open Manage models and download "
                "Qwen2.5-VL 3B, then attach the image again.",
            )
            return
        model_id = self.model_combo.currentData() or self.engine.default_model_id()
        info = self.engine.describe(model_id)
        if not info.get("downloaded"):
            self._set_status("That model is not downloaded yet")
            self._open_models()
            return

        self.composer.clear()
        self.composer.setFixedHeight(46)
        self._clear_image()
        self.btn_send.setEnabled(False)
        self.btn_send.setText("Send")
        self._turn_tools_ok = []

        message: dict = {"role": "user", "content": text}
        if image:
            message["images"] = [_as_data_url(image)]
        self.history.append(message)

        self._add_bubble("user", text, image_path=image)
        self._stream_bubble = self._add_bubble("assistant", "")
        self._stream_buffer = ""
        self._render_timer.start()

        if self.history and self.title_label.text() == "New conversation":
            self.title_label.setText(_short_title(text or "Image question"))

        self._set_state_chip("thinking")
        self._set_status("Loading the model…" if not self.engine.server.is_running() else "Thinking…")
        self.btn_stop.setVisible(True)

        self.chat_worker = ChatWorker(
            self.engine,
            model_id,
            [dict(m) for m in self.history],
            self._system_prompt(),
            tools_enabled=bool(CONFIG.get("actions_enabled")),
            parent=self,
        )
        self.chat_worker.token.connect(self._on_token)
        self.chat_worker.event.connect(self._on_event)
        self.chat_worker.done.connect(self._on_reply_done)
        self.chat_worker.failed.connect(self._on_reply_failed)
        self.chat_worker.start()
        self._apply_listen_gate()

    def _system_prompt(self) -> str:
        custom = str(CONFIG.get("system_prompt") or "").strip()
        if custom:
            return custom
        return build_system_prompt(os.environ.get("USERNAME", ""))

    def _on_token(self, text: str) -> None:
        self._stream_buffer += text
        self._set_state_chip("writing")

    def _flush_stream(self) -> None:
        if self._stream_bubble is None:
            return
        if self._stream_bubble.text == self._stream_buffer:
            return
        self._stream_bubble.set_text(self._stream_buffer)
        self._scroll_to_bottom()

    def _on_event(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "status":
            self._set_status(event.get("text", ""))
        elif kind == "stats":
            self.speed_label.setText(
                f"{event.get('tps', 0):.1f} tok/s · {event.get('tokens', 0)} tokens"
            )
        elif kind == "activity":
            self._log_activity(event.get("text", ""), event.get("kind", "info"))
        elif kind == "tool_start":
            self._set_state_chip("acting")
            self._set_status(f"Running {event.get('label', 'tool')}…")
            self._log_activity(f"→ {event.get('label', 'tool')}", "tool")
        elif kind == "tool_result":
            if event.get("ok"):
                self._turn_tools_ok.append(str(event.get("name") or ""))
            marker = "ok" if event.get("ok") else "failed"
            self._log_activity(f"← {event.get('label')}: {marker} — {event.get('text')}", "tool")
            self._set_status("Thinking…")

    def _on_reply_done(self, text: str) -> None:
        self._render_timer.stop()
        final = text or self._stream_buffer
        if self._stream_bubble is not None:
            self._stream_bubble.set_text(final)
        if final.strip():
            entry: dict = {"role": "assistant", "content": final}
            if self._turn_tools_ok:
                entry["tools_ok"] = list(self._turn_tools_ok)
            self.history.append(entry)
        self._turn_tools_ok = []
        self._stream_buffer = ""
        self._stream_bubble = None
        if self.chat_worker is not None:
            self.chat_worker.wait(2000)
            self.chat_worker = None
        self.btn_stop.setVisible(False)
        self.btn_send.setEnabled(True)
        self._set_state_chip("idle")
        self._set_status("Ready")
        self._save_history()
        self._scroll_to_bottom()
        if CONFIG.get("tts_enabled") and final.strip() and not self._stopped_by_user:
            self.tts.speak(final)
        self._stopped_by_user = False
        self._apply_listen_gate()

    def _on_reply_failed(self, message: str) -> None:
        self._render_timer.stop()
        self._stream_bubble = None
        self._stream_buffer = ""
        if self.chat_worker is not None:
            self.chat_worker.wait(2000)
            self.chat_worker = None
        self.btn_stop.setVisible(False)
        self.btn_send.setEnabled(True)
        self._set_state_chip("error")
        self._set_status("Model error")
        self._add_bubble("assistant", f"**Could not answer.** {message}")
        self._log_activity(message, "error")
        if self.history and self.history[-1]["role"] == "user":
            self.history.pop()
        self._apply_listen_gate()

    def _stop_generation(self) -> None:
        if self.chat_worker and self.chat_worker.isRunning():
            self.chat_worker.stop()
            self._stopped_by_user = True
            self._set_status("Stopped")
            self._log_activity("Generation stopped by the user.", "info")

    # ------------------------------------------------------------- confirm
    def _on_confirm_requested(self, request: DeleteRequest) -> None:
        dialog = DeleteConfirmDialog(request, self)
        approved = dialog.exec() == QDialog.DialogCode.Accepted
        permanent = dialog.permanent.isChecked() if approved else False
        self.confirm_bridge.resolve(approved, permanent)
        if approved:
            self._log_activity(
                f"Deletion approved: {request.summary()} "
                f"({'permanent' if permanent else 'Recycle Bin'})",
                "delete",
            )
        else:
            self._log_activity("Deletion cancelled by the user.", "info")

    def _on_uninstall_requested(self, plan: dict) -> None:
        dialog = UninstallConfirmDialog(plan, self)
        approved = dialog.exec() == QDialog.DialogCode.Accepted
        self.uninstall_bridge.resolve(approved)
        if approved:
            self._log_activity(
                f"Uninstall approved: {plan.get('name')} ({plan.get('command', '')})",
                "delete",
            )
        else:
            self._log_activity(f"Uninstall cancelled: {plan.get('name')}", "info")

    # --------------------------------------------------------------- misc
    def _add_bubble(self, role: str, text: str, image_path: str | None = None) -> ChatBubble:
        bubble = ChatBubble(role, text, image_path)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        if role == "user":
            row.addStretch(1)
            row.addWidget(bubble)
        else:
            row.addWidget(bubble)
            row.addStretch(1)
        self.chat_layout.insertLayout(self.chat_layout.count() - 1, row)
        self._scroll_to_bottom()
        return bubble

    def _scroll_to_bottom(self) -> None:
        QTimer.singleShot(20, lambda: self.chat_scroll.verticalScrollBar().setValue(
            self.chat_scroll.verticalScrollBar().maximum()
        ))

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.top_status.setText(text if len(text) < 90 else text[:87] + "…")

    def _set_state_chip(self, state: str) -> None:
        labels = {
            "idle": "idle",
            "thinking": "thinking",
            "writing": "writing",
            "acting": "acting",
            "error": "error",
        }
        self.chip_state.setText(labels.get(state, state))
        on = state in ("thinking", "writing", "acting")
        self.chip_state.setObjectName("ChipOn" if on else "Chip")
        self.chip_state.style().unpolish(self.chip_state)
        self.chip_state.style().polish(self.chip_state)

    def _on_gpu(self, sample: dict) -> None:
        if not sample.get("ok"):
            self.chip_vram.setText("VRAM —")
            return
        used = sample["used_mb"] / 1024
        total = sample["total_mb"] / 1024
        self.chip_vram.setText(f"VRAM {used:.1f}/{total:.0f} GB")
        self.chip_vram.setToolTip(
            f"{sample['util']}% GPU · {sample['temp']}°C"
        )

    def _log_activity(self, text: str, kind: str = "info") -> None:
        colours = {
            "info": theme.MUTED,
            "tool": theme.BLUE,
            "stt": theme.GREEN,
            "error": theme.RED,
            "delete": theme.ACCENT,
        }
        colour = colours.get(kind, theme.MUTED)
        stamp = datetime.now().strftime("%H:%M:%S")
        safe = (
            str(text)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )
        self.activity.append(
            f"<span style='color:#5b6376'>{stamp}</span> "
            f"<span style='color:{colour}'>{safe}</span>"
        )

    def _toggle_activity(self, on: bool) -> None:
        self.activity.setVisible(on)

    def _open_models(self) -> None:
        if self.model_manager is None:
            self.model_manager = ModelManagerDialog(self.engine, self)
            self.model_manager.finished.connect(self._on_models_closed)
        else:
            for row in self.model_manager.rows:
                row.refresh()
        self.model_manager.show()
        self.model_manager.raise_()
        self.model_manager.activateWindow()

    def _on_models_closed(self, _result: int) -> None:
        self._refresh_models()

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.values is not None:
            self.apply_settings(dialog.values)

    def apply_settings(self, values: dict) -> None:
        """Write a full settings dict to config.json and apply it to the live app."""
        old = CONFIG.as_dict()
        CONFIG.update(values, save=True)

        def changed(*keys: str) -> bool:
            return any(old.get(k) != CONFIG.get(k) for k in keys)

        # Sidebar switches reflect the saved values without re-triggering toggles twice.
        for switch, key in (
            (self.sw_stt, "stt_enabled"),
            (self.sw_tts, "tts_enabled"),
            (self.sw_actions, "actions_enabled"),
        ):
            wanted = bool(CONFIG.get(key))
            switch.blockSignals(True)
            switch.setChecked(wanted)
            switch.blockSignals(False)
            if changed(key):
                if key == "stt_enabled":
                    self._on_stt_toggled(wanted)
                elif key == "tts_enabled":
                    self._on_tts_toggled(wanted)
                else:
                    self._on_actions_toggled(wanted)

        # Speech to text: rebuild the wrapper when any transcription setting changed.
        if changed("stt_model", "stt_device", "stt_compute_type", "stt_language"):
            if self.stt_worker is not None and self.stt_worker.isRunning():
                self.stt_worker.wait(1500)
            self.whisper = WhisperEngine(
                model_size=str(CONFIG.get("stt_model", "base.en")),
                device=str(CONFIG.get("stt_device", "cpu")),
                compute_type=str(CONFIG.get("stt_compute_type", "int8")),
                language=str(CONFIG.get("stt_language", "en") or ""),
            )

        # Text to speech: all properties are read per utterance, voice applies on next speak.
        self.tts.rate = int(CONFIG.get("tts_rate", 180))
        self.tts.volume = float(CONFIG.get("tts_volume", 1.0))
        self.tts.voice_hint = str(CONFIG.get("tts_voice", "") or "")
        self.tts.engine = str(CONFIG.get("tts_engine", "edge") or "edge")
        self.tts.edge_voice = str(CONFIG.get("tts_edge_voice", "en-US-AriaNeural") or "en-US-AriaNeural")
        self.tts.pitch = int(CONFIG.get("tts_pitch", 0) or 0)
        self.tts.set_enabled(bool(CONFIG.get("tts_enabled")))

        # Sidebar microphone picker mirrors the saved device.
        self.mic_combo.blockSignals(True)
        mic_index = self.mic_combo.findData(int(CONFIG.get("mic_device", -1)))
        if mic_index < 0:
            self._populate_mics()
            mic_index = self.mic_combo.findData(int(CONFIG.get("mic_device", -1)))
        if mic_index >= 0:
            self.mic_combo.setCurrentIndex(mic_index)
        self.mic_combo.blockSignals(False)
        if changed("mic_device") and self._handsfree:
            self._restart_mic_stream()

        # Model: sync the picker; unload the running server when its launch plan changed.
        if changed("model_id", "backend"):
            self._refresh_models()
        busy = self.chat_worker is not None and self.chat_worker.isRunning()
        reload_model = changed("model_id", "backend", "context", "gpu_layers")
        if reload_model and not busy:
            self.engine.unload()
        CONFIG.save()
        note = "Settings saved — applied live"
        if reload_model:
            note += " (model reloads after this reply)" if busy else " (model reloads on the next message)"
        self._set_status(note)
        self._log_activity(note + ".", "info")

    def _clear_chat(self) -> None:
        while self.chat_layout.count() > 1:
            item = self.chat_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
            elif item.layout():
                _clear_layout(item.layout())
        self.history = []
        self.title_label.setText("New conversation")
        self._save_history()
        self._set_status("New conversation")

    # ------------------------------------------------------------ history
    def _save_history(self) -> None:
        try:
            trimmed = []
            for m in self.history[-40:]:
                item = {"role": m["role"], "content": m.get("content", "")}
                if m.get("images"):
                    item["had_image"] = True
                if m.get("tools_ok"):
                    item["tools_ok"] = list(m["tools_ok"])
                trimmed.append(item)
            HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            HISTORY_PATH.write_text(json.dumps(trimmed, indent=1), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    def _restore_history(self) -> None:
        if not HISTORY_PATH.is_file():
            return
        try:
            rows = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        for row in rows[-20:]:
            if row.get("role") in ("user", "assistant") and row.get("content"):
                msg = {"role": row["role"], "content": row["content"]}
                if isinstance(row.get("tools_ok"), list):
                    msg["tools_ok"] = [str(t) for t in row["tools_ok"]]
                self.history.append(msg)
                self._add_bubble(row["role"], row["content"])
        if self.history:
            self.title_label.setText(_short_title(self.history[0]["content"]))

    # -------------------------------------------------------------- close
    def closeEvent(self, event) -> None:  # noqa: N802
        CONFIG.update(
            {"window": {"w": self.width(), "h": self.height()}}, save=False
        )
        CONFIG.save()
        try:
            self.gpu.stop()
            self.gpu.wait(6000)
        except Exception:  # noqa: BLE001
            pass
        if self.chat_worker and self.chat_worker.isRunning():
            self.chat_worker.stop()
            self.chat_worker.wait(3000)
        if self.stt_worker and self.stt_worker.isRunning():
            self.stt_worker.wait(2000)
        self._handsfree = False
        self._listen_generation += 1
        self._listen_timer.stop()
        self.recorder.cancel()
        self.tts.shutdown()
        self.engine.unload()
        super().closeEvent(event)


# ---------------------------------------------------------------- helpers
def _section(text: str) -> QLabel:
    label = QLabel(text.upper())
    label.setObjectName("Section")
    return label


def _toggle_row(title: str, subtitle: str, switch: Switch) -> QWidget:
    holder = QWidget()
    lay = QHBoxLayout(holder)
    lay.setContentsMargins(0, 2, 0, 2)
    lay.setSpacing(8)
    col = QVBoxLayout()
    col.setSpacing(1)
    name = QLabel(title)
    name.setStyleSheet("font-size:9.5pt;")
    sub = QLabel(subtitle)
    sub.setStyleSheet(f"color:{theme.MUTED};font-size:8pt;")
    sub.setWordWrap(True)
    col.addWidget(name)
    col.addWidget(sub)
    lay.addLayout(col, 1)
    lay.addWidget(switch, 0, Qt.AlignTop)
    return holder


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w:
            w.deleteLater()
        elif item.layout():
            _clear_layout(item.layout())


def _short_title(text: str) -> str:
    clean = " ".join(text.split())
    return clean if len(clean) <= 42 else clean[:39] + "…"


def _as_data_url(path: str) -> str:
    p = Path(path)
    suffix = p.suffix.lower().lstrip(".") or "png"
    if suffix == "jpg":
        suffix = "jpeg"
    data = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:image/{suffix};base64,{data}"


def _make_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(theme.ACCENT))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(6, 6, 52, 52, 16, 16)
    p.setBrush(QColor("#1a1208"))
    p.drawEllipse(24, 20, 16, 24)
    p.end()
    return QIcon(pix)
