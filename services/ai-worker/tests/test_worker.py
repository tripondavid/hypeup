"""Unit tests for HYPEUP AI Worker (Phases 1, 2, and 3)."""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

WORKER_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = WORKER_DIR.parents[1]
for _p in (str(REPO_ROOT), str(WORKER_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from adapters import deepgram_adapter, gemini_adapter
from contracts.schemas import (
    RULE_KEYS,
    TAGS,
    AuditScorecard,
    CampaignRules,
    EventClip,
    PostMetrics,
    Submission,
)
from main import app
from pipelines import audit as audit_pipeline


def _make_submission(**overrides) -> Submission:
    base = {
        "id": "sub_test_1",
        "campaignId": "camp_volt",
        "influencerId": "inf_1",
        "platform": "TIKTOK",
        "videoUrl": "/media/demo/festival-fixture.mp4",
        "caption": "Energie maxima la festival cu VOLT! #VOLT #ad",
        "submittedAt": "2026-12-12T13:00:00Z",
        "status": "PENDING",
    }
    base.update(overrides)
    return Submission.model_validate(base)


def _make_rules(**overrides) -> CampaignRules:
    base = {
        "targetBrandName": "VOLT",
        "minBrandMentions": 1,
        "requireLogoVisibility": True,
        "minLogoAreaPct": 2.0,
        "blockNegativeSentiment": True,
        "requireCampaignDisclosure": True,
        "bannedCompetitors": ["Monster"],
        "blockHateSpeech": True,
        "minDurationSec": 7,
        "maxDurationSec": 60,
        "requiredHashtags": ["#VOLT"],
    }
    base.update(overrides)
    return CampaignRules.model_validate(base)


# ---------------------------------------------------------------------------
# Phase 1: Mock-Ready API Endpoints
# ---------------------------------------------------------------------------


def test_phase1_endpoints_mock_mode(monkeypatch):
    monkeypatch.setenv("MOCK_AI", "true")
    client = TestClient(app)

    h = client.get("/health")
    assert h.status_code == 200
    h_json = h.json()
    assert h_json["ok"] is True
    assert h_json["mock_ai"] is True
    assert h_json["ffmpeg_ok"] is True
    assert h_json["ffprobe_ok"] is True

    sub = _make_submission()
    rules = _make_rules()
    a = client.post(
        "/audit",
        json={
            "submission": sub.model_dump(mode="json"),
            "rules": rules.model_dump(mode="json"),
            "videoPath": "uploads/demo/festival-fixture.mp4",
            "sponsorLogoPath": "uploads/demo/volt.png",
        },
    )
    assert a.status_code == 200
    sc = AuditScorecard.model_validate(a.json())
    assert sc.status == "VERIFIED"
    assert sc.payoutGrossEur == Decimal("0")
    assert sc.feeEur == Decimal("0")
    assert sc.payoutReleasedEur == Decimal("0")
    assert [r.ruleKey for r in sc.ruleChecks] == RULE_KEYS

    c = client.post(
        "/clips",
        json={
            "footage": {
                "id": "foot_1",
                "campaignId": "camp_volt",
                "videoUrl": "/media/demo/festival-fixture.mp4",
                "durationSec": 48.0,
                "uploadedAt": "2026-12-12T13:00:00Z",
            },
            "footagePath": "uploads/demo/festival-fixture.mp4",
            "mode": "HIGHLIGHTS",
            "aspectRatio": "9:16",
            "maxClips": 3,
        },
    )
    assert c.status_code == 200
    clips = [EventClip.model_validate(item) for item in c.json()]
    assert len(clips) == 3

    rc = client.post(
        "/render-clip",
        json={
            "clip": clips[0].model_dump(mode="json"),
            "footagePath": "uploads/demo/festival-fixture.mp4",
        },
    )
    assert rc.status_code == 200
    rendered = EventClip.model_validate(rc.json())
    assert rendered.clipUrl.startswith("/media/") and rendered.clipUrl.endswith(".mp4")

    st = client.post(
        "/suggest-tags",
        json={
            "title": "Concert de vara pentru studenti",
            "description": "Muzica live si festival cu bauturi energizante.",
            "targetAudience": "Students",
        },
    )
    assert st.status_code == 200
    tags = st.json()["tags"]
    assert len(tags) >= 2
    assert all(t in TAGS for t in tags)


# ---------------------------------------------------------------------------
# Phase 2: Deterministic Code-Only Rules
# ---------------------------------------------------------------------------


def test_rule_duration_ffprobe():
    fixture = REPO_ROOT / "uploads" / "demo" / "festival-fixture.mp4"
    rules_ok = _make_rules(minDurationSec=10, maxDurationSec=60)
    res, dur, err = audit_pipeline.check_duration(fixture, rules_ok, allow_missing_fallback=False)
    assert err is None
    assert 47.5 <= dur <= 48.5
    assert res.result == "PASSED"

    rules_short = _make_rules(minDurationSec=7, maxDurationSec=30)
    res_fail, _, _ = audit_pipeline.check_duration(fixture, rules_short, allow_missing_fallback=False)
    assert res_fail.result == "FAILED"

    res_err, _, err_msg = audit_pipeline.check_duration(
        REPO_ROOT / "uploads" / "does-not-exist.mp4",
        rules_ok,
        allow_missing_fallback=False,
    )
    assert res_err.result == "ERROR"
    assert err_msg is not None


def test_rule_hashtags():
    assert audit_pipeline.check_hashtags("hello", _make_rules(requiredHashtags=[])).result == "SKIPPED"
    assert (
        audit_pipeline.check_hashtags(
            "Super vibe #volt #BeachPlease",
            _make_rules(requiredHashtags=["#VOLT", "beachplease"]),
        ).result
        == "PASSED"
    )
    assert (
        audit_pipeline.check_hashtags(
            "Super vibe #festival",
            _make_rules(requiredHashtags=["#VOLT"]),
        ).result
        == "FAILED"
    )


def test_rule_disclosure_and_brand_mentions():
    assert (
        audit_pipeline.check_disclosure("no tag", _make_rules(requireCampaignDisclosure=False)).result
        == "SKIPPED"
    )
    assert (
        audit_pipeline.check_disclosure("Festival time #Parteneriat", _make_rules()).result
        == "PASSED"
    )
    assert (
        audit_pipeline.check_disclosure("Just dancing", _make_rules()).result
        == "FAILED"
    )
    assert (
        audit_pipeline.check_disclosure("Just dancing", _make_rules(), stt_error="timeout").result
        == "ERROR"
    )

    tr = deepgram_adapter.TranscriptResult(
        transcript="Ne tinem energia sus cu Red Bull la scena.",
        words=[
            deepgram_adapter.TranscriptWord(word="cu", start=1.0, end=1.2, confidence=0.9),
            deepgram_adapter.TranscriptWord(word="Red", start=1.2, end=1.5, confidence=0.9),
            deepgram_adapter.TranscriptWord(word="Bull", start=1.5, end=1.8, confidence=0.9),
        ],
        duration_sec=10.0,
        cost_usd=0.001,
        has_audio=True,
        language="ro",
    )
    rb_rules = _make_rules(targetBrandName="Red Bull", minBrandMentions=2)
    res_rb = audit_pipeline.check_brand_mentions("Super seara #RedBull", rb_rules, transcript_result=tr)
    assert res_rb.result == "PASSED"


def test_rule_metrics_states():
    # No metrics -> SKIPPED
    r_none, m_none = audit_pipeline.check_metrics(_make_rules(minViews=1000), None, 24.0)
    assert r_none.result == "SKIPPED"
    assert m_none.engagementRatio is None

    # Below minViews -> WAITING
    low = PostMetrics(views=500, likes=40, comments=5, durationSec=24.0, fraudSuspected=False)
    r_wait, _ = audit_pipeline.check_metrics(_make_rules(minViews=1000, minEngagementRatio=0.02), low, 24.0)
    assert r_wait.result == "WAITING"

    # Engagement ratio below floor -> FAILED (fraudSuspected)
    bot = PostMetrics(views=10000, likes=5, comments=0, durationSec=24.0, fraudSuspected=False)
    r_fraud, m_fraud = audit_pipeline.check_metrics(_make_rules(minViews=1000, minEngagementRatio=0.02), bot, 24.0)
    assert r_fraud.result == "FAILED"
    assert m_fraud.fraudSuspected is True

    # Instagram hidden likes (-1 -> None), comments-only ratio passes
    ig_hidden = PostMetrics(views=2000, likes=-1, comments=60, durationSec=24.0, fraudSuspected=False)
    assert ig_hidden.likes is None
    r_hidden, m_hidden = audit_pipeline.check_metrics(_make_rules(minViews=1000, minEngagementRatio=0.02), ig_hidden, 24.0)
    assert r_hidden.result == "PASSED"
    assert "likes hidden" in r_hidden.evidence
    assert m_hidden.engagementRatio == pytest.approx(0.03)

    # Zero views -> engagementRatio=None and WAITING on minViews
    zero_v = PostMetrics(views=0, likes=0, comments=0, durationSec=24.0, fraudSuspected=False)
    r_zero, m_zero = audit_pipeline.check_metrics(_make_rules(minViews=100, minEngagementRatio=0.02), zero_v, 24.0)
    assert m_zero.engagementRatio is None
    assert r_zero.result == "WAITING"


# ---------------------------------------------------------------------------
# Phase 3: Fault Isolation, Music-Only Fallback & Gemini Clip Tagging
# ---------------------------------------------------------------------------


def test_fault_isolation_deepgram_and_gemini_errors(monkeypatch):
    monkeypatch.setenv("MOCK_AI", "false")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "test-key")

    client = TestClient(app)
    sub = _make_submission()
    rules = _make_rules(requiredSpokenPhrase="energie cu volt")

    # 1. Deepgram fails, Gemini succeeds -> only STT-dependent rule (spoken_phrase) is ERROR -> NEEDS_REVIEW
    fake_frame_res = gemini_adapter.FrameAuditResult(
        detections=[
            gemini_adapter.LogoDetection(
                label="VOLT",
                isCompetitor=False,
                confidence=0.95,
                box2d=(200, 200, 500, 500),
                screenAreaPct=9.0,
            )
        ],
        unsafe_visual=False,
        unsafe_reason="",
        product_match_note="",
        cost_usd=0.0005,
        input_tokens=300,
        output_tokens=100,
    )
    fake_text_res = gemini_adapter.TextAuditResult(
        sentiment="POSITIVE",
        sentiment_evidence="Upbeat caption",
        unsafe_text=False,
        unsafe_reason="",
        competitor_mentions=[],
        spoken_disclosure_detected=False,
        disclosure_evidence="",
        cost_usd=0.0002,
        input_tokens=150,
        output_tokens=50,
    )

    with (
        patch("adapters.deepgram_adapter.transcribe_video", new=AsyncMock(side_effect=RuntimeError("Deepgram 503"))),
        patch("adapters.gemini_adapter.audit_single_frame", new=AsyncMock(return_value=fake_frame_res)),
        patch("adapters.gemini_adapter.audit_text_sentiment_and_safety", new=AsyncMock(return_value=fake_text_res)),
    ):
        resp = client.post(
            "/audit",
            json={
                "submission": sub.model_dump(mode="json"),
                "rules": rules.model_dump(mode="json"),
                "videoPath": "uploads/demo/festival-fixture.mp4",
            },
        )
    assert resp.status_code == 200
    sc = AuditScorecard.model_validate(resp.json())
    assert sc.status == "NEEDS_REVIEW"
    by_key = {r.ruleKey: r for r in sc.ruleChecks}
    assert by_key["spoken_phrase"].result == "ERROR"
    assert by_key["duration"].result == "PASSED"
    assert by_key["hashtags"].result == "PASSED"
    assert by_key["logo_visibility"].result == "PASSED"
    assert by_key["sentiment"].result == "PASSED"

    # 2. Gemini fails -> vision & sentiment rules ERROR, never HTTP 500
    music_tr = deepgram_adapter.TranscriptResult(
        transcript="",
        words=[],
        duration_sec=48.0,
        cost_usd=0.004,
        has_audio=True,
        language="multi",
    )
    with (
        patch("adapters.deepgram_adapter.transcribe_video", new=AsyncMock(return_value=music_tr)),
        patch("adapters.gemini_adapter.audit_single_frame", new=AsyncMock(side_effect=RuntimeError("Gemini quota"))),
        patch("adapters.gemini_adapter.audit_text_sentiment_and_safety", new=AsyncMock(side_effect=RuntimeError("Gemini quota"))),
    ):
        resp2 = client.post(
            "/audit",
            json={
                "submission": sub.model_dump(mode="json"),
                "rules": _make_rules(requiredSpokenPhrase=None).model_dump(mode="json"),
                "videoPath": "uploads/demo/festival-fixture.mp4",
            },
        )
    assert resp2.status_code == 200
    sc2 = AuditScorecard.model_validate(resp2.json())
    assert sc2.pipelineMode == "MUSIC_ONLY_FALLBACK"
    assert sc2.status == "NEEDS_REVIEW"
    assert len(sc2.auditedFrames) == 10  # 48s video sampled every 5s (cap 10)
    by_key2 = {r.ruleKey: r for r in sc2.ruleChecks}
    assert by_key2["logo_visibility"].result == "ERROR"
    assert by_key2["sentiment"].result == "ERROR"
    assert by_key2["brand_safety"].result == "ERROR"
    assert by_key2["disclosure"].result == "PASSED"
    assert by_key2["brand_mentions"].result == "PASSED"


def test_classify_clip_candidates_returns_categorical_tags(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    parsed_payload = gemini_adapter._ClipClassifySchema(
        items=[
            gemini_adapter._ClipTagItem(
                windowId="w1",
                reasonTag="SPONSOR_VISIBLE",
                title="VOLT banner on stage",
                hookText="Spot VOLT on the mainstage",
                keep=True,
            )
        ]
    )
    fake_resp = SimpleNamespace(parsed=parsed_payload, text="", usage_metadata=None)
    fake_client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content=AsyncMock(return_value=fake_resp))
        )
    )
    with patch("adapters.gemini_adapter._get_client", return_value=(fake_client, "gemini-3.5-flash-lite")):
        out = asyncio.run(
            gemini_adapter.classify_clip_candidates(
                candidates=[{"windowId": "w1", "startSec": 1.5, "endSec": 11.5, "transcript": "", "framePaths": []}],
                mode="SPONSOR",
                brand_name="VOLT",
            )
        )
    assert len(out) == 1
    assert out[0]["reasonTag"] == "SPONSOR_VISIBLE"
    assert "score" not in out[0]


def test_audit_missing_ffmpeg_no_500(monkeypatch):
    client = TestClient(app)
    sub = _make_submission()
    rules = _make_rules()

    with patch("pipelines.audit.subprocess.run", side_effect=FileNotFoundError("ffmpeg")):
        # MOCK_AI=true succeeds cleanly without crashing even if FFmpeg is missing
        monkeypatch.setenv("MOCK_AI", "true")
        r_mock = client.post(
            "/audit",
            json={
                "submission": sub.model_dump(mode="json"),
                "rules": rules.model_dump(mode="json"),
                "videoPath": "uploads/demo/festival-fixture.mp4",
            },
        )
        assert r_mock.status_code == 200, r_mock.text
        sc_mock = AuditScorecard.model_validate(r_mock.json())
        assert sc_mock.status == "VERIFIED"

        # MOCK_AI=false degrades gracefully to ERROR / NEEDS_REVIEW instead of HTTP 500
        monkeypatch.setenv("MOCK_AI", "false")
        monkeypatch.setenv("GEMINI_API_KEY", "test-key")
        monkeypatch.setenv("DEEPGRAM_API_KEY", "test-key")
        fake_text = gemini_adapter.TextAuditResult(
            sentiment="POSITIVE",
            sentiment_evidence="OK",
            unsafe_text=False,
            unsafe_reason="",
            competitor_mentions=[],
            spoken_disclosure_detected=False,
            disclosure_evidence="",
            cost_usd=0.0,
            input_tokens=10,
            output_tokens=10,
        )
        with patch("adapters.gemini_adapter.audit_text_sentiment_and_safety", new=AsyncMock(return_value=fake_text)):
            r_live = client.post(
                "/audit",
                json={
                    "submission": sub.model_dump(mode="json"),
                    "rules": rules.model_dump(mode="json"),
                    "videoPath": "uploads/demo/festival-fixture.mp4",
                },
            )
        assert r_live.status_code == 200, r_live.text
        sc_live = AuditScorecard.model_validate(r_live.json())
        assert sc_live.status == "NEEDS_REVIEW"
        by_key = {r.ruleKey: r for r in sc_live.ruleChecks}
        assert by_key["duration"].result == "ERROR"
        assert by_key["logo_visibility"].result == "ERROR"
