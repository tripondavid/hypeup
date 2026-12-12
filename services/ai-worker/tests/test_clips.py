"""Tests for Pillar I clipping, 9:16 reframing, and hook burn-in (Agent B)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

WORKER_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = WORKER_DIR.parents[1]
for _p in (str(REPO_ROOT), str(WORKER_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import config
from contracts.schemas import EventClip
from main import app
from pipelines import clips as clips_pipeline
from pipelines import reframe as reframe_pipeline
from pipelines import render as render_pipeline

FIXTURE_MP4 = REPO_ROOT / "uploads" / "demo" / "festival-fixture.mp4"


def _ffprobe_info(path: Path) -> dict:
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
            str(path),
        ],
        text=True,
        timeout=15,
    )
    return json.loads(out)


def test_reframe_plan_selection_and_fallbacks():
    # 16:9 640x360 -> 9:16 crop width is 202px
    plan_center = reframe_pipeline.choose_reframe_plan(640, 360, aspect_ratio="9:16", mode="HIGHLIGHTS")
    assert plan_center.method == "CENTER_CROP"
    assert plan_center.dst_w == 720 and plan_center.dst_h == 1280
    assert plan_center.crop_box_px == (219, 0, 202, 360)

    # VOLT left-side logo [541, 14, 715, 237] fits inside 202px crop at x=0
    plan_logo = reframe_pipeline.choose_reframe_plan(
        640, 360, aspect_ratio="9:16", mode="SPONSOR", logo_box=(541, 14, 715, 237)
    )
    assert plan_logo.method == "LOGO_AWARE_CROP"
    assert plan_logo.crop_box_px is not None
    assert plan_logo.crop_box_px[0] == 0

    # Wide logo [200, 100, 600, 750] (416px wide > 202px) falls back to FIT_BLUR_PAD
    plan_blur = reframe_pipeline.choose_reframe_plan(
        640, 360, aspect_ratio="9:16", mode="SPONSOR", logo_box=(200, 100, 600, 750)
    )
    assert plan_blur.method == "FIT_BLUR_PAD"
    assert plan_blur.uses_filter_complex is True

    # Subject crop in HIGHLIGHTS mode
    plan_subj = reframe_pipeline.choose_reframe_plan(
        640, 360, aspect_ratio="9:16", mode="HIGHLIGHTS", subject_box=(100, 700, 900, 950)
    )
    assert plan_subj.method == "SUBJECT_CROP"
    assert plan_subj.crop_box_px is not None
    assert plan_subj.crop_box_px[0] > 219


def test_fit_with_blur_and_hook_render_paths(tmp_path):
    clean_out = tmp_path / "blur_clean.mp4"
    plan_blur = reframe_pipeline.choose_reframe_plan(
        640, 360, aspect_ratio="9:16", mode="SPONSOR", logo_box=(200, 100, 600, 750)
    )
    reframe_pipeline.render_reframed_clip_sync(
        footage_path=FIXTURE_MP4,
        start_sec=18.0,
        end_sec=26.0,
        out_clean_path=clean_out,
        plan=plan_blur,
        has_audio=True,
    )
    info = _ffprobe_info(clean_out)
    v_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert v_stream["width"] == 720 and v_stream["height"] == 1280
    assert 7.5 <= float(info["format"]["duration"]) <= 8.5

    # Test drawtext with Romanian diacritics
    hook_dt = tmp_path / "hook_drawtext.mp4"
    render_pipeline.burn_hook_overlay_sync(
        clean_clip_path=clean_out,
        out_path=hook_dt,
        hook_text="Energie maximă cu VOLT!",
        force_pillow=False,
    )
    assert hook_dt.exists() and hook_dt.stat().st_size > 1000

    # Test Pillow RGBA PNG overlay fallback directly
    hook_pil = tmp_path / "hook_pillow.mp4"
    render_pipeline.burn_hook_overlay_sync(
        clean_clip_path=clean_out,
        out_path=hook_pil,
        hook_text="Energie maximă cu VOLT! ăâîșț",
        force_pillow=True,
    )
    assert hook_pil.exists() and hook_pil.stat().st_size > 1000


def test_clips_and_render_endpoints_mock_mode(monkeypatch):
    monkeypatch.setenv("MOCK_AI", "true")
    client = TestClient(app)

    for mode in ("HIGHLIGHTS", "SPONSOR"):
        resp = client.post(
            "/clips",
            json={
                "footage": {
                    "id": f"foot_test_{mode.lower()}",
                    "campaignId": "camp_volt",
                    "videoUrl": "/media/demo/festival-fixture.mp4",
                    "durationSec": 48.0,
                    "uploadedAt": "2026-12-12T13:55:00Z",
                },
                "footagePath": "uploads/demo/festival-fixture.mp4",
                "mode": mode,
                "aspectRatio": "9:16",
                "maxClips": 3,
                "sponsorLogoPath": "uploads/demo/volt.png",
                "brandName": "VOLT",
            },
        )
        assert resp.status_code == 200, resp.text
        clips = [EventClip.model_validate(item) for item in resp.json()]
        assert len(clips) == 3

        # Verify non-overlapping, 7-15s, 720x1280 playable files
        sorted_clips = sorted(clips, key=lambda c: c.startSec)
        for idx, c in enumerate(sorted_clips):
            dur = c.endSec - c.startSec
            assert 7.0 <= dur <= 15.0
            if idx > 0:
                assert sorted_clips[idx - 1].endSec <= c.startSec + 0.05
            disk_path = config.resolve_media_path(c.clipUrl)
            assert disk_path.exists()
            info = _ffprobe_info(disk_path)
            v_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
            assert v_stream["codec_name"] == "h264"
            assert v_stream["width"] == 720 and v_stream["height"] == 1280
            assert 6.9 <= float(info["format"]["duration"]) <= 15.1

        if mode == "SPONSOR":
            assert any(c.reasonTag == "SPONSOR_VISIBLE" for c in clips)

    # Test /render-clip with edited Romanian hook produces a fresh file without double burn
    edited_clip = clips[0].model_copy(update={"hookText": "Energie maximă cu VOLT!"})
    r1 = client.post(
        "/render-clip",
        json={
            "clip": edited_clip.model_dump(mode="json"),
            "footagePath": "uploads/demo/festival-fixture.mp4",
        },
    )
    assert r1.status_code == 200, r1.text
    out1 = EventClip.model_validate(r1.json())
    assert out1.clipUrl != clips[0].clipUrl
    assert out1.clipUrl.startswith("/media/clips/")
    assert config.resolve_media_path(out1.clipUrl).exists()


def test_clips_short_phrase_window_preserved_uncut(monkeypatch, tmp_path):
    monkeypatch.setenv("MOCK_AI", "true")
    config.ensure_ffmpeg_on_path()
    short_mp4 = tmp_path / "phrase_12_5s.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            "0",
            "-i",
            str(FIXTURE_MP4),
            "-t",
            "12.5",
            "-c",
            "copy",
            str(short_mp4),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )

    client = TestClient(app)
    resp = client.post(
        "/clips",
        json={
            "footage": {
                "id": "foot_phrase_12_5s",
                "campaignId": "camp_volt",
                "videoUrl": str(short_mp4),
                "durationSec": 12.5,
                "uploadedAt": "2026-12-12T15:36:00Z",
            },
            "footagePath": str(short_mp4),
            "mode": "HIGHLIGHTS",
            "aspectRatio": "9:16",
            "maxClips": 1,
        },
    )
    assert resp.status_code == 200, resp.text
    clips = [EventClip.model_validate(item) for item in resp.json()]
    actual_dur = round(clips_pipeline.probe_footage_sync(short_mp4).duration_sec, 2)
    assert len(clips) == 1
    assert clips[0].startSec == 0.0
    assert clips[0].endSec == actual_dur
