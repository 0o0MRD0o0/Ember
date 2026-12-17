"""Model catalog: what Ember knows how to fetch and how it will behave on 8 GB VRAM.

Every entry is a real Hugging Face repo + filename. Sizes are the actual GGUF
file sizes so the VRAM estimate is honest rather than a guess.
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class ModelEntry:
    id: str
    label: str
    repo: str
    filename: str
    size_gb: float
    vision: bool = False
    mmproj_repo: str = ""
    mmproj_file: str = ""
    mmproj_gb: float = 0.0
    note: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)

    @property
    def url(self) -> str:
        return f"https://huggingface.co/{self.repo}/resolve/main/{self.filename}?download=true"

    @property
    def mmproj_url(self) -> str:
        if not self.mmproj_file:
            return ""
        repo = self.mmproj_repo or self.repo
        return f"https://huggingface.co/{repo}/resolve/main/{self.mmproj_file}?download=true"

    @property
    def total_gb(self) -> float:
        return round(self.size_gb + self.mmproj_gb, 2)


CATALOG: tuple[ModelEntry, ...] = (
    ModelEntry(
        id="qwen2.5-7b-q4km",
        label="Qwen2.5 7B Instruct — Q4_K_M",
        repo="bartowski/Qwen2.5-7B-Instruct-GGUF",
        filename="Qwen2.5-7B-Instruct-Q4_K_M.gguf",
        size_gb=4.683,
        note="Default. Best quality that still leaves headroom for 4k context on 8 GB.",
        tags=("chat", "tools", "recommended"),
    ),
    ModelEntry(
        id="qwen2.5-3b-q4km",
        label="Qwen2.5 3B Instruct — Q4_K_M",
        repo="bartowski/Qwen2.5-3B-Instruct-GGUF",
        filename="Qwen2.5-3B-Instruct-Q4_K_M.gguf",
        size_gb=1.930,
        note="Fast replies, small footprint. Good for tool routing and short chat.",
        tags=("chat", "tools", "fast"),
    ),
    ModelEntry(
        id="qwen2.5-1.5b-q4km",
        label="Qwen2.5 1.5B Instruct — Q4_K_M",
        repo="bartowski/Qwen2.5-1.5B-Instruct-GGUF",
        filename="Qwen2.5-1.5B-Instruct-Q4_K_M.gguf",
        size_gb=0.986,
        note="Lowest latency. Useful when the GPU is busy with something else.",
        tags=("chat", "tools", "fast"),
    ),
    ModelEntry(
        id="qwen2.5-vl-3b-q4km",
        label="Qwen2.5-VL 3B — Q4_K_M (vision)",
        repo="ggml-org/Qwen2.5-VL-3B-Instruct-GGUF",
        filename="Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf",
        size_gb=1.930,
        vision=True,
        mmproj_repo="ggml-org/Qwen2.5-VL-3B-Instruct-GGUF",
        mmproj_file="mmproj-Qwen2.5-VL-3B-Instruct-f16.gguf",
        mmproj_gb=1.338,
        note="Reads images and screenshots. Ember overrides its GGUF chat template with a bundled Qwen2.5 tool-capable one, so PC tools work too.",
        tags=("vision", "chat"),
    ),
    ModelEntry(
        id="qwen2.5-7b-vl-q4km",
        label="Qwen2.5-VL 7B — Q4_K_M (vision, tight)",
        repo="ggml-org/Qwen2.5-VL-7B-Instruct-GGUF",
        filename="Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf",
        size_gb=4.683,
        vision=True,
        mmproj_repo="ggml-org/Qwen2.5-VL-7B-Instruct-GGUF",
        mmproj_file="mmproj-Qwen2.5-VL-7B-Instruct-f16.gguf",
        mmproj_gb=1.354,
        note="Fits only with a 2k context. Expect swapping if other apps hold VRAM.",
        tags=("vision", "heavy"),
    ),
)

BY_ID: dict[str, ModelEntry] = {m.id: m for m in CATALOG}

# Rough VRAM model: weights + mmproj + KV cache + CUDA/context overhead.
_KV_PER_1K_CTX_GB = 0.11   # 7B-class, f16 KV, 32 layers
_OVERHEAD_GB = 0.75


def file_ready(entry: ModelEntry, models_dir: Path) -> bool:
    """A partially downloaded GGUF must never look ready."""
    path = models_dir / entry.filename
    if not path.is_file():
        return False
    expected = entry.size_gb * 1_000_000_000
    return path.stat().st_size >= expected * 0.97


def mmproj_ready(entry: ModelEntry, models_dir: Path) -> bool:
    if not entry.mmproj_file:
        return False
    path = models_dir / entry.mmproj_file
    if not path.is_file():
        return False
    return path.stat().st_size >= entry.mmproj_gb * 1_000_000_000 * 0.90


def estimate_vram_gb(entry: ModelEntry, context: int = 4096) -> float:
    kv = _KV_PER_1K_CTX_GB * (context / 1000.0)
    if "3b" in entry.id or "1.5b" in entry.id:
        kv *= 0.55
    return round(entry.total_gb + kv + _OVERHEAD_GB, 2)


def vram_warning(entry: ModelEntry, context: int = 4096, free_gb: float | None = None) -> str:
    need = estimate_vram_gb(entry, context)
    budget = 7.4 if free_gb is None else max(0.0, free_gb - 0.35)
    if need <= budget:
        return ""
    if need <= 8.0 and free_gb is None:
        return (
            f"Tight fit: needs about {need:.1f} GB of 8 GB. Close other GPU apps "
            f"or lower the context to 2048."
        )
    return (
        f"Won't fit: about {need:.1f} GB needed, {budget:.1f} GB usable right now. "
        f"Pick a smaller model or lower the context."
    )

