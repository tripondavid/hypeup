"""Footage and clips (Pillar I). Clips are cut and reframed by the ai-worker; the api stores and serves them.

If the worker is unavailable, clip generation falls back to the cached rehearsal clips in uploads/demo/ (from
docs/pillar-1/stage-rehearsal.zip), marked "offline" in their title, so the stage demo still has something to show.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Request, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError

from contracts.schemas import MAX_CLIP_SEC, MIN_CLIP_SEC, AspectRatio, ClipMode, ClipVisibility, EventClip, Footage, ReframeMethod, User

from . import clock, limits, media, uploads, worker
from .auth import brand_user, current_user, get_store
from .config import FIXTURES_DIR, Settings
from .errors import ApiError, forbidden, not_found
from .events import owned_campaign
from .store import Store, new_id

router = APIRouter()
_clip_revisions_lock = threading.Lock()
_clip_revisions: dict[str, int] = {}


def _bump_revision(clip_id: str) -> int:
    with _clip_revisions_lock:
        rev = _clip_revisions.get(clip_id, 0) + 1
        _clip_revisions[clip_id] = rev
        return rev


def _is_latest_revision(clip_id: str, rev: int) -> bool:
    with _clip_revisions_lock:
        return _clip_revisions.get(clip_id, 0) == rev


class ClipRequest(BaseModel):
    mode: ClipMode
    aspectRatio: AspectRatio = "9:16"
    maxClips: int = Field(default=3, ge=1, le=6)
    phrase: Optional[str] = Field(default=None, max_length=80)  # the spoken phrase this footage was cut around


class ClipChange(BaseModel):
    title: Optional[str] = Field(default=None, max_length=120)
    reason: Optional[str] = Field(default=None, max_length=300)
    hookText: Optional[str] = Field(default=None, max_length=80)
    startSec: Optional[float] = Field(default=None, ge=0)
    endSec: Optional[float] = Field(default=None, gt=0)
    aspectRatio: Optional[AspectRatio] = None
    reframe: Optional[ReframeMethod] = None
    reanalyze: Optional[bool] = None


class ManualClipRequest(BaseModel):
    startSec: float = Field(ge=0)
    endSec: float = Field(gt=0)
    title: Optional[str] = Field(default=None, max_length=120)
    aspectRatio: AspectRatio = "9:16"
    mode: ClipMode = "HIGHLIGHTS"
    hookText: str = Field(default="", max_length=80)
    autoAnalyze: bool = True


class AnalyzeClipBody(BaseModel):
    snapToSentences: bool = False
    reframeOverride: Optional[ReframeMethod] = None


class ClipVisibilityChange(BaseModel):
    visibility: ClipVisibility


@router.post("/campaigns/{campaign_id}/footage", response_model=Footage, status_code=201)
def upload_footage(campaign_id: str, request: Request, video: UploadFile = File(...), user: User = Depends(brand_user),
                   store: Store = Depends(get_store)) -> Footage:
    owned_campaign(store, campaign_id, user)
    footage_id = new_id("ftg")
    limits.check_uploads(store, request.app.state.settings, user)
    path, url = uploads.save_video(video, request.app.state.settings, "footage", footage_id)
    duration = media.duration_sec(path)
    if not duration:
        path.unlink(missing_ok=True)
        raise ApiError(400, "UNREADABLE_VIDEO", "Could not read the video's duration; upload a standard .mp4")
    footage = Footage(id=footage_id, campaignId=campaign_id, videoUrl=url, durationSec=round(duration, 3),
                      uploadedAt=clock.now())
    store.insert_footage(footage)
    return footage


@router.get("/campaigns/{campaign_id}/footage", response_model=list[Footage])
def list_footage(campaign_id: str, user: User = Depends(brand_user), store: Store = Depends(get_store)) -> list[Footage]:
    """The event's uploaded recordings, newest first (owner brand only). Clips per recording: GET .../clips, footageId."""
    owned_campaign(store, campaign_id, user)
    return store.campaign_footage(campaign_id)


def _offline_clips(settings: Settings, footage: Footage, body: ClipRequest) -> list[EventClip]:
    examples = [EventClip.model_validate(c) for c in
                json.loads((FIXTURES_DIR / "example-clips.json").read_text(encoding="utf-8"))]
    clips = []
    for example in examples:
        if example.endSec > footage.durationSec or media.url_to_path(settings.uploads_dir, example.clipUrl) is None:
            continue
        if not media.url_to_path(settings.uploads_dir, example.clipUrl).is_file():
            continue
        clips.append(example.model_copy(update={"id": new_id("clp"), "campaignId": footage.campaignId,
                                                "footageId": footage.id, "mode": body.mode,
                                                "title": f"{example.title} (offline)"}))
    return clips[:body.maxClips]


@router.post("/footage/{footage_id}/clips", response_model=list[EventClip], response_model_exclude_none=True)
def make_clips(footage_id: str, body: ClipRequest, request: Request, user: User = Depends(brand_user),
               store: Store = Depends(get_store)) -> list[EventClip]:
    settings: Settings = request.app.state.settings
    footage = store.get_footage(footage_id)
    if footage is None:
        raise not_found("Footage")
    campaign = owned_campaign(store, footage.campaignId, user)
    request_body = {"footage": footage.model_dump(mode="json"),
                    "footagePath": str(media.url_to_path(settings.uploads_dir, footage.videoUrl)),
                    "mode": body.mode, "aspectRatio": body.aspectRatio, "maxClips": body.maxClips}
    if body.mode == "SPONSOR":
        logo = media.url_to_path(settings.uploads_dir, campaign.logoUrl)
        request_body.update(brandName=campaign.rules.targetBrandName,
                            **({"sponsorLogoPath": str(logo)} if logo and logo.is_file() else {}))
    try:
        answer = worker.post(settings, "/clips", request_body, timeout=settings.clips_timeout_sec)
        # Keep the worker's clip ids: its /render-clip finds the clean (hook-free) cut by id, so a renamed clip would
        # be re-cut without its logo-aware crop. Only ids already used by another footage, mode, or MANUAL clip get renamed.
        taken = {k.id for k in store.campaign_clips(footage.campaignId)
                 if not (k.footageId == footage.id and k.mode == body.mode and k.origin != "MANUAL")}
        clips = []
        for item in answer[:body.maxClips]:
            clip = EventClip.model_validate(item)
            if clip.footageId != footage.id or clip.campaignId != footage.campaignId or clip.endSec > footage.durationSec + 0.05:
                raise ValueError("worker clip does not belong to this footage")
            clip_id = clip.id if clip.id not in taken else new_id("clp")
            taken.add(clip_id)
            clips.append(clip.model_copy(update={"id": clip_id,
                                                 "clipUrl": media.path_to_url(settings.uploads_dir, clip.clipUrl)}))
    except (worker.WorkerUnavailable, ValidationError, ValueError, TypeError, AttributeError):
        if settings.worker_mode != "mock":
            raise ApiError(503, "WORKER_UNAVAILABLE", "The ai-worker is not reachable or returned invalid clips")
        clips = _offline_clips(settings, footage, body)
        if not clips:
            raise ApiError(503, "WORKER_UNAVAILABLE",
                           "The ai-worker is not reachable and no cached demo clips fit this footage")
    phrase = (body.phrase or "").strip()
    if phrase:  # the live phrase search: say on each clip what it was cut for
        clips = [clip.model_copy(update={"phrase": phrase}) for clip in clips]
    store.replace_clips(footage.id, body.mode, clips)
    return clips


def _build_analyze_payload(settings: Settings, store: Store, clip: EventClip, footage: Footage,
                           reframe_override: Optional[ReframeMethod] = None,
                           snap_to_sentences: bool = False) -> dict:
    campaign = store.get_campaign(clip.campaignId)
    payload: dict = {
        "clip": clip.model_dump(mode="json", exclude_none=True),
        "footagePath": str(media.url_to_path(settings.uploads_dir, footage.videoUrl)),
        "bannedCompetitors": sorted({name for rules in [campaign.rules, *(r.rules for r in campaign.extraRules)]
                                     for name in rules.bannedCompetitors}) if campaign else [],
        "snapToSentences": snap_to_sentences,
    }
    if campaign:
        payload["targetBrandName"] = campaign.rules.targetBrandName
        if campaign.rules.requiredSpokenPhrase:
            payload["requiredSpokenPhrase"] = campaign.rules.requiredSpokenPhrase
        logo = media.url_to_path(settings.uploads_dir, campaign.logoUrl)
        if logo and logo.is_file():
            payload["sponsorLogoPath"] = str(logo)
    if reframe_override is not None:
        payload["reframeOverride"] = reframe_override
    return payload


def _run_clip_analysis_job(store: Store, settings: Settings, clip_id: str, rev: int,
                           reframe_override: Optional[ReframeMethod] = None,
                           snap_to_sentences: bool = False) -> None:
    clip = store.get_clip(clip_id)
    if clip is None or not _is_latest_revision(clip_id, rev):
        return
    footage = store.get_footage(clip.footageId)
    if footage is None:
        store.save_clip(clip.model_copy(update={"status": "FAILED"}))
        return
    try:
        answer = worker.post(
            settings,
            "/analyze-clip",
            _build_analyze_payload(settings, store, clip, footage, reframe_override, snap_to_sentences),
            timeout=settings.clips_timeout_sec,
        )
        analyzed = EventClip.model_validate(answer)
        if not _is_latest_revision(clip_id, rev) or store.get_clip(clip_id) is None:
            return
        updated = analyzed.model_copy(update={
            "id": clip.id,
            "campaignId": clip.campaignId,
            "footageId": clip.footageId,
            "origin": clip.origin,
            "visibility": clip.visibility,
            "status": "READY",
            "clipUrl": media.path_to_url(settings.uploads_dir, analyzed.clipUrl) if analyzed.clipUrl else clip.clipUrl,
        })
        store.save_clip(updated)
    except (worker.WorkerUnavailable, ValidationError, ValueError, TypeError, AttributeError, OSError):
        if _is_latest_revision(clip_id, rev):
            current = store.get_clip(clip_id)
            if current is not None:
                store.save_clip(current.model_copy(update={"status": "FAILED"}))


def _run_clip_render_job(store: Store, settings: Settings, clip_id: str, rev: int) -> None:
    clip = store.get_clip(clip_id)
    if clip is None or not _is_latest_revision(clip_id, rev):
        return
    footage = store.get_footage(clip.footageId)
    if footage is None:
        store.save_clip(clip.model_copy(update={"status": "FAILED"}))
        return
    try:
        answer = worker.post(
            settings,
            "/render-clip",
            {"clip": clip.model_dump(mode="json", exclude_none=True),
             "footagePath": str(media.url_to_path(settings.uploads_dir, footage.videoUrl))},
            timeout=settings.clips_timeout_sec,
        )
        rendered = EventClip.model_validate(answer)
        if not _is_latest_revision(clip_id, rev) or store.get_clip(clip_id) is None:
            return
        store.save_clip(clip.model_copy(update={
            "status": "READY",
            "clipUrl": media.path_to_url(settings.uploads_dir, rendered.clipUrl),
            "reframe": rendered.reframe,
            "reframeGeometry": rendered.reframeGeometry if rendered.reframeGeometry is not None else clip.reframeGeometry,
        }))
    except (worker.WorkerUnavailable, ValidationError, ValueError, TypeError, AttributeError, OSError):
        if _is_latest_revision(clip_id, rev):
            current = store.get_clip(clip_id)
            if current is not None:
                store.save_clip(current.model_copy(update={"status": "FAILED"}))


def _cleanup_clip_files(uploads_dir: Path, clip: EventClip) -> None:
    clips_dir = uploads_dir / "clips"
    candidates: set[Path] = {
        clips_dir / f"{clip.id}.mp4",
        clips_dir / f"{clip.id}_clean.mp4",
        clips_dir / f"{clip.id}_clean.meta.json",
    }
    if clips_dir.is_dir():
        candidates.update(clips_dir.glob(f"{clip.id}_*.mp4"))
    clip_path = media.url_to_path(uploads_dir, clip.clipUrl)
    if clip_path is not None:
        try:
            if clip_path.resolve().is_relative_to(clips_dir.resolve()):
                candidates.add(clip_path)
        except OSError:
            pass
    for path in candidates:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


@router.post("/footage/{footage_id}/clips/manual", response_model=EventClip, response_model_exclude_none=True,
             status_code=201)
def create_manual_clip(footage_id: str, body: ManualClipRequest, request: Request, background: BackgroundTasks,
                       user: User = Depends(brand_user), store: Store = Depends(get_store)) -> EventClip:
    settings: Settings = request.app.state.settings
    footage = store.get_footage(footage_id)
    if footage is None:
        raise not_found("Footage")
    owned_campaign(store, footage.campaignId, user)
    duration = body.endSec - body.startSec
    if body.startSec < 0 or body.endSec <= body.startSec or body.endSec > footage.durationSec + 0.05 or duration < MIN_CLIP_SEC - 0.05 or duration > MAX_CLIP_SEC + 0.05:
        raise ApiError(422, "VALIDATION_ERROR", f"Manual clips must fit within the footage and stay {MIN_CLIP_SEC:g}-{MAX_CLIP_SEC:g} s long")
    clip_id = new_id("clp")
    hook = body.hookText.strip() or None
    title = (body.title or "").strip() or f"Manual clip ({body.startSec:.1f}s-{body.endSec:.1f}s)"
    clip = EventClip(
        id=clip_id,
        campaignId=footage.campaignId,
        footageId=footage.id,
        title=title,
        reasonTag="SPONSOR_VISIBLE" if body.mode == "SPONSOR" else "HUMAN_CONNECTION",
        reason="Added manually in Clip Studio",
        mode=body.mode,
        aspectRatio=body.aspectRatio,
        reframe="CENTER_CROP",
        startSec=round(body.startSec, 3),
        endSec=round(body.endSec, 3),
        hookText=hook,
        clipUrl=footage.videoUrl,
        origin="MANUAL",
        status="ANALYZING" if body.autoAnalyze else "RENDERING",
        visibility="PRIVATE_BRAND",
    )
    store.insert_clip(clip)
    rev = _bump_revision(clip.id)
    if body.autoAnalyze:
        background.add_task(_run_clip_analysis_job, store, settings, clip.id, rev)
    else:
        background.add_task(_run_clip_render_job, store, settings, clip.id, rev)
    return clip


@router.post("/clips/{clip_id}/analyze", response_model=EventClip, response_model_exclude_none=True, status_code=202)
def analyze_clip(clip_id: str, request: Request, background: BackgroundTasks,
                 body: AnalyzeClipBody = AnalyzeClipBody(),
                 user: User = Depends(brand_user), store: Store = Depends(get_store)) -> EventClip:
    settings: Settings = request.app.state.settings
    clip = store.get_clip(clip_id)
    if clip is None:
        raise not_found("Clip")
    owned_campaign(store, clip.campaignId, user)
    if store.get_footage(clip.footageId) is None:
        raise not_found("Footage")
    rev = _bump_revision(clip.id)
    analyzing = clip.model_copy(update={"status": "ANALYZING"})
    store.save_clip(analyzing)
    background.add_task(_run_clip_analysis_job, store, settings, clip.id, rev,
                        body.reframeOverride, body.snapToSentences)
    return analyzing


@router.get("/campaigns/{campaign_id}/clips", response_model=list[EventClip], response_model_exclude_none=True)
def list_clips(campaign_id: str, user: User = Depends(current_user), store: Store = Depends(get_store)) -> list[EventClip]:
    campaign = store.get_campaign(campaign_id)
    if campaign is None:
        raise not_found("Event")
    clips = store.campaign_clips(campaign_id)
    if user.role == "BRAND":
        if campaign.brandId != user.id:
            raise forbidden("This event belongs to another brand")
        return clips
    if user.role == "INFLUENCER":
        return [c for c in clips if c.visibility == "SHARED_WITH_CREATORS" and c.status == "READY"]
    raise forbidden("You do not have access to clips for this event")


@router.delete("/clips/{clip_id}", status_code=204)
def remove_clip(clip_id: str, request: Request, user: User = Depends(brand_user),
                store: Store = Depends(get_store)) -> Response:
    settings: Settings = request.app.state.settings
    clip = store.get_clip(clip_id)
    if clip is None:
        raise not_found("Clip")
    owned_campaign(store, clip.campaignId, user)
    _bump_revision(clip.id)
    if not store.delete_clip(clip.id, clip.campaignId):
        raise not_found("Clip")
    _cleanup_clip_files(settings.uploads_dir, clip)
    return Response(status_code=204)


@router.patch("/clips/{clip_id}/visibility", response_model=EventClip, response_model_exclude_none=True)
def set_clip_visibility(clip_id: str, body: ClipVisibilityChange, user: User = Depends(brand_user),
                        store: Store = Depends(get_store)) -> EventClip:
    clip = store.get_clip(clip_id)
    if clip is None:
        raise not_found("Clip")
    owned_campaign(store, clip.campaignId, user)
    updated = clip.model_copy(update={"visibility": body.visibility})
    store.save_clip(updated)
    return updated


@router.patch("/clips/{clip_id}", response_model=EventClip, response_model_exclude_none=True)
def change_clip(clip_id: str, change: ClipChange, request: Request, background: BackgroundTasks,
                user: User = Depends(brand_user), store: Store = Depends(get_store)) -> EventClip:
    settings: Settings = request.app.state.settings
    clip = store.get_clip(clip_id)
    if clip is None:
        raise not_found("Clip")
    if store.get_campaign(clip.campaignId).brandId != user.id:
        raise forbidden("This clip belongs to another brand's event")
    footage = store.get_footage(clip.footageId)
    updates = change.model_dump(exclude_unset=True)
    reanalyze = updates.pop("reanalyze", None)
    if "hookText" in updates:
        updates["hookText"] = (updates["hookText"] or "").strip() or None
    if "reason" in updates:
        updates["reason"] = (updates["reason"] or "").strip() or None
    if "title" in updates:
        cleaned_title = (updates["title"] or "").strip()
        if cleaned_title:
            updates["title"] = cleaned_title
        else:
            updates.pop("title")
    try:
        edited = EventClip.model_validate({**clip.model_dump(), **updates})
    except ValidationError as error:
        raise ApiError(422, "VALIDATION_ERROR", f"Clips must stay {MIN_CLIP_SEC:g}-{MAX_CLIP_SEC:g} s long",
                       error.errors(include_url=False, include_context=False))
    if footage and edited.endSec > footage.durationSec + 0.05:
        raise ApiError(400, "BAD_REQUEST", "The clip cannot end after the footage")

    trim_changed = (abs(edited.startSec - clip.startSec) > 0.05) or (abs(edited.endSec - clip.endSec) > 0.05)
    hook_changed = "hookText" in updates and edited.hookText != clip.hookText
    aspect_changed = "aspectRatio" in updates and edited.aspectRatio != clip.aspectRatio
    reframe_changed = "reframe" in updates and edited.reframe != clip.reframe

    if trim_changed and reanalyze is not False:
        rev = _bump_revision(edited.id)
        analyzing = edited.model_copy(update={"status": "ANALYZING"})
        store.save_clip(analyzing)
        background.add_task(_run_clip_analysis_job, store, settings, analyzing.id, rev,
                            analyzing.reframe if reframe_changed else None, False)
        return analyzing

    if trim_changed or hook_changed or aspect_changed or reframe_changed:
        _bump_revision(edited.id)
        try:
            answer = worker.post(
                settings,
                "/render-clip",
                {"clip": edited.model_dump(mode="json", exclude_none=True),
                 "footagePath": str(media.url_to_path(settings.uploads_dir, footage.videoUrl))},
                timeout=settings.clips_timeout_sec,
            )
            rendered = EventClip.model_validate(answer)
            edited = edited.model_copy(update={
                "clipUrl": media.path_to_url(settings.uploads_dir, rendered.clipUrl),
                "reframe": rendered.reframe,
                "reframeGeometry": (rendered.reframeGeometry
                                    if rendered.reframeGeometry is not None else edited.reframeGeometry),
                "status": "READY",
            })
        except (worker.WorkerUnavailable, ValidationError):
            pass  # saved without re-rendering; the web shows the new hook as an overlay until the worker is back

    store.save_clip(edited)
    return edited
