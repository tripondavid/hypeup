"""Footage and clips (Pillar I). Clips are cut and reframed by the ai-worker; the api stores and serves them.

If the worker is unavailable, clip generation falls back to the cached rehearsal clips in uploads/demo/ (from
docs/pillar-1/stage-rehearsal.zip), marked "offline" in their title, so the stage demo still has something to show.
"""
from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError

from contracts.schemas import AspectRatio, ClipMode, EventClip, Footage, User

from . import clock, limits, media, uploads, worker
from .auth import brand_user, current_user, get_store
from .config import FIXTURES_DIR, Settings
from .errors import ApiError, forbidden, not_found
from .events import owned_campaign
from .store import Store, new_id

router = APIRouter()


class ClipRequest(BaseModel):
    mode: ClipMode
    aspectRatio: AspectRatio = "9:16"
    maxClips: int = Field(default=3, ge=1, le=3)
    phrase: Optional[str] = Field(default=None, max_length=80)  # the spoken phrase this footage was cut around


class ClipChange(BaseModel):
    hookText: Optional[str] = Field(default=None, max_length=80)
    startSec: Optional[float] = Field(default=None, ge=0)
    endSec: Optional[float] = Field(default=None, gt=0)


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
        # be re-cut without its logo-aware crop. Only ids already used by another footage or mode get a new one.
        taken = {k.id for k in store.campaign_clips(footage.campaignId)
                 if not (k.footageId == footage.id and k.mode == body.mode)}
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
        clips = _offline_clips(settings, footage, body)
        if not clips:
            raise ApiError(503, "WORKER_UNAVAILABLE",
                           "The ai-worker is not reachable and no cached demo clips fit this footage")
    phrase = (body.phrase or "").strip()
    if phrase:  # the live phrase search: say on each clip what it was cut for
        clips = [clip.model_copy(update={"phrase": phrase}) for clip in clips]
    store.replace_clips(footage.id, body.mode, clips)
    return clips


@router.get("/campaigns/{campaign_id}/clips", response_model=list[EventClip], response_model_exclude_none=True)
def list_clips(campaign_id: str, _: User = Depends(current_user), store: Store = Depends(get_store)) -> list[EventClip]:
    if store.get_campaign(campaign_id) is None:
        raise not_found("Event")
    return store.campaign_clips(campaign_id)


@router.delete("/clips/{clip_id}", status_code=204)
def remove_clip(clip_id: str, user: User = Depends(brand_user), store: Store = Depends(get_store)) -> Response:
    clip = store.get_clip(clip_id)
    if clip is None:
        raise not_found("Clip")
    owned_campaign(store, clip.campaignId, user)
    if not store.delete_clip(clip.id, clip.campaignId):
        raise not_found("Clip")
    return Response(status_code=204)


@router.patch("/clips/{clip_id}", response_model=EventClip, response_model_exclude_none=True)
def change_clip(clip_id: str, change: ClipChange, request: Request, user: User = Depends(brand_user),
                store: Store = Depends(get_store)) -> EventClip:
    settings: Settings = request.app.state.settings
    clip = store.get_clip(clip_id)
    if clip is None:
        raise not_found("Clip")
    if store.get_campaign(clip.campaignId).brandId != user.id:
        raise forbidden("This clip belongs to another brand's event")
    footage = store.get_footage(clip.footageId)
    updates = change.model_dump(exclude_unset=True)
    if "hookText" in updates and not (updates["hookText"] or "").strip():
        updates["hookText"] = None
    try:
        edited = EventClip.model_validate({**clip.model_dump(), **updates})
    except ValidationError as error:
        raise ApiError(422, "VALIDATION_ERROR", "Clips must stay 7-15 s long",
                       error.errors(include_url=False, include_context=False))
    if footage and edited.endSec > footage.durationSec + 0.05:
        raise ApiError(400, "BAD_REQUEST", "The clip cannot end after the footage")
    try:
        answer = worker.post(settings, "/render-clip", {"clip": edited.model_dump(mode="json", exclude_none=True),
                             "footagePath": str(media.url_to_path(settings.uploads_dir, footage.videoUrl))},
                             timeout=settings.clips_timeout_sec)
        rendered = EventClip.model_validate(answer)
        edited = edited.model_copy(update={"clipUrl": media.path_to_url(settings.uploads_dir, rendered.clipUrl),
                                           "reframe": rendered.reframe})
    except (worker.WorkerUnavailable, ValidationError):
        pass  # saved without re-rendering; the web shows the new hook as an overlay until the worker is back
    store.save_clip(edited)
    return edited
