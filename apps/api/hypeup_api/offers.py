"""Blind offers (Pillar III): a brand offers its price to a chosen influencer; the money is set aside on send."""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from contracts.schemas import BlindOffer, User

from . import clock, db, payouts
from .auth import brand_user, current_user, get_store, influencer_user
from .errors import ApiError, forbidden, not_found
from .events import owned_campaign
from .store import Store, new_id

router = APIRouter()


class NewOffer(BaseModel):
    campaignId: str
    influencerId: str
    offeredPayoutEur: Decimal = Field(gt=0, max_digits=9, decimal_places=2)  # per video
    message: str = Field(min_length=1, max_length=1000)
    videoCount: int = Field(default=1, ge=1, le=100)  # videos the offer pays for


def budget_error(free_cents: int, needed_cents: int) -> ApiError:
    return ApiError(409, "BUDGET_EXHAUSTED",
                    f"€{db.eur(free_cents)} left, this needs €{db.eur(needed_cents)}: top up the budget or lower the price",
                    {"freeEur": float(db.eur(free_cents)), "neededEur": float(db.eur(needed_cents))})


@router.post("/offers", response_model=BlindOffer, status_code=201)
def send_offer(body: NewOffer, user: User = Depends(brand_user), store: Store = Depends(get_store)) -> BlindOffer:
    campaign = owned_campaign(store, body.campaignId, user)
    if campaign.status != "OPEN":
        raise ApiError(409, "EVENT_CLOSED", "The event is closed")
    if store.get_influencer(body.influencerId) is None:
        raise not_found("Influencer")
    price = db.cents(body.offeredPayoutEur)
    total = price * body.videoCount  # set aside now for all the offer's videos
    offer_id = new_id("off")
    with store.conn() as c, db.transaction(c):
        if c.execute("SELECT 1 FROM offers WHERE campaign_id = ? AND influencer_id = ? AND status = 'PENDING'",
                     (campaign.id, body.influencerId)).fetchone():
            raise ApiError(409, "OFFER_PENDING", "An offer to this influencer is already waiting for an answer")
        reserved = c.execute("UPDATE campaigns SET committed_cents = committed_cents + ? WHERE id = ? AND status = 'OPEN' "
                             "AND escrow_remaining_cents - committed_cents >= ?", (total, campaign.id, total)).rowcount
        if not reserved:
            free = c.execute("SELECT escrow_remaining_cents - committed_cents FROM campaigns WHERE id = ?",
                             (campaign.id,)).fetchone()[0]
            raise budget_error(free, total)
        c.execute("INSERT INTO offers (id, campaign_id, influencer_id, offered_cents, message, status, created_at, "
                  "video_count, videos_paid) VALUES (?, ?, ?, ?, ?, 'PENDING', ?, ?, 0)",
                  (offer_id, campaign.id, body.influencerId, price, body.message, clock.iso(clock.now()), body.videoCount))
    return store.get_offer(offer_id)


@router.get("/offers", response_model=list[BlindOffer])
def list_offers(campaignId: Optional[str] = None, user: User = Depends(current_user),
                store: Store = Depends(get_store)) -> list[BlindOffer]:
    store.close_expired()
    if user.role == "BRAND":
        if campaignId:
            owned_campaign(store, campaignId, user)
            return store.list_offers(campaign_ids=[campaignId])
        return store.list_offers(campaign_ids=[k.id for k in store.list_campaigns(brand_id=user.id)])
    return store.list_offers(influencer_ids=[i.id for i in store.influencers_of_user(user.id)],
                             campaign_ids=[campaignId] if campaignId else None)


def _answer(offer_id: str, user: User, store: Store, accept: bool) -> BlindOffer:
    store.close_expired()
    offer = store.get_offer(offer_id)
    if offer is None:
        raise not_found("Offer")
    if offer.influencerId not in {i.id for i in store.influencers_of_user(user.id)}:
        raise forbidden("This offer was sent to another influencer")
    with store.conn() as c, db.transaction(c):
        changed = c.execute("UPDATE offers SET status = ? WHERE id = ? AND status = 'PENDING'",
                            ("ACCEPTED" if accept else "DECLINED", offer_id)).rowcount
        if not changed:
            raise ApiError(409, "OFFER_ANSWERED", f"The offer is already {store.get_offer(offer_id).status.lower()}")
        if not accept:  # a pending offer has no paid videos: free everything it set aside
            total = db.cents(offer.offeredPayoutEur) * offer.videoCount
            c.execute("UPDATE campaigns SET committed_cents = committed_cents - ? WHERE id = ? AND committed_cents >= ?",
                      (total, offer.campaignId, total))
    return store.get_offer(offer_id)


@router.post("/offers/{offer_id}/accept", response_model=BlindOffer)
def accept_offer(offer_id: str, user: User = Depends(influencer_user), store: Store = Depends(get_store)) -> BlindOffer:
    return _answer(offer_id, user, store, accept=True)


@router.post("/offers/{offer_id}/decline", response_model=BlindOffer)
def decline_offer(offer_id: str, request: Request, user: User = Depends(influencer_user),
                  store: Store = Depends(get_store)) -> BlindOffer:
    offer = _answer(offer_id, user, store, accept=False)
    payouts.pay_waiting(store, request.app.state.settings, offer.campaignId)  # the freed money can pay waiting videos
    return offer


@router.post("/offers/{offer_id}/withdraw", response_model=BlindOffer)
def withdraw_offer(offer_id: str, request: Request, user: User = Depends(brand_user),
                   store: Store = Depends(get_store)) -> BlindOffer:
    """The brand takes back an offer nobody has answered yet: frees everything it set aside and pays videos that were
    waiting for budget. Accepted offers stay binding (the influencer may already be filming)."""
    store.close_expired()
    offer = store.get_offer(offer_id)
    if offer is None:
        raise not_found("Offer")
    owned_campaign(store, offer.campaignId, user)
    total = db.cents(offer.offeredPayoutEur) * offer.videoCount
    with store.conn() as c, db.transaction(c):
        changed = c.execute("UPDATE offers SET status = 'WITHDRAWN' WHERE id = ? AND status = 'PENDING'",
                            (offer_id,)).rowcount
        if not changed:
            raise ApiError(409, "OFFER_ANSWERED",
                           f"Only an offer still waiting for an answer can be withdrawn (this one is "
                           f"{store.get_offer(offer_id).status.lower()})")
        c.execute("UPDATE campaigns SET committed_cents = committed_cents - ? WHERE id = ? AND committed_cents >= ?",
                  (total, offer.campaignId, total))
    payouts.pay_waiting(store, request.app.state.settings, offer.campaignId)
    return store.get_offer(offer_id)
