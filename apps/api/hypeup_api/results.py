"""Results and analytics: what events achieved and what they cost or earned. Read-only, from stored data only.

GET /campaigns/{id}/results                         one event, for its brand (EventResults)
GET /brands/me/analytics?days=&campaignId=          all the brand's events: totals, one row per event, daily timeline
GET /influencers/me/analytics?days=&campaignId=     the influencer's earnings, pass rate, what to fix, daily timeline

Filters: days (7, 30 or 90; absent = all time) keeps videos sent and payouts made in that period; campaignId keeps one
event. Budget, held and returned are always current amounts. No metrics fetch (that would advance the cached
snapshots) and no network call. Views and EMV come from the scorecards of paid videos, so they are only as real as the
metrics source (sample numbers in the demo).
"""
from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Query

from contracts.schemas import (AuditScorecard, BrandAnalytics, Campaign, EventResults, InfluencerAnalytics,
                               InfluencerEventAnalytics, RejectionReason, TimelinePoint, User)

from . import clock, db
from .auth import brand_user, current_user, get_store
from .errors import ApiError, forbidden, not_found
from .events import owned_campaign
from .store import Store

router = APIRouter()
WAITING_FOR_BUDGET = "AWAITING_BUDGET"
MAX_DAYS = 120  # all-time timelines show at most the last 120 days
PERIODS = (7, 30, 90)


def _marks(values: list) -> str:
    return ",".join("?" * len(values))


def _since(days: int | None) -> str | None:
    """ISO start of the period: midnight UTC, days-1 days ago, so "7" means today and the 6 days before."""
    if not days:
        return None
    if days not in PERIODS:
        raise ApiError(422, "VALIDATION_ERROR", "days must be 7, 30 or 90 (or left out for all time)")
    return (clock.now().date() - timedelta(days=days - 1)).isoformat()


def _rows(store: Store, campaign_ids: list[str], influencer_ids: list[str] | None = None, since: str | None = None):
    """Videos, ledger rows, scorecards, recordings and clips of these events (optionally one influencer's, one period)."""
    where, args = f"campaign_id IN ({_marks(campaign_ids)})", list(campaign_ids)
    if influencer_ids is not None:
        where += f" AND influencer_id IN ({_marks(influencer_ids)})"
        args += influencer_ids
    if since:
        where += " AND submitted_at >= ?"
        args.append(since)
    with store.conn() as c:
        videos = c.execute(f"SELECT id, campaign_id, influencer_id, status, payout_status, price_cents, submitted_at "
                           f"FROM submissions WHERE {where}", args).fetchall()
        ids = [v["id"] for v in videos]
        ledger = [r for r in c.execute(
            f"SELECT type, amount_cents, submission_id, campaign_id, influencer_id, created_at FROM ledger_entries "
            f"WHERE campaign_id IN ({_marks(campaign_ids)})", campaign_ids)
            # LOCK and REFUND are balances (always current); payouts count only inside the period
            if not since or r["type"] in ("LOCK", "REFUND") or r["created_at"] >= since]
        cards = [AuditScorecard.model_validate_json(r["doc"]) for r in c.execute(
            f"SELECT doc FROM scorecards WHERE submission_id IN ({_marks(ids)})", ids)] if ids else []
        recordings = c.execute(f"SELECT COUNT(*) FROM footage WHERE campaign_id IN ({_marks(campaign_ids)})"
                               + (" AND uploaded_at >= ?" if since else ""), campaign_ids + ([since] if since else [])).fetchone()[0]
        clips = c.execute(f"SELECT COUNT(*) FROM clips WHERE campaign_id IN ({_marks(campaign_ids)})"
                          + (f" AND footage_id IN (SELECT id FROM footage WHERE uploaded_at >= ?)" if since else ""),
                          campaign_ids + ([since] if since else [])).fetchone()[0]
    return videos, ledger, cards, recordings, clips


def _reasons(rejected, cards: list[AuditScorecard]) -> list[RejectionReason]:
    by_id = {card.submissionId: card for card in cards}
    counts = Counter()
    for video in rejected:
        card = by_id.get(video["id"])
        if card:  # one count per video and rule
            counts.update({check.label for check in card.ruleChecks if check.result == "FAILED"})
    return [RejectionReason(label=label, count=n) for label, n in counts.most_common(3)]


def _views_and_emv(cards: list[AuditScorecard], paid_ids: set[str]) -> tuple[int | None, Decimal]:
    paid_cards = [card for card in cards if card.submissionId in paid_ids]
    known = [card.metrics.views for card in paid_cards if card.metrics.views is not None]
    return (sum(known) if known else None), sum((card.emvEur for card in paid_cards), Decimal("0"))


def _timeline(videos, money_rows, paid_ids: set[str], days: int | None) -> list[TimelinePoint]:
    """One point per day: videos by the day they were sent (with their outcome now), money by the day it moved."""
    today = clock.now().date()
    if days:
        start = today - timedelta(days=days - 1)
    else:
        dates = [v["submitted_at"][:10] for v in videos] + [r["created_at"][:10] for r in money_rows]
        start = max(date.fromisoformat(min(dates)), today - timedelta(days=MAX_DAYS - 1)) if dates else today - timedelta(days=6)
    points = {(start + timedelta(days=n)).isoformat(): Counter() for n in range((today - start).days + 1)}
    for v in videos:
        day = points.get(v["submitted_at"][:10])
        if day is None:
            continue
        day["videos"] += 1
        outcome = "paid" if v["id"] in paid_ids else "rejected" if v["status"] == "REJECTED" else "waiting"
        day[outcome] += 1
    for r in money_rows:
        day = points.get(r["created_at"][:10])
        if day is not None:
            day["cents"] += r["amount_cents"]
    return [TimelinePoint(date=d, videos=c["videos"], paid=c["paid"], rejected=c["rejected"], waiting=c["waiting"],
                          amountEur=db.eur(c["cents"])) for d, c in points.items()]


def summarize(store: Store, campaigns: list[Campaign], totals: bool = False, since: str | None = None) -> EventResults:
    """EventResults over events. One event (and not totals): it carries that event's id and title."""
    if not campaigns:
        return EventResults(videosReceived=0, videosPaid=0, videosRejected=0, videosWaiting=0, creators=0,
                            budgetEur=0, spentEur=0, heldEur=0, returnedEur=0, blockedEur=0, topRejectionReasons=[],
                            emvEur=0, recordings=0, clips=0)
    videos, ledger, cards, recordings, clips = _rows(store, [k.id for k in campaigns], since=since)
    money = Counter()
    for row in ledger:
        money[row["type"]] += row["amount_cents"]
    paid_ids = {row["submission_id"] for row in ledger if row["type"] == "RELEASE"}
    if since:  # a payout in the period for a video sent before it still counts as money spent, not as a video
        paid_ids &= {v["id"] for v in videos}
    rejected = [v for v in videos if v["status"] == "REJECTED"]
    paid = len(paid_ids)
    spent_cents = money["RELEASE"] + money["FEE"]
    views, emv = _views_and_emv(cards, paid_ids)
    single = campaigns[0] if len(campaigns) == 1 and not totals else None
    return EventResults(
        campaignId=single.id if single else None,
        title=single.title if single else None,
        videosReceived=len(videos),
        videosPaid=paid,
        videosRejected=len(rejected),
        videosWaiting=max(0, len(videos) - paid - len(rejected)),
        creators=len({v["influencer_id"] for v in videos}),
        budgetEur=db.eur(money["LOCK"]),
        spentEur=db.eur(spent_cents),
        heldEur=sum((k.escrowRemainingEur for k in campaigns), Decimal("0")),
        returnedEur=db.eur(money["REFUND"]),
        costPerPaidVideoEur=db.eur(round(spent_cents / paid)) if paid else None,
        blockedEur=db.eur(sum(v["price_cents"] or 0 for v in rejected)),
        topRejectionReasons=_reasons(rejected, cards),
        avgCheckSec=round(sum(card.latencyMs for card in cards) / len(cards) / 1000, 1) if cards else None,
        views=views,
        emvEur=emv,
        # Only with known views: a raw upload has no views, and "0x return" would misreport it.
        emvPerEuroSpent=round(float(emv / db.eur(spent_cents)), 2) if spent_cents and views else None,
        costPer1000ViewsEur=db.eur(round(spent_cents * 1000 / views)) if views else None,
        recordings=recordings,
        clips=clips,
    )


@router.get("/campaigns/{campaign_id}/results", response_model=EventResults, response_model_exclude_none=True)
def event_results(campaign_id: str, user: User = Depends(brand_user), store: Store = Depends(get_store)) -> EventResults:
    return summarize(store, [owned_campaign(store, campaign_id, user)])


@router.get("/brands/me/analytics", response_model=BrandAnalytics, response_model_exclude_none=True)
def brand_analytics(days: Optional[int] = None, campaignId: Optional[str] = Query(default=None, max_length=64),
                    user: User = Depends(brand_user), store: Store = Depends(get_store)) -> BrandAnalytics:
    campaigns = sorted(store.list_campaigns(brand_id=user.id), key=lambda k: k.createdAt, reverse=True)
    if campaignId:
        campaigns = [owned_campaign(store, campaignId, user)]
    since = _since(days)
    timeline_rows = _rows(store, [k.id for k in campaigns], since=since) if campaigns else ([], [], [], 0, 0)
    videos, ledger = timeline_rows[0], timeline_rows[1]
    paid_ids = {r["submission_id"] for r in ledger if r["type"] == "RELEASE"}
    return BrandAnalytics(
        totals=summarize(store, campaigns, totals=True, since=since),
        events=[summarize(store, [k], since=since) for k in campaigns],
        timeline=_timeline(videos, [r for r in ledger if r["type"] in ("RELEASE", "FEE")], paid_ids, days),
    )


@router.get("/influencers/me/analytics", response_model=InfluencerAnalytics, response_model_exclude_none=True)
def influencer_analytics(days: Optional[int] = None, campaignId: Optional[str] = Query(default=None, max_length=64),
                         user: User = Depends(current_user), store: Store = Depends(get_store)) -> InfluencerAnalytics:
    if user.role != "INFLUENCER":
        raise forbidden("Only influencer accounts have creator analytics")
    mine = [i.id for i in store.influencers_of_user(user.id)]
    with store.conn() as c:
        campaign_ids = [r[0] for r in c.execute(
            f"SELECT DISTINCT campaign_id FROM submissions WHERE influencer_id IN ({_marks(mine)})", mine)] if mine else []
    if campaignId:
        if campaignId not in campaign_ids and store.get_campaign(campaignId) is None:
            raise not_found("Event")
        campaign_ids = [cid for cid in campaign_ids if cid == campaignId]
    titles = {cid: (store.get_campaign(cid).title if store.get_campaign(cid) else cid) for cid in campaign_ids}
    since = _since(days)
    videos, ledger, cards, _, _ = _rows(store, campaign_ids, mine, since) if campaign_ids else ([], [], [], 0, 0)
    my_ids = {v["id"] for v in videos}
    releases = [row for row in ledger if row["type"] == "RELEASE" and row["influencer_id"] in mine]
    paid_ids = {row["submission_id"] for row in releases} & my_ids
    earned_by_event = Counter()
    for row in releases:
        earned_by_event[row["campaign_id"]] += row["amount_cents"]
    earned = sum(earned_by_event.values())
    rejected = [v for v in videos if v["status"] == "REJECTED"]
    passed = [v for v in videos if v["status"] == "VERIFIED"]
    decided = len(passed) + len(rejected)
    views, emv = _views_and_emv(cards, paid_ids)

    latest = {}
    for v in videos:
        latest[v["campaign_id"]] = max(latest.get(v["campaign_id"], ""), v["submitted_at"])
    events = [InfluencerEventAnalytics(
        campaignId=cid, title=titles[cid],
        videosSent=sum(1 for v in videos if v["campaign_id"] == cid),
        videosPaid=sum(1 for v in videos if v["campaign_id"] == cid and v["id"] in paid_ids),
        videosRejected=sum(1 for v in rejected if v["campaign_id"] == cid),
        earnedEur=db.eur(earned_by_event[cid]),
    ) for cid in sorted(latest, key=latest.get, reverse=True)]

    return InfluencerAnalytics(
        earnedEur=db.eur(earned),
        videosSent=len(videos),
        videosPaid=len(paid_ids),
        videosRejected=len(rejected),
        videosWaiting=max(0, len(videos) - len(paid_ids) - len(rejected)),
        videosAwaitingBudget=sum(1 for v in passed if v["payout_status"] == WAITING_FOR_BUDGET),
        passRatePct=round(100 * len(passed) / decided, 1) if decided else None,
        avgEarnedPerPaidVideoEur=db.eur(round(earned / len(paid_ids))) if paid_ids else None,
        topRejectionReasons=_reasons(rejected, cards),
        views=views,
        emvEur=emv,
        events=events,
        timeline=_timeline(videos, releases, paid_ids, days),
    )
