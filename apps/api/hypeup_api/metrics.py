"""Post metrics for rule 1.1 (views and engagement) and the views re-check.

METRICS_SOURCE=cache (default, the only source built): numbers come from contracts/fixtures/post-metrics.json. Each
read of a post returns its next snapshot, so a re-check shows the views growing during the demo. No network call.
Scraping real posts (Apify) is not wired in: it needs a paid key and the team's approval first.
"""
from __future__ import annotations

import json
import logging

from contracts.schemas import CampaignRules, PostMetrics, RuleCheckResult

from . import clock
from .config import FIXTURES_DIR, Settings
from .store import Store

log = logging.getLogger("hypeup.metrics")
LABEL = "Minimum Views & Anti-Fraud Ratio"


def _cache() -> dict[str, list[dict]]:
    path = FIXTURES_DIR / "post-metrics.json"
    return {e["postUrl"].rstrip("/"): e["snapshots"] for e in json.loads(path.read_text(encoding="utf-8"))}


def _from_tiktok(store: Store, settings: Settings, post_url: str, influencer_id: str | None) -> PostMetrics | None:
    """Real numbers through the influencer's connected TikTok account (fork experiment); None if not available."""
    from . import oauth, tiktok  # oauth imports store; keep this module importable on its own

    match = tiktok.VIDEO_ID.search(post_url)
    token = oauth.access_token(store, settings, influencer_id) if (match and influencer_id) else None
    if token is None:
        return None
    try:
        video = tiktok.find_video(token, match.group(1))
    except Exception as error:
        log.warning("TikTok video lookup failed: %s", error)
        return None
    if not video or video.get("view_count") is None:
        return None
    views, likes, comments = int(video["view_count"]), video.get("like_count"), video.get("comment_count")
    ratio = round(((likes or 0) + (comments or 0)) / views, 4) if views else None
    return PostMetrics(views=views, likes=likes, comments=comments, durationSec=0, engagementRatio=ratio,
                       fraudSuspected=False, measuredAt=clock.now())


def fetch(store: Store, settings: Settings, post_url: str | None, influencer_id: str | None = None) -> PostMetrics | None:
    """Current numbers for a public post, or None if they can't be read. METRICS_SOURCE=tiktok tries the influencer's
    connected TikTok account first and falls back to the demo cache."""
    if not post_url:
        return None
    if settings.metrics_source == "tiktok":
        real = _from_tiktok(store, settings, post_url, influencer_id)
        if real is not None:
            return real
    snapshots = _cache().get(post_url.rstrip("/"))
    if not snapshots:
        return None
    with store.conn() as c:
        c.execute("INSERT INTO metric_reads VALUES (?, 1) ON CONFLICT(post_url) DO UPDATE SET reads = reads + 1",
                  (post_url.rstrip("/"),))
        reads = c.execute("SELECT reads FROM metric_reads WHERE post_url = ?", (post_url.rstrip("/"),)).fetchone()[0]
    snap = snapshots[min(reads, len(snapshots)) - 1]
    views = snap.get("views")
    likes = None if snap.get("likes") == -1 else snap.get("likes")
    comments = snap.get("comments")
    ratio = round(((likes or 0) + (comments or 0)) / views, 4) if views else None
    return PostMetrics(views=views, likes=likes, comments=comments, durationSec=snap.get("durationSec", 0),
                       engagementRatio=ratio, fraudSuspected=False, measuredAt=clock.now())


def metrics_rule(rules: CampaignRules, metrics: PostMetrics | None, post_url: str | None,
                 final: bool = False) -> tuple[RuleCheckResult, PostMetrics | None]:
    """Rule 1.1. WAITING while views are below minViews, FAILED when `final` (deadline reached). Returns the rule and
    the metrics with fraudSuspected set."""
    def rule(result: str, evidence: str) -> RuleCheckResult:
        return RuleCheckResult(ruleKey="metrics_views", label=LABEL, result=result, evidence=evidence)

    if rules.minViews is None and rules.minEngagementRatio is None:
        return rule("SKIPPED", "Not required by the brand"), metrics
    if not post_url:
        return rule("SKIPPED", "No public post yet"), metrics
    if metrics is None or metrics.views is None:
        return rule("ERROR", "Could not read this post's numbers"), metrics

    likes = "likes hidden" if metrics.likes is None else f"{metrics.likes:,} likes"
    ratio = f"{metrics.engagementRatio * 100:.2f}% engagement" if metrics.engagementRatio is not None else "no ratio"
    seen = f"{metrics.views:,} views, {likes}, {metrics.comments or 0:,} comments, {ratio}"
    if rules.minEngagementRatio is not None and metrics.engagementRatio is not None \
            and metrics.engagementRatio < rules.minEngagementRatio:
        flagged = metrics.model_copy(update={"fraudSuspected": True})
        return rule("FAILED", f"{seen}: below the {rules.minEngagementRatio * 100:.1f}% floor, views may be bought"), flagged
    if rules.minViews is not None and metrics.views < rules.minViews:
        if final:
            return rule("FAILED", f"{seen}: still below {rules.minViews:,} at the deadline"), metrics
        return rule("WAITING", f"{seen}: below {rules.minViews:,}, checked again until the deadline"), metrics
    return rule("PASSED", seen), metrics
