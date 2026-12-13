"""FastAPI entrypoint for HYPEUP AI Worker (SWE 3, Port 8001)."""
from __future__ import annotations

import importlib
import inspect
from typing import List, Optional

from fastapi import FastAPI
from pydantic import BaseModel, Field

import config  # noqa: F401 - loads .env and puts repo root on sys.path
from contracts.schemas import (
    AspectRatio,
    AuditScorecard,
    CampaignRules,
    ClipMode,
    EventClip,
    Footage,
    PostMetrics,
    ReframeMethod,
    Submission,
    Tag,
)
from pipelines.audit import run_audit
from pipelines.suggest_tags import suggest_tags

app = FastAPI(title="HYPEUP AI Worker", version="0.1.0")


class AuditRequest(BaseModel):
    submission: Submission
    rules: CampaignRules
    videoPath: str
    metrics: Optional[PostMetrics] = None
    sponsorLogoPath: Optional[str] = None
    influencerHandle: Optional[str] = None


class ClipsRequest(BaseModel):
    footage: Footage
    footagePath: str
    mode: ClipMode = "HIGHLIGHTS"
    aspectRatio: AspectRatio = "9:16"
    maxClips: int = Field(default=3, ge=1, le=6)
    sponsorLogoPath: Optional[str] = None
    brandName: Optional[str] = None


class RenderClipRequest(BaseModel):
    clip: EventClip
    footagePath: str


class AnalyzeClipRequest(BaseModel):
    clip: EventClip
    footagePath: str
    targetBrandName: Optional[str] = None
    sponsorLogoPath: Optional[str] = None
    bannedCompetitors: List[str] = Field(default_factory=list)
    requiredSpokenPhrase: Optional[str] = None
    reframeOverride: Optional[ReframeMethod] = None
    snapToSentences: bool = False


class SuggestTagsRequest(BaseModel):
    title: str
    description: str
    targetAudience: Optional[str] = None


class SuggestTagsResponse(BaseModel):
    tags: List[Tag]


@app.get("/health")
def health() -> dict:
    s = config.get_settings()
    ffmpeg_ok, ffprobe_ok = config.check_ffmpeg()
    return {
        "ok": True,
        "mockAi": s.mock_ai,
        "mock_ai": s.mock_ai,
        "ffmpeg_ok": ffmpeg_ok,
        "ffprobe_ok": ffprobe_ok,
        "gemini_configured": bool(s.gemini_api_key),
        "deepgram_configured": bool(s.deepgram_api_key),
        "gemini_model": s.gemini_model,
    }


@app.post("/audit", response_model=AuditScorecard)
async def audit_endpoint(req: AuditRequest) -> AuditScorecard:
    return await run_audit(
        submission=req.submission,
        rules=req.rules,
        video_path_str=req.videoPath,
        metrics=req.metrics,
        sponsor_logo_path_str=req.sponsorLogoPath,
        influencer_handle=req.influencerHandle,
    )


def _mock_clips(req: ClipsRequest) -> List[EventClip]:
    if req.mode == "SPONSOR":
        template_clips = [
            EventClip(
                id=f"clip_{req.footage.id}_1",
                campaignId=req.footage.campaignId,
                footageId=req.footage.id,
                title=f"{req.brandName or 'Sponsor'} stage banner reveal",
                mode="SPONSOR",
                reasonTag="SPONSOR_VISIBLE",
                startSec=1.5,
                endSec=11.5,
                hookText=f"{req.brandName or 'Sponsor'} lights up the mainstage",
                aspectRatio=req.aspectRatio,
                reframe="LOGO_AWARE_CROP",
                clipUrl="/media/demo/sponsor-crop.mp4",
            ),
            EventClip(
                id=f"clip_{req.footage.id}_2",
                campaignId=req.footage.campaignId,
                footageId=req.footage.id,
                title="Mainstage crowd energy",
                mode="SPONSOR",
                reasonTag="CROWD_PEAK",
                startSec=18.5,
                endSec=30.5,
                hookText="Wait for the crowd eruption",
                aspectRatio=req.aspectRatio,
                reframe="SUBJECT_CROP",
                clipUrl="/media/demo/highlight-1.mp4",
            ),
            EventClip(
                id=f"clip_{req.footage.id}_3",
                campaignId=req.footage.campaignId,
                footageId=req.footage.id,
                title="Festival drop moment",
                mode="SPONSOR",
                reasonTag="CHORUS_DROP",
                startSec=36.0,
                endSec=47.5,
                hookText="When the bass hits at midnight",
                aspectRatio=req.aspectRatio,
                reframe="FIT_BLUR_PAD",
                clipUrl="/media/demo/highlight-3.mp4",
            ),
        ]
    else:
        template_clips = [
            EventClip(
                id=f"clip_{req.footage.id}_1",
                campaignId=req.footage.campaignId,
                footageId=req.footage.id,
                title="Crowd peak & drop",
                mode="HIGHLIGHTS",
                reasonTag="CROWD_PEAK",
                startSec=18.5,
                endSec=30.5,
                hookText="Wait for the drop",
                aspectRatio=req.aspectRatio,
                reframe="SUBJECT_CROP",
                clipUrl="/media/demo/highlight-1.mp4",
            ),
            EventClip(
                id=f"clip_{req.footage.id}_2",
                campaignId=req.footage.campaignId,
                footageId=req.footage.id,
                title="Opening chorus build",
                mode="HIGHLIGHTS",
                reasonTag="CHORUS_DROP",
                startSec=6.0,
                endSec=17.5,
                hookText="Hands up from second one",
                aspectRatio=req.aspectRatio,
                reframe="SUBJECT_CROP",
                clipUrl="/media/demo/highlight-2.mp4",
            ),
            EventClip(
                id=f"clip_{req.footage.id}_3",
                campaignId=req.footage.campaignId,
                footageId=req.footage.id,
                title="Finale fireworks burst",
                mode="HIGHLIGHTS",
                reasonTag="FIREWORKS",
                startSec=36.0,
                endSec=47.5,
                hookText="Finale under the stage lights",
                aspectRatio=req.aspectRatio,
                reframe="CENTER_CROP",
                clipUrl="/media/demo/highlight-3.mp4",
            ),
        ]
    return template_clips[: req.maxClips]


@app.post("/clips", response_model=List[EventClip])
async def clips_endpoint(req: ClipsRequest) -> List[EventClip]:
    try:
        clips_mod = importlib.import_module("pipelines.clips")
        fn = getattr(clips_mod, "generate_clips", None) or getattr(clips_mod, "run_clips", None)
        if fn is not None:
            res = fn(req)
            if inspect.isawaitable(res):
                res = await res
            return res
    except ModuleNotFoundError:
        pass
    return _mock_clips(req)


@app.post("/render-clip", response_model=EventClip)
async def render_clip_endpoint(req: RenderClipRequest) -> EventClip:
    try:
        render_mod = importlib.import_module("pipelines.render")
        fn = getattr(render_mod, "render_clip", None) or getattr(render_mod, "run_render_clip", None)
        if fn is not None:
            res = fn(req)
            if inspect.isawaitable(res):
                res = await res
            return res
    except ModuleNotFoundError:
        pass
    clip_url = "/media/demo/opening-hook.mp4" if (req.clip.hookText and req.clip.hookText.strip()) else req.clip.clipUrl
    return req.clip.model_copy(update={"clipUrl": clip_url})


@app.post("/analyze-clip", response_model=EventClip)
async def analyze_clip_endpoint(req: AnalyzeClipRequest) -> EventClip:
    clips_mod = importlib.import_module("pipelines.clips")
    fn = getattr(clips_mod, "analyze_clip", None)
    if fn is not None:
        res = fn(req)
        if inspect.isawaitable(res):
            res = await res
        return res
    return req.clip.model_copy(update={"status": "READY"})


@app.post("/suggest-tags", response_model=SuggestTagsResponse)
async def suggest_tags_endpoint(req: SuggestTagsRequest) -> SuggestTagsResponse:
    tags = await suggest_tags(
        title=req.title,
        description=req.description,
        target_audience=req.targetAudience,
    )
    return SuggestTagsResponse(tags=tags)
