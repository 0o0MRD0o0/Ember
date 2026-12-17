"""Dialogs: destructive-action confirmation and model manager."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..llm import catalog
from ..paths import MODELS_DIR, human_size
from ..tools.files import DeleteRequest
from . import theme
from .workers import DownloadWorker


class DeleteConfirmDialog(QDialog):
    """The gate in front of every deletion. Exact paths, no ambiguity."""

    def __init__(self, request: DeleteRequest, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.request = request
        self.setWindowTitle("Confirm deletion")
        self.setMinimumWidth(560)
        self.setModal(True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        title = QLabel("Delete these items?")
        title.setStyleSheet("font-size:14pt;font-weight:600;")
        lay.addWidget(title)

        subtitle = QLabel(
            f"{len(request.entries)} item(s), {human_size(request.total_bytes)} total. "
            "Check every path before approving."
        )
        subtitle.setStyleSheet(f"color:{theme.MUTED};")
        subtitle.setWordWrap(True)
        lay.addWidget(subtitle)

        listing = QListWidget()
        listing.setMinimumHeight(150)
        for entry in request.entries:
            kind = "Folder" if entry.kind == "folder" else "File"
            item = QListWidgetItem(f"{kind}  ·  {human_size(entry.size)}   {entry.path}")
            item.setToolTip(str(entry.path))
            listing.addItem(item)
        lay.addWidget(listing)

        self.permanent = QCheckBox("Delete permanently (skip the Recycle Bin)")
        self.permanent.setStyleSheet(f"color:{theme.RED};")
        lay.addWidget(self.permanent)

        note = QLabel(
            "Voice input can mishear names. If a path here is not what you meant, cancel and retype it."
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{theme.MUTED};font-size:8.5pt;")
        lay.addWidget(note)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        delete = QPushButton("Delete")
        delete.setObjectName("Danger")
        delete.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(delete)
        lay.addLayout(buttons)

    def decision(self) -> tuple[bool, bool]:
        return (True, self.permanent.isChecked())


class ModelRow(QFrame):
    download_requested = Signal(object)
    delete_requested = Signal(object)

    def __init__(self, entry: catalog.ModelEntry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.entry = entry
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)

        top = QHBoxLayout()
        name = QLabel(entry.label)
        name.setStyleSheet("font-size:10.5pt;font-weight:600;")
        top.addWidget(name)
        top.addStretch(1)
        self.status = QLabel("")
        self.status.setObjectName("Chip")
        top.addWidget(self.status)
        lay.addLayout(top)

        note = QLabel(entry.note)
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{theme.MUTED};font-size:8.5pt;")
        lay.addWidget(note)

        bottom = QHBoxLayout()
        size = QLabel(f"{entry.total_gb:.2f} GB on disk")
        size.setStyleSheet(f"color:{theme.MUTED};font-size:8.5pt;")
        bottom.addWidget(size)
        bottom.addStretch(1)

        self.bar = QProgressBar()
        self.bar.setFixedWidth(180)
        self.bar.setVisible(False)
        self.bar.setTextVisible(True)
        bottom.addWidget(self.bar)

        self.action = QPushButton("Download")
        self.action.setObjectName("Primary")
        self.action.setCursor(Qt.PointingHandCursor)
        self.action.clicked.connect(self._clicked)
        bottom.addWidget(self.action)

        self.remove = QPushButton("Delete")
        self.remove.setObjectName("Ghost")
        self.remove.setCursor(Qt.PointingHandCursor)
        self.remove.clicked.connect(lambda: self.delete_requested.emit(self.entry))
        self.remove.setVisible(False)
        bottom.addWidget(self.remove)
        lay.addLayout(bottom)

        self.refresh()

    def refresh(self) -> None:
        path = MODELS_DIR / self.entry.filename
        present = catalog.file_ready(self.entry, MODELS_DIR)
        self.status.setText("Ready" if present else "Not downloaded")
        self.status.setObjectName("ChipOn" if present else "Chip")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.action.setVisible(not present)
        self.remove.setVisible(present)
        self.bar.setVisible(False)

    def _clicked(self) -> None:
        self.download_requested.emit(self.entry)

    def set_progress(self, done: int, total: int) -> None:
        self.bar.setVisible(True)
        if total > 0:
            pct = int(done * 100 / total)
            self.bar.setValue(pct)
            self.bar.setFormat(f"{pct}%  ·  {human_size(done)} / {human_size(total)}")
        else:
            self.bar.setFormat(human_size(done))

    def mark_failed(self, message: str) -> None:
        self.bar.setVisible(False)
        self.status.setText("Failed")
        self.status.setObjectName("Chip")
        self.status.setToolTip(message)


class ModelManagerDialog(QDialog):
    def __init__(self, engine, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.engine = engine
        self.worker: DownloadWorker | None = None
        self.setWindowTitle("Models")
        self.setMinimumSize(680, 620)
        self.setModal(False)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        head = QHBoxLayout()
        title = QLabel("Local models")
        title.setStyleSheet("font-size:14pt;font-weight:600;")
        head.addWidget(title)
        head.addStretch(1)
        open_folder = QPushButton("Open models folder")
        open_folder.clicked.connect(lambda: os.startfile(str(MODELS_DIR)))  # type: ignore[attr-defined]
        head.addWidget(open_folder)
        root.addLayout(head)

        info = QLabel(
            "Everything runs on this PC. On a GTX 1080 (8 GB) keep the total under about 7 GB: "
            "weights plus the KV cache for your context length."
        )
        info.setWordWrap(True)
        info.setStyleSheet(f"color:{theme.MUTED};")
        root.addWidget(info)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        holder = QWidget()
        self.rows_layout = QVBoxLayout(holder)
        self.rows_layout.setContentsMargins(0, 0, 6, 0)
        self.rows_layout.setSpacing(8)

        self.rows: list[ModelRow] = []
        for entry in catalog.CATALOG:
            row = ModelRow(entry)
            row.download_requested.connect(self.start_download)
            row.delete_requested.connect(self.delete_model)
            self.rows.append(row)
            self.rows_layout.addWidget(row)
        self.rows_layout.addStretch(1)
        scroll.setWidget(holder)
        root.addWidget(scroll, 1)

        self.footer = QLabel("")
        self.footer.setStyleSheet(f"color:{theme.MUTED};font-size:8.5pt;")
        self.footer.setWordWrap(True)
        root.addWidget(self.footer)

        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        root.addLayout(row)

    # ------------------------------------------------------------ actions
    def start_download(self, entry: catalog.ModelEntry) -> None:
        if self.worker and self.worker.isRunning():
            self.footer.setText("One download at a time — wait for the current one to finish.")
            return
        row = next((r for r in self.rows if r.entry.id == entry.id), None)
        self.worker = DownloadWorker(entry, self)
        if row:
            self.worker.progress.connect(row.set_progress)
            self.worker.status.connect(self.footer.setText)
            self.worker.finished_path.connect(lambda _p: (row.refresh(), self.footer.setText("Download complete.")))
            self.worker.failed.connect(lambda msg: (row.mark_failed(msg), self.footer.setText(msg)))
        self.worker.start()

    def delete_model(self, entry: catalog.ModelEntry) -> None:
        path = MODELS_DIR / entry.filename
        if not path.is_file():
            return
        reply = QMessageBox.question(
            self,
            "Delete model file",
            f"Delete {path.name}?\n\nIt will need to be downloaded again ({entry.total_gb:.1f} GB).",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        try:
            path.unlink()
            if entry.mmproj_file:
                mm = MODELS_DIR / entry.mmproj_file
                if mm.is_file():
                    mm.unlink()
        except OSError as exc:
            QMessageBox.warning(self, "Could not delete", str(exc))
        for row in self.rows:
            row.refresh()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            self.worker.wait(3000)
        super().closeEvent(event)


class UninstallConfirmDialog(QDialog):
    """Confirmation before launching a program's registered uninstaller."""

    def __init__(self, plan: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.plan = plan
        self.setWindowTitle("Confirm uninstall")
        self.setMinimumWidth(580)
        self.setModal(True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        title = QLabel("Uninstall this program?")
        title.setStyleSheet("font-size:14pt;font-weight:600;")
        lay.addWidget(title)

        name = QLabel(str(plan.get("name", "Unknown program")))
        name.setStyleSheet("font-size:11.5pt;font-weight:600;")
        name.setWordWrap(True)
        lay.addWidget(name)

        details: list[str] = []
        if plan.get("version"):
            details.append(f"Version: {plan['version']}")
        if plan.get("publisher"):
            details.append(f"Publisher: {plan['publisher']}")
        if plan.get("location"):
            details.append(f"Installed at: {plan['location']}")
        details.append(f"Uninstaller: {plan.get('command', '')}")
        info = QLabel("\n".join(details))
        info.setWordWrap(True)
        info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        info.setStyleSheet(f"color:{theme.MUTED};")
        lay.addWidget(info)

        note = QLabel(
            "Ember will run the program's own uninstaller — the same one Windows Settings > Apps "
            "uses. It may open its own window or ask for administrator permission. Ember does not "
            "delete the program folder by hand."
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{theme.MUTED};font-size:8.5pt;")
        lay.addWidget(note)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        confirm = QPushButton("Uninstall")
        confirm.setObjectName("Danger")
        confirm.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(confirm)
        lay.addLayout(buttons)
