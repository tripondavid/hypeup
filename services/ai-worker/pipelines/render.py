"""Hook overlay burn-in and /render-clip handler (C5)."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from weakref import WeakValueDictionary

from PIL import Image, ImageDraw, ImageFont

import config
from contracts.schemas import EventClip, ReframeGeometry, TrackedBoxSample, TrackedDetection
from pipelines import reframe

logger = logging.getLogger(__name__)

_clip_locks: "WeakValueDictionary[str, asyncio.Lock]" = WeakValueDictionary()


def clip_files_lock(clip_id: str) -> asyncio.Lock:
    """Hold this while writing or reading {clip_id}_clean.mp4: two jobs writing it at once leave a broken video."""
    lock = _clip_locks.get(clip_id)
    if lock is None:
        lock = _clip_locks[clip_id] = asyncio.Lock()
    return lock


FONT_PATH = config.WORKER_DIR / "assets" / "font.ttf"


@lru_cache(maxsize=1)
def supports_drawtext() -> bool:
    """Return True if the active FFmpeg binary supports the drawtext filter."""
    config.ensure_ffmpeg_on_path()
    try:
        out = subprocess.check_output(
            ["ffmpeg", "-hide_banner", "-filters"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
        return any(" drawtext " in line for line in out.splitlines())
    except Exception:
        return False


def _probe_video_info(video_path: Path) -> Tuple[float, int, int, bool]:
    config.ensure_ffmpeg_on_path()
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(video_path),
        ],
        text=True,
        timeout=15,
    )
    data = json.loads(out)
    dur = float(data.get("format", {}).get("duration") or 0.0)
    w, h = 720, 1280
    has_audio = False
    for st in data.get("streams", []):
        if st.get("codec_type") == "video":
            w = int(st.get("width") or w)
            h = int(st.get("height") or h)
        elif st.get("codec_type") == "audio":
            has_audio = True
    return dur, w, h, has_audio


def _wrap_hook_lines(text: str, max_chars: int = 22, max_lines: int = 3) -> List[str]:
    cleaned = " ".join((text or "").strip().split())
    if not cleaned:
        return []
    lines = textwrap.wrap(cleaned, width=max_chars, break_long_words=True)
    return lines[:max_lines]


def _escape_filter_path(path: Path) -> str:
    s = path.resolve().as_posix()
    return s.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _burn_hook_drawtext_sync(
    clean_clip_path: Path,
    out_path: Path,
    lines: List[str],
    video_w: int,
    overlay_duration_sec: float,
) -> Path:
    config.ensure_ffmpeg_on_path()
    if not FONT_PATH.exists():
        raise FileNotFoundError(f"Bundled font missing at {FONT_PATH}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fontsize = max(24, min(52, int(round(video_w * 0.06))))

    fd, txt_name = tempfile.mkstemp(prefix="hypeup_hook_", suffix=".txt")
    os.close(fd)
    txt_path = Path(txt_name)
    try:
        txt_path.write_text("\n".join(lines), encoding="utf-8")
        vf = (
            f"drawtext=fontfile='{_escape_filter_path(FONT_PATH)}':"
            f"textfile='{_escape_filter_path(txt_path)}':"
            f"fontsize={fontsize}:fontcolor=white:"
            f"borderw=2:bordercolor=black@0.8:"
            f"box=1:boxcolor=black@0.68:boxborderw=20:"
            f"line_spacing=10:"
            f"x=(w-text_w)/2:y=h*0.15:"
            f"enable='between(t,0,{overlay_duration_sec:.2f})'"
        )
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(clean_clip_path),
                "-vf",
                vf,
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                str(out_path),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0 or not out_path.exists():
            raise RuntimeError(f"FFmpeg drawtext failed: {proc.stderr[-400:]}")
        return out_path
    finally:
        txt_path.unlink(missing_ok=True)


def _burn_hook_pillow_overlay_sync(
    clean_clip_path: Path,
    out_path: Path,
    lines: List[str],
    video_w: int,
    video_h: int,
    overlay_duration_sec: float,
) -> Path:
    """Render wrapped UTF-8 hook onto a transparent RGBA PNG and composite via FFmpeg overlay."""
    config.ensure_ffmpeg_on_path()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    fontsize = max(24, min(52, int(round(video_w * 0.06))))
    font = (
        ImageFont.truetype(str(FONT_PATH), fontsize)
        if FONT_PATH.exists()
        else ImageFont.load_default()
    )

    canvas = Image.new("RGBA", (video_w, video_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    line_heights: List[int] = []
    line_widths: List[int] = []
    for ln in lines:
        bbox = draw.textbbox((0, 0), ln, font=font)
        line_widths.append(bbox[2] - bbox[0])
        line_heights.append(max(fontsize, bbox[3] - bbox[1]))

    line_gap = 12
    pad_x = 28
    pad_y = 20
    text_block_w = max(line_widths) if line_widths else 100
    text_block_h = sum(line_heights) + line_gap * max(0, len(lines) - 1)
    pill_w = min(video_w - 40, text_block_w + pad_x * 2)
    pill_h = text_block_h + pad_y * 2
    pill_x1 = (video_w - pill_w) // 2
    pill_y1 = int(video_h * 0.14)
    pill_x2 = pill_x1 + pill_w
    pill_y2 = pill_y1 + pill_h

    draw.rounded_rectangle(
        [pill_x1, pill_y1, pill_x2, pill_y2],
        radius=22,
        fill=(12, 12, 16, 185),
    )

    y_cursor = pill_y1 + pad_y
    for idx, ln in enumerate(lines):
        lw = line_widths[idx]
        lh = line_heights[idx]
        tx = (video_w - lw) // 2
        draw.text((tx, y_cursor), ln, font=font, fill=(255, 255, 255, 255))
        y_cursor += lh + line_gap

    fd, png_name = tempfile.mkstemp(prefix="hypeup_overlay_", suffix=".png")
    os.close(fd)
    png_path = Path(png_name)
    try:
        canvas.save(png_path, format="PNG")
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(clean_clip_path),
                "-i",
                str(png_path),
                "-filter_complex",
                f"[0:v][1:v]overlay=0:0:enable='between(t,0,{overlay_duration_sec:.2f})'[vout]",
                "-map",
                "[vout]",
                "-map",
                "0:a?",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                str(out_path),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0 or not out_path.exists():
            raise RuntimeError(f"FFmpeg PNG overlay failed: {proc.stderr[-400:]}")
        return out_path
    finally:
        png_path.unlink(missing_ok=True)


def burn_hook_overlay_sync(
    clean_clip_path: Path,
    out_path: Path,
    hook_text: Optional[str],
    overlay_duration_sec: float = 3.5,
    force_pillow: bool = False,
) -> Path:
    """Burn hook_text over the first 3.5s from clean_clip_path into out_path."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines = _wrap_hook_lines(hook_text or "")
    if not lines:
        shutil.copy2(clean_clip_path, out_path)
        return out_path

    _, w, h, _ = _probe_video_info(clean_clip_path)
    if not force_pillow and supports_drawtext():
        try:
            return _burn_hook_drawtext_sync(clean_clip_path, out_path, lines, w, overlay_duration_sec)
        except Exception as exc:
            logger.warning("drawtext failed, falling back to Pillow PNG overlay: %s", exc)

    return _burn_hook_pillow_overlay_sync(clean_clip_path, out_path, lines, w, h, overlay_duration_sec)


async def burn_hook_overlay(
    clean_clip_path: Path,
    out_path: Path,
    hook_text: Optional[str],
    overlay_duration_sec: float = 3.5,
    force_pillow: bool = False,
) -> Path:
    return await asyncio.to_thread(
        burn_hook_overlay_sync,
        clean_clip_path,
        out_path,
        hook_text,
        overlay_duration_sec,
        force_pillow,
    )


def clean_meta_path(clean_clip_path: Path) -> Path:
    return clean_clip_path.with_suffix(".meta.json")


def write_clean_meta(
    clean_clip_path: Path,
    start_sec: float,
    end_sec: float,
    aspect_ratio: str,
    reframe_method: str,
    reframe_geometry: Optional[ReframeGeometry] = None,
) -> Path:
    """Persist sidecar metadata next to {clip_id}_clean.mp4 for exact trim/aspect re-cut detection."""
    meta_path = clean_meta_path(clean_clip_path)
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    payload: Dict[str, Any] = {
        "startSec": round(float(start_sec), 3),
        "endSec": round(float(end_sec), 3),
        "aspectRatio": str(aspect_ratio),
        "reframe": str(reframe_method),
    }
    if reframe_geometry is not None:
        payload["reframeGeometry"] = reframe_geometry.model_dump(mode="json")
    meta_path.write_text(json.dumps(payload), encoding="utf-8")
    return meta_path


def read_clean_meta(clean_clip_path: Path) -> Optional[Dict[str, Any]]:
    meta_path = clean_meta_path(clean_clip_path)
    if not meta_path.exists():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


async def render_clip(req) -> EventClip:
    """Handle POST /render-clip: re-render edited hook/trim/aspect cleanly from _clean.mp4 or source footage."""
    async with clip_files_lock(req.clip.id):
        return await _render_clip(req)


async def _render_clip(req) -> EventClip:
    settings = config.get_settings()
    clips_dir = settings.uploads_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    clip: EventClip = req.clip
    footage_path = config.resolve_media_path(req.footagePath)
    clean_path = clips_dir / f"{clip.id}_clean.mp4"
    target_dur = float(clip.endSec) - float(clip.startSec)
    meta = read_clean_meta(clean_path)

    needs_clean_render = not clean_path.exists()
    if not needs_clean_render:
        if meta is not None:
            try:
                prev_start = float(meta["startSec"])
                prev_end = float(meta["endSec"])
                prev_aspect = str(meta.get("aspectRatio") or "")
                if (
                    abs(prev_start - float(clip.startSec)) > 0.05
                    or abs(prev_end - float(clip.endSec)) > 0.05
                    or prev_aspect != str(clip.aspectRatio)
                ):
                    needs_clean_render = True
            except (KeyError, TypeError, ValueError):
                needs_clean_render = True
        else:
            try:
                existing_dur, existing_w, existing_h, _ = await asyncio.to_thread(_probe_video_info, clean_path)
                if (
                    abs(existing_dur - target_dur) > 0.35
                    or not reframe.aspect_ratio_matches(existing_w, existing_h, clip.aspectRatio, tolerance=0.05)
                ):
                    needs_clean_render = True
            except Exception:
                needs_clean_render = True

    reframe_method = str(meta.get("reframe") or clip.reframe) if meta else clip.reframe
    reframe_geometry: Optional[ReframeGeometry] = clip.reframeGeometry
    if reframe_geometry is None and meta and isinstance(meta.get("reframeGeometry"), dict):
        try:
            reframe_geometry = ReframeGeometry.model_validate(meta["reframeGeometry"])
        except Exception:
            reframe_geometry = None

    if needs_clean_render:
        if not footage_path.exists():
            raise FileNotFoundError(f"Source footage not found for render-clip: {footage_path}")
        _, src_w, src_h, has_audio = await asyncio.to_thread(_probe_video_info, footage_path)
        plan = reframe.choose_reframe_plan(
            src_w=src_w,
            src_h=src_h,
            aspect_ratio=clip.aspectRatio,
            mode=clip.mode,
        )
        await reframe.render_reframed_clip(
            footage_path=footage_path,
            start_sec=clip.startSec,
            end_sec=clip.endSec,
            out_clean_path=clean_path,
            plan=plan,
            has_audio=has_audio,
        )
        reframe_method = plan.method
        reframe_geometry = plan.geometry
        write_clean_meta(
            clean_path,
            clip.startSec,
            clip.endSec,
            clip.aspectRatio,
            reframe_method,
            reframe_geometry=reframe_geometry,
        )

    cleaned_hook = (clip.hookText or "").strip() or None
    out_path = clips_dir / f"{clip.id}_v{uuid.uuid4().hex[:8]}.mp4"
    await burn_hook_overlay(
        clean_clip_path=clean_path,
        out_path=out_path,
        hook_text=cleaned_hook,
    )
    return clip.model_copy(
        update={
            "clipUrl": config.to_media_url(out_path),
            "reframe": reframe_method,
            "hookText": cleaned_hook,
            "reframeGeometry": reframe_geometry,
        }
    )


@dataclass(frozen=True)
class TrackedBoxFrame:
    t_sec: float
    label: str
    confidence: float
    box2d: Tuple[int, int, int, int]
    screen_area_pct: float
    is_competitor: bool
    track_id: int


def _norm_track_label(label: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "", (label or "").lower())
    return cleaned or "brand"


def _unpack_detection(det: Any) -> Optional[Tuple[str, float, Tuple[int, int, int, int], bool]]:
    if isinstance(det, dict):
        label = str(det.get("label") or "brand").strip() or "brand"
        conf = float(det.get("confidence") or 0.8)
        raw_box = det.get("box2d")
        is_comp = bool(det.get("isCompetitor", False))
    else:
        label = str(getattr(det, "label", "brand") or "brand").strip() or "brand"
        conf = float(getattr(det, "confidence", 0.8) or 0.8)
        raw_box = getattr(det, "box2d", None)
        is_comp = bool(getattr(det, "isCompetitor", False))
    if not raw_box or len(raw_box) != 4:
        return None
    ymin, xmin, ymax, xmax = [max(0, min(1000, int(round(c)))) for c in raw_box]
    if ymin >= ymax or xmin >= xmax:
        return None
    return label, max(0.0, min(1.0, conf)), (ymin, xmin, ymax, xmax), is_comp


def _box_center_dist(a: Tuple[int, int, int, int], b: Tuple[int, int, int, int]) -> float:
    acx, acy = (a[1] + a[3]) / 2.0, (a[0] + a[2]) / 2.0
    bcx, bcy = (b[1] + b[3]) / 2.0, (b[0] + b[2]) / 2.0
    return math.hypot(acx - bcx, acy - bcy)


def _matches_banned_competitor(label: str, banned_norms: Sequence[str]) -> bool:
    norm_lbl = _norm_track_label(label)
    if not norm_lbl:
        return False
    tokens = [tok for tok in re.findall(r"[a-z0-9]+", (label or "").lower()) if tok]
    for comp in banned_norms:
        if not comp:
            continue
        if norm_lbl == comp or comp in tokens or (len(comp) >= 4 and (comp in norm_lbl or norm_lbl in comp)):
            return True
    return False


def _associate_tracks(
    keyframe_detections: Sequence[Tuple[float, Sequence[Any]]],
    max_gap_sec: float = 1.6,
    duration_sec: Optional[float] = None,
) -> Tuple[
    List[Tuple[float, List[Tuple[int, str, float, Tuple[int, int, int, int], bool]]]],
    Dict[int, List[Tuple[float, str, float, Tuple[int, int, int, int], bool]]],
]:
    """Associate detections across keyframes into persistent trackIds by normalized label + nearest center."""
    parsed_kfs: List[Tuple[float, List[Tuple[str, float, Tuple[int, int, int, int], bool]]]] = []
    for t_sec, dets in sorted(keyframe_detections, key=lambda item: float(item[0])):
        t_val = float(t_sec)
        if duration_sec is not None:
            t_val = max(0.0, min(duration_sec, t_val))
        else:
            t_val = max(0.0, t_val)
        clean_dets = [u for d in dets if (u := _unpack_detection(d)) is not None]
        parsed_kfs.append((t_val, clean_dets))

    next_track_id = 1
    tracks: Dict[int, List[Tuple[float, str, float, Tuple[int, int, int, int], bool]]] = {}
    associated_kfs: List[Tuple[float, List[Tuple[int, str, float, Tuple[int, int, int, int], bool]]]] = []
    prev_track_ids: List[int] = []
    prev_t: Optional[float] = None
    prev_dets: List[Tuple[str, float, Tuple[int, int, int, int], bool]] = []

    for cur_t, cur_dets in parsed_kfs:
        cur_track_ids: List[int] = [-1] * len(cur_dets)
        if prev_t is not None and (cur_t - prev_t) <= max_gap_sec and prev_dets and cur_dets:
            pairs: List[Tuple[float, int, int]] = []
            for pi, (plbl, _, pbox, pcomp) in enumerate(prev_dets):
                for ci, (clbl, _, cbox, ccomp) in enumerate(cur_dets):
                    if pcomp != ccomp or _norm_track_label(plbl) != _norm_track_label(clbl):
                        continue
                    dist = _box_center_dist(pbox, cbox)
                    if dist <= 450.0:
                        pairs.append((dist, pi, ci))
            pairs.sort(key=lambda item: item[0])
            used_prev: set[int] = set()
            used_cur: set[int] = set()
            for _, pi, ci in pairs:
                if pi in used_prev or ci in used_cur:
                    continue
                tid = prev_track_ids[pi]
                cur_track_ids[ci] = tid
                used_prev.add(pi)
                used_cur.add(ci)

        kf_items: List[Tuple[int, str, float, Tuple[int, int, int, int], bool]] = []
        for ci, (lbl, conf, box, comp) in enumerate(cur_dets):
            if cur_track_ids[ci] == -1:
                cur_track_ids[ci] = next_track_id
                next_track_id += 1
            tid = cur_track_ids[ci]
            tracks.setdefault(tid, []).append((cur_t, lbl, conf, box, comp))
            kf_items.append((tid, lbl, conf, box, comp))

        associated_kfs.append((cur_t, kf_items))
        prev_t = cur_t
        prev_dets = cur_dets
        prev_track_ids = cur_track_ids

    return associated_kfs, tracks


def build_tracked_box_samples(
    keyframe_detections: Sequence[Tuple[float, Sequence[Any]]],
    banned_competitors: Optional[Sequence[str]] = None,
    max_gap_sec: float = 2.6,
) -> List[TrackedBoxSample]:
    """Build contract TrackedBoxSample list with persistent trackIds and competitor flags."""
    if not keyframe_detections:
        return []
    banned_norms = [n for raw in (banned_competitors or ()) if (n := _norm_track_label(str(raw)))]
    # Normalize competitor flag first so track association groups competitor detections consistently
    normalized_kfs: List[Tuple[float, List[Dict[str, Any]]]] = []
    for t_sec, dets in keyframe_detections:
        items: List[Dict[str, Any]] = []
        for det in dets:
            unpacked = _unpack_detection(det)
            if unpacked is None:
                continue
            lbl, conf, box, is_comp = unpacked
            items.append(
                {
                    "label": lbl,
                    "confidence": conf,
                    "box2d": box,
                    "isCompetitor": bool(is_comp or _matches_banned_competitor(lbl, banned_norms)),
                }
            )
        if items:
            normalized_kfs.append((float(t_sec), items))

    if not normalized_kfs:
        return []

    associated_kfs, _ = _associate_tracks(normalized_kfs, max_gap_sec=max_gap_sec)
    samples: List[TrackedBoxSample] = []
    for t_val, kf_items in associated_kfs:
        if not kf_items:
            continue
        dets_out = [
            TrackedDetection(
                trackId=tid,
                label=lbl,
                isCompetitor=comp,
                confidence=round(conf, 3),
                box2d=box,
                screenAreaPct=max(
                    0.0,
                    min(100.0, round(((box[2] - box[0]) * (box[3] - box[1])) / 1_000_000.0 * 100.0, 2)),
                ),
            )
            for tid, lbl, conf, box, comp in kf_items
        ]
        samples.append(TrackedBoxSample(tSec=round(t_val, 3), detections=dets_out))
    return samples


def interpolate_tracked_boxes(
    keyframe_detections: Sequence[Tuple[float, Sequence[Any]]],
    duration_sec: float,
    fps: float = 20.0,
    max_gap_sec: float = 1.6,
) -> List[Tuple[float, float, List[TrackedBoxFrame]]]:
    """Associate detections across 1Hz keyframes into per-brand tracks and linearly interpolate at fps."""
    if duration_sec <= 0 or not keyframe_detections:
        return []

    _, tracks = _associate_tracks(keyframe_detections, max_gap_sec=max_gap_sec, duration_sec=duration_sec)

    if not tracks:
        return []

    dt = 1.0 / max(1.0, float(fps))
    step_count = max(1, int(math.ceil(duration_sec / dt)))
    bins: List[List[TrackedBoxFrame]] = [[] for _ in range(step_count)]

    def _add_to_bin(idx: int, t_val: float, lbl: str, conf: float, box: Tuple[int, int, int, int], comp: bool, tid: int) -> None:
        if idx < 0 or idx >= step_count:
            return
        area = round(((box[2] - box[0]) * (box[3] - box[1])) / 1_000_000.0 * 100.0, 2)
        bins[idx].append(
            TrackedBoxFrame(
                t_sec=round(t_val, 3),
                label=lbl,
                confidence=round(conf, 3),
                box2d=box,
                screen_area_pct=max(0.0, min(100.0, area)),
                is_competitor=comp,
                track_id=tid,
            )
        )

    for tid, pts in tracks.items():
        pts.sort(key=lambda p: p[0])
        # Lead-in 0.35s before first sighting
        t_first, lbl0, conf0, box0, comp0 = pts[0]
        lead_start = max(0.0, t_first - 0.35)
        for bi in range(int(lead_start / dt), min(step_count, int(math.floor(t_first / dt)))):
            _add_to_bin(bi, bi * dt, lbl0, conf0, box0, comp0, tid)

        # Interpolate consecutive points within max_gap_sec
        for k in range(len(pts) - 1):
            ta, la, ca, ba, compa = pts[k]
            tb, lb, cb, bb, compb = pts[k + 1]
            if (tb - ta) > max_gap_sec:
                # Hold briefly after ta, drop cleanly during gap
                tail_end = min(duration_sec, ta + 0.40)
                for bi in range(int(ta / dt), min(step_count, int(math.ceil(tail_end / dt)))):
                    _add_to_bin(bi, bi * dt, la, ca, ba, compa, tid)
                continue
            start_i = max(0, int(math.floor(ta / dt)))
            end_i = min(step_count, int(math.ceil(tb / dt)))
            span = max(1e-4, tb - ta)
            for bi in range(start_i, end_i):
                t_mid = min(tb, max(ta, (bi + 0.5) * dt))
                alpha = (t_mid - ta) / span
                interp_box = (
                    int(round(ba[0] + (bb[0] - ba[0]) * alpha)),
                    int(round(ba[1] + (bb[1] - ba[1]) * alpha)),
                    int(round(ba[2] + (bb[2] - ba[2]) * alpha)),
                    int(round(ba[3] + (bb[3] - ba[3]) * alpha)),
                )
                interp_conf = ca + (cb - ca) * alpha
                _add_to_bin(bi, bi * dt, lb if alpha >= 0.5 else la, interp_conf, interp_box, compb if alpha >= 0.5 else compa, tid)

        # Hold trailing 0.40s after last sighting
        t_last, lbl_last, conf_last, box_last, comp_last = pts[-1]
        trail_end = min(duration_sec, t_last + 0.40)
        for bi in range(max(0, int(math.floor(t_last / dt))), min(step_count, int(math.ceil(trail_end / dt)))):
            _add_to_bin(bi, bi * dt, lbl_last, conf_last, box_last, comp_last, tid)

    slices: List[Tuple[float, float, List[TrackedBoxFrame]]] = []
    for idx, items in enumerate(bins):
        if not items:
            continue
        t0 = round(idx * dt, 3)
        t1 = round(min(duration_sec, (idx + 1) * dt), 3)
        if t1 > t0:
            slices.append((t0, t1, items))
    return slices


def _ass_timestamp(sec: float) -> str:
    total_cs = max(0, int(round(sec * 100.0)))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _ass_escape_text(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _track_ass_bgr(track_id: int, is_competitor: bool) -> str:
    if is_competitor:
        return "&H004444EF&"  # Red #ef4444
    palette = (
        "&H005EC522&",  # Emerald #22c55e
        "&H00D4B606&",  # Cyan #06b6d4
        "&H000B9EF5&",  # Amber #f59e0b
        "&H00F6828B&",  # Violet #8b82f6
    )
    return palette[(max(1, track_id) - 1) % len(palette)]


def _track_rgb(track_id: int, is_competitor: bool) -> Tuple[int, int, int, int]:
    if is_competitor:
        return (239, 68, 68, 245)
    palette = (
        (34, 197, 94, 245),
        (6, 182, 212, 245),
        (245, 158, 11, 245),
        (139, 92, 246, 245),
    )
    return palette[(max(1, track_id) - 1) % len(palette)]


def _build_ass_overlay_content(
    slices: Sequence[Tuple[float, float, List[TrackedBoxFrame]]],
    w: int,
    h: int,
    font_name: str,
) -> str:
    stroke = max(4, int(round(min(w, h) * 0.006)))
    fontsize = max(18, min(28, int(round(w * 0.030))))
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {w}\n"
        f"PlayResY: {h}\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: BoxDraw,{font_name},{fontsize},&H005EC522,&H00000000,&H00000000,&H00000000,"
        "1,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines: List[str] = [header]
    for t0, t1, frames in slices:
        s_ts = _ass_timestamp(t0)
        e_ts = _ass_timestamp(t1)
        for tb in frames:
            ymin, xmin, ymax, xmax = tb.box2d
            x0 = max(0, min(w - 2, int(round(xmin * w / 1000.0))))
            y0 = max(0, min(h - 2, int(round(ymin * h / 1000.0))))
            x1 = max(x0 + 2, min(w, int(round(xmax * w / 1000.0))))
            y1 = max(y0 + 2, min(h, int(round(ymax * h / 1000.0))))
            col = _track_ass_bgr(tb.track_id, tb.is_competitor)

            # 4 crisp border bars as a filled vector drawing
            t_in = min(y1, y0 + stroke)
            b_in = max(y0, y1 - stroke)
            l_in = min(x1, x0 + stroke)
            r_in = max(x0, x1 - stroke)
            rect_draw = (
                f"m {x0} {y0} l {x1} {y0} l {x1} {t_in} l {x0} {t_in} "
                f"m {x0} {b_in} l {x1} {b_in} l {x1} {y1} l {x0} {y1} "
                f"m {x0} {y0} l {l_in} {y0} l {l_in} {y1} l {x0} {y1} "
                f"m {r_in} {y0} l {x1} {y0} l {x1} {y1} l {r_in} {y1}"
            )

            lbl = f"{tb.label} ({tb.confidence:.2f}, {tb.screen_area_pct:.1f}%)"
            pw = min(w - 8, max(80, int(round(len(lbl) * fontsize * 0.56)) + 18))
            ph = fontsize + 10
            tx = max(0, min(w - pw, x0))
            ty = max(0, y0 - ph - 2)
            pill_draw = f"m {tx} {ty} l {tx + pw} {ty} l {tx + pw} {ty + ph} l {tx} {ty + ph}"

            lines.append(
                f"Dialogue: 1,{s_ts},{e_ts},BoxDraw,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\1c{col}\\p1}}{rect_draw} {pill_draw}{{\\p0}}"
            )
            lines.append(
                f"Dialogue: 2,{s_ts},{e_ts},BoxDraw,,0,0,0,,{{\\an7\\pos({tx + 8},{ty + 4})\\fs{fontsize}\\bord0\\shad0\\1c&H00000000&\\b1}}{_ass_escape_text(lbl)}"
            )
    return "\n".join(lines) + "\n"


def _render_tracked_boxes_ass_sync(
    video_path: Path,
    out_path: Path,
    slices: Sequence[Tuple[float, float, List[TrackedBoxFrame]]],
    w: int,
    h: int,
) -> Path:
    ass_content = _build_ass_overlay_content(slices, w, h, font_name="Inter")
    fd, ass_name = tempfile.mkstemp(prefix="hypeup_tracks_", suffix=".ass")
    os.close(fd)
    ass_path = Path(ass_name)
    try:
        ass_path.write_text(ass_content, encoding="utf-8")
        vf = f"ass='{_escape_filter_path(ass_path)}':fontsdir='{_escape_filter_path(FONT_PATH.parent)}'"
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(video_path),
                "-vf",
                vf,
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                str(out_path),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0 or not out_path.exists():
            raise RuntimeError(f"FFmpeg ASS tracked bbox render failed: {proc.stderr[-400:]}")
        return out_path
    finally:
        ass_path.unlink(missing_ok=True)


def _render_tracked_boxes_pillow_pipe_sync(
    video_path: Path,
    out_path: Path,
    keyframe_detections: Sequence[Tuple[float, Sequence[Any]]],
    dur: float,
    w: int,
    h: int,
    fps: float = 15.0,
) -> Path:
    slices = interpolate_tracked_boxes(keyframe_detections, dur, fps=fps)
    if not slices:
        shutil.copy2(video_path, out_path)
        return out_path

    font_size = max(18, min(26, int(round(w * 0.030))))
    font = ImageFont.truetype(str(FONT_PATH), font_size) if FONT_PATH.exists() else ImageFont.load_default()
    slice_by_idx: Dict[int, List[TrackedBoxFrame]] = {int(round(t0 * fps)): boxes for t0, _, boxes in slices}
    total_frames = max(1, int(math.ceil(dur * fps)))

    proc = subprocess.Popen(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(video_path),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgba",
            "-s",
            f"{w}x{h}",
            "-r",
            f"{fps:.2f}",
            "-i",
            "pipe:0",
            "-filter_complex",
            "[0:v][1:v]overlay=0:0:shortest=1[vout]",
            "-map",
            "[vout]",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            str(out_path),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    empty_bytes = bytes(w * h * 4)
    assert proc.stdin is not None
    try:
        for idx in range(total_frames):
            boxes = slice_by_idx.get(idx)
            if not boxes:
                proc.stdin.write(empty_bytes)
                continue
            canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(canvas)
            for tb in boxes:
                ymin, xmin, ymax, xmax = tb.box2d
                x0, y0 = int(round(xmin * w / 1000.0)), int(round(ymin * h / 1000.0))
                x1, y1 = int(round(xmax * w / 1000.0)), int(round(ymax * h / 1000.0))
                col = _track_rgb(tb.track_id, tb.is_competitor)
                draw.rectangle([x0, y0, x1, y1], outline=col, width=5)
                lbl = f"{tb.label} ({tb.confidence:.2f}, {tb.screen_area_pct:.1f}%)"
                tbox = draw.textbbox((0, 0), lbl, font=font)
                tw, th = tbox[2] - tbox[0], tbox[3] - tbox[1]
                tx = max(0, min(w - tw - 14, x0))
                ty = max(0, y0 - th - 10)
                draw.rectangle([tx, ty, tx + tw + 14, ty + th + 8], fill=col)
                draw.text((tx + 7, ty + 3), lbl, fill=(0, 0, 0, 255), font=font)
            proc.stdin.write(canvas.tobytes())
        proc.stdin.close()
    except BrokenPipeError:
        pass
    _, stderr = proc.communicate(timeout=120)
    if proc.returncode != 0 or not out_path.exists():
        raise RuntimeError(f"FFmpeg raw RGBA tracked bbox render failed: {stderr.decode(errors='ignore')[-400:]}")
    return out_path


def render_tracked_boxes_overlay_sync(
    video_path: Path,
    out_path: Path,
    keyframe_detections: Sequence[Tuple[float, Sequence[Any]]],
    fps: float = 20.0,
) -> Path:
    """Burn smooth interpolated moving brand/subject bounding boxes onto a clip."""
    config.ensure_ffmpeg_on_path()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    dur, w, h, _ = _probe_video_info(video_path)
    slices = interpolate_tracked_boxes(keyframe_detections, duration_sec=dur, fps=fps)
    if not slices:
        shutil.copy2(video_path, out_path)
        return out_path

    try:
        return _render_tracked_boxes_ass_sync(video_path, out_path, slices, w, h)
    except Exception as exc:
        logger.warning("ASS tracked box render failed, falling back to Pillow RGBA pipe: %s", exc)
        return _render_tracked_boxes_pillow_pipe_sync(video_path, out_path, keyframe_detections, dur, w, h, fps=min(15.0, fps))


async def render_tracked_boxes_overlay(
    video_path: Path,
    out_path: Path,
    keyframe_detections: Sequence[Tuple[float, Sequence[Any]]],
    fps: float = 20.0,
) -> Path:
    return await asyncio.to_thread(
        render_tracked_boxes_overlay_sync,
        video_path,
        out_path,
        keyframe_detections,
        fps,
    )
