"""Unit tests for Deepgram Nova-3 keyterm prompting and space-insensitive / guarded fuzzy spoken matching."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

import httpx

WORKER_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = WORKER_DIR.parents[1]
for _p in (str(REPO_ROOT), str(WORKER_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from adapters import deepgram_adapter
from contracts.schemas import CampaignRules
from pipelines import audit as audit_pipeline

FIXTURE_MP4 = REPO_ROOT / "uploads" / "demo" / "festival-fixture.mp4"


def test_find_spoken_matches_compound_and_timestamps():
    words = [
        {"word": "Salut", "start": 0.4, "end": 0.8},
        {"word": "hack", "start": 1.2, "end": 1.55},
        {"word": "stage", "start": 1.6, "end": 2.05},
        {"word": "Romania!", "start": 2.1, "end": 2.7},
    ]
    matches = audit_pipeline.find_spoken_matches(words, "Salut hack stage Romania!", "hackstage")
    assert len(matches) == 1
    assert matches[0]["start"] == 1.2
    assert matches[0]["end"] == 2.05
    assert matches[0]["matchType"] == "exact_compound"
    assert matches[0]["score"] == 1.0
    assert matches[0]["text"] == "hack stage"


def test_find_spoken_matches_hypeup_fuzzy_and_diacritics():
    words_hype = [
        {"word": "Folosim", "start": 0.5, "end": 0.9},
        {"word": "hype", "start": 1.0, "end": 1.3},
        {"word": "up", "start": 1.35, "end": 1.6},
        {"word": "acum", "start": 1.7, "end": 2.0},
    ]
    m_hype = audit_pipeline.find_spoken_matches(words_hype, "", "HYPEUP")
    assert len(m_hype) == 1
    assert m_hype[0]["matchType"] == "exact_compound"
    assert m_hype[0]["start"] == 1.0 and m_hype[0]["end"] == 1.6

    words_bp = [
        {"word": "Deci", "start": 34.7, "end": 35.0},
        {"word": "BichPlease", "start": 35.1, "end": 35.9},
        {"word": "este", "start": 36.0, "end": 36.3},
    ]
    m_bp = audit_pipeline.find_spoken_matches(words_bp, "", "Beach, Please!")
    assert len(m_bp) == 1
    assert m_bp[0]["matchType"] == "fuzzy"
    assert m_bp[0]["score"] >= 0.82
    assert m_bp[0]["start"] == 35.1 and m_bp[0]["end"] == 35.9

    words_ro = [
        {"word": "Avem", "start": 5.0, "end": 5.3},
        {"word": "energie", "start": 5.4, "end": 5.9},
        {"word": "toata", "start": 6.0, "end": 6.4},
        {"word": "noaptea", "start": 6.5, "end": 7.1},
    ]
    m_ro = audit_pipeline.find_spoken_matches(words_ro, "", "energie toată noaptea")
    assert len(m_ro) == 1
    assert m_ro[0]["matchType"] == "exact"
    assert m_ro[0]["start"] == 5.4 and m_ro[0]["end"] == 7.1


def test_find_spoken_matches_negative_guards_and_fallback():
    words_neg = [
        {"word": "revolt", "start": 0.5, "end": 1.0},
        {"word": "bolt", "start": 1.2, "end": 1.6},
        {"word": "stage", "start": 2.0, "end": 2.5},
    ]
    assert audit_pipeline.find_spoken_matches(words_neg, "", "VOLT") == []
    assert audit_pipeline.find_spoken_matches(words_neg, "", "hackstage") == []

    # Fallback when words list is empty uses transcript.split()
    m_fb = audit_pipeline.find_spoken_matches([], "Ne vedem pe red bull arena", "RedBull")
    assert len(m_fb) == 1
    assert m_fb[0]["matchType"] == "exact_compound"


def test_build_audit_keyterms_and_spoken_mentions():
    rules = CampaignRules(
        requiredSpokenPhrase="energie toată noaptea",
        targetBrandName="Beach, Please!",
        minBrandMentions=1,
        requireLogoVisibility=False,
        minLogoAreaPct=0.5,
        blockNegativeSentiment=False,
        requireCampaignDisclosure=False,
        bannedCompetitors=["Red Bull", "VOLT"],
        blockHateSpeech=False,
        minDurationSec=5,
        maxDurationSec=60,
        requiredHashtags=[],
    )
    keyterms = audit_pipeline._build_audit_keyterms(rules)
    assert "Beach, Please!" in keyterms
    assert "energie toată noaptea" in keyterms
    assert "Red Bull" in keyterms
    assert "VOLT" in keyterms
    assert all(":" not in k for k in keyterms)

    tr = deepgram_adapter.TranscriptResult(
        transcript="Mergem la Beach Please cu energie toata noaptea",
        words=[
            deepgram_adapter.TranscriptWord("Mergem", 1.0, 1.3, 0.99),
            deepgram_adapter.TranscriptWord("la", 1.35, 1.5, 0.99),
            deepgram_adapter.TranscriptWord("Beach", 1.6, 1.9, 0.99),
            deepgram_adapter.TranscriptWord("Please", 1.95, 2.4, 0.99),
            deepgram_adapter.TranscriptWord("cu", 2.5, 2.7, 0.99),
            deepgram_adapter.TranscriptWord("energie", 2.8, 3.2, 0.99),
            deepgram_adapter.TranscriptWord("toata", 3.25, 3.6, 0.99),
            deepgram_adapter.TranscriptWord("noaptea", 3.65, 4.1, 0.99),
        ],
        duration_sec=10.0,
        cost_usd=0.0,
        has_audio=True,
        language="multi",
    )
    res = audit_pipeline.check_brand_mentions("Sunwave vibe", rules, transcript_result=tr)
    assert res.result == "PASSED"
    assert "1x in transcript (1.6s)" in res.evidence


def test_deepgram_keyterm_query_params_and_400_retry(tmp_path):
    dummy_vid = tmp_path / "clip.mp4"
    dummy_vid.write_bytes(b"fake")

    seen_params = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, params=None, headers=None, content=None):
            seen_params.append(list(params) if isinstance(params, list) else params)
            req = httpx.Request("POST", url)
            if len(seen_params) == 1:
                return httpx.Response(400, json={"err_msg": "Invalid keyterm"}, request=req)
            return httpx.Response(
                200,
                json={
                    "metadata": {"duration": 12.0},
                    "results": {
                        "channels": [
                            {
                                "alternatives": [
                                    {
                                        "transcript": "hack stage",
                                        "words": [
                                            {"punctuated_word": "hack", "start": 0.5, "end": 0.8, "confidence": 0.99},
                                            {"punctuated_word": "stage", "start": 0.9, "end": 1.3, "confidence": 0.99},
                                        ],
                                    }
                                ]
                            }
                        ]
                    },
                },
                request=req,
            )

    def fake_extract(video_path, out_wav):
        out_wav.write_bytes(b"RIFF0000WAVE")

    raw_terms = [f"Brand{i}" for i in range(60)]
    raw_terms.insert(0, "  hackstage  ")
    raw_terms.insert(1, "HACKSTAGE")  # duplicate

    with (
        patch.object(deepgram_adapter, "_has_audio_stream", return_value=True),
        patch.object(deepgram_adapter, "_probe_duration", return_value=12.0),
        patch.object(deepgram_adapter, "_extract_wav", side_effect=fake_extract),
        patch.object(deepgram_adapter.httpx, "AsyncClient", FakeAsyncClient),
    ):
        res = asyncio.run(
            deepgram_adapter.transcribe_video(
                dummy_vid,
                language="multi",
                api_key="dg_test_key",
                keyterms=raw_terms,
            )
        )

    assert res.transcript == "hack stage"
    assert len(res.words) == 2
    assert len(seen_params) == 2

    # First call included repeated keyterm params capped at 50 without duplicates
    first_keyterms = [v for k, v in seen_params[0] if k == "keyterm"]
    assert len(first_keyterms) == 50
    assert first_keyterms[0] == "hackstage"
    assert sum(1 for t in first_keyterms if t.lower() == "hackstage") == 1

    # Retry stripped keyterm params after HTTP 400
    retry_keyterms = [v for k, v in seen_params[1] if k == "keyterm"]
    assert retry_keyterms == []
