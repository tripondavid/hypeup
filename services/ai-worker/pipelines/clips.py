"""Pillar I candidate detection, Sponsor prioritization, and 3 non-overlapping clips pipeline (C3)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any, Dict, List, Optional, Sequence, Tuple

import config
from contracts.schemas import MAX_CLIP_SEC, MIN_CLIP_SEC, AspectRatio, ClipMode, ClipReasonTag, EventClip, TranscriptWord
from pipelines import reframe, render, sound

logger = logging.getLogger(__name__)

# What we know about a moment before any AI has looked at it. Titles say only that. The contract needs a reasonTag, so it stays at the
# default, and the web app hides the badge for these titles.
_SIGNAL_TITLES: Dict[str, str] = {
    "sound": "Moment",
    "loudness": "Loud moment",
    "scene": "Scene change",
    "grid": "Moment",
    "speech": "Spoken moment",
    "quiet": "Quiet moment",
    "yamnet": "Audio peak",
}


def _signal_title(source_signal: str, start_sec: float, heard: Optional[str] = None) -> str:
    return f"{heard or _SIGNAL_TITLES.get(source_signal, 'Moment')} at {int(start_sec) // 60}:{int(start_sec) % 60:02d}"


# Speech of the last few recordings, so HIGHLIGHTS and SPONSOR on the same footage pay for one transcription.
_SPEECH_CACHE: Dict[Tuple[str, int], Tuple[List[Any], float]] = {}
_LAST_PIPELINE_DIAGNOSTICS: Dict[str, Any] = {}


def get_last_pipeline_diagnostics() -> Dict[str, Any]:
    """Return diagnostics from the latest generate_clips run (blocks, jumps, utterances, cost, latency)."""
    return dict(_LAST_PIPELINE_DIAGNOSTICS)


async def _spoken_words_with_cost(
    footage_path: Path,
    has_audio: bool,
    language: str = "multi",
) -> Tuple[List[Any], float]:
    """Words with timestamps + incremental Deepgram USD cost, or ([], 0.0)."""
    if not has_audio or not config.get_settings().deepgram_api_key:
        return [], 0.0
    key = (str(footage_path), footage_path.stat().st_mtime_ns)
    if key not in _SPEECH_CACHE:
        from adapters import deepgram_adapter

        try:
            res = await deepgram_adapter.transcribe_video(video_path=footage_path, language=language)
        except Exception as exc:
            logger.warning("Clip transcription failed, titles use the picture only: %s", exc)
            return [], 0.0
        while len(_SPEECH_CACHE) >= 8:
            _SPEECH_CACHE.pop(next(iter(_SPEECH_CACHE)))
        cost = float(getattr(res, "cost_usd", 0.0) or 0.0)
        _SPEECH_CACHE[key] = (res.words, cost)
        return res.words, cost
    return _SPEECH_CACHE[key][0], 0.0


async def _spoken_words(footage_path: Path, has_audio: bool) -> List[Any]:
    """Words with timestamps, or [] when there is no speech to read. Clips still work without it."""
    words, _ = await _spoken_words_with_cost(footage_path, has_audio)
    return words


# Gemini takes the recording inside the request. Longer ones (about 20 minutes) are cut by sound and scene changes instead.
_MAX_WATCH_BYTES = 18_000_000


def _small_copy_sync(footage_path: Path, out: Path, has_audio: bool) -> bytes:
    """Gemini looks at one small picture per second, so it gets a small copy instead of the full recording."""
    config.ensure_ffmpeg_on_path()
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(footage_path), "-vf", "fps=2,scale=-2:360", "-c:v", "libx264",
         "-preset", "veryfast", "-crf", "30", "-pix_fmt", "yuv420p", *(["-ac", "1", "-c:a", "aac", "-b:a", "48k"] if has_audio else ["-an"]),
         "-movflags", "+faststart", str(out)],
        check=True, capture_output=True, timeout=180,
    )
    data = out.read_bytes()
    out.unlink(missing_ok=True)
    return data


def _cut_sound_sync(footage_path: Path, start: float, end: float, out: Path) -> Path:
    config.ensure_ffmpeg_on_path()
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{start:.2f}", "-i", str(footage_path), "-t", f"{end - start:.2f}",
         "-vn", "-ac", "1", "-ar", "16000", str(out)],
        check=True, capture_output=True, timeout=60,
    )
    return out


def _fit(start: float, end: float, duration: float) -> Tuple[float, float]:
    """Keeps a moment inside the recording and 7-15 s long. A short one grows on both sides, a long one loses its end."""
    start, end = max(0.0, start), min(duration, end)
    missing = 7.0 - (end - start)
    if missing > 0:
        start = max(0.0, min(start - missing / 2, duration - 7.0))
        end = start + 7.0
    return round(start, 2), round(min(end, start + 15.0, duration), 2)


def _to_clip_relative_words(
    words: Sequence[Any],
    start_sec: float,
    end_sec: float,
) -> Tuple[Optional[str], List[TranscriptWord]]:
    """Slice transcript words inside [start_sec, end_sec] and rebase timestamps to 0..duration."""
    dur = max(0.0, float(end_sec) - float(start_sec))
    rel_words: List[TranscriptWord] = []
    text_parts: List[str] = []
    for w in words or ():
        if isinstance(w, dict):
            w_text = str(w.get("punctuated_word") or w.get("word") or "").strip()
            w_start = float(w.get("start") or 0.0)
            w_end = float(w.get("end") or w_start)
            w_conf = float(w.get("confidence") or 1.0)
        else:
            w_text = str(getattr(w, "word", "") or "").strip()
            w_start = float(getattr(w, "start", 0.0) or 0.0)
            w_end = float(getattr(w, "end", w_start) or w_start)
            w_conf = float(getattr(w, "confidence", 1.0) or 1.0)
        if not w_text or w_end <= start_sec or w_start >= end_sec:
            continue
        rel_s = round(max(0.0, w_start - start_sec), 3)
        rel_e = round(max(rel_s, min(dur, w_end - start_sec)), 3)
        rel_words.append(
            TranscriptWord(
                word=w_text,
                start=rel_s,
                end=rel_e,
                confidence=max(0.0, min(1.0, round(w_conf, 3))),
            )
        )
        text_parts.append(w_text)
    snippet = " ".join(text_parts).strip() or None
    return snippet, rel_words


def snap_to_sentences(start: float, end: float, words: List[Any], length: float, reach: float = 2.0) -> Tuple[float, float]:
    """Moves both cuts to the nearest pause or sentence end within `reach`, or else to the nearest gap between words.

    `length` is how long the transcribed sound is: speech that touches its edges may continue outside it."""
    def breaks(after: Any, before: Any) -> bool:
        return after.word.rstrip().endswith((".", "?", "!")) or before.start - after.end > 0.5

    pairs = list(zip(words, words[1:]))
    starts = [(w.start, w.start > 0.5) for w in words[:1]] + [(b.start, breaks(a, b)) for a, b in pairs]
    ends = [(a.end, breaks(a, b)) for a, b in pairs] + [(w.end, length - w.end > 0.5) for w in words[-1:]]

    def nearest(points: List[Tuple[float, bool]], at: float) -> Optional[float]:
        near = [(not clean, abs(second - at), second) for second, clean in points if abs(second - at) <= reach]
        return min(near)[2] if near else None

    new_start, new_end = nearest(starts, start), nearest(ends, end)
    start = start if new_start is None else max(0.0, new_start - 0.15)
    end = end if new_end is None else new_end + 0.25
    return start, end


async def _watch(
    footage_path: Path,
    meta: "FootageMetadata",
    heard: sound.Heard,
    work_dir: Path,
    max_clips: int,
    yamnet_events: Optional[Dict[str, Any]] = None,
    mode: ClipMode = "HIGHLIGHTS",
    brand_name: Optional[str] = None,
) -> Tuple[Optional[List["CandidateWindow"]], float]:
    """The moments Gemini finds worth sharing, best first ([] = none). Returns (None, 0.0) to fall back to WSC."""
    from adapters import deepgram_adapter, gemini_adapter

    dg_cost = 0.0
    try:
        video = await asyncio.to_thread(_small_copy_sync, footage_path, work_dir / "watch.mp4", meta.has_audio)
        if len(video) > _MAX_WATCH_BYTES:
            logger.warning("Compressed proxy %dB exceeds 18MB limit; falling back to 2s WSC fusion", len(video))
            return None, 0.0

        hint_parts = [
            f"{name} around {int(second) // 60:02d}:{int(second) % 60:02d}"
            for second, _ in sorted(sound.special_moments(heard))
            if (name := sound.main_sound(heard, second - 1, second + 1))
        ]
        if not hint_parts and yamnet_events and yamnet_events.get("available"):
            for cat, plist in (yamnet_events.get("peaks") or {}).items():
                for t_sec, score in plist[:2]:
                    hint_parts.append(f"{cat} ({score:.2f}) around {int(t_sec) // 60:02d}:{int(t_sec) % 60:02d}")
        sounds = ", ".join(hint_parts)

        if mode == "SPONSOR":
            found = await gemini_adapter.find_moments(
                video, meta.duration_sec, sounds, max_clips, mode="SPONSOR", brand_name=brand_name
            )
        else:
            found = await gemini_adapter.find_moments(video, meta.duration_sec, sounds, max_clips)
    except Exception as exc:
        logger.warning("Gemini could not watch the recording, falling back to 2s WSC fusion: %s", exc)
        return None, 0.0

    yamnet_speech_times = [
        float(t_sec) for t_sec, _ in ((yamnet_events or {}).get("peaks") or {}).get("ARTIST_SPEECH", [])
    ]
    windows: List[CandidateWindow] = []
    for idx, moment in enumerate(found):
        start, end = moment["startSec"], moment["endSec"]
        has_yamnet_speech = any((start - 1.5) <= t <= (end + 1.5) for t in yamnet_speech_times)
        tag = moment["reasonTag"]
        should_snap = (
            bool(config.get_settings().deepgram_api_key)
            and meta.has_audio
            and (
                sound.talking(heard, start, end)
                or has_yamnet_speech
                or tag in ("ARTIST_SPEECH", "MEME_POTENTIAL", "SPONSOR_VISIBLE")
            )
        )
        snap_words: List[Any] = []
        if should_snap:
            # Transcribe just around this clip so sentence boundaries don't cut mid-phrase.
            before, after = max(0.0, start - 3), min(meta.duration_sec, end + 3)
            part = work_dir / f"moment_{idx}.wav"
            try:
                await asyncio.to_thread(_cut_sound_sync, footage_path, before, after, part)
                res = await deepgram_adapter.transcribe_video(video_path=part, language="multi")
                dg_cost += float(getattr(res, "cost_usd", 0.0) or 0.0)
                snap_words = [
                    {
                        "word": w.word,
                        "start": before + float(w.start),
                        "end": before + float(w.end),
                        "confidence": w.confidence,
                    }
                    for w in res.words
                ]
                start, end = snap_to_sentences(start - before, end - before, res.words, after - before)
                start, end = start + before, end + before
            except Exception as exc:
                logger.warning("Could not find the sentence around %.1fs, keeping Gemini's times: %s", start, exc)
            finally:
                part.unlink(missing_ok=True)
        start, end = _fit(start, end, meta.duration_sec)
        snippet, rel_words = _to_clip_relative_words(snap_words, start, end)
        window = CandidateWindow(
            window_id=f"m{idx + 1}",
            start_sec=start,
            end_sec=end,
            source_signal="grid",
            signal_strength=1.0,
            trigger_source="GEMINI_WATCH",
            reason_tag=moment["reasonTag"],
            title=moment["title"].strip() or _signal_title("grid", start),
            reason=moment["reason"].strip() or None,
            transcript_snippet=snippet or "",
            transcript_words=rel_words,
        )
        if not any(_overlaps(window, other) for other in windows):
            windows.append(window)

    # Guardrail in HIGHLIGHTS (maxClips >= 3): keep at most 1 SPONSOR_VISIBLE when non-sponsor moments exist
    if mode == "HIGHLIGHTS" and max_clips >= 3:
        non_sponsor = [w for w in windows if w.reason_tag != "SPONSOR_VISIBLE"]
        if non_sponsor:
            kept: List[CandidateWindow] = []
            sponsor_count = 0
            for w in windows:
                if w.reason_tag == "SPONSOR_VISIBLE":
                    if sponsor_count >= 1:
                        continue
                    sponsor_count += 1
                kept.append(w)
            windows = kept

    return windows, dg_cost


def _clamp_reason(text: str, max_len: int = 140) -> str:
    cleaned = " ".join((text or "").strip().split())
    if len(cleaned) <= max_len:
        return cleaned
    trimmed = cleaned[: max_len - 1].rsplit(" ", 1)[0].rstrip(",;:- ")
    return f"{trimmed or cleaned[: max_len - 1]}…"


def _signal_reason(cand: "CandidateWindow") -> str:
    if cand.transcript_snippet:
        snippet = cand.transcript_snippet.strip()
        if len(snippet) > 85:
            snippet = snippet[:84].rsplit(" ", 1)[0] + "…"
        return _clamp_reason(f'Spoken highlight captured intact: "{snippet}".')
    if cand.loudness_delta >= 2.5:
        return _clamp_reason(f"Sudden +{cand.loudness_delta:.1f} LUFS audio jump captures buildup into climax.")
    if cand.audio_summary:
        return _clamp_reason(f"Detected strong audio activity ({cand.audio_summary}).")
    if cand.heard in sound.SPECIAL:
        return _clamp_reason(f"{cand.heard} can be heard here.")
    by_sig = {
        "loudness": "High sustained audio loudness peak during the event.",
        "scene": "Rapid visual scene cut marks a distinct moment.",
        "quiet": "Calm dialogue/atmosphere window contrasting louder peaks.",
        "speech": "Spoken segment framed with pre-speech lead-in and reaction tail.",
    }
    return _clamp_reason(
        by_sig.get(
            cand.source_signal,
            f"Timeline highlight window from {cand.start_sec:.1f}s to {cand.end_sec:.1f}s.",
        )
    )


@dataclass(frozen=True)
class FootageMetadata:
    duration_sec: float
    width: int
    height: int
    fps: float
    has_audio: bool


@dataclass(frozen=True)
class SpeechUtterance:
    start_sec: float
    end_sec: float
    text: str
    word_count: int
    words_per_sec: float


@dataclass
class TimelineBlock:
    index: int
    start_sec: float
    end_sec: float
    loudness_lufs: Optional[float] = None
    loudness_delta: float = 0.0
    scene_cut_count: int = 0
    scene_max_score: float = 0.0
    yamnet_tags: List[str] = field(default_factory=list)
    speech_text: str = ""
    speech_word_count: int = 0


@dataclass
class CandidateWindow:
    window_id: str
    start_sec: float
    end_sec: float
    source_signal: str  # "speech" | "loudness" | "yamnet" | "scene" | "quiet" | "sound" | "grid"
    signal_strength: float
    frame_path: Optional[Path] = None
    frame_paths: List[Path] = field(default_factory=list)
    reason_tag: ClipReasonTag = "CROWD_PEAK"
    title: str = "Event highlight"
    reason: Optional[str] = None  # one sentence for the user: why this moment
    heard: Optional[str] = None  # what the sound model recognised, e.g. "Cheering"
    trigger_source: str = ""  # e.g. SPEECH_UTTERANCE, LOUDNESS_DROP, YAMNET_CROWD_PEAK, SCENE_CUT, QUIET_MOMENT
    loudness_delta: float = 0.0
    transcript_snippet: str = ""
    transcript_words: List[TranscriptWord] = field(default_factory=list)
    selected_rank: Optional[int] = None
    keep: bool = True
    has_logo: bool = False
    logo_box: Optional[Tuple[int, int, int, int]] = None
    subject_box: Optional[Tuple[int, int, int, int]] = None
    framing_keyframes: List[reframe.KeyframeTarget] = field(default_factory=list)
    raw_brand_keyframes: List[Tuple[float, List[Any]]] = field(default_factory=list)
    audio_summary: str = ""
    extra_tags: List[str] = field(default_factory=list)


def probe_footage_sync(footage_path: Path) -> FootageMetadata:
    """Probe duration, resolution, fps, and audio presence via ffprobe."""
    config.ensure_ffmpeg_on_path()
    if not footage_path.exists():
        raise FileNotFoundError(f"Footage file not found: {footage_path}")

    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(footage_path),
        ],
        text=True,
        timeout=20,
    )
    data = json.loads(out)
    duration_sec = float(data.get("format", {}).get("duration") or 0.0)
    width, height, fps = 640, 360, 30.0
    has_audio = False

    for st in data.get("streams", []):
        if st.get("codec_type") == "video":
            width = int(st.get("width") or width)
            height = int(st.get("height") or height)
            rate_str = st.get("r_frame_rate") or "30/1"
            if "/" in rate_str:
                num, den = rate_str.split("/", 1)
                if float(den) > 0:
                    fps = round(float(num) / float(den), 2)
            else:
                fps = float(rate_str)
        elif st.get("codec_type") == "audio":
            has_audio = True

    return FootageMetadata(
        duration_sec=duration_sec,
        width=width,
        height=height,
        fps=fps,
        has_audio=has_audio,
    )


def compute_loudness_jumps(
    bin_lufs: Dict[int, float],
    bin_sec: float = 2.0,
    min_delta: float = 2.5,
) -> List[Tuple[float, float]]:
    """Find largest upward LUFS deltas between adjacent populated 2s blocks [(timestamp_sec, delta_lufs)]."""
    if len(bin_lufs) < 2:
        return []
    indices = sorted(bin_lufs.keys())
    raw_jumps: List[Tuple[float, float]] = []
    for pos in range(1, len(indices)):
        prev_idx = indices[pos - 1]
        curr_idx = indices[pos]
        if curr_idx - prev_idx > 2:
            continue
        delta = round(bin_lufs[curr_idx] - bin_lufs[prev_idx], 2)
        if delta >= min_delta:
            raw_jumps.append((round(curr_idx * bin_sec, 2), delta))

    raw_jumps.sort(key=lambda item: item[1], reverse=True)
    spaced: List[Tuple[float, float]] = []
    for t_sec, delta in raw_jumps:
        if not any(abs(t_sec - st) < 5.0 for st, _ in spaced):
            spaced.append((t_sec, delta))
        if len(spaced) >= 5:
            break
    return spaced


def detect_loudness_timeline_sync(
    footage_path: Path,
    has_audio: bool,
    bin_sec: float = 2.0,
) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]], Dict[int, float]]:
    """Run FFmpeg ebur128 to extract momentary peaks, upward LUFS contrast jumps, and 2s bin means."""
    if not has_audio:
        return [], [], {}
    config.ensure_ffmpeg_on_path()
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-nostats",
                "-i",
                str(footage_path),
                "-af",
                "ebur128=framelog=info",  # at "verbose" FFmpeg prints no readings
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("FFmpeg ebur128 loudness scan failed: %s", exc)
        return [], [], {}

    pattern = re.compile(r"t:\s*([0-9]+(?:\.[0-9]+)?)\s+.*?M:\s*(-?[0-9]+(?:\.[0-9]+)?)")
    samples: List[Tuple[float, float]] = []
    bin_buckets: Dict[int, List[float]] = {}
    for line in proc.stderr.splitlines():
        m = pattern.search(line)
        if m:
            t_sec = float(m.group(1))
            lufs = float(m.group(2))
            if lufs >= -70.0:
                b_idx = int(t_sec // bin_sec)
                bin_buckets.setdefault(b_idx, []).append(lufs)
            if lufs > -60.0:
                samples.append((t_sec, lufs))

    bin_lufs: Dict[int, float] = {
        b_idx: round(sum(vals) / len(vals), 2)
        for b_idx, vals in bin_buckets.items()
        if vals
    }
    jumps = compute_loudness_jumps(bin_lufs, bin_sec=bin_sec)

    # Keep top non-adjacent peaks (>= 5s apart)
    samples.sort(key=lambda item: item[1], reverse=True)
    peaks: List[Tuple[float, float]] = []
    for t_sec, lufs in samples:
        if not any(abs(t_sec - pt) < 5.0 for pt, _ in peaks):
            peaks.append((t_sec, lufs))
        if len(peaks) >= 5:
            break
    return peaks, jumps, bin_lufs


def detect_loudness_peaks_sync(footage_path: Path, has_audio: bool) -> List[Tuple[float, float]]:
    """Run FFmpeg ebur128 to locate momentary loudness peaks [(timestamp_sec, lufs)]."""
    peaks, _, _ = detect_loudness_timeline_sync(footage_path, has_audio)
    return peaks


def detect_scene_events_sync(footage_path: Path) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]]]:
    """Run FFmpeg scdet to locate top spaced scene changes AND all raw scene events."""
    config.ensure_ffmpeg_on_path()
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-i",
                str(footage_path),
                "-vf",
                "scdet=threshold=10,metadata=print",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("FFmpeg scdet scene scan failed: %s", exc)
        return [], []

    time_re = re.compile(r"lavfi\.scd\.time:\s*([0-9]+(?:\.[0-9]+)?)")
    score_re = re.compile(r"lavfi\.scd\.score:\s*([0-9]+(?:\.[0-9]+)?)")

    events: List[Tuple[float, float]] = []
    pending_score: Optional[float] = None
    for line in proc.stderr.splitlines():
        sm = score_re.search(line)
        if sm:
            pending_score = float(sm.group(1))
        tm = time_re.search(line)
        if tm:
            t_sec = float(tm.group(1))
            events.append((t_sec, pending_score if pending_score is not None else 10.0))
            pending_score = None

    sorted_events = sorted(events, key=lambda item: item[1], reverse=True)
    selected: List[Tuple[float, float]] = []
    for t_sec, score in sorted_events:
        if not any(abs(t_sec - et) < 5.0 for et, _ in selected):
            selected.append((t_sec, score))
        if len(selected) >= 5:
            break
    return selected, events


def detect_scene_changes_sync(footage_path: Path) -> List[Tuple[float, float]]:
    """Run FFmpeg scdet to locate visual scene-change peaks [(timestamp_sec, score)]."""
    selected, _ = detect_scene_events_sync(footage_path)
    return selected


def group_utterances(
    words: List[Any],
    pause_threshold: float = 0.7,
    max_duration: float = 12.0,
) -> List[SpeechUtterance]:
    """Group word-level timestamps into natural utterances (split on pauses >= 0.7s or duration >= 12s)."""
    if not words:
        return []
    ordered = sorted(words, key=lambda w: float(w.start))
    groups: List[List[Any]] = []
    cur: List[Any] = [ordered[0]]
    for w in ordered[1:]:
        pause = float(w.start) - float(cur[-1].end)
        span = float(w.end) - float(cur[0].start)
        if pause >= pause_threshold or span >= max_duration:
            groups.append(cur)
            cur = [w]
        else:
            cur.append(w)
    if cur:
        groups.append(cur)

    utterances: List[SpeechUtterance] = []
    for g in groups:
        s = float(g[0].start)
        e = max(s + 0.1, float(g[-1].end))
        text = " ".join(str(w.word).strip() for w in g if str(w.word).strip())
        if not text:
            continue
        wc = len(g)
        utterances.append(
            SpeechUtterance(
                start_sec=round(s, 2),
                end_sec=round(e, 2),
                text=text,
                word_count=wc,
                words_per_sec=round(wc / max(0.2, e - s), 2),
            )
        )
    return utterances


def build_timeline_blocks(
    duration_sec: float,
    bin_sec: float = 2.0,
    bin_lufs: Optional[Dict[int, float]] = None,
    scene_events: Optional[List[Tuple[float, float]]] = None,
    yamnet_events: Optional[Dict[str, Any]] = None,
    words: Optional[List[Any]] = None,
) -> List[TimelineBlock]:
    """Build contiguous 2-second timeline blocks fusing loudness, contrast, scene cuts, YAMNet, and speech."""
    if duration_sec <= 0:
        return []
    num_blocks = max(1, int((duration_sec + bin_sec - 1e-6) // bin_sec))
    bin_lufs = bin_lufs or {}
    blocks: List[TimelineBlock] = []
    prev_lufs: Optional[float] = None
    prev_idx: Optional[int] = None

    for idx in range(num_blocks):
        s = round(idx * bin_sec, 2)
        e = round(min(duration_sec, (idx + 1) * bin_sec), 2)
        if e <= s:
            break
        lufs = bin_lufs.get(idx)
        delta = 0.0
        if lufs is not None and prev_lufs is not None and prev_idx is not None and (idx - prev_idx) <= 2:
            delta = round(lufs - prev_lufs, 2)
        if lufs is not None:
            prev_lufs = lufs
            prev_idx = idx
        blocks.append(
            TimelineBlock(
                index=idx,
                start_sec=s,
                end_sec=e,
                loudness_lufs=lufs,
                loudness_delta=delta,
            )
        )

    for t_sec, score in scene_events or []:
        idx = min(len(blocks) - 1, max(0, int(float(t_sec) // bin_sec)))
        blocks[idx].scene_cut_count += 1
        blocks[idx].scene_max_score = max(blocks[idx].scene_max_score, float(score))

    if yamnet_events and yamnet_events.get("available"):
        for frame in yamnet_events.get("timeline") or []:
            t_sec = float(frame.get("time_sec", 0.0))
            idx = min(len(blocks) - 1, max(0, int(t_sec // bin_sec)))
            cats = frame.get("categories") or {}
            for cat, val in cats.items():
                if float(val) >= 0.25 and cat not in blocks[idx].yamnet_tags:
                    blocks[idx].yamnet_tags.append(cat)
            top_lbl = str(frame.get("top_label") or "").strip()
            if top_lbl and top_lbl not in blocks[idx].yamnet_tags and not cats:
                blocks[idx].yamnet_tags.append(top_lbl)

    for w in words or []:
        mid = (float(w.start) + float(w.end)) / 2.0
        idx = min(len(blocks) - 1, max(0, int(mid // bin_sec)))
        txt = str(w.word).strip()
        if txt:
            blocks[idx].speech_text = f"{blocks[idx].speech_text} {txt}".strip()
            blocks[idx].speech_word_count += 1

    return blocks


def _clamp_window(center_sec: float, target_len: float, total_dur: float) -> Tuple[float, float]:
    clip_len = max(7.0, min(15.0, target_len, total_dur))
    start = max(0.0, center_sec - clip_len / 2.0)
    if start + clip_len > total_dur:
        start = max(0.0, total_dur - clip_len)
    end = min(total_dur, start + clip_len)
    return round(start, 2), round(end, 2)


def frame_speech_utterance(utt: SpeechUtterance, duration_sec: float) -> Tuple[float, float]:
    """Frame a spoken utterance with 0.8s lead-in and 1.8s reaction tail, clamped 7.0-15.0s without cutting mid-sentence."""
    start = max(0.0, float(utt.start_sec) - 0.8)
    end = min(duration_sec, float(utt.end_sec) + 1.8)
    if end - start > 15.0:
        end = min(duration_sec, start + 15.0)
    if end - start < 7.0 and duration_sec > 0:
        target_len = min(7.0, duration_sec)
        missing = target_len - (end - start)
        pad_before = min(start, missing / 2.0)
        start = max(0.0, start - pad_before)
        rem = target_len - (end - start)
        if rem > 0:
            end = min(duration_sec, end + rem)
            rem2 = target_len - (end - start)
            if rem2 > 0:
                start = max(0.0, start - rem2)
    return round(start, 2), round(end, 2)


def frame_buildup_climax(
    peak_sec: float,
    duration_sec: float,
    buildup_sec: float = 3.5,
    climax_sec: float = 6.5,
) -> Tuple[float, float]:
    """WSC asymmetric framing: 3.5s buildup before the peak + 6.5s climax/reaction after."""
    clip_len = max(7.0, min(15.0, buildup_sec + climax_sec, duration_sec)) if duration_sec >= 7.0 else max(0.5, duration_sec)
    start = max(0.0, peak_sec - buildup_sec)
    if start + clip_len > duration_sec:
        start = max(0.0, duration_sec - clip_len)
    end = min(duration_sec, start + clip_len)
    return round(start, 2), round(end, 2)


def _window_tiou(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    inter = max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
    union = max(a[1], b[1]) - min(a[0], b[0])
    return inter / union if union > 0 else 0.0


def build_wsc_candidate_windows(
    duration_sec: float,
    timeline_blocks: List[TimelineBlock],
    utterances: List[SpeechUtterance],
    loudness_peaks: List[Tuple[float, float]],
    loudness_jumps: List[Tuple[float, float]],
    scene_changes: List[Tuple[float, float]],
    yamnet_events: Optional[Dict[str, Any]] = None,
    sound_moments: Optional[List[Tuple[float, float]]] = None,
    max_clips: int = 3,
) -> List[CandidateWindow]:
    """Build 6-8 diverse narrative candidate windows using signal-specific WSC framing rules."""
    from adapters import yamnet_adapter

    if duration_sec < 7.0:
        raise ValueError(f"Footage duration {duration_sec:.2f}s is shorter than minimum 7s clip length")

    if max_clips == 1 and 7.0 <= duration_sec <= 15.0:
        end = round(duration_sec, 2)
        return [
            CandidateWindow(
                window_id="w1",
                start_sec=0.0,
                end_sec=end,
                source_signal="speech" if utterances else "grid",
                signal_strength=100.0,
                trigger_source="FULL_PHRASE",
                reason_tag="ARTIST_SPEECH",
                title=_signal_title("speech", 0.0),
                transcript_snippet=" ".join(u.text for u in utterances),
                audio_summary=yamnet_adapter.summarize_window_audio(yamnet_events, 0.0, end),
            )
        ]

    pool: List[CandidateWindow] = []
    counter = 0

    def _next_id() -> str:
        nonlocal counter
        counter += 1
        return f"w{counter}"

    # 1. Speech utterances (Deepgram primary, YAMNet ARTIST_SPEECH fallback)
    if utterances:
        ranked_utts = sorted(
            utterances,
            key=lambda u: (1 if u.word_count >= 2 else 0, u.word_count, u.words_per_sec),
            reverse=True,
        )
        for utt in ranked_utts[:3]:
            s, e = frame_speech_utterance(utt, duration_sec)
            pool.append(
                CandidateWindow(
                    window_id=_next_id(),
                    start_sec=s,
                    end_sec=e,
                    source_signal="speech",
                    signal_strength=50.0 + min(30.0, float(utt.word_count)),
                    trigger_source="SPEECH_UTTERANCE",
                    reason_tag="ARTIST_SPEECH",
                    title=_signal_title("speech", s),
                    transcript_snippet=utt.text,
                    audio_summary=yamnet_adapter.summarize_window_audio(yamnet_events, s, e),
                )
            )
    elif yamnet_events and yamnet_events.get("available"):
        for t_sec, score in (yamnet_events.get("peaks") or {}).get("ARTIST_SPEECH", [])[:2]:
            s, e = _clamp_window(float(t_sec), 10.0, duration_sec)
            pool.append(
                CandidateWindow(
                    window_id=_next_id(),
                    start_sec=s,
                    end_sec=e,
                    source_signal="speech",
                    signal_strength=35.0 + float(score) * 15.0,
                    trigger_source="SPEECH_UTTERANCE",
                    reason_tag="ARTIST_SPEECH",
                    title=_signal_title("speech", s),
                    audio_summary=yamnet_adapter.summarize_window_audio(yamnet_events, s, e),
                )
            )

    # 2. Loudness contrast jumps (quiet buildup -> climax drop)
    for t_sec, delta in loudness_jumps[:2]:
        s, e = frame_buildup_climax(float(t_sec), duration_sec)
        pool.append(
            CandidateWindow(
                window_id=_next_id(),
                start_sec=s,
                end_sec=e,
                source_signal="loudness",
                signal_strength=40.0 + min(30.0, float(delta)),
                trigger_source="LOUDNESS_DROP",
                loudness_delta=float(delta),
                reason_tag="CHORUS_DROP",
                title=_signal_title("loudness", s),
                audio_summary=yamnet_adapter.summarize_window_audio(yamnet_events, s, e),
            )
        )

    # 3. YAMNet crowd/fireworks/music-drop peaks
    if yamnet_events and yamnet_events.get("available"):
        peaks_by_cat = yamnet_events.get("peaks") or {}
        cat_map: List[Tuple[str, str, ClipReasonTag]] = [
            ("CROWD_PEAK", "YAMNET_CHEERING", "CROWD_PEAK"),
            ("FIREWORKS", "YAMNET_FIREWORKS", "FIREWORKS"),
            ("MUSIC_DROP", "YAMNET_MUSIC_DROP", "CHORUS_DROP"),
        ]
        for cat, trig, tag in cat_map:
            for t_sec, score in peaks_by_cat.get(cat, [])[:2]:
                s, e = frame_buildup_climax(float(t_sec), duration_sec)
                pool.append(
                    CandidateWindow(
                        window_id=_next_id(),
                        start_sec=s,
                        end_sec=e,
                        source_signal="yamnet",
                        signal_strength=30.0 + float(score) * 20.0,
                        trigger_source=trig,
                        reason_tag=tag,
                        title=_signal_title("yamnet", s),
                        audio_summary=yamnet_adapter.summarize_window_audio(yamnet_events, s, e),
                    )
                )

    # 4. Scene cuts (visual transitions)
    for t_sec, score in scene_changes[:2]:
        s, e = _clamp_window(float(t_sec) + 1.5, 10.0, duration_sec)
        pool.append(
            CandidateWindow(
                window_id=_next_id(),
                start_sec=s,
                end_sec=e,
                source_signal="scene",
                signal_strength=22.0 + min(20.0, float(score) * 0.3),
                trigger_source="SCENE_CUT",
                reason_tag="ARTIST_MOMENT",
                title=_signal_title("scene", s),
                audio_summary=yamnet_adapter.summarize_window_audio(yamnet_events, s, e),
            )
        )

    # 5. Quiet / calm coverage blocks (ensure calm artist/fan/sponsor moments aren't starved)
    lufs_blocks = [b for b in timeline_blocks if b.loudness_lufs is not None and b.loudness_lufs > -60.0]
    quiet_blocks: List[TimelineBlock] = []
    if lufs_blocks:
        med_lufs = median(b.loudness_lufs for b in lufs_blocks if b.loudness_lufs is not None)
        quiet_blocks = sorted(
            [b for b in lufs_blocks if b.loudness_lufs is not None and b.loudness_lufs <= med_lufs],
            key=lambda b: (
                -(1 if b.speech_word_count > 0 or b.scene_cut_count > 0 else 0),
                b.loudness_lufs or 0.0,
            ),
        )
    elif timeline_blocks:
        mid_b = timeline_blocks[len(timeline_blocks) // 2]
        quiet_blocks = [mid_b]

    for qb in quiet_blocks[:2]:
        s, e = _clamp_window((qb.start_sec + qb.end_sec) / 2.0, 10.0, duration_sec)
        pool.append(
            CandidateWindow(
                window_id=_next_id(),
                start_sec=s,
                end_sec=e,
                source_signal="quiet",
                signal_strength=20.0 + (5.0 if qb.speech_word_count > 0 else 0.0) + (3.0 if qb.scene_cut_count > 0 else 0.0),
                trigger_source="QUIET_MOMENT",
                reason_tag="HUMAN_CONNECTION",
                title=_signal_title("quiet", s),
                transcript_snippet=qb.speech_text,
                audio_summary=yamnet_adapter.summarize_window_audio(yamnet_events, s, e),
            )
        )

    # 6. Peak loudness + sound.py + timeline grid fallback
    for t_sec, strength in sound_moments or []:
        s, e = frame_buildup_climax(float(t_sec), duration_sec)
        pool.append(
            CandidateWindow(
                window_id=_next_id(),
                start_sec=s,
                end_sec=e,
                source_signal="sound",
                signal_strength=25.0 + float(strength),
                trigger_source="YAMNET_CHEERING",
                reason_tag="CROWD_PEAK",
                title=_signal_title("sound", s),
                audio_summary=yamnet_adapter.summarize_window_audio(yamnet_events, s, e),
            )
        )

    for t_sec, lufs in loudness_peaks[:3]:
        s, e = frame_buildup_climax(float(t_sec), duration_sec)
        pool.append(
            CandidateWindow(
                window_id=_next_id(),
                start_sec=s,
                end_sec=e,
                source_signal="loudness",
                signal_strength=max(5.0, 30.0 + float(lufs)),
                trigger_source="LOUDNESS_PEAK",
                reason_tag="CROWD_PEAK",
                title=_signal_title("loudness", s),
                audio_summary=yamnet_adapter.summarize_window_audio(yamnet_events, s, e),
            )
        )

    grid_count = max(4, min(6, int(duration_sec // 8) or 4))
    step = duration_sec / grid_count
    for i in range(grid_count):
        mid = (i + 0.5) * step
        s, e = _clamp_window(mid, 10.0, duration_sec)
        pool.append(
            CandidateWindow(
                window_id=_next_id(),
                start_sec=s,
                end_sec=e,
                source_signal="grid",
                signal_strength=1.0,
                trigger_source="GRID",
                reason_tag="CROWD_PEAK",
                title=_signal_title("grid", s),
                audio_summary=yamnet_adapter.summarize_window_audio(yamnet_events, s, e),
            )
        )

    # Deduplicate (tIoU > 0.65) while protecting at least 1 speech & 1 quiet/visual candidate
    deduped: List[CandidateWindow] = []

    def _accept(cand: CandidateWindow) -> bool:
        span = (cand.start_sec, cand.end_sec)
        if any(_window_tiou(span, (ex.start_sec, ex.end_sec)) > 0.65 for ex in deduped):
            return False
        cand.window_id = f"w{len(deduped) + 1}"
        deduped.append(cand)
        return True

    speech_pool = [c for c in pool if c.trigger_source == "SPEECH_UTTERANCE"]
    quiet_vis_pool = [c for c in pool if c.trigger_source in ("QUIET_MOMENT", "SCENE_CUT")]

    if speech_pool:
        _accept(speech_pool[0])
    for qv in quiet_vis_pool:
        if _accept(qv):
            break

    for cand in pool:
        if cand in deduped:
            continue
        _accept(cand)
        if len(deduped) >= 8:
            break

    return deduped


def build_candidate_windows(
    duration_sec: float,
    loudness_peaks: List[Tuple[float, float]],
    scene_changes: List[Tuple[float, float]],
    clip_len: float = 10.0,
    max_clips: int = 3,
    yamnet_events: Optional[Dict[str, Any]] = None,
    sound_moments: Optional[List[Tuple[float, float]]] = None,
) -> List[CandidateWindow]:
    """Combine YAMNet audio events, recognised sounds, loudness peaks, scene changes, and full-video grid into candidates.

    When 7.0 <= duration_sec <= 15.0 and max_clips == 1 (e.g. live phrase cuts),
    preserve the full [0.0, duration_sec] window uncut.
    """
    from adapters import yamnet_adapter

    if duration_sec < 7.0:
        raise ValueError(f"Footage duration {duration_sec:.2f}s is shorter than minimum 7s clip length")

    if max_clips == 1 and 7.0 <= duration_sec <= 15.0:
        end = round(duration_sec, 2)
        return [
            CandidateWindow(
                window_id="w1",
                start_sec=0.0,
                end_sec=end,
                source_signal="grid",
                signal_strength=1.0,
                trigger_source="FULL_PHRASE",
                reason_tag="ARTIST_SPEECH",
                title=_signal_title("grid", 0.0),
                audio_summary=yamnet_adapter.summarize_window_audio(yamnet_events, 0.0, end),
            )
        ]

    target_len = max(7.0, min(15.0, clip_len))
    raw_points: List[Tuple[float, str, float, ClipReasonTag]] = []

    if yamnet_events and yamnet_events.get("available"):
        peaks_by_cat = yamnet_events.get("peaks") or {}
        for cat in ("CROWD_PEAK", "FIREWORKS", "ARTIST_SPEECH"):
            tag: ClipReasonTag = cat  # type: ignore[assignment]
            for t_sec, score in peaks_by_cat.get(cat, [])[:3]:
                raw_points.append((float(t_sec), "yamnet", 10.0 + float(score) * 10.0, tag))

    for t_sec, strength in sound_moments or []:
        raw_points.append((float(t_sec), "sound", float(strength), "CROWD_PEAK"))

    for t_sec, lufs in loudness_peaks[:4]:
        raw_points.append((t_sec, "loudness", max(0.1, lufs + 60.0), "CROWD_PEAK"))

    for t_sec, score in scene_changes[:4]:
        raw_points.append((t_sec + 1.5, "scene", score, "CROWD_PEAK"))

    # Full-footage evenly spaced scan points (guarantees coverage across the entire timeline)
    grid_count = max(4, min(8, int(duration_sec // 6) or 4))
    step = duration_sec / grid_count
    for i in range(grid_count):
        mid = (i + 0.5) * step
        raw_points.append((mid, "grid", 1.0, "CROWD_PEAK"))

    candidates: List[CandidateWindow] = []
    for t_sec, source, strength, default_tag in raw_points:
        s, e = _clamp_window(t_sec, target_len, duration_sec)
        mid = (s + e) / 2.0
        if any(abs(mid - (c.start_sec + c.end_sec) / 2.0) < 4.5 for c in candidates):
            continue
        wid = f"w{len(candidates) + 1}"
        candidates.append(
            CandidateWindow(
                window_id=wid,
                start_sec=s,
                end_sec=e,
                source_signal=source,
                signal_strength=strength,
                reason_tag=default_tag,
                title=_signal_title(source, s),
                audio_summary=yamnet_adapter.summarize_window_audio(yamnet_events, s, e),
            )
        )
        if len(candidates) >= 8:
            break

    return candidates


def _extract_frame_sync(video_path: Path, timestamp_sec: float, out_jpg: Path) -> bool:
    config.ensure_ffmpeg_on_path()
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{max(0.0, timestamp_sec):.2f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(out_jpg),
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    return proc.returncode == 0 and out_jpg.exists() and out_jpg.stat().st_size > 0


def _overlaps(a: CandidateWindow, b: CandidateWindow, min_gap: float = 0.05) -> bool:
    return not (a.end_sec <= b.start_sec + min_gap or b.end_sec <= a.start_sec + min_gap)


def _diversity_bucket(cand: CandidateWindow) -> str:
    """Group clip categories into narrative/signal buckets for diversity protection."""
    if cand.reason_tag == "ARTIST_SPEECH" or cand.trigger_source == "SPEECH_UTTERANCE":
        return "speech"
    if cand.reason_tag in ("FIREWORKS",):
        return "fireworks"
    if cand.reason_tag in ("ARTIST_MOMENT", "HUMAN_CONNECTION", "MEME_POTENTIAL") or cand.trigger_source in ("QUIET_MOMENT", "SCENE_CUT"):
        return "narrative"
    return "energy"


def select_non_overlapping(
    candidates: List[CandidateWindow],
    max_clips: int,
    duration_sec: float,
    mode: ClipMode,
    backfill: bool = True,
    enforce_diversity: bool = False,
) -> List[CandidateWindow]:
    """Pick up to max_clips non-overlapping 7-15s windows, prioritizing Sponsor logos or multimodal diversity."""
    if backfill:
        active_pool = [c for c in candidates if c.keep] or list(candidates)
    else:
        active_pool = [c for c in candidates if c.keep]
        if not active_pool:
            return []

    if mode == "SPONSOR":
        ordered = sorted(
            active_pool,
            key=lambda c: (
                1 if c.has_logo else 0,
                1 if c.reason_tag == "SPONSOR_VISIBLE" else 0,
                1 if c.selected_rank is not None else 0,
                -(c.selected_rank or 999),
                c.signal_strength,
            ),
            reverse=True,
        )
    elif enforce_diversity:
        ordered = sorted(
            active_pool,
            key=lambda c: (
                1 if c.selected_rank is not None else 0,
                -(c.selected_rank or 999),
                1 if (c.trigger_source == "SPEECH_UTTERANCE" or c.reason_tag == "ARTIST_SPEECH") else 0,
                1 if c.trigger_source in ("LOUDNESS_DROP", "YAMNET_FIREWORKS") else 0,
                1 if c.heard in sound.SPECIAL else 0,
                1 if c.source_signal != "grid" else 0,
                c.signal_strength,
            ),
            reverse=True,
        )
    else:
        ordered = sorted(
            active_pool,
            key=lambda c: (
                1 if c.heard in sound.SPECIAL else 0,
                1 if c.source_signal != "grid" else 0,
                c.signal_strength,
            ),
            reverse=True,
        )

    chosen: List[CandidateWindow] = []
    if enforce_diversity and mode != "SPONSOR" and max_clips >= 2:
        chosen_tags: set[str] = set()
        chosen_buckets: set[str] = set()
        remaining = list(ordered)
        while remaining and len(chosen) < max_clips:
            non_overlapping = [c for c in remaining if not any(_overlaps(c, ex) for ex in chosen)]
            if not non_overlapping:
                break
            top = non_overlapping[0]
            pick = top

            # Protect diversity: don't take a redundant energy/crowd tag if a non-overlapping
            # speech or distinct visual/narrative candidate is available.
            if top.reason_tag in chosen_tags or (
                _diversity_bucket(top) == "energy"
                and "energy" in chosen_buckets
                and any(_diversity_bucket(alt) in ("speech", "narrative", "fireworks") for alt in non_overlapping[1:])
            ):
                distinct = [
                    alt
                    for alt in non_overlapping[1:]
                    if alt.reason_tag not in chosen_tags
                    and alt.source_signal != "grid"
                    and (
                        _diversity_bucket(alt) != _diversity_bucket(top)
                        or _diversity_bucket(alt) != "energy"
                    )
                ]
                speech_first = [alt for alt in distinct if _diversity_bucket(alt) == "speech"]
                if speech_first and "speech" not in chosen_buckets:
                    pick = speech_first[0]
                elif distinct:
                    pick = distinct[0]

            chosen.append(pick)
            chosen_tags.add(pick.reason_tag)
            chosen_buckets.add(_diversity_bucket(pick))
            remaining.remove(pick)
    else:
        for cand in ordered:
            if any(_overlaps(cand, existing) for existing in chosen):
                continue
            chosen.append(cand)
            if len(chosen) >= max_clips:
                break

    if len(chosen) < max_clips and backfill:
        # Fallback to real signal candidates marked keep=False only if keep=True alone yielded < max_clips
        for cand in candidates:
            if cand in chosen or any(_overlaps(cand, existing) for existing in chosen):
                continue
            chosen.append(cand)
            if len(chosen) >= max_clips:
                return chosen

    if len(chosen) >= max_clips or not backfill:
        return chosen

    # Deterministic non-overlapping backfill across actual open timeline gaps >= 7.0s
    slot_len = max(7.0, min(11.0, duration_sec / max(1, max_clips)))
    ordered_chosen = sorted(chosen, key=lambda c: c.start_sec)
    gaps: List[Tuple[float, float]] = []
    cur = 0.0
    for c in ordered_chosen:
        if c.start_sec - cur >= 7.1:
            gaps.append((cur + (0.05 if cur > 0 else 0.0), c.start_sec - 0.05))
        cur = max(cur, c.end_sec)
    if duration_sec - cur >= 7.1:
        gaps.append((cur + (0.05 if cur > 0 else 0.0), duration_sec))

    for gs, ge in gaps:
        pos = gs
        while len(chosen) < max_clips and pos + 7.0 <= ge:
            end = min(ge, pos + slot_len)
            if end - pos < 7.0:
                break
            extra = CandidateWindow(
                window_id=f"bf_{len(chosen) + 1}",
                start_sec=round(pos, 2),
                end_sec=round(end, 2),
                source_signal="grid",
                signal_strength=0.5,
                reason_tag="CROWD_PEAK",
                title=_signal_title("grid", pos),
            )
            if not any(_overlaps(extra, existing) for existing in chosen):
                chosen.append(extra)
            pos = end + 0.1

    return chosen


def _resolve_sponsor_logo(sponsor_logo_path_str: Optional[str], brand_name: Optional[str]) -> Optional[Path]:
    del brand_name
    if sponsor_logo_path_str:
        p = config.resolve_media_path(sponsor_logo_path_str)
        if p.exists():
            return p
    return None


async def generate_clips(req) -> List[EventClip]:
    """Handle POST /clips: 2s block-wise multi-signal index, WSC narrative framing, Gemini fusion, 9:16. No text is put on the video."""
    global _LAST_PIPELINE_DIAGNOSTICS
    t_start = time.perf_counter()
    settings = config.get_settings()
    footage_path = config.resolve_media_path(req.footagePath)
    meta = await asyncio.to_thread(probe_footage_sync, footage_path)

    # A short recording with one clip is a moment somebody already chose (a phrase they said): keep it whole.
    already_chosen = req.maxClips == 1 and 7.0 <= meta.duration_sec <= 15.0
    highlights = req.mode == "HIGHLIGHTS" and not already_chosen
    work_dir = settings.uploads_dir / "clips" / "_work" / req.footage.id
    brand_name = (req.brandName or "Sponsor").strip() or "Sponsor"
    sponsor_logo_path = _resolve_sponsor_logo(req.sponsorLogoPath, req.brandName)

    words: List[Any] = []
    utterances: List[SpeechUtterance] = []
    timeline_blocks: List[TimelineBlock] = []
    loudness_jumps: List[Tuple[float, float]] = []
    yamnet_events: Optional[Dict[str, Any]] = None
    heard: sound.Heard = []
    candidates: List[CandidateWindow] = []
    watched: Optional[List[CandidateWindow]] = None
    deepgram_cost_usd = 0.0
    gemini_cost_usd = 0.0
    gemini_before_cost = 0.0
    wsc_fusion_active = False

    if not settings.mock_ai and settings.gemini_api_key:
        from adapters import gemini_adapter as _ga_cost

        gemini_before_cost = float(_ga_cost.get_usage_telemetry().get("cost_usd", 0.0) or 0.0)

    if settings.mock_ai:
        loudness_peaks, scene_changes, heard = await asyncio.gather(
            asyncio.to_thread(detect_loudness_peaks_sync, footage_path, meta.has_audio),
            asyncio.to_thread(detect_scene_changes_sync, footage_path),
            asyncio.to_thread(sound.listen, footage_path) if meta.has_audio else asyncio.sleep(0, []),
        )
        candidates = build_candidate_windows(
            duration_sec=meta.duration_sec,
            loudness_peaks=loudness_peaks,
            scene_changes=scene_changes,
            max_clips=req.maxClips,
            yamnet_events=None,
            sound_moments=sound.special_moments(heard),
        )
    else:
        from adapters import gemini_adapter, yamnet_adapter

        use_watch = settings.clips_use_watch
        if use_watch and not already_chosen and settings.gemini_api_key:
            yamnet_events, heard = await asyncio.gather(
                asyncio.to_thread(yamnet_adapter.detect_audio_events_sync, footage_path),
                asyncio.to_thread(sound.listen, footage_path) if meta.has_audio else asyncio.sleep(0, []),
            )
            watched, watch_dg_cost = await _watch(
                footage_path,
                meta,
                heard,
                work_dir,
                req.maxClips,
                yamnet_events=yamnet_events,
                mode=req.mode,
                brand_name=brand_name,
            )
            deepgram_cost_usd += watch_dg_cost

        if watched is not None:
            candidates = watched
            wsc_fusion_active = False
        else:
            speech_key = (str(footage_path), footage_path.stat().st_mtime_ns) if meta.has_audio else None
            run_stt_in_stage1 = (not already_chosen) and (
                req.mode != "SPONSOR" or (speech_key in _SPEECH_CACHE)
            )
            loud_task = asyncio.to_thread(detect_loudness_timeline_sync, footage_path, meta.has_audio)
            scene_task = asyncio.to_thread(detect_scene_events_sync, footage_path)
            yamnet_task = (
                asyncio.sleep(0, yamnet_events)
                if yamnet_events is not None
                else (
                    asyncio.to_thread(yamnet_adapter.detect_audio_events_sync, footage_path)
                    if not already_chosen
                    else asyncio.sleep(0, {"available": False, "peaks": {}, "timeline": []})
                )
            )
            sound_task = (
                asyncio.sleep(0, heard)
                if heard
                else (asyncio.to_thread(sound.listen, footage_path) if meta.has_audio else asyncio.sleep(0, []))
            )
            stt_task = (
                _spoken_words_with_cost(footage_path, meta.has_audio)
                if run_stt_in_stage1
                else asyncio.sleep(0, ([], 0.0))
            )

            (loudness_peaks, loudness_jumps, bin_lufs), (scene_changes, all_scenes), yamnet_events, heard, (words, wsc_dg_cost) = await asyncio.gather(
                loud_task,
                scene_task,
                yamnet_task,
                sound_task,
                stt_task,
            )
            deepgram_cost_usd += wsc_dg_cost

            utterances = group_utterances(words)
            timeline_blocks = build_timeline_blocks(
                duration_sec=meta.duration_sec,
                bin_sec=2.0,
                bin_lufs=bin_lufs,
                scene_events=all_scenes,
                yamnet_events=yamnet_events,
                words=words,
            )
            wsc_fusion_active = not already_chosen
            candidates = build_wsc_candidate_windows(
                duration_sec=meta.duration_sec,
                timeline_blocks=timeline_blocks,
                utterances=utterances,
                loudness_peaks=loudness_peaks,
                loudness_jumps=loudness_jumps,
                scene_changes=scene_changes,
                yamnet_events=yamnet_events,
                sound_moments=sound.special_moments(heard),
                max_clips=req.maxClips,
            )

    if watched is None:
        for cand in candidates:
            cand.heard = sound.main_sound(heard, cand.start_sec, cand.end_sec)
            cand.title = _signal_title(cand.source_signal, cand.start_sec, cand.heard)
            if cand.heard == "Fireworks":
                cand.reason_tag = "FIREWORKS"
            cand.reason = _signal_reason(cand)
            if words and not cand.transcript_snippet:
                snippet, rel_words = _to_clip_relative_words(words, cand.start_sec, cand.end_sec)
                cand.transcript_snippet = snippet or ""
                cand.transcript_words = rel_words
            elif words and not cand.transcript_words:
                _, rel_words = _to_clip_relative_words(words, cand.start_sec, cand.end_sec)
                cand.transcript_words = rel_words

        if highlights and heard and settings.mock_ai:
            # In fast mock mode without AI words/blocks, drop plain talking / empty grid clips.
            candidates = [c for c in candidates if c.heard != "Talking" and (c.heard or c.source_signal != "grid")]

    if not candidates:
        return []

    # Extract representative frame(s) per candidate (up to 2 frames — buildup + climax — capped at 12 total)
    if watched is None:
        max_two_count = max(0, 12 - len(candidates))
        for idx, cand in enumerate(candidates):
            dur = max(0.5, cand.end_sec - cand.start_sec)
            if not settings.mock_ai and idx < max_two_count and dur >= 4.0:
                if cand.trigger_source in ("LOUDNESS_DROP", "YAMNET_CHEERING", "YAMNET_FIREWORKS", "YAMNET_MUSIC_DROP", "LOUDNESS_PEAK"):
                    offsets = (0.22, 0.65)
                else:
                    offsets = (0.30, 0.72)
                for f_idx, frac in enumerate(offsets):
                    fpath = work_dir / f"cand_{idx}_{f_idx}.jpg"
                    ok = await asyncio.to_thread(_extract_frame_sync, footage_path, cand.start_sec + dur * frac, fpath)
                    if ok:
                        cand.frame_paths.append(fpath)
                if cand.frame_paths:
                    cand.frame_path = cand.frame_paths[-1]
            else:
                mid = (cand.start_sec + cand.end_sec) / 2.0
                fpath = work_dir / f"cand_{idx}.jpg"
                ok = await asyncio.to_thread(_extract_frame_sync, footage_path, mid, fpath)
                if ok:
                    cand.frame_path = fpath
                    cand.frame_paths = [fpath]

    gemini_decided = False

    if watched is not None:
        gemini_decided = True  # Gemini has already seen the recording and chosen the moments
    if settings.mock_ai:
        # Deterministic mock enrichment (MOCK_AI=true only)
        if req.mode == "SPONSOR" and candidates:
            candidates[0].reason_tag = "SPONSOR_VISIBLE"
            candidates[0].title = f"{brand_name} logo (test mode)"
            candidates[0].reason = _clamp_reason(
                f"Offline test spotlight for {brand_name} sponsor showcase window."
            )
            # Known demo banner region for deterministic offline mock validation
            candidates[0].has_logo = True
            candidates[0].logo_box = (541, 14, 715, 237)
            dur0 = max(1.0, candidates[0].end_sec - candidates[0].start_sec)
            candidates[0].raw_brand_keyframes = [
                (0.5, [{"label": brand_name, "confidence": 0.95, "box2d": (541, 14, 715, 237), "isCompetitor": False}]),
                (
                    round(max(1.0, dur0 - 0.5), 2),
                    [{"label": brand_name, "confidence": 0.94, "box2d": (541, 20, 715, 243), "isCompetitor": False}],
                ),
            ]
    elif not settings.gemini_api_key:
        logger.warning("MOCK_AI=false but GEMINI_API_KEY is not configured; using signal-based windows without AI tags")
    else:
        from adapters import gemini_adapter

        # 1. In SPONSOR mode, locate target sponsor logo on candidate frames first
        if req.mode == "SPONSOR":
            sem = asyncio.Semaphore(4)

            async def _check_logo(cand: CandidateWindow) -> None:
                check_frames = cand.frame_paths or ([cand.frame_path] if cand.frame_path else [])
                if not check_frames:
                    return
                async with sem:
                    for fp in check_frames:
                        try:
                            res = await gemini_adapter.audit_single_frame(
                                frame_path=fp,
                                target_brand=brand_name,
                                reference_logo_path=sponsor_logo_path,
                                block_hate_speech=False,
                            )
                            target_boxes = [d for d in res.detections if not d.isCompetitor]
                            if target_boxes:
                                best_box = max(target_boxes, key=lambda d: d.screenAreaPct)
                                cand.has_logo = True
                                cand.logo_box = best_box.box2d
                                cand.reason_tag = "SPONSOR_VISIBLE"
                                cand.title = f"{brand_name} sponsor spotlight"
                                cand.reason = f"The {brand_name} logo is on screen."
                                break
                        except Exception as exc:
                            logger.warning("Sponsor frame scan failed on %s: %s", cand.window_id, exc)

            await asyncio.gather(*[_check_logo(c) for c in candidates])

        # 2. Categorical reasonTag + title enrichment (never numeric scores). Sponsor clips are already named after the logo.
        describe = req.mode != "SPONSOR"
        words = []
        if describe and not words:
            words, extra_dg_cost = await _spoken_words_with_cost(footage_path, meta.has_audio)
            deepgram_cost_usd += extra_dg_cost
            for cand in candidates:
                snippet, rel_words = _to_clip_relative_words(words, cand.start_sec, cand.end_sec)
                cand.transcript_snippet = snippet or ""
                cand.transcript_words = rel_words

        try:
            payload = [
                {
                    "windowId": c.window_id,
                    "startSec": c.start_sec,
                    "endSec": c.end_sec,
                    "triggerSource": c.trigger_source or _SIGNAL_TITLES.get(c.source_signal, "Moment"),
                    "loudnessDelta": c.loudness_delta,
                    "transcript": c.transcript_snippet
                    or " ".join(
                        str(w.word).strip() for w in words if float(w.end) > c.start_sec and float(w.start) < c.end_sec
                    ).strip(),
                    "audioSummary": c.audio_summary,
                    "signal": _SIGNAL_TITLES.get(c.source_signal, "Moment"),
                    "sound": c.heard,
                    "framePaths": [str(fp) for fp in (c.frame_paths or ([c.frame_path] if c.frame_path else []))[:2]],
                }
                for c in candidates
            ]
            tagged = (
                await gemini_adapter.classify_clip_candidates(
                    candidates=payload,
                    mode=req.mode,
                    brand_name=req.brandName,
                    sponsor_logo_path=sponsor_logo_path,
                    max_clips=req.maxClips,
                )
                if describe
                else []
            )
            if tagged:
                gemini_decided = True
            by_id: Dict[str, Dict[str, Any]] = {str(item.get("windowId")): item for item in tagged}
            for c in candidates:
                info = by_id.get(c.window_id)
                if not info:
                    continue
                c.reason_tag = info.get("reasonTag", c.reason_tag)
                c.title = (info.get("title") or c.title).strip() or c.title
                ai_reason = (info.get("reason") or "").strip()
                if ai_reason:
                    c.reason = ai_reason
                rank_val = info.get("selectedRank")
                c.selected_rank = int(rank_val) if isinstance(rank_val, int) else None
                c.keep = bool(info.get("keep", True))
        except Exception as exc:
            logger.warning("Gemini classify_clip_candidates failed, using signal-only tags: %s", exc)

    allow_backfill = (not highlights) or (wsc_fusion_active and not gemini_decided)
    chosen = (
        candidates[: req.maxClips]
        if watched is not None
        else select_non_overlapping(
            candidates=candidates,
            max_clips=req.maxClips,
            duration_sec=meta.duration_sec,
            mode=req.mode,
            backfill=allow_backfill,
            enforce_diversity=wsc_fusion_active,
        )
    )

    aspect: AspectRatio = req.aspectRatio
    burn_boxes_live = os.getenv("CLIPS_BURN_TRACKED_BOXES", "").strip().lower() == "true"
    already_target_aspect = reframe.aspect_ratio_matches(meta.width, meta.height, aspect, tolerance=0.05)
    skip_framing_scan = already_target_aspect and req.mode != "SPONSOR" and not burn_boxes_live

    # Dynamic pan-and-scan brand & subject tracking across chosen clips (0.5 Hz default via FRAMING_SCAN_HZ)
    if chosen and not settings.mock_ai and settings.gemini_api_key and not skip_framing_scan:
        scan_hz = settings.framing_scan_hz

        async def _detect_framing(cand_idx: int, cand: CandidateWindow) -> None:
            kfs, raw_brands, logo_box, subj_box = await _scan_window_framing(
                footage_path=footage_path,
                start_sec=cand.start_sec,
                end_sec=cand.end_sec,
                work_dir=work_dir,
                prefix=f"reframe_{cand_idx}",
                target_brand=brand_name if req.mode == "SPONSOR" else None,
                scan_hz=scan_hz,
                max_frames_cap=10,
            )
            cand.framing_keyframes = kfs
            cand.raw_brand_keyframes = raw_brands
            if logo_box and cand.logo_box is None:
                cand.logo_box = logo_box
            elif subj_box and cand.subject_box is None:
                cand.subject_box = subj_box

        await asyncio.gather(*[_detect_framing(i, c) for i, c in enumerate(chosen)])

    if not settings.mock_ai and settings.gemini_api_key:
        from adapters import gemini_adapter as _ga_cost

        gemini_after_cost = float(_ga_cost.get_usage_telemetry().get("cost_usd", 0.0) or 0.0)
        gemini_cost_usd = max(0.0, gemini_after_cost - gemini_before_cost)

    clips_dir = settings.uploads_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    out_clips: List[EventClip] = []

    for idx, cand in enumerate(chosen):
        clip_id = f"clip_{req.footage.id}_{req.mode.lower()}_{idx + 1}"
        clean_path = clips_dir / f"{clip_id}_clean.mp4"
        final_path = clips_dir / f"{clip_id}.mp4"

        plan = reframe.choose_dynamic_reframe_plan(
            src_w=meta.width,
            src_h=meta.height,
            aspect_ratio=aspect,
            mode=req.mode,
            keyframes=cand.framing_keyframes or None,
            logo_box=cand.logo_box,
            subject_box=cand.subject_box,
        )
        async with render.clip_files_lock(clip_id):
            await reframe.render_reframed_clip(
                footage_path=footage_path,
                start_sec=cand.start_sec,
                end_sec=cand.end_sec,
                out_clean_path=clean_path,
                plan=plan,
                has_audio=meta.has_audio,
            )

            if req.mode == "SPONSOR":
                plan = await reframe.recheck_exported_sponsor_logo(
                    footage_path=footage_path,
                    start_sec=cand.start_sec,
                    end_sec=cand.end_sec,
                    out_clean_path=clean_path,
                    plan=plan,
                    brand_name=brand_name,
                    sponsor_logo_path=sponsor_logo_path,
                    has_audio=meta.has_audio,
                )

            render.write_clean_meta(
                clean_path,
                cand.start_sec,
                cand.end_sec,
                aspect,
                plan.method,
                reframe_geometry=plan.geometry,
            )
            effective_hook = cand.hook_text if settings.clips_auto_hook else None

            await render.burn_hook_overlay(
                clean_clip_path=clean_path,
                out_path=final_path,
                hook_text=effective_hook,  # empty by default unless CLIPS_AUTO_HOOK=true; brand adds text via /render-clip
            )

        if burn_boxes_live and not settings.mock_ai and settings.gemini_api_key:
            from adapters import gemini_adapter

            clip_dur = max(0.5, cand.end_sec - cand.start_sec)
            out_kfs: List[Tuple[float, List[Any]]] = []
            sem_out = asyncio.Semaphore(6)

            async def _scan_exported(t_rel: float, j_idx: int) -> Tuple[float, List[Any]]:
                fp = work_dir / f"outbox_{idx}_{j_idx}.jpg"
                ok = await asyncio.to_thread(_extract_frame_sync, final_path, t_rel, fp)
                if not ok:
                    return t_rel, []
                async with sem_out:
                    try:
                        res = await gemini_adapter.audit_single_frame(
                            frame_path=fp,
                            target_brand="any visible brand, sponsor, product, or festival logo (set label to exact brand)",
                            reference_logo_path=None,
                            block_hate_speech=False,
                        )
                        return t_rel, list(res.detections)
                    except Exception:
                        return t_rel, []

            ts_list = [round(t_c, 2) for t_c in [0.5 + k for k in range(int(clip_dur))] if t_c < clip_dur - 0.15]
            if not ts_list:
                ts_list = [round(clip_dur / 2.0, 2)]
            out_kfs = await asyncio.gather(*[_scan_exported(t_r, j) for j, t_r in enumerate(ts_list)])
            if any(dets for _, dets in out_kfs):
                boxed_tmp = clips_dir / f"{clip_id}_boxed.mp4"
                await render.render_tracked_boxes_overlay(final_path, boxed_tmp, out_kfs, fps=20.0)
                boxed_tmp.replace(final_path)

        tracked_boxes = render.build_tracked_box_samples(cand.raw_brand_keyframes)
        out_clips.append(
            EventClip(
                id=clip_id,
                campaignId=req.footage.campaignId,
                footageId=req.footage.id,
                title=cand.title,
                mode=req.mode,
                reasonTag=cand.reason_tag,
                startSec=cand.start_sec,
                endSec=cand.end_sec,
                hookText=effective_hook,
                reason=_clamp_reason(cand.reason or _signal_reason(cand)),
                aspectRatio=aspect,
                reframe=plan.method,
                clipUrl=config.to_media_url(final_path),
                transcriptSnippet=cand.transcript_snippet or None,
                transcriptWords=cand.transcript_words,
                trackedBoxes=tracked_boxes,
                reframeGeometry=plan.geometry,
            )
        )

    latency_ms = int((time.perf_counter() - t_start) * 1000)
    total_cost_usd = round(deepgram_cost_usd + gemini_cost_usd, 6)
    _LAST_PIPELINE_DIAGNOSTICS = {
        "mode": req.mode,
        "wsc_fusion_active": wsc_fusion_active,
        "duration_sec": meta.duration_sec,
        "timeline_blocks_count": len(timeline_blocks),
        "timeline_blocks": [
            {
                "start_sec": b.start_sec,
                "end_sec": b.end_sec,
                "loudness_lufs": b.loudness_lufs,
                "loudness_delta": b.loudness_delta,
                "scene_cut_count": b.scene_cut_count,
                "yamnet_tags": b.yamnet_tags,
                "speech_word_count": b.speech_word_count,
                "speech_text": b.speech_text,
            }
            for b in timeline_blocks
        ],
        "loudness_jumps": loudness_jumps,
        "yamnet_peaks": (yamnet_events or {}).get("peaks") or {},
        "utterances": [
            {
                "start_sec": u.start_sec,
                "end_sec": u.end_sec,
                "word_count": u.word_count,
                "text": u.text,
            }
            for u in utterances
        ],
        "selected_clips": [
            {
                "id": clip.id,
                "startSec": clip.startSec,
                "endSec": clip.endSec,
                "triggerSource": cand.trigger_source or cand.source_signal,
                "reasonTag": clip.reasonTag,
                "hookText": clip.hookText,
                "transcriptSnippet": cand.transcript_snippet,
                "audioSummary": cand.audio_summary,
                "loudnessDelta": cand.loudness_delta,
                "selectedRank": cand.selected_rank,
            }
            for clip, cand in zip(out_clips, chosen)
        ],
        "deepgram_cost_usd": round(deepgram_cost_usd, 6),
        "gemini_cost_usd": round(gemini_cost_usd, 6),
        "total_cost_usd": total_cost_usd,
        "latency_ms": latency_ms,
    }
    logger.info(
        "generate_clips complete mode=%s clips=%d latency_ms=%d deepgram_usd=%.5f gemini_usd=%.5f total_usd=%.5f",
        req.mode,
        len(out_clips),
        latency_ms,
        deepgram_cost_usd,
        gemini_cost_usd,
        total_cost_usd,
    )

    return out_clips


async def _scan_window_framing(
    footage_path: Path,
    start_sec: float,
    end_sec: float,
    work_dir: Path,
    prefix: str,
    target_brand: Optional[str],
    scan_hz: float,
    max_frames_cap: int = 10,
) -> Tuple[
    List[reframe.KeyframeTarget],
    List[Tuple[float, List[Any]]],
    Optional[Tuple[int, int, int, int]],
    Optional[Tuple[int, int, int, int]],
]:
    """Sample [start_sec, end_sec] and run Gemini framing/brand detection on extracted JPEGs."""
    from adapters import gemini_adapter

    dur = max(0.5, float(end_sec) - float(start_sec))
    max_frames = max(2, min(max_frames_cap, int(round(dur * scan_hz)) + 1))
    step_sec = 1.0 / max(0.1, scan_hz)
    rel_times: List[float] = []
    t_cur = min(0.5, dur / 2.0)
    while t_cur < dur - 0.25 and len(rel_times) < max_frames:
        rel_times.append(round(t_cur, 2))
        t_cur += step_sec
    if not rel_times:
        rel_times = [round(dur / 2.0, 2)]

    work_dir.mkdir(parents=True, exist_ok=True)
    sample_items: List[Tuple[float, Path]] = []
    for f_idx, t_rel in enumerate(rel_times):
        fp = work_dir / f"{prefix}_{f_idx}.jpg"
        ok = await asyncio.to_thread(_extract_frame_sync, footage_path, start_sec + t_rel, fp)
        if ok:
            sample_items.append((t_rel, fp))
    if not sample_items:
        return [], [], None, None

    sem = asyncio.Semaphore(6)

    async def _scan_one(t_rel: float, fp: Path) -> Tuple[float, Dict[str, Any]]:
        async with sem:
            try:
                res = await gemini_adapter.detect_clip_framing_targets(
                    frame_path=fp,
                    target_brand=target_brand,
                )
                return t_rel, res
            except Exception as exc:
                logger.warning("Framing scan failed on %s: %s", fp.name, exc)
                return t_rel, {"brands": [], "subjectBox": None}

    scanned = await asyncio.gather(*[_scan_one(t_rel, fp) for t_rel, fp in sample_items])
    scanned.sort(key=lambda item: item[0])

    kfs: List[reframe.KeyframeTarget] = []
    raw_brands: List[Tuple[float, List[Any]]] = []
    all_brand_boxes: List[Tuple[int, int, int, int]] = []
    all_subj_boxes: List[Tuple[int, int, int, int]] = []

    for t_rel, res in scanned:
        brands = res.get("brands") or []
        subj = res.get("subjectBox")
        b_boxes = tuple(b.box2d for b in brands)
        if b_boxes:
            all_brand_boxes.extend(b_boxes)
            raw_brands.append((t_rel, list(brands)))
        if subj:
            all_subj_boxes.append(subj)
        kfs.append(reframe.KeyframeTarget(t_sec=t_rel, brand_boxes=b_boxes, subject_box=subj))

    logo_box: Optional[Tuple[int, int, int, int]] = None
    subj_box: Optional[Tuple[int, int, int, int]] = None
    if all_brand_boxes:
        logo_box = (
            min(b[0] for b in all_brand_boxes),
            min(b[1] for b in all_brand_boxes),
            max(b[2] for b in all_brand_boxes),
            max(b[3] for b in all_brand_boxes),
        )
    elif all_subj_boxes:
        subj_box = (
            int(round(median(b[0] for b in all_subj_boxes))),
            int(round(median(b[1] for b in all_subj_boxes))),
            int(round(median(b[2] for b in all_subj_boxes))),
            int(round(median(b[3] for b in all_subj_boxes))),
        )
    return kfs, raw_brands, logo_box, subj_box


def _clamp_manual_span(start_sec: float, end_sec: float, duration_sec: float) -> Tuple[float, float]:
    """Clamp clip window to footage bounds and the contract clip length."""
    max_dur = max(0.5, float(duration_sec))
    start = max(0.0, min(float(start_sec), max(0.0, max_dur - MIN_CLIP_SEC)))
    end = max(start + min(MIN_CLIP_SEC, max_dur), min(float(end_sec), max_dur, start + MAX_CLIP_SEC))
    return round(start, 2), round(end, 2)


async def analyze_clip(req) -> EventClip:
    """Handle POST /analyze-clip: targeted transcript, brand/subject bbox scan, reason/tag, and dynamic reframe."""
    t_start = time.perf_counter()
    settings = config.get_settings()
    clip: EventClip = req.clip
    footage_path = config.resolve_media_path(req.footagePath)
    meta = await asyncio.to_thread(probe_footage_sync, footage_path)

    start_sec, end_sec = _clamp_manual_span(clip.startSec, clip.endSec, meta.duration_sec)
    dur = max(0.5, end_sec - start_sec)
    aspect: AspectRatio = clip.aspectRatio
    clips_dir = settings.uploads_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    work_dir = clips_dir / "_work" / f"analyze_{clip.id}_{uuid.uuid4().hex[:6]}"
    work_dir.mkdir(parents=True, exist_ok=True)

    brand_hint = (req.targetBrandName or "").strip() or None
    sponsor_logo_path = _resolve_sponsor_logo(req.sponsorLogoPath, brand_hint)
    competitors = [c.strip() for c in (req.bannedCompetitors or []) if c and c.strip()]

    transcript_snippet: Optional[str] = None
    transcript_words: List[TranscriptWord] = []
    kfs: List[reframe.KeyframeTarget] = []
    raw_brands: List[Tuple[float, List[Any]]] = []
    logo_box: Optional[Tuple[int, int, int, int]] = None
    subj_box: Optional[Tuple[int, int, int, int]] = None
    reason_tag: ClipReasonTag = clip.reasonTag
    title: str = (clip.title or "").strip() or f"Clip at {int(start_sec) // 60}:{int(start_sec) % 60:02d}"
    reason: Optional[str] = clip.reason

    if settings.mock_ai:
        brand_label = brand_hint or "VOLT"
        transcript_snippet = f"Live showcase featuring {brand_label}."
        w_mid = round(min(dur * 0.45, dur), 3)
        transcript_words = [
            TranscriptWord(word="Live", start=0.4, end=min(0.9, dur), confidence=0.96),
            TranscriptWord(word=brand_label, start=w_mid, end=min(round(w_mid + 0.6, 3), dur), confidence=0.98),
        ]
        sample_ts = [round(min(dur - 0.2, 0.5), 2), round(dur / 2.0, 2), round(max(0.5, dur - 0.5), 2)]
        raw_brands = [
            (
                sample_ts[0],
                [{"label": brand_label, "confidence": 0.96, "box2d": (460, 120, 640, 320), "isCompetitor": False}],
            ),
            (
                sample_ts[1],
                [{"label": brand_label, "confidence": 0.95, "box2d": (450, 220, 630, 420), "isCompetitor": False}],
            ),
            (
                sample_ts[2],
                [{"label": brand_label, "confidence": 0.94, "box2d": (465, 300, 645, 500), "isCompetitor": False}],
            ),
        ]
        kfs = [
            reframe.KeyframeTarget(t_sec=ts, brand_boxes=(dets[0]["box2d"],), subject_box=(180, 100, 920, 620))
            for ts, dets in raw_brands
        ]
        logo_box = (450, 120, 645, 500)
        subj_box = (180, 100, 920, 620)
        reason_tag = "SPONSOR_VISIBLE" if clip.mode == "SPONSOR" else clip.reasonTag
        reason = _clamp_reason(
            f"Highlights {brand_label} clearly in frame during this {dur:.0f}s manual selection."
        )
    else:
        from adapters import deepgram_adapter, gemini_adapter, yamnet_adapter

        audio_summary = ""
        heard_words: List[Any] = []
        audio_wav = work_dir / "slice.wav"
        pad = 2.5 if req.snapToSentences else 0.0
        pad_start = max(0.0, start_sec - pad)
        pad_end = min(meta.duration_sec, end_sec + pad)

        async def _run_stt_slice() -> Tuple[List[Any], float, float]:
            if not meta.has_audio or not settings.deepgram_api_key:
                return [], pad_start, pad_end
            await asyncio.to_thread(_cut_sound_sync, footage_path, pad_start, pad_end, audio_wav)
            hints = [t for t in [brand_hint, req.requiredSpokenPhrase, *competitors] if t]
            res = await deepgram_adapter.transcribe_video(
                video_path=audio_wav,
                language="multi",
                keyterms=hints or None,
            )
            rebased = [
                {
                    "word": w.word,
                    "start": pad_start + float(w.start),
                    "end": pad_start + float(w.end),
                    "confidence": w.confidence,
                }
                for w in res.words
            ]
            return rebased, pad_start, pad_end

        async def _run_yamnet_slice() -> str:
            if not meta.has_audio:
                return ""
            ym_wav = audio_wav if audio_wav.exists() else (work_dir / "ym.wav")
            if not ym_wav.exists():
                await asyncio.to_thread(_cut_sound_sync, footage_path, start_sec, end_sec, ym_wav)
            events = await asyncio.to_thread(yamnet_adapter.detect_audio_events_sync, ym_wav)
            return yamnet_adapter.summarize_window_audio(events, 0.0, max(1.0, end_sec - start_sec))

        async def _run_framing() -> Tuple[
            List[reframe.KeyframeTarget],
            List[Tuple[float, List[Any]]],
            Optional[Tuple[int, int, int, int]],
            Optional[Tuple[int, int, int, int]],
        ]:
            if not settings.gemini_api_key:
                return [], [], None, None
            return await _scan_window_framing(
                footage_path=footage_path,
                start_sec=start_sec,
                end_sec=end_sec,
                work_dir=work_dir,
                prefix="analyze_kf",
                target_brand=brand_hint,
                scan_hz=settings.framing_scan_hz,
                max_frames_cap=12,
            )

        stt_res, ym_res, framing_res = await asyncio.gather(
            _run_stt_slice(),
            _run_yamnet_slice(),
            _run_framing(),
            return_exceptions=True,
        )

        if isinstance(stt_res, Exception):
            logger.warning("analyze_clip Deepgram failed cleanly: %s", stt_res)
        else:
            heard_words, _, _ = stt_res
            if req.snapToSentences and heard_words:
                rel_words_objs = [
                    deepgram_adapter.TranscriptWord(
                        word=w["word"],
                        start=max(0.0, w["start"] - pad_start),
                        end=max(0.0, w["end"] - pad_start),
                        confidence=float(w["confidence"]),
                    )
                    for w in heard_words
                ]
                ns, ne = snap_to_sentences(
                    start_sec - pad_start,
                    end_sec - pad_start,
                    rel_words_objs,
                    max(0.5, pad_end - pad_start),
                )
                snapped_s = ns + pad_start
                snapped_e = ne + pad_start
                if snapped_e - snapped_s < MIN_CLIP_SEC:
                    snapped_s, snapped_e = _clamp_manual_span(snapped_s, snapped_s + MIN_CLIP_SEC, meta.duration_sec)
                elif snapped_e - snapped_s > MAX_CLIP_SEC:
                    snapped_e = snapped_s + MAX_CLIP_SEC
                start_sec, end_sec = _clamp_manual_span(snapped_s, snapped_e, meta.duration_sec)
                dur = max(0.5, end_sec - start_sec)

        transcript_snippet, transcript_words = _to_clip_relative_words(heard_words, start_sec, end_sec)

        if isinstance(ym_res, Exception):
            logger.warning("analyze_clip YAMNet failed cleanly: %s", ym_res)
        else:
            audio_summary = str(ym_res or "")

        if isinstance(framing_res, Exception):
            logger.warning("analyze_clip framing failed cleanly: %s", framing_res)
        else:
            kfs, raw_brands, logo_box, subj_box = framing_res

        # Editorial classification on 2 frames + transcript + audio events
        if settings.gemini_api_key:
            ed_frames: List[str] = []
            for f_idx, frac in enumerate((0.25, 0.75)):
                fp = work_dir / f"ed_{f_idx}.jpg"
                if await asyncio.to_thread(_extract_frame_sync, footage_path, start_sec + dur * frac, fp):
                    ed_frames.append(str(fp))
            try:
                tagged = await gemini_adapter.classify_clip_candidates(
                    candidates=[
                        {
                            "windowId": "manual_1",
                            "startSec": start_sec,
                            "endSec": end_sec,
                            "triggerSource": "MANUAL_CLIP",
                            "transcript": transcript_snippet or "",
                            "audioSummary": audio_summary,
                            "signal": "User-selected clip",
                            "framePaths": ed_frames,
                        }
                    ],
                    mode=clip.mode,
                    brand_name=brand_hint,
                    sponsor_logo_path=sponsor_logo_path,
                    max_clips=1,
                )
                if tagged:
                    info = tagged[0]
                    reason_tag = info.get("reasonTag", reason_tag)
                    ai_title = (info.get("title") or "").strip()
                    placeholder_title = not title or bool(re.search(r"^(Manual clip|Untitled|Clip at )", title, re.I))
                    if ai_title and placeholder_title:
                        title = ai_title
                    ai_reason = (info.get("reason") or "").strip()
                    if ai_reason:
                        reason = _clamp_reason(ai_reason)
            except Exception as exc:
                logger.warning("analyze_clip classify failed, falling back to signal reason: %s", exc)

        if not reason:
            detected_labels = list(
                dict.fromkeys(
                    (b.get("label") if isinstance(b, dict) else getattr(b, "label", ""))
                    for _, bs in raw_brands
                    for b in bs
                )
            )
            detected_labels = [lbl for lbl in detected_labels if lbl]
            if transcript_snippet:
                preview = transcript_snippet if len(transcript_snippet) <= 80 else transcript_snippet[:79].rsplit(" ", 1)[0] + "…"
                reason = _clamp_reason(f'Spoken clip capturing: "{preview}".')
            elif detected_labels:
                reason = _clamp_reason(f"Features {', '.join(detected_labels[:2])} on screen with crowd atmosphere.")
            elif audio_summary:
                reason = _clamp_reason(f"Captures {audio_summary} over {dur:.0f}s.")
            else:
                reason = _clamp_reason(f"Selected {dur:.0f}s highlight window ({start_sec:.1f}s–{end_sec:.1f}s).")

    tracked_boxes = render.build_tracked_box_samples(raw_brands, banned_competitors=competitors)

    plan = reframe.choose_dynamic_reframe_plan(
        src_w=meta.width,
        src_h=meta.height,
        aspect_ratio=aspect,
        mode=clip.mode,
        keyframes=kfs or None,
        logo_box=logo_box,
        subject_box=subj_box,
        reframe_override=req.reframeOverride,
    )
    clean_path = clips_dir / f"{clip.id}_clean.mp4"
    async with render.clip_files_lock(clip.id):
        await reframe.render_reframed_clip(
            footage_path=footage_path,
            start_sec=start_sec,
            end_sec=end_sec,
            out_clean_path=clean_path,
            plan=plan,
            has_audio=meta.has_audio,
        )
        if clip.mode == "SPONSOR" and req.reframeOverride is None and brand_hint:
            plan = await reframe.recheck_exported_sponsor_logo(
                footage_path=footage_path,
                start_sec=start_sec,
                end_sec=end_sec,
                out_clean_path=clean_path,
                plan=plan,
                brand_name=brand_hint,
                sponsor_logo_path=sponsor_logo_path,
                has_audio=meta.has_audio,
            )

        render.write_clean_meta(
            clean_path,
            start_sec,
            end_sec,
            aspect,
            plan.method,
            reframe_geometry=plan.geometry,
        )
        cleaned_hook = (clip.hookText or "").strip() or None
        out_path = clips_dir / f"{clip.id}_v{uuid.uuid4().hex[:8]}.mp4"
        await render.burn_hook_overlay(
            clean_clip_path=clean_path,
            out_path=out_path,
            hook_text=cleaned_hook,
        )
    latency_ms = int((time.perf_counter() - t_start) * 1000)
    logger.info(
        "analyze_clip complete clip=%s span=[%.2f,%.2f] method=%s boxes=%d latency_ms=%d",
        clip.id,
        start_sec,
        end_sec,
        plan.method,
        len(tracked_boxes),
        latency_ms,
    )
    return clip.model_copy(
        update={
            "title": title,
            "reasonTag": reason_tag,
            "startSec": start_sec,
            "endSec": end_sec,
            "hookText": cleaned_hook,
            "reason": _clamp_reason(reason or "") or clip.reason,
            "reframe": plan.method,
            "clipUrl": config.to_media_url(out_path),
            "status": "READY",
            "transcriptSnippet": transcript_snippet,
            "transcriptWords": transcript_words,
            "trackedBoxes": tracked_boxes,
            "reframeGeometry": plan.geometry,
        }
    )
