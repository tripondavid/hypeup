"""Send a video to the creator's own TikTok or YouTube, as a draft (fork experiment).

POST /publish {platform, submissionId | clipId, caption?}  (influencer only)
- TikTok: Content Posting API "upload" flow. The video lands in the creator's TikTok inbox; they finish and post it in
  the TikTok app. Our TikTok app is in sandbox (not audited), so TikTok does not allow public direct posting yet.
- YouTube: videos.insert with privacyStatus=private. Our Google project is in Testing (unverified), and Google keeps
  uploads from unverified projects private; the creator publishes it from YouTube Studio.
Nothing is ever published publicly by HypeUp; the creator always makes the final decision on their own account.
"""
from __future__ import annotations

import logging
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, model_validator

from contracts.schemas import User

from . import media, oauth, tiktok, youtube, youtube_oauth
from .auth import get_store, influencer_user
from .config import Settings
from .errors import ApiError, forbidden, not_found
from .store import Store

router = APIRouter()
log = logging.getLogger("hypeup.publish")


class PublishRequest(BaseModel):
    platform: Literal["TIKTOK", "YOUTUBE"]
    submissionId: Optional[str] = None  # one of the creator's own videos
    clipId: Optional[str] = None  # or a clip from an event
    caption: Optional[str] = Field(default=None, max_length=2200)

    @model_validator(mode="after")
    def _one_source(self):
        if bool(self.submissionId) == bool(self.clipId):
            raise ValueError("give submissionId or clipId")
        return self


class PublishResult(BaseModel):
    platform: Literal["TIKTOK", "YOUTUBE"]
    status: Literal["IN_TIKTOK_INBOX", "PRIVATE_ON_YOUTUBE"]
    externalId: str  # TikTok publish_id or YouTube video id
    url: Optional[str] = None  # YouTube Studio link to finish publishing
    note: str  # what the creator does next, and why it is a draft


def _source(store: Store, settings: Settings, body: PublishRequest, influencer_ids: list[str]):
    """(file path, default title, default caption) of the video to send, after checking the creator may use it."""
    if body.submissionId:
        sub = store.get_submission(body.submissionId)
        if sub is None:
            raise not_found("Video")
        if sub.influencerId not in influencer_ids:
            raise forbidden("You can only send your own videos")
        path, title, caption = media.url_to_path(settings.uploads_dir, sub.videoUrl), "", sub.caption
    else:
        clip = store.get_clip(body.clipId)
        if clip is None:
            raise not_found("Clip")
        path, title, caption = media.url_to_path(settings.uploads_dir, clip.clipUrl), clip.title, clip.title
    if path is None or not path.is_file():
        raise ApiError(404, "NOT_FOUND", "The video file is no longer available")
    return path, title, caption


@router.post("/publish", response_model=PublishResult, response_model_exclude_none=True)
def publish(body: PublishRequest, request: Request, user: User = Depends(influencer_user),
            store: Store = Depends(get_store)) -> PublishResult:
    settings: Settings = request.app.state.settings
    profiles = store.influencers_of_user(user.id)
    if not profiles:
        raise ApiError(400, "BAD_REQUEST", "Your account has no influencer profile")
    path, title, caption = _source(store, settings, body, [p.id for p in profiles])
    caption = (body.caption or caption or "").strip()
    profile = profiles[0]

    if body.platform == "TIKTOK":
        token = oauth.access_token(store, settings, profile.id)
        if token is None:
            raise ApiError(400, "NOT_CONNECTED", "Connect TikTok first")
        with store.conn() as c:
            scope = (c.execute("SELECT scope FROM social_accounts WHERE influencer_id = ?", (profile.id,)).fetchone() or [""])[0]
        if tiktok.UPLOAD_SCOPE not in scope:
            raise ApiError(403, "RECONNECT_NEEDED", "Disconnect and connect TikTok again to allow sending drafts")
        try:
            publish_id = tiktok.upload_to_inbox(token, path)
        except Exception as failure:
            log.warning("TikTok draft upload failed for %s: %s", profile.id, failure)
            raise ApiError(502, "PUBLISH_FAILED", "TikTok didn’t accept the video. Try again in a moment.")
        return PublishResult(platform="TIKTOK", status="IN_TIKTOK_INBOX", externalId=publish_id,
                             note="Open TikTok: the video is waiting in your inbox. Add the caption and post it there. "
                                  "HypeUp's TikTok app is in sandbox, so TikTok doesn't let it post publicly for you.")

    granted = youtube_oauth.access_token(store, settings, profile.id)
    if granted is None:
        raise ApiError(400, "NOT_CONNECTED", "Connect YouTube first")
    token, scope = granted
    if youtube.UPLOAD_SCOPE not in scope:
        raise ApiError(403, "RECONNECT_NEEDED", "Disconnect and connect YouTube again to allow uploads")
    try:
        video_id = youtube.upload_private(token, path, title or caption.split("\n")[0] or "HypeUp video", caption)
    except Exception as failure:
        log.warning("YouTube upload failed for %s: %s", profile.id, failure)
        raise ApiError(502, "PUBLISH_FAILED", "YouTube didn’t accept the video. Try again in a moment.")
    return PublishResult(platform="YOUTUBE", status="PRIVATE_ON_YOUTUBE", externalId=video_id,
                         url=f"https://studio.youtube.com/video/{video_id}/edit",
                         note="Uploaded to your channel as private. Review it in YouTube Studio and publish it there. "
                              "HypeUp's Google project is in testing, and YouTube keeps uploads from unverified apps private.")
