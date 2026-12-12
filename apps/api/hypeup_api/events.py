"""Events (`Campaign`): create with held budget, edit terms, close with refund, ledger and submissions views."""
from __future__ import annotations

import json
import shutil
from datetime import datetime
from decimal import Decimal
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from pydantic import AnyHttpUrl, AwareDatetime, BaseModel, Field, ValidationError

from contracts.schemas import Campaign, CampaignRules, LedgerEntry, Submission, Tag, User

from . import clock, db, limits, media, payouts, uploads
from .auth import brand_user, current_user, get_store
from .errors import ApiError, forbidden, not_found
from .store import Store, new_id

router = APIRouter()


class NewEvent(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=4000)
    websiteUrl: AnyHttpUrl
    targetAudience: Optional[str] = Field(default=None, max_length=500)
    tags: List[Tag] = Field(min_length=1)
    maxVideos: int = Field(ge=1, le=1000)
    maxVideosPerInfluencer: int = Field(default=1, ge=1)
    payoutPerVideoEur: Decimal = Field(gt=0, max_digits=9, decimal_places=2)
    endsAt: AwareDatetime
    rules: CampaignRules


class EventChange(BaseModel):
    maxVideos: Optional[int] = Field(default=None, ge=1, le=1000)
    payoutPerVideoEur: Optional[Decimal] = Field(default=None, gt=0, max_digits=9, decimal_places=2)
    endsAt: Optional[AwareDatetime] = None


def owned_campaign(store: Store, campaign_id: str, user: User) -> Campaign:
    store.close_expired()
    campaign = store.get_campaign(campaign_id)
    if campaign is None:
        raise not_found("Event")
    if campaign.brandId != user.id:
        raise forbidden("This event belongs to another brand")
    return campaign


@router.post("/campaigns", response_model=Campaign, response_model_exclude_none=True, status_code=201)
def create_event(request: Request, logo: UploadFile = File(...), data: str = Form(...),
                 user: User = Depends(brand_user), store: Store = Depends(get_store)) -> Campaign:
    try:
        event = NewEvent.model_validate(json.loads(data))
    except (json.JSONDecodeError, ValidationError) as error:
        details = error.errors(include_url=False, include_context=False) if isinstance(error, ValidationError) else None
        raise ApiError(422, "VALIDATION_ERROR", "Field 'data' is not a valid event", details)
    now = clock.now()
    if event.endsAt <= now:
        raise ApiError(400, "BAD_REQUEST", "endsAt must be in the future")
    if event.maxVideosPerInfluencer > event.maxVideos:
        raise ApiError(400, "BAD_REQUEST", "maxVideosPerInfluencer cannot exceed maxVideos")
    limits.check_events(store, request.app.state.settings, user)
    campaign_id = new_id("cmp")
    _, logo_url = uploads.save_image(logo, request.app.state.settings, "logos", campaign_id)
    budget = event.payoutPerVideoEur * event.maxVideos
    campaign = Campaign(id=campaign_id, brandId=user.id, orgName=user.displayName, logoUrl=logo_url, title=event.title,
                        description=event.description, websiteUrl=str(event.websiteUrl),
                        targetAudience=event.targetAudience, tags=event.tags, status="OPEN", budgetEur=budget,
                        escrowRemainingEur=budget, committedEur=0, maxVideos=event.maxVideos,
                        maxVideosPerInfluencer=event.maxVideosPerInfluencer,
                        payoutPerVideoEur=event.payoutPerVideoEur, rules=event.rules, createdAt=now,
                        endsAt=event.endsAt)
    store.insert_campaign(campaign)
    return store.get_campaign(campaign_id)


@router.patch("/campaigns/{campaign_id}", response_model=Campaign, response_model_exclude_none=True)
def change_event(campaign_id: str, change: EventChange, request: Request, user: User = Depends(brand_user),
                 store: Store = Depends(get_store)) -> Campaign:
    campaign = owned_campaign(store, campaign_id, user)
    if campaign.status != "OPEN":
        raise ApiError(409, "EVENT_CLOSED", "The event is closed")
    max_videos = change.maxVideos or campaign.maxVideos
    price = change.payoutPerVideoEur or campaign.payoutPerVideoEur
    ends_at: datetime = change.endsAt or campaign.endsAt
    if ends_at <= clock.now():
        raise ApiError(400, "BAD_REQUEST", "endsAt must be in the future")
    paid = sum(1 for e in store.campaign_ledger(campaign_id) if e.type == "RELEASE")
    if max_videos < paid:
        raise ApiError(400, "BAD_REQUEST", f"{paid} videos are already paid; maxVideos cannot be lower")
    if campaign.maxVideosPerInfluencer > max_videos:
        raise ApiError(400, "BAD_REQUEST", "maxVideos cannot be lower than maxVideosPerInfluencer")
    needed = (max_videos - paid) * price
    free = campaign.escrowRemainingEur - campaign.committedEur  # money promised to offers is not available
    if needed > free:
        raise ApiError(409, "BUDGET_EXHAUSTED", "Not enough free money for this change: top up first",
                       {"freeEur": float(free), "neededEur": float(needed)})
    store.update_campaign_terms(campaign_id, max_videos, db.cents(price), clock.iso(ends_at))
    with store.conn() as c:  # an earlier end also ends the views wait, so the final check runs before closing
        c.execute("UPDATE submissions SET metrics_deadline = ? WHERE campaign_id = ? AND status = 'AWAITING_METRICS' "
                  "AND metrics_deadline > ?", (clock.iso(ends_at), campaign_id, clock.iso(ends_at)))
    payouts.pay_waiting(store, request.app.state.settings, campaign_id)  # more slots may pay waiting videos
    return store.get_campaign(campaign_id)


class TopUp(BaseModel):
    amountEur: Decimal = Field(gt=0, max_digits=9, decimal_places=2)
    # Omitted: as many extra videos as the amount pays for at the event's price, so the money can actually be used.
    addVideos: Optional[int] = Field(default=None, ge=0, le=1000)


@router.post("/campaigns/{campaign_id}/top-up", response_model=Campaign, response_model_exclude_none=True)
def top_up(campaign_id: str, body: TopUp, request: Request, user: User = Depends(brand_user),
           store: Store = Depends(get_store)) -> Campaign:
    """Adds money (another LOCK) and optionally more videos, then pays videos that passed while the budget was empty."""
    campaign = owned_campaign(store, campaign_id, user)
    if campaign.status != "OPEN":
        raise ApiError(409, "EVENT_CLOSED", "The event is closed")
    amount = db.cents(body.amountEur)
    add_videos = body.addVideos if body.addVideos is not None else amount // db.cents(campaign.payoutPerVideoEur)
    with store.conn() as c, db.transaction(c):
        added = c.execute("UPDATE campaigns SET budget_cents = budget_cents + ?, escrow_remaining_cents = "
                          "escrow_remaining_cents + ?, max_videos = max_videos + ? WHERE id = ? AND status = 'OPEN'",
                          (amount, amount, add_videos, campaign_id)).rowcount
        if not added:  # closed between the check above and this update
            raise ApiError(409, "EVENT_CLOSED", "The event is closed")
        store._ledger(c, campaign_id, "LOCK", amount, clock.iso(clock.now()))
    payouts.pay_waiting(store, request.app.state.settings, campaign_id)
    return store.get_campaign(campaign_id)


@router.post("/campaigns/{campaign_id}/close", response_model=Campaign, response_model_exclude_none=True)
def close_event(campaign_id: str, user: User = Depends(brand_user), store: Store = Depends(get_store)) -> Campaign:
    owned_campaign(store, campaign_id, user)
    if store.close_campaign(campaign_id) == "BUSY":
        raise ApiError(409, "AUDIT_IN_PROGRESS", "A video is still being checked; close the event again in a moment")
    return store.get_campaign(campaign_id)


@router.get("/campaigns/{campaign_id}/ledger", response_model=list[LedgerEntry], response_model_exclude_none=True)
def event_ledger(campaign_id: str, user: User = Depends(brand_user), store: Store = Depends(get_store)) -> list[LedgerEntry]:
    owned_campaign(store, campaign_id, user)
    return store.campaign_ledger(campaign_id)


@router.get("/campaigns/{campaign_id}/submissions", response_model=list[Submission], response_model_exclude_none=True)
def event_submissions(campaign_id: str, user: User = Depends(brand_user),
                      store: Store = Depends(get_store)) -> list[Submission]:
    owned_campaign(store, campaign_id, user)
    return store.campaign_submissions(campaign_id)


@router.get("/influencers/me/ledger", response_model=list[LedgerEntry], response_model_exclude_none=True)
def my_ledger(user: User = Depends(current_user), store: Store = Depends(get_store)) -> list[LedgerEntry]:
    if user.role != "INFLUENCER":
        raise forbidden("Only influencer accounts have a wallet")
    return store.influencer_releases([i.id for i in store.influencers_of_user(user.id)])


@router.get("/influencers/me/submissions", response_model=list[Submission], response_model_exclude_none=True)
def my_submissions(user: User = Depends(current_user), store: Store = Depends(get_store)) -> list[Submission]:
    """Every video this influencer sent, to any event, newest first ("My videos", on any device)."""
    if user.role != "INFLUENCER":
        raise forbidden("Only influencer accounts send videos")
    return store.influencer_submissions([i.id for i in store.influencers_of_user(user.id)])


def _remove_event_files(uploads_dir, items: list[str]) -> None:
    """Best effort, after the database delete: the event's own files only. Shared demo media (/media/demo/...) stays."""
    clips_dir = uploads_dir / "clips"
    for item in items:
        if item.startswith("clip:"):  # the worker's clean cut and edited versions of this clip
            targets = list(clips_dir.glob(f"{item[5:]}*.mp4"))
        elif item.startswith("footage:"):  # the worker's scratch folder for this recording
            targets = [clips_dir / "_work" / item[8:]]
        else:
            path = media.url_to_path(uploads_dir, item)
            targets = [path] if path and path.parent.name in ("logos", "footage", "clips") else []
        for target in targets:
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            else:
                target.unlink(missing_ok=True)


@router.delete("/campaigns/{campaign_id}")
def delete_event(campaign_id: str, request: Request, user: User = Depends(brand_user),
                 store: Store = Depends(get_store)) -> dict:
    """Deletes an event nobody has committed to yet: no videos sent, no offer accepted. Otherwise close it instead,
    so payment and wallet records stay intact."""
    owned_campaign(store, campaign_id, user)
    outcome, files = store.delete_campaign(campaign_id)
    if outcome == "HAS_ACTIVITY":
        raise ApiError(409, "EVENT_HAS_ACTIVITY",
                       "This event already has videos or an accepted offer, so its payment records must stay. "
                       "Close the event instead.")
    _remove_event_files(request.app.state.settings.uploads_dir, files)
    return {"id": campaign_id, "deleted": True}
