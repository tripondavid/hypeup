"""Suggestions (Pillar III): tags for a new event, and influencers who fit an event."""
from __future__ import annotations

import re
from typing import List, Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, ValidationError

from contracts.schemas import TAGS, Campaign, Influencer, SuggestedInfluencer, Tag, User, VerifiedAccount

from . import worker
from .auth import brand_user, get_store
from .events import owned_campaign
from .store import Store

router = APIRouter()

# Offline keyword fallback: words that point to each predefined tag (English and Romanian).
KEYWORDS: dict[str, list[str]] = {
    "music": ["music", "muzic", "dj", "djs", "band", "trupa", "artist", "song", "melod"],
    "festival": ["festival", "fest", "open air"],
    "nightlife": ["night", "noapte", "club", "party", "petrecere", "rave"],
    "concerts": ["concert", "live show", "gig", "stage", "scena"],
    "lifestyle": ["lifestyle", "daily", "vibe"],
    "fashion": ["fashion", "moda", "outfit", "style", "stil"],
    "beauty": ["beauty", "makeup", "machiaj", "skincare"],
    "fitness": ["fitness", "gym", "workout", "sala", "antrenament"],
    "sports": ["sport", "football", "fotbal", "run", "alerg", "match", "meci"],
    "food": ["food", "mancare", "mâncare", "restaurant", "coffee", "cafea", "drink", "bautur", "băutur"],
    "travel": ["travel", "calator", "călător", "trip", "beach", "plaja", "plajă", "seaside", "litoral"],
    "tech": ["tech", "app", "apps", "gadget", "ai", "software", "hackathon"],
    "gaming": ["gaming", "game", "games", "esport", "joc", "jocuri"],
    "comedy": ["comedy", "funny", "umor", "stand-up", "meme"],
    "students": ["student", "campus", "universit", "facult"],
    "family": ["family", "familie", "kids", "copii"],
}
assert set(KEYWORDS) == set(TAGS), "every predefined tag needs keywords"


class TagRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=4000)
    targetAudience: Optional[str] = Field(default=None, max_length=500)


class TagSuggestions(BaseModel):
    tags: List[Tag]


def _pattern(word: str) -> str:
    # Short words must match whole ("app" is not "happy"); longer ones match at a word start ("festival" in "festivals").
    word = re.escape(word)
    return rf"(?<!\w){word}(?!\w)" if len(word) <= 4 else rf"(?<!\w){word}"


def keyword_tags(text: str, limit: int = 5) -> list[str]:
    low = text.lower()
    hits = {tag: sum(len(re.findall(_pattern(word), low)) for word in words) for tag, words in KEYWORDS.items()}
    return [tag for tag, n in sorted(hits.items(), key=lambda kv: -kv[1]) if n > 0][:limit]


@router.post("/suggestions/tags", response_model=TagSuggestions)
def suggest_tags(body: TagRequest, request: Request, _: User = Depends(brand_user)) -> TagSuggestions:
    settings = request.app.state.settings
    try:
        answer = worker.post(settings, "/suggest-tags", body.model_dump(exclude_none=True), timeout=20)
        tags = TagSuggestions.model_validate(answer).tags
        return TagSuggestions(tags=list(dict.fromkeys(tags))[:5])
    except (worker.WorkerUnavailable, ValidationError):
        return TagSuggestions(tags=keyword_tags(" ".join(filter(None, [body.title, body.description,
                                                                          body.targetAudience]))))


def rank(campaign: Campaign, influencers: list[Influencer], limit: int) -> list[SuggestedInfluencer]:
    """Shared tags first, then a city named in the event's text, then engagement. Needs at least one shared tag."""
    text = f"{campaign.title} {campaign.description} {campaign.targetAudience or ''}".lower()
    results = []
    for inf in influencers:
        shared = [t for t in inf.tags if t in campaign.tags]
        if not shared:
            continue
        overlap = len(shared) / len(campaign.tags)
        city = bool(re.search(rf"\b{re.escape(inf.zone.lower())}\b", text))
        engagement = min(inf.engagementRatio / 0.10, 1.0)  # 10% engagement or more counts as full marks
        score = round(0.6 * overlap + 0.15 * city + 0.25 * engagement, 3)
        reasons = [f"{len(shared)} of {len(campaign.tags)} tags ({', '.join(shared)})"]
        reasons += [inf.zone] if city else []
        reasons.append(f"{inf.engagementRatio * 100:.1f}% engagement")
        results.append(SuggestedInfluencer(influencer=inf, score=score, reasons=reasons))
    results.sort(key=lambda s: (-s.score, -s.influencer.followers))
    return results[:limit]


@router.get("/campaigns/{campaign_id}/suggested-influencers", response_model=list[SuggestedInfluencer])
def suggested_influencers(campaign_id: str, limit: int = Query(default=10, ge=1, le=50), user: User = Depends(brand_user),
                          store: Store = Depends(get_store)) -> list[SuggestedInfluencer]:
    campaign = owned_campaign(store, campaign_id, user)
    everyone = store.list_influencers()
    rows = rank(campaign, everyone, limit)
    accounts = verified_accounts(store, [i.id for i in everyone])
    # New creators have no tags yet, so ranking can't match them. Verified ones still show, after the matches.
    listed = {row.influencer.id for row in rows}
    newcomers = [SuggestedInfluencer(influencer=i, score=0, reasons=["New creator: no tags yet"])
                 for i in everyone if i.id in accounts and i.id not in listed and not i.tags]
    newcomers.sort(key=lambda row: -max((a.audience or 0) for a in accounts[row.influencer.id]))
    rows = (rows + newcomers)[:max(limit, len(rows))]
    return [row.model_copy(update={"verified": accounts.get(row.influencer.id, [])}) for row in rows]


def verified_accounts(store: Store, influencer_ids: list[str]) -> dict[str, list[VerifiedAccount]]:
    """Connected TikTok and YouTube accounts (fork OAuth tables): public handle and audience only, never tokens.
    Connecting is the creator's choice, and both Connect panels tell them brands will see these numbers."""
    if not influencer_ids:
        return {}
    marks = ",".join("?" * len(influencer_ids))
    found: dict[str, list[VerifiedAccount]] = {}
    with store.conn() as c:
        for r in c.execute(f"SELECT influencer_id, username, followers FROM social_accounts WHERE platform = 'TIKTOK' "
                           f"AND influencer_id IN ({marks})", influencer_ids):
            if r["username"]:
                found.setdefault(r["influencer_id"], []).append(
                    VerifiedAccount(platform="TIKTOK", handle=f"@{r['username']}", audience=r["followers"]))
        for r in c.execute(f"SELECT influencer_id, handle, title, subscribers FROM youtube_accounts "
                           f"WHERE influencer_id IN ({marks})", influencer_ids):
            handle = r["handle"] or r["title"]
            if handle:
                found.setdefault(r["influencer_id"], []).append(VerifiedAccount(
                    platform="YOUTUBE", handle=handle, audience=r["subscribers"]))
    return found
