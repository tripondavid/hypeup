"""Static 9:16 vertical reframing pipeline (C4) with Sponsor logo-aware crop and blur-pad fallback."""
from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import config
from contracts.schemas import AspectRatio, ClipMode, CropKeyframe, ReframeGeometry, ReframeMethod

logger = logging.getLogger(__name__)

_ASPECT_DIMS: dict[AspectRatio, Tuple[int, int]] = {
    "9:16": (720, 1280),
    "1:1": (720, 720),
    "16:9": (1280, 720),
}


@dataclass(frozen=True)
class ReframePlan:
    method: ReframeMethod
    filter_spec: str
    uses_filter_complex: bool
    dst_w: int
    dst_h: int
    crop_box_px: Optional[Tuple[int, int, int, int]] = None  # (x, y, w, h) in source pixels
    geometry: Optional[ReframeGeometry] = None


def _build_geometry(
    src_w: int,
    src_h: int,
    dst_w: int,
    dst_h: int,
    method: ReframeMethod,
    crop_track: Sequence[CropKeyframe] = (),
) -> ReframeGeometry:
    return ReframeGeometry(
        srcWidth=max(1, int(src_w)),
        srcHeight=max(1, int(src_h)),
        dstWidth=max(1, int(dst_w)),
        dstHeight=max(1, int(dst_h)),
        method=method,
        cropTrack=list(crop_track),
    )


@dataclass(frozen=True)
class KeyframeTarget:
    t_sec: float
    brand_boxes: Tuple[Tuple[int, int, int, int], ...] = ()
    subject_box: Optional[Tuple[int, int, int, int]] = None


def target_dimensions(aspect_ratio: AspectRatio) -> Tuple[int, int]:
    return _ASPECT_DIMS.get(aspect_ratio, (720, 1280))


def aspect_ratio_matches(
    src_w: int,
    src_h: int,
    aspect_ratio: AspectRatio = "9:16",
    tolerance: float = 0.05,
) -> bool:
    """Return True if source video aspect ratio already matches target aspectRatio within tolerance."""
    if src_w <= 0 or src_h <= 0:
        return False
    dst_w, dst_h = target_dimensions(aspect_ratio)
    src_ratio = src_w / float(src_h)
    dst_ratio = dst_w / float(dst_h)
    return abs(src_ratio - dst_ratio) / dst_ratio <= tolerance


def _even(value: int, minimum: int = 2) -> int:
    v = max(minimum, int(value))
    return v - (v % 2)


def _compute_crop_size(src_w: int, src_h: int, dst_w: int, dst_h: int) -> Tuple[int, int]:
    target_ratio = dst_w / dst_h
    src_ratio = src_w / max(1, src_h)
    if src_ratio > target_ratio:
        crop_h = _even(src_h)
        crop_w = min(_even(src_w), _even(int(round(crop_h * target_ratio))))
    else:
        crop_w = _even(src_w)
        crop_h = min(_even(src_h), _even(int(round(crop_w / target_ratio))))
    return crop_w, crop_h


def build_crop_filter(x: int, y: int, crop_w: int, crop_h: int, dst_w: int, dst_h: int) -> str:
    return f"crop={crop_w}:{crop_h}:{x}:{y},scale={dst_w}:{dst_h}:flags=lanczos,setsar=1"


def build_center_crop_filter(src_w: int, src_h: int, dst_w: int, dst_h: int) -> Tuple[str, Tuple[int, int, int, int]]:
    crop_w, crop_h = _compute_crop_size(src_w, src_h, dst_w, dst_h)
    x = max(0, (src_w - crop_w) // 2)
    y = max(0, (src_h - crop_h) // 2)
    return build_crop_filter(x, y, crop_w, crop_h, dst_w, dst_h), (x, y, crop_w, crop_h)


def build_fit_with_blur_filter(dst_w: int, dst_h: int) -> str:
    return (
        f"[0:v]split=2[bg][fg];"
        f"[bg]scale={dst_w}:{dst_h}:force_original_aspect_ratio=increase,"
        f"crop={dst_w}:{dst_h},gblur=sigma=24[bgb];"
        f"[fg]scale={dst_w}:{dst_h}:force_original_aspect_ratio=decrease[fgs];"
        f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1[vout]"
    )


def _norm_box_to_pixels(
    box2d: Sequence[int],
    src_w: int,
    src_h: int,
    pad_frac: float = 0.08,
) -> Tuple[int, int, int, int]:
    ymin, xmin, ymax, xmax = box2d
    x1 = (xmin / 1000.0) * src_w
    y1 = (ymin / 1000.0) * src_h
    x2 = (xmax / 1000.0) * src_w
    y2 = (ymax / 1000.0) * src_h
    bw = max(1.0, x2 - x1)
    bh = max(1.0, y2 - y1)
    px1 = max(0, int(round(x1 - bw * pad_frac)))
    py1 = max(0, int(round(y1 - bh * pad_frac)))
    px2 = min(src_w, int(round(x2 + bw * pad_frac)))
    py2 = min(src_h, int(round(y2 + bh * pad_frac)))
    return px1, py1, px2, py2


def choose_reframe_plan(
    src_w: int,
    src_h: int,
    aspect_ratio: AspectRatio = "9:16",
    mode: ClipMode = "HIGHLIGHTS",
    logo_box: Optional[Sequence[int]] = None,
    subject_box: Optional[Sequence[int]] = None,
    reframe_override: Optional[ReframeMethod] = None,
) -> ReframePlan:
    """Choose static crop or fit-with-blur plan keeping target logo/subject visible."""
    dst_w, dst_h = target_dimensions(aspect_ratio)
    crop_w, crop_h = _compute_crop_size(src_w, src_h, dst_w, dst_h)

    if reframe_override == "FIT_BLUR_PAD":
        return ReframePlan(
            method="FIT_BLUR_PAD",
            filter_spec=build_fit_with_blur_filter(dst_w, dst_h),
            uses_filter_complex=True,
            dst_w=dst_w,
            dst_h=dst_h,
            crop_box_px=None,
            geometry=_build_geometry(src_w, src_h, dst_w, dst_h, "FIT_BLUR_PAD"),
        )

    if reframe_override == "CENTER_CROP":
        center_vf, crop_px = build_center_crop_filter(src_w, src_h, dst_w, dst_h)
        cx, cy, cw, ch = crop_px
        return ReframePlan(
            method="CENTER_CROP",
            filter_spec=center_vf,
            uses_filter_complex=False,
            dst_w=dst_w,
            dst_h=dst_h,
            crop_box_px=crop_px,
            geometry=_build_geometry(
                src_w, src_h, dst_w, dst_h, "CENTER_CROP",
                [CropKeyframe(tSec=0.0, x=float(cx), y=float(cy), w=float(cw), h=float(ch))],
            ),
        )

    if logo_box is not None and len(logo_box) == 4:
        lx1, ly1, lx2, ly2 = _norm_box_to_pixels(logo_box, src_w, src_h, pad_frac=0.08)
        logo_w = lx2 - lx1
        logo_h = ly2 - ly1
        if logo_w <= crop_w and logo_h <= crop_h:
            cx = (lx1 + lx2) // 2 - crop_w // 2
            cy = (ly1 + ly2) // 2 - crop_h // 2
            cx = max(0, min(src_w - crop_w, cx))
            cy = max(0, min(src_h - crop_h, cy))
            # Verify raw unpadded box is completely inside crop window
            raw_x1 = (logo_box[1] / 1000.0) * src_w
            raw_y1 = (logo_box[0] / 1000.0) * src_h
            raw_x2 = (logo_box[3] / 1000.0) * src_w
            raw_y2 = (logo_box[2] / 1000.0) * src_h
            if cx <= raw_x1 and raw_x2 <= (cx + crop_w) and cy <= raw_y1 and raw_y2 <= (cy + crop_h):
                return ReframePlan(
                    method="LOGO_AWARE_CROP",
                    filter_spec=build_crop_filter(cx, cy, crop_w, crop_h, dst_w, dst_h),
                    uses_filter_complex=False,
                    dst_w=dst_w,
                    dst_h=dst_h,
                    crop_box_px=(cx, cy, crop_w, crop_h),
                    geometry=_build_geometry(
                        src_w, src_h, dst_w, dst_h, "LOGO_AWARE_CROP",
                        [CropKeyframe(tSec=0.0, x=float(cx), y=float(cy), w=float(crop_w), h=float(crop_h))],
                    ),
                )
        # Cropping to 9:16 would clip the logo -> preserve entire frame with blurred padding
        return ReframePlan(
            method="FIT_BLUR_PAD",
            filter_spec=build_fit_with_blur_filter(dst_w, dst_h),
            uses_filter_complex=True,
            dst_w=dst_w,
            dst_h=dst_h,
            crop_box_px=None,
            geometry=_build_geometry(src_w, src_h, dst_w, dst_h, "FIT_BLUR_PAD"),
        )

    if subject_box is not None and len(subject_box) == 4:
        sx1, sy1, sx2, sy2 = _norm_box_to_pixels(subject_box, src_w, src_h, pad_frac=0.0)
        if (sx2 - sx1) > crop_w or (sy2 - sy1) > crop_h:
            return ReframePlan(
                method="FIT_BLUR_PAD",
                filter_spec=build_fit_with_blur_filter(dst_w, dst_h),
                uses_filter_complex=True,
                dst_w=dst_w,
                dst_h=dst_h,
                crop_box_px=None,
                geometry=_build_geometry(src_w, src_h, dst_w, dst_h, "FIT_BLUR_PAD"),
            )
        cx = max(0, min(src_w - crop_w, (sx1 + sx2) // 2 - crop_w // 2))
        cy = max(0, min(src_h - crop_h, (sy1 + sy2) // 2 - crop_h // 2))
        return ReframePlan(
            method="SUBJECT_CROP",
            filter_spec=build_crop_filter(cx, cy, crop_w, crop_h, dst_w, dst_h),
            uses_filter_complex=False,
            dst_w=dst_w,
            dst_h=dst_h,
            crop_box_px=(cx, cy, crop_w, crop_h),
            geometry=_build_geometry(
                src_w, src_h, dst_w, dst_h, "SUBJECT_CROP",
                [CropKeyframe(tSec=0.0, x=float(cx), y=float(cy), w=float(crop_w), h=float(crop_h))],
            ),
        )

    center_vf, crop_px = build_center_crop_filter(src_w, src_h, dst_w, dst_h)
    cx, cy, cw, ch = crop_px
    return ReframePlan(
        method="CENTER_CROP",
        filter_spec=center_vf,
        uses_filter_complex=False,
        dst_w=dst_w,
        dst_h=dst_h,
        crop_box_px=crop_px,
        geometry=_build_geometry(
            src_w, src_h, dst_w, dst_h, "CENTER_CROP",
            [CropKeyframe(tSec=0.0, x=float(cx), y=float(cy), w=float(cw), h=float(ch))],
        ),
    )


def smooth_crop_positions(
    keyframes: Sequence[Tuple[float, float]],
    max_offset: int,
    max_velocity_px_per_sec: float = 220.0,
) -> List[Tuple[float, float]]:
    """Clamp crop offsets, smooth interior points [0.25, 0.5, 0.25], and limit pan velocity."""
    if not keyframes:
        return []
    upper = float(max(0, int(max_offset)))
    ordered = sorted((float(t), max(0.0, min(upper, float(v)))) for t, v in keyframes)
    if len(ordered) == 1 or upper == 0.0:
        return [(round(ordered[0][0], 3), round(ordered[0][1], 2))] if len(ordered) == 1 else [
            (round(t, 3), 0.0) for t, _ in ordered
        ]

    times = [t for t, _ in ordered]
    vals = [v for _, v in ordered]
    smoothed = list(vals)
    for i in range(1, len(vals) - 1):
        smoothed[i] = 0.25 * vals[i - 1] + 0.5 * vals[i] + 0.25 * vals[i + 1]

    vel_clamped = [max(0.0, min(upper, smoothed[0]))]
    for i in range(1, len(smoothed)):
        dt = max(0.05, times[i] - times[i - 1])
        max_step = max_velocity_px_per_sec * dt
        prev = vel_clamped[-1]
        cur = max(prev - max_step, min(prev + max_step, smoothed[i]))
        vel_clamped.append(max(0.0, min(upper, cur)))

    return [(round(times[i], 3), round(vel_clamped[i], 2)) for i in range(len(times))]


def build_dynamic_crop_expression(
    keyframes: Sequence[Tuple[float, float]],
    max_offset: int,
) -> str:
    """Build a clamped piecewise-linear FFmpeg crop x(t)/y(t) expression across keyframes."""
    upper = max(0, int(max_offset))
    if not keyframes or upper == 0:
        return "0"

    deduped: List[Tuple[float, float]] = []
    for t_sec, val in sorted((float(t), max(0.0, min(float(upper), float(v)))) for t, v in keyframes):
        if deduped and abs(t_sec - deduped[-1][0]) < 0.01:
            deduped[-1] = (t_sec, val)
        else:
            deduped.append((t_sec, val))

    if len(deduped) == 1:
        return str(max(0, min(upper, int(round(deduped[0][1])))))

    vals = [v for _, v in deduped]
    if max(vals) - min(vals) <= 1.0:
        return str(max(0, min(upper, int(round(sum(vals) / len(vals))))))

    t0, x0 = deduped[0]
    tk, xk = deduped[-1]
    terms: List[str] = [f"lt(t,{t0:.3f})*{x0:.2f}"]
    for i in range(len(deduped) - 1):
        ti, xi = deduped[i]
        tn, xn = deduped[i + 1]
        dt = max(0.001, tn - ti)
        slope = (xn - xi) / dt
        if abs(slope) < 1e-4:
            seg = f"{xi:.2f}"
        else:
            sign = "+" if slope >= 0 else "-"
            seg = f"({xi:.2f}{sign}{abs(slope):.3f}*(t-{ti:.3f}))"
        terms.append(f"gte(t,{ti:.3f})*lt(t,{tn:.3f})*{seg}")
    terms.append(f"gte(t,{tk:.3f})*{xk:.2f}")
    return f"clip({'+'.join(terms)},0,{upper})"


def choose_dynamic_reframe_plan(
    src_w: int,
    src_h: int,
    aspect_ratio: AspectRatio = "9:16",
    mode: ClipMode = "HIGHLIGHTS",
    keyframes: Optional[Sequence[KeyframeTarget]] = None,
    logo_box: Optional[Sequence[int]] = None,
    subject_box: Optional[Sequence[int]] = None,
    reframe_override: Optional[ReframeMethod] = None,
) -> ReframePlan:
    """Choose smooth pan-and-scan dynamic crop across keyframes, or fit-with-blur when wide targets would be clipped."""
    if reframe_override in ("FIT_BLUR_PAD", "CENTER_CROP") or not keyframes:
        return choose_reframe_plan(
            src_w=src_w,
            src_h=src_h,
            aspect_ratio=aspect_ratio,
            mode=mode,
            logo_box=logo_box,
            subject_box=subject_box,
            reframe_override=reframe_override,
        )

    dst_w, dst_h = target_dimensions(aspect_ratio)
    crop_w, crop_h = _compute_crop_size(src_w, src_h, dst_w, dst_h)
    max_x = max(0, src_w - crop_w)
    max_y = max(0, src_h - crop_h)
    default_cx = max_x // 2
    default_cy = max_y // 2

    raw_x: List[Tuple[float, float]] = []
    raw_y: List[Tuple[float, float]] = []
    saw_brand = False
    saw_subject = False

    def _union_px(boxes: Sequence[Sequence[int]], pad_frac: float) -> Tuple[int, int, int, int]:
        pxs = [_norm_box_to_pixels(b, src_w, src_h, pad_frac=pad_frac) for b in boxes if len(b) == 4]
        return (
            min(p[0] for p in pxs),
            min(p[1] for p in pxs),
            max(p[2] for p in pxs),
            max(p[3] for p in pxs),
        )

    for kf in sorted(keyframes, key=lambda k: k.t_sec):
        brands = [b for b in kf.brand_boxes if len(b) == 4]
        subj = kf.subject_box if (kf.subject_box is not None and len(kf.subject_box) == 4) else None

        if mode == "SPONSOR":
            targets = list(brands)
            if brands:
                saw_brand = True
            if subj is not None:
                saw_subject = True
                if brands:
                    targets.append(subj)
                else:
                    targets = [subj]
            if targets:
                ux1, uy1, ux2, uy2 = _union_px(targets, pad_frac=0.06 if brands else 0.0)
                if brands and ((ux2 - ux1) > crop_w or (uy2 - uy1) > crop_h):
                    return ReframePlan(
                        method="FIT_BLUR_PAD",
                        filter_spec=build_fit_with_blur_filter(dst_w, dst_h),
                        uses_filter_complex=True,
                        dst_w=dst_w,
                        dst_h=dst_h,
                        crop_box_px=None,
                        geometry=_build_geometry(src_w, src_h, dst_w, dst_h, "FIT_BLUR_PAD"),
                    )
                cx = float((ux1 + ux2) // 2 - crop_w // 2)
                cy = float((uy1 + uy2) // 2 - crop_h // 2)
            else:
                cx, cy = float(default_cx), float(default_cy)
        else:
            if brands:
                saw_brand = True
                ux1, uy1, ux2, uy2 = _union_px(brands, pad_frac=0.06)
                if (ux2 - ux1) > crop_w or (uy2 - uy1) > crop_h:
                    return ReframePlan(
                        method="FIT_BLUR_PAD",
                        filter_spec=build_fit_with_blur_filter(dst_w, dst_h),
                        uses_filter_complex=True,
                        dst_w=dst_w,
                        dst_h=dst_h,
                        crop_box_px=None,
                        geometry=_build_geometry(src_w, src_h, dst_w, dst_h, "FIT_BLUR_PAD"),
                    )
                cx = float((ux1 + ux2) // 2 - crop_w // 2)
                cy = float((uy1 + uy2) // 2 - crop_h // 2)
            elif subj is not None:
                saw_subject = True
                sx1, sy1, sx2, sy2 = _norm_box_to_pixels(subj, src_w, src_h, pad_frac=0.0)
                if (sx2 - sx1) > crop_w * 1.15 or (sy2 - sy1) > crop_h * 1.15:
                    return ReframePlan(
                        method="FIT_BLUR_PAD",
                        filter_spec=build_fit_with_blur_filter(dst_w, dst_h),
                        uses_filter_complex=True,
                        dst_w=dst_w,
                        dst_h=dst_h,
                        crop_box_px=None,
                        geometry=_build_geometry(src_w, src_h, dst_w, dst_h, "FIT_BLUR_PAD"),
                    )
                cx = float((sx1 + sx2) // 2 - crop_w // 2)
                cy = float((sy1 + sy2) // 2 - crop_h // 2)
            else:
                cx, cy = float(default_cx), float(default_cy)

        raw_x.append((kf.t_sec, cx))
        raw_y.append((kf.t_sec, cy))

    if not saw_brand and not saw_subject:
        return choose_reframe_plan(
            src_w=src_w,
            src_h=src_h,
            aspect_ratio=aspect_ratio,
            mode=mode,
            logo_box=logo_box,
            subject_box=subject_box,
        )

    smooth_x = smooth_crop_positions(raw_x, max_offset=max_x)
    smooth_y = smooth_crop_positions(raw_y, max_offset=max_y)
    x_expr = build_dynamic_crop_expression(smooth_x, max_offset=max_x)
    y_expr = build_dynamic_crop_expression(smooth_y, max_offset=max_y)
    method: ReframeMethod = "LOGO_AWARE_CROP" if saw_brand else "SUBJECT_CROP"

    first_x = max(0, min(max_x, int(round(smooth_x[0][1]))))
    first_y = max(0, min(max_y, int(round(smooth_y[0][1]))))
    crop_track = [
        CropKeyframe(
            tSec=round(smooth_x[i][0], 3),
            x=round(smooth_x[i][1], 2),
            y=round(smooth_y[i][1], 2),
            w=float(crop_w),
            h=float(crop_h),
        )
        for i in range(len(smooth_x))
    ]
    filter_spec = f"crop=w={crop_w}:h={crop_h}:x='{x_expr}':y='{y_expr}',scale={dst_w}:{dst_h}:flags=lanczos,setsar=1"
    return ReframePlan(
        method=method,
        filter_spec=filter_spec,
        uses_filter_complex=False,
        dst_w=dst_w,
        dst_h=dst_h,
        crop_box_px=(first_x, first_y, crop_w, crop_h),
        geometry=_build_geometry(src_w, src_h, dst_w, dst_h, method, crop_track),
    )


def render_reframed_clip_sync(
    footage_path: Path,
    start_sec: float,
    end_sec: float,
    out_clean_path: Path,
    plan: ReframePlan,
    has_audio: bool = True,
) -> Path:
    """Slice [start_sec, end_sec] and render a clean reframed H.264/AAC MP4."""
    config.ensure_ffmpeg_on_path()
    out_clean_path.parent.mkdir(parents=True, exist_ok=True)
    duration = max(0.5, float(end_sec) - float(start_sec))

    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        f"{max(0.0, float(start_sec)):.3f}",
        "-i",
        str(footage_path),
        "-t",
        f"{duration:.3f}",
    ]

    if plan.uses_filter_complex:
        cmd.extend(["-filter_complex", plan.filter_spec, "-map", "[vout]"])
    else:
        cmd.extend(["-vf", plan.filter_spec, "-map", "0:v:0"])

    if has_audio:
        cmd.extend(["-map", "0:a?", "-c:a", "aac", "-b:a", "128k"])
    else:
        cmd.append("-an")

    cmd.extend(
        [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(out_clean_path),
        ]
    )

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0 or not out_clean_path.exists():
        raise RuntimeError(f"FFmpeg reframe failed: {proc.stderr[-500:]}")
    return out_clean_path


async def render_reframed_clip(
    footage_path: Path,
    start_sec: float,
    end_sec: float,
    out_clean_path: Path,
    plan: ReframePlan,
    has_audio: bool = True,
) -> Path:
    return await asyncio.to_thread(
        render_reframed_clip_sync,
        footage_path,
        start_sec,
        end_sec,
        out_clean_path,
        plan,
        has_audio,
    )


def _extract_mid_frame_sync(video_path: Path, out_jpg: Path, duration_sec: float) -> bool:
    config.ensure_ffmpeg_on_path()
    ts = max(0.2, duration_sec / 2.0)
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{ts:.2f}",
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


async def recheck_exported_sponsor_logo(
    footage_path: Path,
    start_sec: float,
    end_sec: float,
    out_clean_path: Path,
    plan: ReframePlan,
    brand_name: str,
    sponsor_logo_path: Optional[Path] = None,
    has_audio: bool = True,
) -> ReframePlan:
    """In SPONSOR mode, verify the logo survived the 9:16 crop; fall back to FIT_BLUR_PAD if lost."""
    settings = config.get_settings()
    if settings.mock_ai or not settings.gemini_api_key or plan.method != "LOGO_AWARE_CROP":
        return plan

    fd, tmp_name = tempfile.mkstemp(prefix="hypeup_recheck_", suffix=".jpg")
    os.close(fd)
    tmp_jpg = Path(tmp_name)
    try:
        clip_dur = max(1.0, end_sec - start_sec)
        ok = await asyncio.to_thread(_extract_mid_frame_sync, out_clean_path, tmp_jpg, clip_dur)
        if not ok:
            return plan

        from adapters import gemini_adapter

        result = await gemini_adapter.audit_single_frame(
            frame_path=tmp_jpg,
            target_brand=brand_name,
            reference_logo_path=sponsor_logo_path,
            block_hate_speech=False,
        )
        has_target_logo = any(not d.isCompetitor for d in result.detections)
        if has_target_logo:
            return plan

        logger.info(
            "Sponsor logo '%s' lost in %s crop on %s; re-rendering with FIT_BLUR_PAD",
            brand_name,
            plan.method,
            out_clean_path.name,
        )
        src_w = plan.geometry.srcWidth if plan.geometry else plan.dst_w
        src_h = plan.geometry.srcHeight if plan.geometry else plan.dst_h
        fallback_plan = ReframePlan(
            method="FIT_BLUR_PAD",
            filter_spec=build_fit_with_blur_filter(plan.dst_w, plan.dst_h),
            uses_filter_complex=True,
            dst_w=plan.dst_w,
            dst_h=plan.dst_h,
            crop_box_px=None,
            geometry=_build_geometry(src_w, src_h, plan.dst_w, plan.dst_h, "FIT_BLUR_PAD"),
        )
        await render_reframed_clip(
            footage_path=footage_path,
            start_sec=start_sec,
            end_sec=end_sec,
            out_clean_path=out_clean_path,
            plan=fallback_plan,
            has_audio=has_audio,
        )
        return fallback_plan
    except Exception as exc:
        logger.warning("Sponsor logo re-check skipped due to error: %s", exc)
        return plan
    finally:
        tmp_jpg.unlink(missing_ok=True)
