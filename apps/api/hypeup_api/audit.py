"""Runs the Pillar II audit for a submission.

WORKER_MODE=worker (default): POST the submission to the ai-worker (`AI_WORKER_URL/audit`, contracts/api.md). If the
worker is unreachable or answers with something that is not a valid scorecard, fall back to the offline mock so the
stage demo never stalls. WORKER_MODE=mock: never call the worker.

The offline mock checks only what the caption shows (hashtags, disclosure, banned competitors, brand mentions) and
marks everything else as an offline result in its evidence. It never calls any external service.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path

import httpx

from contracts.schemas import (AuditScorecard, AuditedFrame, Campaign, CampaignRules, LogoDetection, PostMetrics,
                               RuleCheckResult, Submission, decide_status, emv_eur)

from . import clock, media
from .config import Settings
from .metrics import fetch, metrics_rule
from .payouts import pay_waiting, settle
from .store import Store, for_rule

log = logging.getLogger("hypeup.audit")
OFFLINE = "offline check"
DISCLOSURE = re.compile(r"#(ad|reclama|publicitate|sponsored|sponsorizat|partner|parteneriat)\b|parteneriat|"
                        r"colaborare plătită|paid partnership", re.IGNORECASE)


def _word(text: str) -> str:
    """Case-insensitive whole-word pattern: '#VOLT' does not match '#VOLTAGE', 'VOLT' does not match 'revolt'."""
    return rf"(?<!\w){re.escape(text.lower())}(?!\w)"


def _rule(key: str, label: str, result: str, evidence: str) -> RuleCheckResult:
    return RuleCheckResult(ruleKey=key, label=label, result=result, evidence=evidence)


def offline_scorecard(sub: Submission, campaign: Campaign, influencer_handle: str, started: float,
                      metrics: PostMetrics | None = None, duration: float | None = None,
                      video_checked: bool = True) -> AuditScorecard:
    rules: CampaignRules = campaign.rules
    caption = sub.caption
    low = caption.lower()
    brand = rules.targetBrandName
    checks = []
    unchecked = "Not checked: the AI worker was unavailable; a person needs to review the video"

    def video_rule(key: str, label: str, offline_evidence: str) -> RuleCheckResult:
        return _rule(key, label, "PASSED", f"{offline_evidence} ({OFFLINE})") if video_checked else \
            _rule(key, label, "ERROR", unchecked)

    views_rule, metrics = metrics_rule(rules, metrics, sub.postUrl)
    checks.append(views_rule)
    if rules.requiredSpokenPhrase:
        checks.append(video_rule("spoken_phrase", "Required Spoken Phrase", f"Said '{rules.requiredSpokenPhrase}' at 00:03.8"))
    else:
        checks.append(_rule("spoken_phrase", "Required Spoken Phrase", "SKIPPED", "Not required by the brand"))
    if rules.requireLogoVisibility:
        checks.append(video_rule("logo_visibility", "Logo / Product Placement",
                                 f"{brand} visible in 1 sampled frame, 9.4% of the screen"))
    else:
        checks.append(_rule("logo_visibility", "Logo / Product Placement", "SKIPPED", "Not required by the brand"))

    mentions = len(re.findall(_word(brand), low))
    if rules.minBrandMentions == 0:
        checks.append(_rule("brand_mentions", "Brand Verbal Mention", "SKIPPED", "Not required by the brand"))
    elif video_checked:
        total = mentions + 1  # the offline transcript below mentions the brand once
        checks.append(_rule("brand_mentions", "Brand Verbal Mention", "PASSED" if total >= rules.minBrandMentions else "FAILED",
                            f"'{brand}' {mentions}x in caption + 1x in transcript ({OFFLINE}); need {rules.minBrandMentions}"))
    elif mentions >= rules.minBrandMentions:
        checks.append(_rule("brand_mentions", "Brand Verbal Mention", "PASSED", f"'{brand}' {mentions}x in the caption"))
    else:
        checks.append(_rule("brand_mentions", "Brand Verbal Mention", "ERROR", unchecked))
    if rules.blockNegativeSentiment:
        checks.append(video_rule("sentiment", "No Negative Sentiment", "Positive tone"))
    else:
        checks.append(_rule("sentiment", "No Negative Sentiment", "SKIPPED", "Not required by the brand"))
    if rules.requireCampaignDisclosure:
        found = DISCLOSURE.search(caption)
        checks.append(_rule("disclosure", "Campaign Disclosure", "PASSED" if found else "FAILED",
                            f"Caption contains '{found.group(0)}'" if found else "No #ad or partnership disclosure in the caption"))
    else:
        checks.append(_rule("disclosure", "Campaign Disclosure", "SKIPPED", "Not required by the brand"))
    banned = [b for b in rules.bannedCompetitors if re.search(_word(b), low)]
    if banned:
        checks.append(_rule("brand_safety", "No Competitors / Hate Speech", "FAILED", f"Caption mentions {', '.join(banned)}"))
    else:
        checks.append(video_rule("brand_safety", "No Competitors / Hate Speech", "No banned competitors in the caption"))
    if duration is None:
        checks.append(_rule("duration", "Clip Duration", "SKIPPED", f"Not measured ({OFFLINE})"))
    else:
        fits = rules.minDurationSec <= duration <= rules.maxDurationSec
        checks.append(_rule("duration", "Clip Duration", "PASSED" if fits else "FAILED",
                            f"{duration:.1f} s (allowed {rules.minDurationSec}-{rules.maxDurationSec} s)"))
    if rules.requiredHashtags:
        missing = [h for h in rules.requiredHashtags if not re.search(_word(h), low)]
        checks.append(_rule("hashtags", "Required Hashtags", "FAILED" if missing else "PASSED",
                            f"Missing {', '.join(missing)}" if missing else f"Caption contains {', '.join(rules.requiredHashtags)}"))
    else:
        checks.append(_rule("hashtags", "Required Hashtags", "SKIPPED", "Not required by the brand"))

    frames = [AuditedFrame(timestampSec=5.2, imageUrl="/media/demo/frame-5s.jpg", detections=[
        LogoDetection(label=brand, isCompetitor=False, confidence=0.96, box2d=(410, 320, 740, 605), screenAreaPct=9.4)])] \
        if rules.requireLogoVisibility and video_checked else []
    return AuditScorecard(
        submissionId=sub.id, campaignId=sub.campaignId, influencerId=sub.influencerId, influencerHandle=influencer_handle,
        platform=sub.platform, videoUrl=sub.videoUrl, caption=caption, status=decide_status([c.result for c in checks]),
        pipelineMode="TRANSCRIPT_TARGETED",
        metrics=metrics or PostMetrics(views=None, likes=None, comments=None, durationSec=0, engagementRatio=None,
                                       fraudSuspected=False),
        transcript=f"({OFFLINE}) Suntem la eveniment cu {brand}!" if video_checked else "", sentiment="POSITIVE", ruleChecks=checks,
        auditedFrames=frames, avgLogoAreaPct=9.4 if frames else 0,
        emvEur=emv_eur(sub.platform, metrics.views, metrics.likes, metrics.comments) if metrics else 0, payoutGrossEur=0, feeEur=0,
        payoutReleasedEur=0, auditCostUsd=0, latencyMs=int((time.monotonic() - started) * 1000), auditedAt=clock.now())


def _worker_scorecard(settings: Settings, sub: Submission, campaign: Campaign, video_path: str,
                      metrics: PostMetrics | None, handle: str) -> AuditScorecard:
    body = {"submission": sub.model_dump(mode="json", exclude_none=True),
            "rules": campaign.rules.model_dump(mode="json", exclude_none=True), "videoPath": video_path,
            "influencerHandle": handle}
    if metrics is not None:
        body["metrics"] = metrics.model_dump(mode="json", exclude_none=True)
    logo = media.url_to_path(settings.uploads_dir, campaign.logoUrl)
    if logo is not None and logo.is_file():
        body["sponsorLogoPath"] = str(logo)  # reference image for the logo check
    response = httpx.post(f"{settings.ai_worker_url.rstrip('/')}/audit", json=body, timeout=settings.audit_timeout_sec)
    response.raise_for_status()
    card = AuditScorecard.model_validate(response.json())
    if card.submissionId != sub.id or card.campaignId != sub.campaignId:
        raise ValueError("worker scorecard is for a different submission")
    return _with_api_views_rule(card, campaign, sub, metrics)


def _with_api_views_rule(card: AuditScorecard, campaign: Campaign, sub: Submission,
                         metrics: PostMetrics | None) -> AuditScorecard:
    """The api owns the post numbers, so it decides rule 1.1 itself. This keeps a video with an unreadable post from
    being paid just because the worker saw no metrics, and keeps the deadline logic in one place."""
    rule, metrics = metrics_rule(campaign.rules, metrics, sub.postUrl)
    checks = [rule if c.ruleKey == "metrics_views" else c for c in card.ruleChecks]
    update = {"ruleChecks": [c.model_dump() for c in checks], "status": decide_status([c.result for c in checks])}
    if metrics is not None:
        update.update(metrics=metrics.model_dump(),
                      emvEur=emv_eur(sub.platform, metrics.views, metrics.likes, metrics.comments))
    return AuditScorecard.model_validate({**card.model_dump(), **update})


def run_audit(store: Store, settings: Settings, submission_id: str, video_path: str) -> None:
    """Background job: PENDING -> AUDITING -> final status, then the payout transaction."""
    started = time.monotonic()
    sub = store.get_submission(submission_id)
    if sub is None:  # the demo data was reset while this audit was queued
        return
    campaign = for_rule(store.get_campaign(sub.campaignId), sub.ruleId)  # checked against the rule it was made for
    handle = store.get_influencer(sub.influencerId).handle
    if not store.set_submission_status(submission_id, "AUDITING", only_from=("PENDING", "AUDITING")):
        return  # already decided (e.g. a second api process resumed the same audit)
    try:
        metrics = fetch(store, settings, sub.postUrl, sub.influencerId)
        card = None
        if settings.worker_mode == "worker":
            try:
                card = _worker_scorecard(settings, sub, campaign, video_path, metrics, handle)
            except Exception as error:  # unreachable worker, timeout, bad answer: keep the demo going
                log.warning("ai-worker audit failed for %s, using the offline check: %s", submission_id, error)
        if card is None:
            duration = media.duration_sec(Path(video_path)) if Path(video_path).is_file() else None
            # WORKER_MODE=mock: the offline check stands in for the AI (demo and development). Worker mode with the
            # worker failing: checks that need the video were not run, so they are ERROR and a person reviews it.
            card = offline_scorecard(sub, campaign, handle, started, metrics, duration,
                                     video_checked=settings.worker_mode == "mock")
        settle(store, settings, card)
        pay_waiting(store, settings, sub.campaignId)  # a limit release may have freed money for waiting videos
    except Exception:
        log.exception("audit of %s failed; a person needs to look at it", submission_id)
        store.set_submission_status(submission_id, "NEEDS_REVIEW", only_from=("PENDING", "AUDITING"))


def resume_unfinished(store: Store, settings: Settings) -> int:
    """At start-up: audits cut off by a restart (PENDING/AUDITING) run again in the background. Returns how many."""
    with store.conn() as c:
        stuck = [(r["id"], r["video_url"]) for r in c.execute(
            "SELECT id, video_url FROM submissions WHERE status IN ('PENDING', 'AUDITING')")]
    for submission_id, video_url in stuck:
        path = media.url_to_path(settings.uploads_dir, video_url)
        threading.Thread(target=run_audit, args=(store, settings, submission_id, str(path)), daemon=True,
                         name=f"resume-{submission_id}").start()
    return len(stuck)
