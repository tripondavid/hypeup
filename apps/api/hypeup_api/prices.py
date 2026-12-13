"""What brands in a niche usually pay, so the web app can tell a brand when its price is unusually low or high.

Only ranges over several brands leave the api, never one brand's numbers, and a brand's own events don't count towards
what it is compared with.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import timedelta
from statistics import quantiles
from typing import Iterable, Optional

from fastapi import APIRouter, Depends, Query

from contracts.schemas import CreatorPrices, MarketPrice, PriceGuide, PriceRange, Tag, User

from . import clock
from .auth import brand_user, get_store
from .store import Store

router = APIRouter()

# The minimums Cheerful uses before publishing a price: enough samples, enough brands, and no brand behind most of them.
MIN_SAMPLES, MIN_BRANDS, MAX_BRAND_SHARE = 15, 5, 0.5
HISTORY = timedelta(days=365)

# Follower bands with the typical (median) brand offer and creator ask for one video, in US dollars. Cheerful, measured
# 16 September 2026, mostly US deals, CC BY 4.0: https://www.cheerful.ai/research/influencer-rates
MARKET = [(1_000, 9_999, 150, 450), (10_000, 49_999, 200, 500), (50_000, 249_999, 650, 1500), (250_000, None, 3000, 4250)]


def usual_range(rows: Iterable[tuple[str, float]]) -> Optional[PriceRange]:
    """The middle half of (brand id, price in cents), to the nearest €5. None when there is too little to compare with."""
    rows = list(rows)
    brands = Counter(brand for brand, _ in rows)
    if len(rows) < MIN_SAMPLES or len(brands) < MIN_BRANDS or max(brands.values()) > MAX_BRAND_SHARE * len(rows):
        return None
    low, _, high = quantiles([price for _, price in rows], n=4, method="inclusive")
    return PriceRange(lowEur=5 * round(low / 500), highEur=5 * round(high / 500), samples=len(rows), brands=len(brands))


@router.get("/suggestions/prices", response_model=PriceGuide, response_model_exclude_none=True)
def price_guide(tag: list[Tag] = Query(min_length=1), user: User = Depends(brand_user), store: Store = Depends(get_store)) -> PriceGuide:
    """For the first of the event's tags with enough events from other brands: what an event pays per video, and what
    creators of each size accepted."""
    since = clock.iso(clock.now() - HISTORY)
    with store.conn() as c:
        events = c.execute(  # an event with several rules counts once, at its average price per video
            "SELECT k.brand_id, k.tags, (k.max_videos * k.payout_per_video_cents + COALESCE(SUM(r.max_videos * r.payout_per_video_cents), 0))"
            " * 1.0 / (k.max_videos + COALESCE(SUM(r.max_videos), 0)) AS price FROM campaigns k"
            " LEFT JOIN campaign_rules r ON r.campaign_id = k.id WHERE k.brand_id != ? AND k.created_at >= ? GROUP BY k.id",
            (user.id, since)).fetchall()
        offers = c.execute(
            "SELECT k.brand_id, k.tags, o.offered_cents AS price, i.followers FROM offers o JOIN campaigns k ON k.id = o.campaign_id"
            " JOIN influencers i ON i.id = o.influencer_id WHERE o.status = 'ACCEPTED' AND k.brand_id != ? AND o.created_at >= ?",
            (user.id, since)).fetchall()

    def within(rows, niche):
        return [row for row in rows if niche in json.loads(row["tags"])]

    found = None
    for niche in dict.fromkeys(tag):
        found = usual_range((row["brand_id"], row["price"]) for row in within(events, niche))
        if found:
            break
    accepted = within(offers, niche) if found else []
    return PriceGuide(niche=niche if found else None, events=found, creators=[
        CreatorPrices(minFollowers=low, maxFollowers=high, market=MarketPrice(offerUsd=offer, askUsd=ask), accepted=usual_range(
            (row["brand_id"], row["price"]) for row in accepted if low <= row["followers"] and (high is None or row["followers"] <= high)))
        for low, high, offer, ask in MARKET])
