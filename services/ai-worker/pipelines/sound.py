"""Tells what kind of sound is in a recording: cheering, applause, talking, music... Runs on this computer, no paid calls.

Uses YAMNet (Google, Apache 2.0, assets/yamnet.tflite). Without the model or ai-edge-litert, clips fall back to loudness alone.
"""
from __future__ import annotations

import logging
import subprocess
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config

logger = logging.getLogger(__name__)

MODEL = config.WORKER_DIR / "assets" / "yamnet.tflite"
RATE, FRAME, STEP = 16_000, 15_600, 7_800  # the model hears 0.975 s at a time; we move on by half of that

# Sounds people share, best first. One of these makes a moment a better clip than talking, music or plain volume.
SPECIAL: Dict[str, Tuple[str, ...]] = {
    "Cheering": ("Cheering", "Crowd", "Whoop"),
    "Applause": ("Applause", "Clapping"),
    "Fireworks": ("Fireworks",),
    "Laughter": ("Laughter", "Belly laugh"),
    "Singing": ("Singing", "Choir", "Chant", "Rapping"),
    "Shouting": ("Shout", "Yell", "Screaming"),
}
COMMON: Dict[str, Tuple[str, ...]] = {"Talking": ("Speech", "Conversation"), "Music": ("Music",)}
SURE = 0.3

Heard = List[Tuple[float, Dict[str, float]]]  # (second, score 0..1 per sound)


def listen(video: Path) -> Heard:
    """Scores every half second of the recording. [] when it has no sound or the model is missing."""
    try:
        import numpy as np
        from ai_edge_litert.interpreter import Interpreter

        config.ensure_ffmpeg_on_path()
        raw = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"],
            capture_output=True, check=True, timeout=120,
        ).stdout
        audio = np.frombuffer(raw, np.float32)
        names = zipfile.ZipFile(MODEL).read("yamnet_label_list.txt").decode().splitlines()
        groups = {name: [names.index(label) for label in labels] for name, labels in {**SPECIAL, **COMMON}.items()}
        model = Interpreter(model_path=str(MODEL))
        model.allocate_tensors()
        source, result = model.get_input_details()[0]["index"], model.get_output_details()[0]["index"]
        heard: Heard = []
        for start in range(0, len(audio) - FRAME + 1, STEP):
            model.set_tensor(source, audio[start:start + FRAME].copy())
            model.invoke()
            scores = model.get_tensor(result)[0]
            heard.append(((start + FRAME / 2) / RATE, {name: float(max(scores[i] for i in ids)) for name, ids in groups.items()}))
        return heard
    except Exception as exc:
        logger.warning("Sound recognition skipped, using loudness only: %s", exc)
        return []


def _score(heard: Heard, name: str, start: float, end: float) -> float:
    """Average of the three clearest half seconds, so one odd click doesn't count."""
    best = sorted((scores[name] for second, scores in heard if start <= second <= end), reverse=True)[:3]
    return sum(best) / 3


def main_sound(heard: Heard, start: float, end: float) -> Optional[str]:
    """The sound that describes this stretch, or None when nothing is clear."""
    for name in SPECIAL:
        if _score(heard, name, start, end) >= SURE:
            return name
    name = max(COMMON, key=lambda item: _score(heard, item, start, end))
    return name if _score(heard, name, start, end) >= SURE else None


def talking(heard: Heard, start: float, end: float) -> bool:
    return _score(heard, "Talking", start, end) >= SURE


def special_moments(heard: Heard, limit: int = 4, gap: float = 5.0) -> List[Tuple[float, float]]:
    """[(second, strength)] where a sound worth sharing is clearest, at least `gap` seconds apart."""
    ranked = sorted(((_score(heard, name, second - 0.6, second + 0.6), second) for second, _ in heard for name in SPECIAL), reverse=True)
    chosen: List[Tuple[float, float]] = []
    for strength, second in ranked:
        if strength < SURE or len(chosen) >= limit:
            break
        if all(abs(second - other) >= gap for other, _ in chosen):
            chosen.append((second, strength * 60))  # same range as loudness
    return chosen
