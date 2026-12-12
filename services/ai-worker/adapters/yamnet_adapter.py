"""Lightweight local YAMNet audio-event detection via MediaPipe AudioClassifier (no TensorFlow)."""
from __future__ import annotations

import logging
import os
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import config

logger = logging.getLogger(__name__)

MODEL_PATH = config.WORKER_DIR / "assets" / "yamnet.tflite"
SAMPLE_RATE = 16000
HOP_HALF_SAMPLES = 7680  # 0.48s offset to complement MediaPipe's 0.975s window stepping

# AudioSet 521 -> HYPEUP Pillar I categories
CATEGORY_LABELS: Dict[str, Tuple[str, ...]] = {
    "CROWD_PEAK": (
        "Cheering",
        "Applause",
        "Crowd",
        "Screaming",
        "Chant",
        "Whoop",
        "Yell",
        "Laughter",
    ),
    "FIREWORKS": (
        "Fireworks",
        "Firecracker",
        "Burst, pop",
        "Explosion",
        "Boom",
    ),
    "ARTIST_SPEECH": (
        "Speech",
        "Narration, monologue",
        "Conversation",
    ),
    "MUSIC_DROP": (
        "Singing",
        "Music",
        "Beatboxing",
        "Choir",
    ),
}

_LABEL_TO_CATEGORY: Dict[str, str] = {
    label.lower(): category
    for category, labels in CATEGORY_LABELS.items()
    for label in labels
}


def map_label_to_category(label: str) -> Optional[str]:
    """Map an AudioSet class label to a HYPEUP Pillar I audio category, or None."""
    return _LABEL_TO_CATEGORY.get((label or "").strip().lower())


def score_frame_categories(label_scores: Dict[str, float]) -> Dict[str, float]:
    """Aggregate raw AudioSet label scores into Pillar I category scores.

    ARTIST_SPEECH is only emitted when speech is meaningful relative to music
    (score >= 0.25 and >= 0.6 * music_score, or >= 0.35 standalone).
    """
    raw: Dict[str, float] = {k: 0.0 for k in CATEGORY_LABELS}
    for label, score in label_scores.items():
        cat = map_label_to_category(label)
        if cat is not None and score > raw[cat]:
            raw[cat] = float(score)

    music_score = raw["MUSIC_DROP"]
    speech_score = raw["ARTIST_SPEECH"]
    if not (speech_score >= 0.35 or (speech_score >= 0.25 and speech_score >= music_score * 0.6)):
        raw["ARTIST_SPEECH"] = 0.0

    return {k: round(v, 4) for k, v in raw.items() if v > 0.0}


def _empty_result(latency_ms: int = 0) -> Dict[str, Any]:
    return {
        "available": False,
        "peaks": {cat: [] for cat in CATEGORY_LABELS},
        "timeline": [],
        "top_labels": [],
        "latency_ms": latency_ms,
    }


def _has_audio_stream(video_path: Path) -> bool:
    config.ensure_ffmpeg_on_path()
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "a",
                "-show_entries",
                "stream=codec_type",
                "-of",
                "csv=p=0",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return proc.returncode == 0 and bool(proc.stdout.strip())
    except (OSError, FileNotFoundError, subprocess.SubprocessError):
        return False


def _extract_pcm_wav(video_path: Path, out_wav: Path) -> None:
    config.ensure_ffmpeg_on_path()
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(video_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "-sample_fmt",
            "s16",
            "-f",
            "wav",
            str(out_wav),
        ],
        capture_output=True,
        text=True,
        timeout=45,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg WAV extraction failed: {proc.stderr[-300:]}")


def _read_wav_float32(wav_path: Path, np: Any) -> Any:
    with wave.open(str(wav_path), "rb") as wf:
        n_channels = wf.getnchannels()
        n_frames = wf.getnframes()
        raw_bytes = wf.readframes(n_frames)
    pcm = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32) / 32768.0
    if n_channels > 1:
        pcm = pcm.reshape(-1, n_channels).mean(axis=1)
    return pcm


def _pick_spaced_peaks(
    frames: List[Dict[str, Any]],
    category: str,
    min_score: float = 0.15,
    min_gap_sec: float = 5.0,
    max_peaks: int = 4,
) -> List[Tuple[float, float]]:
    candidates = [
        (float(f["time_sec"]), float(f["categories"][category]))
        for f in frames
        if f["categories"].get(category, 0.0) >= min_score
    ]
    candidates.sort(key=lambda item: item[1], reverse=True)
    selected: List[Tuple[float, float]] = []
    for ts, score in candidates:
        if not any(abs(ts - prev_t) < min_gap_sec for prev_t, _ in selected):
            selected.append((round(ts, 2), round(score, 4)))
        if len(selected) >= max_peaks:
            break
    return selected


def detect_audio_events_sync(video_path: str | Path) -> Dict[str, Any]:
    """Run local YAMNet audio classification across video_path and return peaks + timeline."""
    started = time.perf_counter()
    path = Path(video_path)
    if not path.exists():
        logger.warning("YAMNet skipped: video file not found: %s", path)
        return _empty_result()

    if not MODEL_PATH.exists():
        logger.warning("YAMNet model missing at %s; falling back to ebur128+scdet", MODEL_PATH)
        return _empty_result()

    try:
        import numpy as np
        from mediapipe.tasks.python import BaseOptions
        from mediapipe.tasks.python.audio import AudioClassifier, AudioClassifierOptions
        from mediapipe.tasks.python.components.containers import AudioData
    except Exception as exc:
        logger.warning("YAMNet runtime unavailable (%s); falling back to ebur128+scdet", exc)
        return _empty_result()

    if not _has_audio_stream(path):
        return {
            "available": True,
            "peaks": {cat: [] for cat in CATEGORY_LABELS},
            "timeline": [],
            "top_labels": [],
            "latency_ms": max(1, int((time.perf_counter() - started) * 1000)),
        }

    fd, tmp_name = tempfile.mkstemp(prefix="hypeup_yamnet_", suffix=".wav")
    os.close(fd)
    tmp_wav = Path(tmp_name)
    try:
        _extract_pcm_wav(path, tmp_wav)
        samples = _read_wav_float32(tmp_wav, np)
        if samples.size < SAMPLE_RATE // 2:
            return _empty_result(max(1, int((time.perf_counter() - started) * 1000)))

        options = AudioClassifierOptions(
            base_options=BaseOptions(model_asset_path=str(MODEL_PATH)),
            max_results=10,
            score_threshold=0.05,
        )
        timeline: List[Dict[str, Any]] = []
        max_by_label: Dict[str, float] = {}

        with AudioClassifier.create_from_options(options) as classifier:
            passes: List[Tuple[float, Any]] = [(0.0, samples)]
            if samples.size > HOP_HALF_SAMPLES + SAMPLE_RATE // 2:
                passes.append((HOP_HALF_SAMPLES / SAMPLE_RATE, samples[HOP_HALF_SAMPLES:]))

            for offset_sec, chunk in passes:
                audio_data = AudioData.create_from_array(chunk, SAMPLE_RATE)
                results = classifier.classify(audio_data)
                for res in results:
                    ts_sec = round((res.timestamp_ms or 0) / 1000.0 + offset_sec, 2)
                    cats = res.classifications[0].categories if res.classifications else []
                    label_scores: Dict[str, float] = {}
                    for c in cats:
                        name = str(c.category_name or "").strip()
                        sc = float(c.score or 0.0)
                        if not name:
                            continue
                        label_scores[name] = round(sc, 4)
                        if sc > max_by_label.get(name, 0.0):
                            max_by_label[name] = round(sc, 4)

                    top_label = max(label_scores, key=label_scores.get) if label_scores else ""
                    timeline.append(
                        {
                            "time_sec": ts_sec,
                            "top_label": top_label,
                            "labels": label_scores,
                            "categories": score_frame_categories(label_scores),
                        }
                    )

        timeline.sort(key=lambda item: item["time_sec"])
        peaks = {
            "CROWD_PEAK": _pick_spaced_peaks(timeline, "CROWD_PEAK", min_score=0.12),
            "FIREWORKS": _pick_spaced_peaks(timeline, "FIREWORKS", min_score=0.12),
            "ARTIST_SPEECH": _pick_spaced_peaks(timeline, "ARTIST_SPEECH", min_score=0.25),
            "MUSIC_DROP": _pick_spaced_peaks(timeline, "MUSIC_DROP", min_score=0.25),
        }
        top_labels = sorted(max_by_label.items(), key=lambda kv: kv[1], reverse=True)[:10]
        return {
            "available": True,
            "peaks": peaks,
            "timeline": timeline,
            "top_labels": [{"label": lbl, "max_score": sc} for lbl, sc in top_labels],
            "latency_ms": max(1, int((time.perf_counter() - started) * 1000)),
        }
    except Exception as exc:
        logger.warning("YAMNet inference failed on %s (%s); falling back", path, exc)
        return _empty_result(max(1, int((time.perf_counter() - started) * 1000)))
    finally:
        tmp_wav.unlink(missing_ok=True)


def summarize_window_audio(
    events: Optional[Dict[str, Any]],
    start_sec: float,
    end_sec: float,
    top_k: int = 4,
) -> str:
    """Return a concise human-readable audio summary for [start_sec, end_sec]."""
    if not events or not events.get("timeline"):
        return ""

    window_max: Dict[str, float] = {}
    for frame in events["timeline"]:
        t = float(frame.get("time_sec", -1.0))
        if start_sec - 0.5 <= t <= end_sec + 0.5:
            for lbl, sc in (frame.get("labels") or {}).items():
                if float(sc) > window_max.get(lbl, 0.0):
                    window_max[lbl] = float(sc)

    if not window_max:
        return ""

    ranked = sorted(window_max.items(), key=lambda kv: kv[1], reverse=True)[:top_k]
    return ", ".join(f"{lbl} ({sc:.2f})" for lbl, sc in ranked)
