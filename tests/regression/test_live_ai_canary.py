"""Optional live AI canary verification (`RUN_LIVE_AI=1` only).

Verifies real `MOCK_AI=false` `/clips` and `/analyze-clip` latency, USD cost,
reason quality (zero boilerplate), `reframeGeometry`, and `trackedBoxes` on `beachplease.mp4`.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKER_DIR = REPO_ROOT / "services" / "ai-worker"
for _p in (str(REPO_ROOT), str(WORKER_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from adapters import gemini_adapter  # noqa: E402
from contracts.schemas import EventClip  # noqa: E402
from main import app  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_LIVE_AI") != "1",
    reason="Live AI canary skipped by default ($0 mode). Pass RUN_LIVE_AI=1 or ./scripts/regression.sh --live.",
)

FORBIDDEN_BOILERPLATE = (
    "no clear audio",
    "without clear audio",
    "no transcript",
    "missing transcript",
    "unclear audio",
)


def test_live_ai_clips_and_analyze_clip_canary(monkeypatch):
    demo_video = REPO_ROOT / "uploads" / "demo" / "beachplease.mp4"
    if not demo_video.is_file():
        pytest.skip("uploads/demo/beachplease.mp4 not present")

    # Load repo-root .env keys if available cleanly
    env_file = REPO_ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.strip().startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())

    if not os.getenv("GEMINI_API_KEY"):
        pytest.skip("GEMINI_API_KEY not configured for live canary")

    monkeypatch.setenv("MOCK_AI", "false")
    monkeypatch.setenv("CLIPS_USE_WATCH", "true")

    client = TestClient(app)

    # 1. Live /clips (HIGHLIGHTS)
    gemini_adapter.reset_usage_telemetry()
    t0 = time.perf_counter()
    clips_resp = client.post(
        "/clips",
        json={
            "footage": {
                "id": "foot_live_canary",
                "campaignId": "camp_canary",
                "videoUrl": "/media/demo/beachplease.mp4",
                "durationSec": 45.0,
                "uploadedAt": "2026-12-13T00:00:00Z",
            },
            "footagePath": str(demo_video),
            "mode": "HIGHLIGHTS",
            "aspectRatio": "9:16",
            "maxClips": 3,
            "brandName": "Beach, Please!",
        },
    )
    clips_ms = int((time.perf_counter() - t0) * 1000)
    clips_cost = float(gemini_adapter.get_usage_telemetry().get("cost_usd", 0.0) or 0.0)
    assert clips_resp.status_code == 200, clips_resp.text
    assert clips_ms <= 25_000, f"/clips exceeded 25s guardrail ({clips_ms}ms)"

    clips = [EventClip.model_validate(item) for item in clips_resp.json()]
    assert len(clips) >= 1
    for c in clips:
        reason = (c.reason or "").strip()
        assert reason, f"Clip {c.id} missing reason"
        low = reason.lower()
        for bad in FORBIDDEN_BOILERPLATE:
            assert bad not in low, f"Forbidden boilerplate {bad!r} in reason: {reason!r}"
        assert c.reframeGeometry is not None
        out_path = REPO_ROOT / "uploads" / c.clipUrl.removeprefix("/media/")
        assert out_path.is_file() and out_path.stat().st_size > 1000

    # 2. Live /analyze-clip on a 10s manual slice
    gemini_adapter.reset_usage_telemetry()
    t1 = time.perf_counter()
    manual_clip = EventClip(
        id="clp_canary_manual",
        campaignId="camp_canary",
        footageId="foot_live_canary",
        title="Canary manual cut",
        mode="SPONSOR",
        reasonTag="SPONSOR_VISIBLE",
        startSec=5.0,
        endSec=15.0,
        aspectRatio="9:16",
        reframe="CENTER_CROP",
        clipUrl="/media/clips/clp_canary_manual.mp4",
        origin="MANUAL",
    )
    analyze_resp = client.post(
        "/analyze-clip",
        json={
            "clip": manual_clip.model_dump(mode="json", exclude_none=True),
            "footagePath": str(demo_video),
            "targetBrandName": "Beach, Please!",
            "bannedCompetitors": [],
        },
    )
    analyze_ms = int((time.perf_counter() - t1) * 1000)
    analyze_cost = float(gemini_adapter.get_usage_telemetry().get("cost_usd", 0.0) or 0.0)
    assert analyze_resp.status_code == 200, analyze_resp.text
    assert analyze_ms <= 25_000, f"/analyze-clip exceeded 25s guardrail ({analyze_ms}ms)"
    assert analyze_cost < 0.03, f"/analyze-clip cost too high: ${analyze_cost:.4f}"

    analyzed = EventClip.model_validate(analyze_resp.json())
    assert len(analyzed.trackedBoxes) > 0, "Expected non-empty trackedBoxes from /analyze-clip"
    assert analyzed.reframeGeometry is not None
    assert analyzed.reason and all(b not in analyzed.reason.lower() for b in FORBIDDEN_BOILERPLATE)

    print(
        f"[LIVE CANARY] /clips: {clips_ms}ms (${clips_cost:.5f}, {len(clips)} clips) | "
        f"/analyze-clip: {analyze_ms}ms (${analyze_cost:.5f}, {len(analyzed.trackedBoxes)} box samples)"
    )
