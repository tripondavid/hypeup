"""Tests for Pillar I clipping, 9:16 reframing, and hook burn-in (Agent B)."""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

WORKER_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = WORKER_DIR.parents[1]
for _p in (str(REPO_ROOT), str(WORKER_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import config
from adapters import yamnet_adapter
from contracts.schemas import EventClip, ReframeGeometry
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


def _clips_request(mode: str, footage_id: str) -> dict:
    return {
        "footage": {"id": footage_id, "campaignId": "camp_volt", "videoUrl": "/media/demo/festival-fixture.mp4",
                    "durationSec": 48.0, "uploadedAt": "2026-12-12T15:50:00Z"},
        "footagePath": "uploads/demo/festival-fixture.mp4", "mode": mode, "aspectRatio": "9:16", "maxClips": 3, "brandName": "VOLT",
    }


def test_clips_without_ai_have_no_text_and_plain_titles(monkeypatch):
    monkeypatch.setenv("MOCK_AI", "true")
    for mode in ("HIGHLIGHTS", "SPONSOR"):
        clips = TestClient(app).post("/clips", json=_clips_request(mode, f"foot_no_hook_{mode.lower()}")).json()
        assert clips and all(c.get("hookText") is None for c in clips)
        assert all(re.search(r" at \d+:\d\d$", c["title"]) or c["title"].startswith("VOLT logo") for c in clips)


def test_titles_come_from_the_words_spoken_in_each_moment(monkeypatch):
    """Both paid services are replaced, so this makes no calls."""
    from adapters import deepgram_adapter, gemini_adapter

    monkeypatch.setenv("MOCK_AI", "false")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "test")
    transcriptions, sent = [], []

    async def transcribe(video_path, language="multi", api_key=None):
        transcriptions.append(video_path)
        words = [deepgram_adapter.TranscriptWord(f"w{second}", second, second + 0.5, 1.0) for second in range(48)]
        return deepgram_adapter.TranscriptResult("", words, 48.0, 0.0, True, language)

    async def classify(candidates, **_):
        sent.extend(candidates)
        return [{"windowId": c["windowId"], "reasonTag": "ARTIST_SPEECH", "title": c["transcript"].split()[1]} for c in candidates]

    async def no_logo(**_):
        return gemini_adapter.FrameAuditResult([], False, "", "", 0.0, 0, 0)

    async def no_framing(**_):
        return {"brands": [], "subjectBox": None}

    async def cannot_watch(*_):
        raise RuntimeError("Gemini is busy")

    monkeypatch.setattr(gemini_adapter, "find_moments", cannot_watch)
    monkeypatch.setattr(deepgram_adapter, "transcribe_video", transcribe)
    monkeypatch.setattr(gemini_adapter, "classify_clip_candidates", classify)
    monkeypatch.setattr(gemini_adapter, "audit_single_frame", no_logo)
    monkeypatch.setattr(gemini_adapter, "detect_clip_framing_targets", no_framing)
    for mode in ("HIGHLIGHTS", "SPONSOR"):
        resp = TestClient(app).post("/clips", json=_clips_request(mode, "foot_spoken"))
        assert resp.status_code == 200, resp.text
        for clip in resp.json():
            assert clip.get("hookText") is None  # no text on the video unless the user adds it
            if mode == "HIGHLIGHTS":
                assert clip["startSec"] - 0.5 <= int(clip["title"][1:]) <= clip["endSec"]
    assert len(transcriptions) == 1  # Sponsor clips are named after the logo, so they need no transcript
    assert all(c["transcript"] and c["signal"] and "sound" in c for c in sent)


def test_loudness_is_measured():
    assert clips_pipeline.detect_loudness_peaks_sync(FIXTURE_MP4, True)


def test_cheering_beats_louder_talking():
    from pipelines import sound

    quiet = {name: 0.0 for name in (*sound.SPECIAL, *sound.COMMON)}
    heard = [(s / 2, {**quiet, "Talking": 0.9, "Cheering": 0.8 if 30 <= s / 2 <= 34 else 0.0}) for s in range(96)]
    assert sound.main_sound(heard, 0, 10) == "Talking"
    assert sound.main_sound(heard, 27, 37) == "Cheering"
    assert sound.main_sound([(1.0, quiet)], 0, 10) is None
    moments = sound.special_moments(heard)
    assert moments and all(30 <= second <= 34 for second, _ in moments)

    windows = clips_pipeline.build_candidate_windows(48.0, [(8.0, -5.0)], [], sound_moments=moments)
    for window in windows:
        window.heard = sound.main_sound(heard, window.start_sec, window.end_sec)
    best = clips_pipeline.select_non_overlapping(windows, 1, 48.0, "HIGHLIGHTS")[0]
    assert best.heard == "Cheering"


def test_clips_still_work_without_the_sound_model(monkeypatch):
    from pipelines import sound

    monkeypatch.setattr(sound, "MODEL", Path("missing.tflite"))
    assert sound.listen(FIXTURE_MP4) == []
    assert sound.special_moments([]) == [] and sound.main_sound([], 0, 10) is None


def _watching(monkeypatch, moments):
    """Gemini's answer is replaced, so this makes no calls."""
    from adapters import gemini_adapter

    monkeypatch.setenv("MOCK_AI", "false")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "")
    monkeypatch.setenv("CLIPS_USE_WATCH", "true")
    sent = []

    async def find(video, duration_sec, sounds, max_moments):
        sent.append(video)
        return moments

    async def no_framing(**_):
        return {"brands": [], "subjectBox": None}

    monkeypatch.setattr(gemini_adapter, "find_moments", find)
    monkeypatch.setattr(gemini_adapter, "detect_clip_framing_targets", no_framing)
    return sent


def test_gemini_picks_the_moments_and_says_why(monkeypatch):
    moment = {"reasonTag": "HUMAN_CONNECTION", "title": "The hug", "reason": "Two friends meet again."}
    sent = _watching(monkeypatch, [{**moment, "startSec": 20.0, "endSec": 23.0}, {**moment, "startSec": 21.0, "endSec": 30.0},
                                   {**moment, "startSec": 30.0, "endSec": 47.9}])
    clips = TestClient(app).post("/clips", json=_clips_request("HIGHLIGHTS", "foot_watched")).json()
    assert [(c["startSec"], c["endSec"]) for c in clips] == [(18.0, 25.0), (30.0, 45.0)]
    assert clips[0]["reason"] == "Two friends meet again." and clips[0]["title"] == "The hug" and clips[0]["hookText"] is None
    assert 1000 < len(sent[0]) < FIXTURE_MP4.stat().st_size * 2


def test_no_clips_when_nothing_stands_out(monkeypatch):
    _watching(monkeypatch, [])
    resp = TestClient(app).post("/clips", json=_clips_request("HIGHLIGHTS", "foot_boring"))
    assert resp.status_code == 200 and resp.json() == []


def test_plain_talking_gives_no_clips_without_ai(monkeypatch):
    from pipelines import sound

    quiet = {name: 0.0 for name in (*sound.SPECIAL, *sound.COMMON)}
    talk = [(s / 2, {**quiet, "Talking": 0.9}) for s in range(96)]
    monkeypatch.setenv("MOCK_AI", "true")
    monkeypatch.setattr(sound, "listen", lambda _: talk)
    assert TestClient(app).post("/clips", json=_clips_request("HIGHLIGHTS", "foot_talk")).json() == []

    cheer = [(s, {**scores, "Cheering": 0.8 if 30 <= s <= 34 else 0.0}) for s, scores in talk]
    monkeypatch.setattr(sound, "listen", lambda _: cheer)
    clips = TestClient(app).post("/clips", json=_clips_request("HIGHLIGHTS", "foot_cheer")).json()
    assert clips and all(c["reason"] == "Cheering can be heard here." for c in clips)


def test_cuts_land_between_sentences():
    from adapters.deepgram_adapter import TranscriptWord as Word

    words = [Word("Salut.", 0.0, 0.5, 1), Word("Azi", 1.4, 1.8, 1), Word("am", 1.9, 2.0, 1), Word("câștigat!", 9.0, 9.6, 1), Word("Deci", 9.8, 10.1, 1)]
    start, end = clips_pipeline.snap_to_sentences(2.0, 10.0, words, 10.3)
    assert (round(start, 2), round(end, 2)) == (1.25, 9.85)
    assert clips_pipeline.snap_to_sentences(5.0, 15.0, [], 20.0) == (5.0, 15.0)


def test_yamnet_category_mapping_and_summary():
    assert yamnet_adapter.map_label_to_category("Cheering") == "CROWD_PEAK"
    assert yamnet_adapter.map_label_to_category("Fireworks") == "FIREWORKS"
    assert yamnet_adapter.map_label_to_category("Speech") == "ARTIST_SPEECH"
    assert yamnet_adapter.map_label_to_category("Singing") == "MUSIC_DROP"
    assert yamnet_adapter.map_label_to_category("Silence") is None

    cats_music_only = yamnet_adapter.score_frame_categories({"Music": 0.90, "Speech": 0.15})
    assert "ARTIST_SPEECH" not in cats_music_only
    assert cats_music_only["MUSIC_DROP"] == 0.90

    cats_speech_dom = yamnet_adapter.score_frame_categories({"Music": 0.40, "Speech": 0.85, "Cheering": 0.72})
    assert cats_speech_dom["ARTIST_SPEECH"] == 0.85
    assert cats_speech_dom["CROWD_PEAK"] == 0.72

    fake_events = {
        "available": True,
        "peaks": {"CROWD_PEAK": [(12.0, 0.84)], "FIREWORKS": [], "ARTIST_SPEECH": [], "MUSIC_DROP": []},
        "timeline": [
            {"time_sec": 10.0, "labels": {"Cheering": 0.84, "Crowd": 0.76, "Music": 0.62}},
            {"time_sec": 14.0, "labels": {"Cheering": 0.50}},
        ],
    }
    summary = yamnet_adapter.summarize_window_audio(fake_events, 9.0, 19.0)
    assert summary == "Cheering (0.84), Crowd (0.76), Music (0.62)"


def test_yamnet_graceful_fallback_when_unavailable(monkeypatch, tmp_path):
    monkeypatch.setenv("MOCK_AI", "false")
    monkeypatch.setenv("GEMINI_API_KEY", "")

    with patch.object(yamnet_adapter, "MODEL_PATH", tmp_path / "missing_yamnet.tflite"):
        ev = yamnet_adapter.detect_audio_events_sync(FIXTURE_MP4)
        assert ev["available"] is False
        assert ev["timeline"] == []

        client = TestClient(app)
        resp = client.post(
            "/clips",
            json={
                "footage": {
                    "id": "foot_yamnet_fallback",
                    "campaignId": "camp_volt",
                    "videoUrl": "/media/demo/festival-fixture.mp4",
                    "durationSec": 48.0,
                    "uploadedAt": "2026-12-12T15:56:00Z",
                },
                "footagePath": "uploads/demo/festival-fixture.mp4",
                "mode": "HIGHLIGHTS",
                "aspectRatio": "9:16",
                "maxClips": 3,
            },
        )
        assert resp.status_code == 200, resp.text
        clips = [EventClip.model_validate(item) for item in resp.json()]
        assert len(clips) == 3


def test_speech_utterance_boundary_snapping():
    from types import SimpleNamespace

    words = [
        SimpleNamespace(word="Bună", start=11.4, end=11.8),
        SimpleNamespace(word="seara", start=11.9, end=12.4),
        SimpleNamespace(word="București", start=12.5, end=13.5),
        SimpleNamespace(word="suntem", start=13.7, end=14.5),
        SimpleNamespace(word="împreună!", start=14.6, end=15.8),
        # >= 0.7s pause -> distinct utterance
        SimpleNamespace(word="Mâinile", start=27.0, end=27.6),
        SimpleNamespace(word="sus!", start=27.7, end=28.3),
    ]
    utterances = clips_pipeline.group_utterances(words, pause_threshold=0.7, max_duration=12.0)
    assert len(utterances) == 2
    assert utterances[0].text == "Bună seara București suntem împreună!"
    assert utterances[1].text == "Mâinile sus!"

    blocks = clips_pipeline.build_timeline_blocks(duration_sec=40.0, bin_sec=2.0, words=words)
    cands = clips_pipeline.build_wsc_candidate_windows(
        duration_sec=40.0,
        timeline_blocks=blocks,
        utterances=utterances,
        loudness_peaks=[(5.0, -8.0)],
        loudness_jumps=[],
        scene_changes=[],
    )
    speech_cands = [c for c in cands if c.trigger_source == "SPEECH_UTTERANCE"]
    assert speech_cands
    top_speech = speech_cands[0]
    # Exact 0.8s lead-in and 1.8s reaction tail around [11.4, 15.8] -> [10.6, 17.6]
    assert top_speech.start_sec <= 10.61
    assert top_speech.end_sec >= 17.59
    assert 7.0 <= (top_speech.end_sec - top_speech.start_sec) <= 15.0
    assert "Bună seara București suntem împreună!" in top_speech.transcript_snippet


def test_loudness_contrast_detects_quiet_to_loud_drop():
    # Quiet buildup in bins 0..5 (~ -34 LUFS), sharp beat drop at bin 6 (t=12s, -10.5 LUFS)
    bin_lufs = {
        0: -32.0,
        1: -33.0,
        2: -34.0,
        3: -34.5,
        4: -34.0,
        5: -34.0,
        6: -10.5,
        7: -11.0,
        8: -12.0,
    }
    jumps = clips_pipeline.compute_loudness_jumps(bin_lufs, bin_sec=2.0, min_delta=2.5)
    assert jumps
    jump_t, jump_delta = jumps[0]
    assert jump_t == 12.0
    assert jump_delta == 23.5

    blocks = clips_pipeline.build_timeline_blocks(duration_sec=36.0, bin_sec=2.0, bin_lufs=bin_lufs)
    assert blocks[6].start_sec == 12.0
    assert blocks[6].loudness_delta == 23.5

    cands = clips_pipeline.build_wsc_candidate_windows(
        duration_sec=36.0,
        timeline_blocks=blocks,
        utterances=[],
        loudness_peaks=[(12.5, -10.5)],
        loudness_jumps=jumps,
        scene_changes=[],
    )
    drop_cands = [c for c in cands if c.trigger_source == "LOUDNESS_DROP"]
    assert drop_cands
    # Asymmetric WSC framing: 3.5s buildup + 6.5s climax around t=12.0 -> [8.5, 18.5]
    assert drop_cands[0].start_sec == 8.5
    assert drop_cands[0].end_sec == 18.5
    assert drop_cands[0].loudness_delta == 23.5


def test_diversity_selection_protects_speech_from_loudness_peaks():
    cands = [
        clips_pipeline.CandidateWindow(
            window_id="w1",
            start_sec=0.0,
            end_sec=10.0,
            source_signal="loudness",
            signal_strength=98.0,
            trigger_source="LOUDNESS_PEAK",
            reason_tag="CROWD_PEAK",
            selected_rank=1,
            keep=True,
        ),
        clips_pipeline.CandidateWindow(
            window_id="w2",
            start_sec=12.0,
            end_sec=22.0,
            source_signal="loudness",
            signal_strength=95.0,
            trigger_source="LOUDNESS_PEAK",
            reason_tag="CROWD_PEAK",
            selected_rank=2,
            keep=True,
        ),
        clips_pipeline.CandidateWindow(
            window_id="w3",
            start_sec=24.0,
            end_sec=34.0,
            source_signal="yamnet",
            signal_strength=92.0,
            trigger_source="YAMNET_CHEERING",
            reason_tag="CROWD_PEAK",
            selected_rank=3,
            keep=True,
        ),
        clips_pipeline.CandidateWindow(
            window_id="w4",
            start_sec=36.0,
            end_sec=46.0,
            source_signal="speech",
            signal_strength=65.0,
            trigger_source="SPEECH_UTTERANCE",
            reason_tag="ARTIST_SPEECH",
            selected_rank=4,
            keep=True,
        ),
    ]
    chosen = clips_pipeline.select_non_overlapping(
        candidates=cands,
        max_clips=3,
        duration_sec=50.0,
        mode="HIGHLIGHTS",
        backfill=False,
        enforce_diversity=True,
    )
    assert len(chosen) == 3
    assert any(c.trigger_source == "SPEECH_UTTERANCE" and c.reason_tag == "ARTIST_SPEECH" for c in chosen)


def test_reframe_highlights_brand_and_wide_subject():
    # Off-center left Coca-Cola logo in HIGHLIGHTS mode on 1024x576 shifts crop window to x=0
    plan_logo = reframe_pipeline.choose_reframe_plan(
        1024, 576, aspect_ratio="9:16", mode="HIGHLIGHTS", logo_box=(256, 0, 399, 281)
    )
    assert plan_logo.method == "LOGO_AWARE_CROP"
    assert plan_logo.crop_box_px is not None
    assert plan_logo.crop_box_px[0] == 0

    # Wide multi-brand union spanning left Coca-Cola + right Harman Kardon falls back to FIT_BLUR_PAD
    plan_wide = reframe_pipeline.choose_reframe_plan(
        1024, 576, aspect_ratio="9:16", mode="HIGHLIGHTS", logo_box=(256, 0, 672, 835)
    )
    assert plan_wide.method == "FIT_BLUR_PAD"
    assert plan_wide.uses_filter_complex is True

    # Wide subject in HIGHLIGHTS also preserves entire frame with blurred padding
    plan_wide_subj = reframe_pipeline.choose_reframe_plan(
        1024, 576, aspect_ratio="9:16", mode="HIGHLIGHTS", subject_box=(100, 100, 900, 800)
    )
    assert plan_wide_subj.method == "FIT_BLUR_PAD"


def test_dynamic_crop_expression_clamping_and_smoothing(tmp_path):
    # 1. Smoothing + velocity clamp + bounds clamping
    smoothed = reframe_pipeline.smooth_crop_positions(
        keyframes=[(0.5, -40.0), (1.5, 420.0), (2.5, 520.0)],
        max_offset=438,
        max_velocity_px_per_sec=180.0,
    )
    assert smoothed[0][1] == 0.0
    assert all(0.0 <= v <= 438.0 for _, v in smoothed)
    assert smoothed[1][1] - smoothed[0][1] <= 180.01

    expr = reframe_pipeline.build_dynamic_crop_expression(smoothed, max_offset=438)
    assert expr.startswith("clip(") and expr.endswith(",0,438)")

    # 2. Dynamic SUBJECT_CROP + real FFmpeg encode verification on FIXTURE_MP4 (640x360)
    kfs = [
        reframe_pipeline.KeyframeTarget(t_sec=0.5, subject_box=(150, 80, 850, 260)),
        reframe_pipeline.KeyframeTarget(t_sec=1.5, subject_box=(150, 420, 850, 600)),
        reframe_pipeline.KeyframeTarget(t_sec=2.5, subject_box=(150, 720, 850, 900)),
    ]
    dyn_plan = reframe_pipeline.choose_dynamic_reframe_plan(
        src_w=640, src_h=360, aspect_ratio="9:16", mode="HIGHLIGHTS", keyframes=kfs
    )
    assert dyn_plan.method == "SUBJECT_CROP"
    assert "x='clip(" in dyn_plan.filter_spec

    dyn_out = tmp_path / "dyn_pan.mp4"
    reframe_pipeline.render_reframed_clip_sync(
        footage_path=FIXTURE_MP4,
        start_sec=0.0,
        end_sec=3.0,
        out_clean_path=dyn_out,
        plan=dyn_plan,
        has_audio=True,
    )
    info = _ffprobe_info(dyn_out)
    v_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert v_stream["width"] == 720 and v_stream["height"] == 1280

    # 3. Simultaneous speaker + logo too wide in SPONSOR mode falls back cleanly to FIT_BLUR_PAD
    wide_sponsor = [
        reframe_pipeline.KeyframeTarget(
            t_sec=0.5,
            brand_boxes=((250, 20, 400, 220),),
            subject_box=(200, 680, 850, 920),
        )
    ]
    sponsor_plan = reframe_pipeline.choose_dynamic_reframe_plan(
        src_w=640, src_h=360, aspect_ratio="9:16", mode="SPONSOR", keyframes=wide_sponsor
    )
    assert sponsor_plan.method == "FIT_BLUR_PAD"


def test_multi_brand_linear_box_interpolation(tmp_path):
    # Two brands tracked simultaneously at 1Hz, Muller drops out after t=1.5s
    kfs = [
        (
            0.5,
            [
                {"label": "Coca-Cola", "confidence": 0.90, "box2d": (200, 100, 300, 300), "isCompetitor": False},
                {"label": "Muller", "confidence": 0.80, "box2d": (500, 600, 600, 800), "isCompetitor": True},
            ],
        ),
        (
            1.5,
            [
                {"label": "Coca-Cola", "confidence": 0.96, "box2d": (400, 300, 500, 500), "isCompetitor": False},
                {"label": "Muller", "confidence": 0.86, "box2d": (540, 640, 640, 840), "isCompetitor": True},
            ],
        ),
        (
            2.5,
            [
                {"label": "Coca-Cola", "confidence": 0.98, "box2d": (600, 500, 700, 700), "isCompetitor": False},
            ],
        ),
    ]
    slices = render_pipeline.interpolate_tracked_boxes(kfs, duration_sec=3.0, fps=20.0)
    assert slices

    # Around t=1.0s both tracks are active and midpoint-interpolated
    mid_slice = next(s for s in slices if s[0] <= 1.0 < s[1])
    by_label = {tb.label: tb for tb in mid_slice[2]}
    assert set(by_label.keys()) == {"Coca-Cola", "Muller"}
    assert by_label["Coca-Cola"].track_id != by_label["Muller"].track_id
    assert 290 <= by_label["Coca-Cola"].box2d[0] <= 320
    assert 190 <= by_label["Coca-Cola"].box2d[1] <= 220

    # At t=2.3s (beyond Muller's 1.5+0.40s tail), Muller is gone while Coca-Cola remains
    late_slice = next(s for s in slices if s[0] <= 2.3 < s[1])
    late_labels = [tb.label for tb in late_slice[2]]
    assert "Coca-Cola" in late_labels
    assert "Muller" not in late_labels

    # Render real MP4 with smooth tracked box overlay
    base_clip = tmp_path / "base_720x1280.mp4"
    plan_center = reframe_pipeline.choose_reframe_plan(640, 360, aspect_ratio="9:16", mode="HIGHLIGHTS")
    reframe_pipeline.render_reframed_clip_sync(FIXTURE_MP4, 0.0, 3.0, base_clip, plan_center, has_audio=True)
    tracked_out = tmp_path / "tracked_out.mp4"
    render_pipeline.render_tracked_boxes_overlay_sync(base_clip, tracked_out, kfs, fps=20.0)
    info = _ffprobe_info(tracked_out)
    v_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert v_stream["codec_name"] == "h264"
    assert v_stream["width"] == 720 and v_stream["height"] == 1280


def test_clips_use_watch_default_true_and_max_clips_cap(monkeypatch):
    import pytest
    from pydantic import ValidationError
    from main import ClipsRequest

    monkeypatch.delenv("CLIPS_USE_WATCH", raising=False)
    assert config.get_settings().clips_use_watch is True

    monkeypatch.setenv("CLIPS_USE_WATCH", "false")
    assert config.get_settings().clips_use_watch is False

    base_footage = {
        "id": "foot_cap",
        "campaignId": "camp_volt",
        "videoUrl": "/media/demo/festival-fixture.mp4",
        "durationSec": 48.0,
        "uploadedAt": "2026-12-12T17:30:00Z",
    }
    r_ok = ClipsRequest(footage=base_footage, footagePath="uploads/demo/festival-fixture.mp4", maxClips=6)
    assert r_ok.maxClips == 6

    with pytest.raises(ValidationError):
        ClipsRequest(footage=base_footage, footagePath="uploads/demo/festival-fixture.mp4", maxClips=7)


def test_clip_reason_non_empty_and_already_vertical_skips_framing_scan(monkeypatch):
    from adapters import gemini_adapter

    monkeypatch.delenv("FRAMING_SCAN_HZ", raising=False)
    assert config.get_settings().framing_scan_hz == 0.5

    assert reframe_pipeline.aspect_ratio_matches(720, 1280, "9:16") is True
    assert reframe_pipeline.aspect_ratio_matches(1080, 1920, "9:16") is True
    assert reframe_pipeline.aspect_ratio_matches(1024, 576, "9:16") is False

    # 1. Mock mode populates non-empty <= 140 char reason for every clip
    monkeypatch.setenv("MOCK_AI", "true")
    for mode in ("HIGHLIGHTS", "SPONSOR"):
        resp = TestClient(app).post("/clips", json=_clips_request(mode, f"foot_reason_{mode.lower()}"))
        assert resp.status_code == 200, resp.text
        clips = resp.json()
        assert clips and all((c.get("reason") or "").strip() and len(c["reason"]) <= 140 for c in clips)

    # 2. Already-9:16 footage (beachplease.mp4 720x1280) skips redundant Gemini framing scans
    beach_mp4 = REPO_ROOT / "uploads" / "demo" / "beachplease.mp4"
    if beach_mp4.exists():
        framing_calls = 0
        monkeypatch.setenv("MOCK_AI", "false")
        monkeypatch.setenv("GEMINI_API_KEY", "test")
        monkeypatch.setenv("DEEPGRAM_API_KEY", "")
        monkeypatch.setenv("CLIPS_USE_WATCH", "true")
        monkeypatch.delenv("CLIPS_BURN_TRACKED_BOXES", raising=False)

        async def mock_find(video, duration_sec, sounds, max_moments):
            return [
                {
                    "startSec": 4.0,
                    "endSec": 14.0,
                    "reasonTag": "CROWD_PEAK",
                    "title": "Crowd singalong",
                    "hookText": "150,000 fans singing",
                    "reason": "Massive crowd sings the chorus together under stage lights.",
                }
            ]

        async def count_framing(**_):
            nonlocal framing_calls
            framing_calls += 1
            return {"brands": [], "subjectBox": None}

        monkeypatch.setattr(gemini_adapter, "find_moments", mock_find)
        monkeypatch.setattr(gemini_adapter, "detect_clip_framing_targets", count_framing)

        resp = TestClient(app).post(
            "/clips",
            json={
                "footage": {
                    "id": "foot_skip_vert",
                    "campaignId": "camp_bp",
                    "videoUrl": "/media/demo/beachplease.mp4",
                    "durationSec": 42.6,
                    "uploadedAt": "2026-12-12T17:45:00Z",
                },
                "footagePath": "uploads/demo/beachplease.mp4",
                "mode": "HIGHLIGHTS",
                "aspectRatio": "9:16",
                "maxClips": 4,
            },
        )
        assert resp.status_code == 200, resp.text
        out = resp.json()
        assert len(out) == 1
        assert framing_calls == 0
        assert (out[0].get("reason") or "").strip() == "Massive crowd sings the chorus together under stage lights."


def test_renders_of_one_clip_at_the_same_time_leave_playable_videos(monkeypatch, tmp_path):
    """Dragging a clip's edge several times in a row starts several renders of the same clip."""
    settings = replace(config.get_settings(), uploads_dir=tmp_path)
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    monkeypatch.setattr(config, "to_media_url", str)
    spans = [(2.0, 12.0), (3.0, 4.0), (5.0, 11.0), (6.0, 6.5), (1.0, 9.0)]
    clips = [
        EventClip(
            id="clip_test_parallel", campaignId="camp_volt", footageId="foot_meta", title="Parallel", mode="HIGHLIGHTS",
            reasonTag="CROWD_PEAK", startSec=start, endSec=end, aspectRatio="9:16", reframe="CENTER_CROP", clipUrl="",
        )
        for start, end in spans
    ]

    async def render_all():
        return await asyncio.gather(
            *[render_pipeline.render_clip(SimpleNamespace(clip=clip, footagePath=str(FIXTURE_MP4))) for clip in clips]
        )

    for (start, end), out in zip(spans, asyncio.run(render_all())):
        decoded = subprocess.run(["ffmpeg", "-v", "error", "-i", out.clipUrl, "-f", "null", "-"], capture_output=True, text=True)
        assert decoded.returncode == 0 and not decoded.stderr, decoded.stderr[-300:]
        assert abs(float(_ffprobe_info(Path(out.clipUrl))["format"]["duration"]) - (end - start)) < 0.15


def test_render_clip_trim_aspect_and_clear_hook():
    settings = config.get_settings()
    clips_dir = settings.uploads_dir / "clips"
    clip_id = "clip_test_sidecar_meta_1"
    clean_path = clips_dir / f"{clip_id}_clean.mp4"
    meta_path = render_pipeline.clean_meta_path(clean_path)
    clean_path.unlink(missing_ok=True)
    meta_path.unlink(missing_ok=True)

    client = TestClient(app)
    base_clip = EventClip(
        id=clip_id,
        campaignId="camp_volt",
        footageId="foot_meta",
        title="Sidecar trim test",
        mode="HIGHLIGHTS",
        reasonTag="CROWD_PEAK",
        startSec=2.0,
        endSec=12.0,
        hookText="Initial text",
        reason="Test clip.",
        aspectRatio="9:16",
        reframe="CENTER_CROP",
        clipUrl=f"/media/clips/{clip_id}.mp4",
    )

    # 0. Seed _clean.mp4 + .meta.json via initial /render-clip
    r0 = client.post(
        "/render-clip",
        json={"clip": base_clip.model_dump(mode="json"), "footagePath": "uploads/demo/festival-fixture.mp4"},
    )
    assert r0.status_code == 200, r0.text
    assert clean_path.exists() and meta_path.exists()
    meta0 = render_pipeline.read_clean_meta(clean_path)
    assert meta0 is not None and meta0["startSec"] == 2.0 and meta0["endSec"] == 12.0 and meta0["aspectRatio"] == "9:16"

    # (c) Clearing hookText to "" takes the fast path without re-cutting and clears hookText
    with patch.object(reframe_pipeline, "render_reframed_clip", wraps=reframe_pipeline.render_reframed_clip) as spy:
        cleared = base_clip.model_copy(update={"hookText": ""})
        r_clear = client.post(
            "/render-clip",
            json={"clip": cleared.model_dump(mode="json"), "footagePath": "uploads/demo/festival-fixture.mp4"},
        )
        assert r_clear.status_code == 200, r_clear.text
        out_clear = EventClip.model_validate(r_clear.json())
        assert spy.call_count == 0
        assert out_clear.hookText is None
        assert out_clear.clipUrl != r0.json()["clipUrl"]
        assert config.resolve_media_path(out_clear.clipUrl).exists()

    # (a) Shifting [2.0, 12.0] -> [5.0, 15.0] (identical 10s duration) MUST trigger real re-cut & update .meta.json
    with patch.object(reframe_pipeline, "render_reframed_clip", wraps=reframe_pipeline.render_reframed_clip) as spy:
        shifted = cleared.model_copy(update={"startSec": 5.0, "endSec": 15.0})
        r_shift = client.post(
            "/render-clip",
            json={"clip": shifted.model_dump(mode="json"), "footagePath": "uploads/demo/festival-fixture.mp4"},
        )
        assert r_shift.status_code == 200, r_shift.text
        assert spy.call_count == 1
        meta_shift = render_pipeline.read_clean_meta(clean_path)
        assert meta_shift is not None and meta_shift["startSec"] == 5.0 and meta_shift["endSec"] == 15.0

    # (b) Changing aspectRatio 9:16 -> 1:1 MUST trigger real re-cut with 720x720 output
    with patch.object(reframe_pipeline, "render_reframed_clip", wraps=reframe_pipeline.render_reframed_clip) as spy:
        square = shifted.model_copy(update={"aspectRatio": "1:1"})
        r_sq = client.post(
            "/render-clip",
            json={"clip": square.model_dump(mode="json"), "footagePath": "uploads/demo/festival-fixture.mp4"},
        )
        assert r_sq.status_code == 200, r_sq.text
        out_sq = EventClip.model_validate(r_sq.json())
        assert spy.call_count == 1
        meta_sq = render_pipeline.read_clean_meta(clean_path)
        assert meta_sq is not None and meta_sq["aspectRatio"] == "1:1"
        info = _ffprobe_info(config.resolve_media_path(out_sq.clipUrl))
        v_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
        assert v_stream["width"] == 720 and v_stream["height"] == 720


def test_event_clip_duration_bounds_and_optional_defaults():
    base = dict(
        id="clip_bounds",
        campaignId="camp_1",
        footageId="ftg_1",
        title="Manual test",
        mode="HIGHLIGHTS",
        reasonTag="CROWD_PEAK",
        startSec=2.0,
        endSec=5.5,
        reframe="CENTER_CROP",
        clipUrl="/media/clips/clip_bounds.mp4",
    )
    short_clip = EventClip(**base)
    assert short_clip.origin == "AI"
    assert short_clip.status == "READY"
    assert short_clip.visibility == "SHARED_WITH_CREATORS"
    assert short_clip.trackedBoxes == []
    assert short_clip.transcriptWords == []

    long_clip = EventClip(**{**base, "endSec": 47.0})
    assert long_clip.endSec - long_clip.startSec == 45.0

    with pytest.raises(ValidationError):
        EventClip(**{**base, "endSec": 2.3})  # 0.3s < 0.5s
    with pytest.raises(ValidationError):
        EventClip(**{**base, "endSec": 67.0})  # 65.0s > 60s


def test_reframe_geometry_across_modes_and_identity():
    # Static center crop on 16:9 640x360 -> 202x360 at x=219
    plan_center = reframe_pipeline.choose_reframe_plan(640, 360, aspect_ratio="9:16", mode="HIGHLIGHTS")
    assert plan_center.geometry is not None
    assert plan_center.geometry.method == "CENTER_CROP"
    assert plan_center.geometry.srcWidth == 640 and plan_center.geometry.srcHeight == 360
    assert plan_center.geometry.dstWidth == 720 and plan_center.geometry.dstHeight == 1280
    assert len(plan_center.geometry.cropTrack) == 1
    assert plan_center.geometry.cropTrack[0].x == 219.0 and plan_center.geometry.cropTrack[0].w == 202.0

    # FIT_BLUR_PAD has empty cropTrack
    plan_blur = reframe_pipeline.choose_reframe_plan(
        640, 360, aspect_ratio="9:16", mode="SPONSOR", logo_box=(200, 100, 600, 750)
    )
    assert plan_blur.geometry is not None
    assert plan_blur.geometry.method == "FIT_BLUR_PAD"
    assert plan_blur.geometry.cropTrack == []

    # Already matching 9:16 identity pass-through
    plan_id = reframe_pipeline.choose_reframe_plan(720, 1280, aspect_ratio="9:16", mode="HIGHLIGHTS")
    assert plan_id.geometry is not None
    assert len(plan_id.geometry.cropTrack) == 1
    kf0 = plan_id.geometry.cropTrack[0]
    assert (kf0.x, kf0.y, kf0.w, kf0.h) == (0.0, 0.0, 720.0, 1280.0)

    # Dynamic pan-and-scan populates matching cropTrack keyframes
    dyn_kfs = [
        reframe_pipeline.KeyframeTarget(t_sec=0.5, brand_boxes=((400, 120, 600, 260),)),
        reframe_pipeline.KeyframeTarget(t_sec=2.5, brand_boxes=((400, 420, 600, 560),)),
        reframe_pipeline.KeyframeTarget(t_sec=4.5, brand_boxes=((400, 760, 600, 900),)),
    ]
    plan_dyn = reframe_pipeline.choose_dynamic_reframe_plan(
        1280, 720, aspect_ratio="9:16", mode="SPONSOR", keyframes=dyn_kfs
    )
    assert plan_dyn.geometry is not None
    assert plan_dyn.geometry.method == "LOGO_AWARE_CROP"
    assert len(plan_dyn.geometry.cropTrack) == 3
    xs = [k.x for k in plan_dyn.geometry.cropTrack]
    assert xs[0] < xs[1] < xs[2]
    for k in plan_dyn.geometry.cropTrack:
        assert 0.0 <= k.x <= (1280.0 - k.w)


def test_build_tracked_box_samples_tracks_and_competitors():
    kfs = [
        (
            0.5,
            [
                {"label": "VOLT", "confidence": 0.94, "box2d": (400, 100, 550, 250), "isCompetitor": False},
                {"label": "ZAP", "confidence": 0.88, "box2d": (600, 700, 750, 860), "isCompetitor": False},
            ],
        ),
        (
            2.5,  # 0.5 Hz spacing (< max_gap_sec=2.6)
            [
                {"label": "volt", "confidence": 0.91, "box2d": (410, 140, 560, 290), "isCompetitor": False},
                {"label": "zap", "confidence": 0.90, "box2d": (610, 720, 760, 880), "isCompetitor": False},
                {"label": "ZAP Energy", "confidence": 0.85, "box2d": (100, 100, 220, 240), "isCompetitor": False},
            ],
        ),
    ]
    samples = render_pipeline.build_tracked_box_samples(kfs, banned_competitors=["ZAP"])
    assert len(samples) == 2
    s0_by_lbl = {d.label.lower(): d for d in samples[0].detections}
    s1_by_lbl = {d.label.lower(): d for d in samples[1].detections}
    assert s0_by_lbl["volt"].trackId == s1_by_lbl["volt"].trackId
    assert s0_by_lbl["volt"].isCompetitor is False
    assert s0_by_lbl["zap"].trackId == s1_by_lbl["zap"].trackId
    assert s0_by_lbl["zap"].isCompetitor is True
    assert s1_by_lbl["zap"].isCompetitor is True
    assert s1_by_lbl["zap energy"].isCompetitor is True
    assert s0_by_lbl["volt"].screenAreaPct > 0


def test_clips_emits_geometry_and_tracked_boxes_in_mock_mode(monkeypatch):
    monkeypatch.setenv("MOCK_AI", "true")
    client = TestClient(app)
    resp = client.post(
        "/clips",
        json={
            "footage": {
                "id": "foot_geom_mock",
                "campaignId": "camp_volt",
                "videoUrl": "/media/demo/festival-fixture.mp4",
                "durationSec": 48.0,
                "uploadedAt": "2026-12-12T13:55:00Z",
            },
            "footagePath": "uploads/demo/festival-fixture.mp4",
            "mode": "SPONSOR",
            "aspectRatio": "9:16",
            "maxClips": 1,
            "brandName": "VOLT",
        },
    )
    assert resp.status_code == 200, resp.text
    clip = EventClip.model_validate(resp.json()[0])
    assert clip.reframeGeometry is not None
    assert clip.reframeGeometry.srcWidth == 640 and clip.reframeGeometry.dstWidth == 720
    assert len(clip.trackedBoxes) >= 1
    assert clip.trackedBoxes[0].detections[0].label == "VOLT"


def test_analyze_clip_mock_and_live_mocked_ai(monkeypatch):
    client = TestClient(app)

    # 1. MOCK_AI=true with 20s manual clip + FIT_BLUR_PAD override
    monkeypatch.setenv("MOCK_AI", "true")
    manual_clip = EventClip(
        id="clip_manual_20s",
        campaignId="camp_volt",
        footageId="foot_man",
        title="Manual long cut",
        mode="SPONSOR",
        reasonTag="CROWD_PEAK",
        startSec=4.0,
        endSec=24.0,
        aspectRatio="9:16",
        reframe="CENTER_CROP",
        clipUrl="/media/clips/clip_manual_20s.mp4",
        origin="MANUAL",
    )
    resp_mock = client.post(
        "/analyze-clip",
        json={
            "clip": manual_clip.model_dump(mode="json"),
            "footagePath": "uploads/demo/festival-fixture.mp4",
            "targetBrandName": "VOLT",
            "reframeOverride": "FIT_BLUR_PAD",
        },
    )
    assert resp_mock.status_code == 200, resp_mock.text
    out_mock = EventClip.model_validate(resp_mock.json())
    assert out_mock.status == "READY"
    assert out_mock.reframe == "FIT_BLUR_PAD"
    assert out_mock.reframeGeometry is not None and out_mock.reframeGeometry.cropTrack == []
    assert out_mock.transcriptSnippet and len(out_mock.transcriptWords) == 2
    assert len(out_mock.trackedBoxes) == 3
    assert (out_mock.endSec - out_mock.startSec) == 20.0

    # 2. MOCK_AI=false with mocked Deepgram + Gemini (including competitor + fault isolation)
    monkeypatch.setenv("MOCK_AI", "false")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "fake-dg")

    from adapters import deepgram_adapter, gemini_adapter
    from contracts.schemas import LogoDetection

    dg_res = deepgram_adapter.TranscriptResult(
        transcript="Energie cu VOLT pe mainstage.",
        words=[
            deepgram_adapter.TranscriptWord(word="Energie", start=1.2, end=1.8, confidence=0.95),
            deepgram_adapter.TranscriptWord(word="cu", start=2.0, end=2.4, confidence=0.96),
            deepgram_adapter.TranscriptWord(word="VOLT.", start=2.6, end=7.4, confidence=0.99),
            deepgram_adapter.TranscriptWord(word="Super!", start=10.4, end=11.0, confidence=0.92),
        ],
        duration_sec=13.0,
        cost_usd=0.001,
        has_audio=True,
        language="multi",
    )
    fake_framing = {
        "brands": [
            LogoDetection(
                label="ZAP",
                isCompetitor=False,
                confidence=0.92,
                box2d=(420, 120, 580, 300),
                screenAreaPct=2.88,
            )
        ],
        "subjectBox": (150, 100, 920, 320),
    }

    with (
        patch.object(deepgram_adapter, "transcribe_video", AsyncMock(return_value=dg_res)),
        patch.object(gemini_adapter, "detect_clip_framing_targets", AsyncMock(return_value=fake_framing)),
        patch.object(gemini_adapter, "classify_clip_candidates", AsyncMock(side_effect=RuntimeError("Gemini 503"))),
    ):
        clip_live = manual_clip.model_copy(
            update={"id": "clip_manual_live_test", "title": "Custom user title", "startSec": 5.0, "endSec": 10.6, "reason": None}
        )
        resp_live = client.post(
            "/analyze-clip",
            json={
                "clip": clip_live.model_dump(mode="json"),
                "footagePath": "uploads/demo/festival-fixture.mp4",
                "targetBrandName": "VOLT",
                "bannedCompetitors": ["ZAP"],
                "snapToSentences": True,
            },
        )
    assert resp_live.status_code == 200, resp_live.text
    out_live = EventClip.model_validate(resp_live.json())
    assert out_live.status == "READY"
    assert out_live.title == "Custom user title"  # custom user title preserved
    assert out_live.reason and "transcript" not in out_live.reason.lower()
    assert out_live.transcriptSnippet == "Energie cu VOLT."  # snapped before 9.5s gap!
    assert all(0.0 <= w.start <= w.end <= (out_live.endSec - out_live.startSec) for w in out_live.transcriptWords)
    assert out_live.trackedBoxes and out_live.trackedBoxes[0].detections[0].isCompetitor is True
    assert out_live.reframeGeometry is not None and len(out_live.reframeGeometry.cropTrack) >= 1
    assert config.resolve_media_path(out_live.clipUrl).exists()
