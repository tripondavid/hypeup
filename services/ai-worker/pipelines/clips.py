"""Pillar I candidate detection, Sponsor prioritization, and 3 non-overlapping clips pipeline (C3)."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import config
from contracts.schemas import AspectRatio, ClipMode, ClipReasonTag, EventClip
from pipelines import reframe, render

logger = logging.getLogger(__name__)

_DEFAULT_HOOKS: Dict[ClipReasonTag, str] = {
    "CROWD_PEAK": "Wait for the crowd drop",
    "SPONSOR_VISIBLE": "Spot the mainstage energy",
    "CHORUS_DROP": "When the chorus hits live",
    "FIREWORKS": "Lights up the night sky",
    "ARTIST_SPEECH": "Listen to what they said",
    "ARTIST_MOMENT": "Unforgettable stage moment",
    "HUMAN_CONNECTION": "Pure crowd connection",
    "MEME_POTENTIAL": "Watch that reaction",
}


@dataclass(frozen=True)
class FootageMetadata:
    duration_sec: float
    width: int
    height: int
    fps: float
    has_audio: bool


@dataclass
class CandidateWindow:
    window_id: str
    start_sec: float
    end_sec: float
    source_signal: str  # "loudness" | "scene" | "grid"
    signal_strength: float
    frame_path: Optional[Path] = None
    reason_tag: ClipReasonTag = "CROWD_PEAK"
    title: str = "Event highlight"
    hook_text: Optional[str] = None
    has_logo: bool = False
    logo_box: Optional[Tuple[int, int, int, int]] = None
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


def detect_loudness_peaks_sync(footage_path: Path, has_audio: bool) -> List[Tuple[float, float]]:
    """Run FFmpeg ebur128 to locate momentary loudness peaks [(timestamp_sec, lufs)]."""
    if not has_audio:
        return []
    config.ensure_ffmpeg_on_path()
    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            str(footage_path),
            "-af",
            "ebur128=framelog=verbose",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    pattern = re.compile(r"t:\s*([0-9]+(?:\.[0-9]+)?)\s+.*?M:\s*(-?[0-9]+(?:\.[0-9]+)?)")
    samples: List[Tuple[float, float]] = []
    for line in proc.stderr.splitlines():
        m = pattern.search(line)
        if m:
            t_sec = float(m.group(1))
            lufs = float(m.group(2))
            if lufs > -60.0:
                samples.append((t_sec, lufs))

    # Keep top non-adjacent peaks (>= 5s apart)
    samples.sort(key=lambda item: item[1], reverse=True)
    peaks: List[Tuple[float, float]] = []
    for t_sec, lufs in samples:
        if not any(abs(t_sec - pt) < 5.0 for pt, _ in peaks):
            peaks.append((t_sec, lufs))
        if len(peaks) >= 5:
            break
    return peaks


def detect_scene_changes_sync(footage_path: Path) -> List[Tuple[float, float]]:
    """Run FFmpeg scdet to locate visual scene-change peaks [(timestamp_sec, score)]."""
    config.ensure_ffmpeg_on_path()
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

    events.sort(key=lambda item: item[1], reverse=True)
    selected: List[Tuple[float, float]] = []
    for t_sec, score in events:
        if not any(abs(t_sec - et) < 5.0 for et, _ in selected):
            selected.append((t_sec, score))
        if len(selected) >= 5:
            break
    return selected


def _clamp_window(center_sec: float, target_len: float, total_dur: float) -> Tuple[float, float]:
    clip_len = max(7.0, min(15.0, target_len, total_dur))
    start = max(0.0, center_sec - clip_len / 2.0)
    if start + clip_len > total_dur:
        start = max(0.0, total_dur - clip_len)
    end = min(total_dur, start + clip_len)
    return round(start, 2), round(end, 2)


def build_candidate_windows(
    duration_sec: float,
    loudness_peaks: List[Tuple[float, float]],
    scene_changes: List[Tuple[float, float]],
    clip_len: float = 10.0,
    max_clips: int = 3,
) -> List[CandidateWindow]:
    """Combine loudness peaks, scene changes, and full-video coverage grid into 6-8 candidates.

    When 7.0 <= duration_sec <= 15.0 and max_clips == 1 (e.g. live phrase cuts),
    preserve the full [0.0, duration_sec] window uncut.
    """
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
                reason_tag="ARTIST_SPEECH",
                title=f"Event moment (0s-{int(end)}s)",
                hook_text=_DEFAULT_HOOKS["ARTIST_SPEECH"],
            )
        ]

    target_len = max(7.0, min(15.0, clip_len))
    raw_points: List[Tuple[float, str, float, ClipReasonTag]] = []

    for idx, (t_sec, lufs) in enumerate(loudness_peaks[:4]):
        tag: ClipReasonTag = "CROWD_PEAK" if idx % 2 == 0 else "CHORUS_DROP"
        raw_points.append((t_sec, "loudness", max(0.1, lufs + 60.0), tag))

    for idx, (t_sec, score) in enumerate(scene_changes[:4]):
        tag = "FIREWORKS" if idx % 2 == 0 else "ARTIST_MOMENT"
        raw_points.append((t_sec + 1.5, "scene", score, tag))

    # Full-footage evenly spaced scan points (guarantees coverage across the entire timeline)
    grid_count = max(4, min(8, int(duration_sec // 6) or 4))
    step = duration_sec / grid_count
    for i in range(grid_count):
        mid = (i + 0.5) * step
        raw_points.append((mid, "grid", 1.0, "CROWD_PEAK" if i % 2 == 0 else "CHORUS_DROP"))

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
                title=f"Event moment ({int(s)}s-{int(e)}s)",
                hook_text=_DEFAULT_HOOKS[default_tag],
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


def select_non_overlapping(
    candidates: List[CandidateWindow],
    max_clips: int,
    duration_sec: float,
    mode: ClipMode,
) -> List[CandidateWindow]:
    """Pick up to max_clips non-overlapping 7-15s windows, prioritizing Sponsor logos in SPONSOR mode."""
    if mode == "SPONSOR":
        ordered = sorted(
            candidates,
            key=lambda c: (1 if c.has_logo else 0, 1 if c.reason_tag == "SPONSOR_VISIBLE" else 0, c.signal_strength),
            reverse=True,
        )
    else:
        ordered = sorted(
            candidates,
            key=lambda c: (1 if c.source_signal != "grid" else 0, c.signal_strength),
            reverse=True,
        )

    chosen: List[CandidateWindow] = []
    for cand in ordered:
        if any(_overlaps(cand, existing) for existing in chosen):
            continue
        chosen.append(cand)
        if len(chosen) >= max_clips:
            return chosen

    # Deterministic non-overlapping backfill if needed
    slot_len = max(7.0, min(11.0, duration_sec / max(1, max_clips)))
    cursor = 0.0
    while len(chosen) < max_clips and cursor + 7.0 <= duration_sec:
        end = min(duration_sec, cursor + slot_len)
        if end - cursor < 7.0:
            break
        backfill = CandidateWindow(
            window_id=f"bf_{len(chosen) + 1}",
            start_sec=round(cursor, 2),
            end_sec=round(end, 2),
            source_signal="grid",
            signal_strength=0.5,
            reason_tag="SPONSOR_VISIBLE" if (mode == "SPONSOR" and len(chosen) == 0) else "CROWD_PEAK",
            title=f"Event moment ({int(cursor)}s-{int(end)}s)",
            hook_text=_DEFAULT_HOOKS["SPONSOR_VISIBLE" if mode == "SPONSOR" else "CROWD_PEAK"],
        )
        if not any(_overlaps(backfill, existing) for existing in chosen):
            chosen.append(backfill)
        cursor = end + 0.5

    return chosen


def _resolve_sponsor_logo(sponsor_logo_path_str: Optional[str], brand_name: Optional[str]) -> Optional[Path]:
    del brand_name
    if sponsor_logo_path_str:
        p = config.resolve_media_path(sponsor_logo_path_str)
        if p.exists():
            return p
    return None


async def generate_clips(req) -> List[EventClip]:
    """Handle POST /clips: detect windows, classify/prioritize with Gemini, reframe to 9:16, burn hooks."""
    settings = config.get_settings()
    footage_path = config.resolve_media_path(req.footagePath)
    meta = await asyncio.to_thread(probe_footage_sync, footage_path)

    loudness_peaks, scene_changes = await asyncio.gather(
        asyncio.to_thread(detect_loudness_peaks_sync, footage_path, meta.has_audio),
        asyncio.to_thread(detect_scene_changes_sync, footage_path),
    )

    candidates = build_candidate_windows(
        duration_sec=meta.duration_sec,
        loudness_peaks=loudness_peaks,
        scene_changes=scene_changes,
        max_clips=req.maxClips,
    )

    work_dir = settings.uploads_dir / "clips" / "_work" / req.footage.id
    for idx, cand in enumerate(candidates):
        mid = (cand.start_sec + cand.end_sec) / 2.0
        fpath = work_dir / f"cand_{idx}.jpg"
        ok = await asyncio.to_thread(_extract_frame_sync, footage_path, mid, fpath)
        if ok:
            cand.frame_path = fpath

    brand_name = (req.brandName or "Sponsor").strip() or "Sponsor"
    sponsor_logo_path = _resolve_sponsor_logo(req.sponsorLogoPath, req.brandName)

    if settings.mock_ai:
        # Deterministic mock enrichment (MOCK_AI=true only)
        if req.mode == "SPONSOR" and candidates:
            candidates[0].reason_tag = "SPONSOR_VISIBLE"
            candidates[0].title = f"{brand_name} stage highlight"
            candidates[0].hook_text = f"{brand_name} lights up the crowd"
            # Known demo banner region for deterministic offline mock validation
            candidates[0].has_logo = True
            candidates[0].logo_box = (541, 14, 715, 237)
    elif not settings.gemini_api_key:
        logger.warning("MOCK_AI=false but GEMINI_API_KEY is not configured; using signal-based windows without AI tags")
    else:
        from adapters import gemini_adapter

        # 1. In SPONSOR mode, locate target sponsor logo on candidate frames first
        if req.mode == "SPONSOR":
            sem = asyncio.Semaphore(4)

            async def _check_logo(cand: CandidateWindow) -> None:
                if cand.frame_path is None:
                    return
                async with sem:
                    try:
                        res = await gemini_adapter.audit_single_frame(
                            frame_path=cand.frame_path,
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
                            cand.hook_text = f"Spot {brand_name} live on stage"
                    except Exception as exc:
                        logger.warning("Sponsor frame scan failed on %s: %s", cand.window_id, exc)

            await asyncio.gather(*[_check_logo(c) for c in candidates])

        # 2. Categorical reasonTag + hookText enrichment (never numeric scores)
        try:
            payload = [
                {
                    "windowId": c.window_id,
                    "startSec": c.start_sec,
                    "endSec": c.end_sec,
                    "transcript": "",
                    "framePaths": [str(c.frame_path)] if c.frame_path else [],
                }
                for c in candidates
            ]
            tagged = await gemini_adapter.classify_clip_candidates(
                candidates=payload,
                mode=req.mode,
                brand_name=req.brandName,
                sponsor_logo_path=sponsor_logo_path,
            )
            by_id: Dict[str, Dict[str, Any]] = {str(item.get("windowId")): item for item in tagged}
            for c in candidates:
                info = by_id.get(c.window_id)
                if not info:
                    continue
                if not (req.mode == "SPONSOR" and c.has_logo):
                    c.reason_tag = info.get("reasonTag", c.reason_tag)
                    c.title = (info.get("title") or c.title).strip() or c.title
                hook = (info.get("hookText") or "").strip()
                if hook:
                    c.hook_text = hook
        except Exception as exc:
            logger.warning("Gemini classify_clip_candidates failed, using signal-only tags: %s", exc)

    chosen = select_non_overlapping(
        candidates=candidates,
        max_clips=req.maxClips,
        duration_sec=meta.duration_sec,
        mode=req.mode,
    )

    clips_dir = settings.uploads_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    aspect: AspectRatio = req.aspectRatio
    out_clips: List[EventClip] = []

    for idx, cand in enumerate(chosen):
        clip_id = f"clip_{req.footage.id}_{req.mode.lower()}_{idx + 1}"
        clean_path = clips_dir / f"{clip_id}_clean.mp4"
        final_path = clips_dir / f"{clip_id}.mp4"

        plan = reframe.choose_reframe_plan(
            src_w=meta.width,
            src_h=meta.height,
            aspect_ratio=aspect,
            mode=req.mode,
            logo_box=cand.logo_box,
        )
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

        await render.burn_hook_overlay(
            clean_clip_path=clean_path,
            out_path=final_path,
            hook_text=cand.hook_text,
        )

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
                hookText=cand.hook_text,
                aspectRatio=aspect,
                reframe=plan.method,
                clipUrl=config.to_media_url(final_path),
            )
        )

    return out_clips
