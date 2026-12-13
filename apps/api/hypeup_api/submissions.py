"""Submissions (Pillar II): an influencer uploads a video to an event; the audit runs in the background."""
from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Request, UploadFile
from pydantic import AnyHttpUrl, BaseModel, Field, ValidationError

from contracts.schemas import AuditScorecard, SocialPlatform, Submission, User

from . import clock, db, limits, media, payouts, uploads
from .audit import run_audit
from .auth import brand_user, current_user, get_store, influencer_user
from .errors import ApiError, forbidden, not_found
from .store import Store, for_rule, new_id

router = APIRouter()


class NewSubmission(BaseModel):
    campaignId: str
    platform: SocialPlatform
    caption: str = Field(max_length=2200)
    postUrl: Optional[AnyHttpUrl] = None
    offerId: Optional[str] = None
    ruleId: Optional[str] = None  # which rule the video is for; an offer's video takes the offer's rule


def visible_submission(store: Store, submission_id: str, user: User) -> Submission:
    sub = store.get_submission(submission_id)
    if sub is None:
        raise not_found("Submission")
    if user.role == "INFLUENCER":
        allowed = any(i.id == sub.influencerId for i in store.influencers_of_user(user.id))
    else:
        campaign = store.get_campaign(sub.campaignId)
        allowed = campaign is not None and campaign.brandId == user.id
    if not allowed:
        raise forbidden("Only the influencer who sent it and the event's brand can see this submission")
    return sub


@router.post("/submissions", response_model=Submission, response_model_exclude_none=True, status_code=201)
def submit_video(request: Request, background: BackgroundTasks, video: UploadFile = File(...), data: str = Form(...),
                 user: User = Depends(influencer_user), store: Store = Depends(get_store)) -> Submission:
    try:
        body = NewSubmission.model_validate(json.loads(data))
    except (json.JSONDecodeError, ValidationError) as error:
        details = error.errors(include_url=False, include_context=False) if isinstance(error, ValidationError) else None
        raise ApiError(422, "VALIDATION_ERROR", "Field 'data' is not a valid submission", details)

    store.close_expired()
    campaign = store.get_campaign(body.campaignId)
    if campaign is None:
        raise not_found("Event")
    if campaign.status != "OPEN" or campaign.endsAt <= clock.now():
        raise ApiError(409, "EVENT_CLOSED", "This event no longer accepts videos")
    profile = next((i for i in store.influencers_of_user(user.id) if i.platform == body.platform), None)
    if profile is None:
        raise ApiError(400, "BAD_REQUEST", f"Your account has no {body.platform} profile")
    if body.offerId:
        offer = store.get_offer(body.offerId)
        if (offer is None or offer.influencerId != profile.id or offer.campaignId != campaign.id
                or offer.status != "ACCEPTED"):
            raise ApiError(409, "OFFER_NOT_ACCEPTED", "This is not your accepted offer for this event")
        if offer.videosPaid >= offer.videoCount:
            raise ApiError(409, "OFFER_COMPLETED", "This offer already has all its videos paid")
    if for_rule(campaign, body.ruleId) is None:
        raise not_found("Rule")
    offer_id = body.offerId or store.open_accepted_offer(campaign.id, profile.id)  # forgot to pick it: attach it
    offer = store.get_offer(offer_id) if offer_id else None
    rule_id = offer.ruleId if offer else body.ruleId

    submission_id = new_id("sub")
    limits.check_uploads(store, request.app.state.settings, user)
    path, url = uploads.save_video(video, request.app.state.settings, "submissions", submission_id)
    if not media.duration_sec(path):  # not a playable MP4: never let it reach a payout
        path.unlink(missing_ok=True)
        raise ApiError(400, "UNREADABLE_VIDEO", "This file is not a playable .mp4 video")
    sub = Submission(id=submission_id, campaignId=campaign.id, influencerId=profile.id, offerId=offer_id,
                     platform=body.platform, videoUrl=url, postUrl=str(body.postUrl) if body.postUrl else None,
                     caption=body.caption, submittedAt=clock.now(), status="PENDING", ruleId=rule_id)
    price = offer.offeredPayoutEur if offer else for_rule(campaign, rule_id).payoutPerVideoEur
    store.insert_submission(sub, db.cents(price))  # several videos per offer are fine; the payout decides who is paid
    background.add_task(run_audit, store, request.app.state.settings, submission_id, str(path))
    return sub


@router.get("/submissions/{submission_id}", response_model=Submission, response_model_exclude_none=True)
def get_submission(submission_id: str, user: User = Depends(current_user), store: Store = Depends(get_store)) -> Submission:
    store.close_expired()  # also runs final views checks whose deadline passed
    return visible_submission(store, submission_id, user)


@router.post("/submissions/{submission_id}/recheck-metrics", response_model=Submission, response_model_exclude_none=True)
def recheck_metrics(submission_id: str, request: Request, user: User = Depends(brand_user),
                    store: Store = Depends(get_store)) -> Submission:
    """Demo button "Re-check views": reads the post's numbers again (cached in the demo) and pays if they now pass."""
    sub = visible_submission(store, submission_id, user)
    if sub.status != "AWAITING_METRICS":
        raise ApiError(409, "NOT_WAITING", f"Only submissions waiting for views can be re-checked (this one is {sub.status})")
    result = payouts.recheck(store, request.app.state.settings, submission_id)
    payouts.pay_waiting(store, request.app.state.settings, result.campaignId)  # e.g. a limit release freed money
    return store.get_submission(submission_id)


class ReviewDecision(BaseModel):
    approve: bool


@router.post("/submissions/{submission_id}/review", response_model=Submission, response_model_exclude_none=True)
def review_submission(submission_id: str, decision: ReviewDecision, request: Request, user: User = Depends(brand_user),
                      store: Store = Depends(get_store)) -> Submission:
    """The event's brand decides a NEEDS_REVIEW video (a check could not run): approve pays it, reject closes it."""
    sub = visible_submission(store, submission_id, user)
    if sub.status != "NEEDS_REVIEW":
        raise ApiError(409, "NOT_IN_REVIEW", f"Only submissions that need review can be decided (this one is {sub.status})")
    result = payouts.review(store, request.app.state.settings, submission_id, decision.approve)
    payouts.pay_waiting(store, request.app.state.settings, result.campaignId)
    return store.get_submission(submission_id)


@router.get("/submissions/{submission_id}/scorecard", response_model=AuditScorecard)
def get_scorecard(submission_id: str, user: User = Depends(current_user),
                  store: Store = Depends(get_store)) -> AuditScorecard:
    visible_submission(store, submission_id, user)
    card = store.get_scorecard(submission_id)
    if card is None:
        raise ApiError(404, "NOT_FOUND", "The audit has not finished yet")
    return card
