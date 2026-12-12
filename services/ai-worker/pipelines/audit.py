"""Pillar II video audit pipeline: deterministic rules + Deepgram + Gemini."""
from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import time
import unicodedata
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config
from adapters import deepgram_adapter, gemini_adapter
from contracts.schemas import (
    RULE_KEYS,
    AuditedFrame,
    AuditScorecard,
    CampaignRules,
    LogoDetection,
    PipelineMode,
    PostMetrics,
    RuleCheckResult,
    RuleKey,
    Sentiment,
    Submission,
    decide_status,
    emv_eur,
)

logger = logging.getLogger(__name__)
find_spoken_matches = deepgram_adapter.find_spoken_matches


def _build_audit_keyterms(rules: CampaignRules) -> List[str]:
    """Build dynamic Nova-3 keyterms from campaign rules (target brand, phrase, banned competitors)."""
    raw: List[str] = []
    for candidate in (rules.targetBrandName, rules.requiredSpokenPhrase, *rules.bannedCompetitors):
        text = " ".join((candidate or "").strip().split())
        if not text:
            continue
        raw.append(text)
    # Also include compact forms for multi-word brand/competitor names (e.g. "Red Bull" -> "RedBull")
    for single_brand in (rules.targetBrandName, *rules.bannedCompetitors):
        text = " ".join((single_brand or "").strip().split())
        if text and (" " in text or "-" in text or "," in text):
            compact = re.sub(r"[^A-Za-z0-9]+", "", text)
            if compact and compact.lower() != text.lower():
                raw.append(compact)
    return deepgram_adapter._clean_keyterms(raw, limit=50)

_RULE_LABELS: Dict[RuleKey, str] = {
    "metrics_views": "Minimum Views & Anti-Fraud Ratio",
    "spoken_phrase": "Required Spoken Phrase",
    "logo_visibility": "Logo / Product Placement",
    "brand_mentions": "Brand Verbal Mention",
    "sentiment": "No Negative Sentiment",
    "disclosure": "Campaign Disclosure",
    "brand_safety": "No Competitors / Hate Speech",
    "duration": "Clip Duration",
    "hashtags": "Required Hashtags",
}

_CAPTION_DISCLOSURE_HASHTAGS = {
    "#ad",
    "#p",
    "#publicitate",
    "#reclama",
    "#parteneriat",
    "#sponsorizat",
    "#sponsored",
    "#paidpartnership",
    "#promo",
    "#collab",
}

_CAPTION_DISCLOSURE_PHRASES = (
    "parteneriat platit",
    "in parteneriat cu",
    "campania oficiala",
    "paid partnership",
    "sponsored by",
)


def normalize_text(text: str) -> str:
    """Lowercase and strip Unicode combining accents (Romanian diacritics -> ASCII)."""
    decomposed = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _compact_alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", normalize_text(text))


def _count_brand_in_text(text: str, brand_name: str) -> int:
    """Count non-overlapping brand occurrences, supporting space/hashtag variants."""
    norm_brand = re.sub(r"\s+", " ", normalize_text(brand_name)).strip()
    compact_brand = _compact_alnum(brand_name)
    if not compact_brand:
        return 0

    norm_text = normalize_text(text)
    if norm_brand and " " in norm_brand:
        # Match either spaced ("red bull") or collapsed ("redbull" / "#redbull")
        escaped = re.escape(norm_brand).replace(r"\ ", r"[\s_-]*")
        pattern = rf"(?<![a-z0-9]){escaped}(?![a-z0-9])"
        return len(re.findall(pattern, norm_text))

    pattern = rf"(?<![a-z0-9]){re.escape(compact_brand)}(?![a-z0-9])"
    return len(re.findall(pattern, norm_text))


def _probe_video_duration(video_path: Path) -> float:
    config.ensure_ffmpeg_on_path()
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(proc.stderr.strip() or f"ffprobe failed for {video_path}")
    return float(proc.stdout.strip())


def _extract_frame(video_path: Path, timestamp_sec: float, out_path: Path) -> bool:
    config.ensure_ffmpeg_on_path()
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-ss",
                f"{max(0.0, timestamp_sec):.2f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(out_path),
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        return proc.returncode == 0 and out_path.exists() and out_path.stat().st_size > 0
    except (OSError, FileNotFoundError, subprocess.SubprocessError) as exc:
        logger.warning("Frame extraction failed for %s at %.2fs: %s", video_path, timestamp_sec, exc)
        return False


# ---------------------------------------------------------------------------
# Phase 2: Deterministic code-only rule checks
# ---------------------------------------------------------------------------


def check_duration(
    video_path: Path,
    rules: CampaignRules,
    fallback_duration_sec: Optional[float] = None,
    allow_missing_fallback: bool = False,
) -> Tuple[RuleCheckResult, float, Optional[str]]:
    """Rule 1.8: Verify video duration via ffprobe."""
    duration_sec: Optional[float] = None
    probe_error: Optional[str] = None

    if video_path.exists():
        try:
            duration_sec = _probe_video_duration(video_path)
        except Exception as exc:
            probe_error = str(exc)
    else:
        probe_error = f"Video file not found: {video_path}"

    if duration_sec is None:
        if allow_missing_fallback:
            duration_sec = float(fallback_duration_sec if fallback_duration_sec is not None else 24.0)
        else:
            return (
                RuleCheckResult(
                    ruleKey="duration",
                    label=_RULE_LABELS["duration"],
                    result="ERROR",
                    evidence=f"Could not probe video duration: {probe_error}",
                ),
                float(fallback_duration_sec or 0.0),
                probe_error,
            )

    in_range = (rules.minDurationSec - 0.05) <= duration_sec <= (rules.maxDurationSec + 0.05)
    return (
        RuleCheckResult(
            ruleKey="duration",
            label=_RULE_LABELS["duration"],
            result="PASSED" if in_range else "FAILED",
            evidence=f"{duration_sec:.1f} s (allowed {rules.minDurationSec}-{rules.maxDurationSec} s)",
        ),
        round(duration_sec, 2),
        None,
    )


def check_hashtags(caption: str, rules: CampaignRules) -> RuleCheckResult:
    """Rule 1.9: Case-insensitive required hashtag match in caption."""
    if not rules.requiredHashtags:
        return RuleCheckResult(
            ruleKey="hashtags",
            label=_RULE_LABELS["hashtags"],
            result="SKIPPED",
            evidence="No required hashtags configured",
        )

    norm_caption = normalize_text(caption)
    found_tags = {
        "#" + m.lstrip("#")
        for m in re.findall(r"#[a-z0-9_]+", norm_caption)
    }

    matched: List[str] = []
    missing: List[str] = []
    for raw_tag in rules.requiredHashtags:
        cleaned = raw_tag.strip()
        if not cleaned:
            continue
        norm_req = "#" + normalize_text(cleaned).lstrip("#")
        if norm_req in found_tags:
            matched.append(cleaned if cleaned.startswith("#") else f"#{cleaned}")
        else:
            missing.append(cleaned if cleaned.startswith("#") else f"#{cleaned}")

    if not missing:
        return RuleCheckResult(
            ruleKey="hashtags",
            label=_RULE_LABELS["hashtags"],
            result="PASSED",
            evidence=f"Caption contains {', '.join(matched)}",
        )
    return RuleCheckResult(
        ruleKey="hashtags",
        label=_RULE_LABELS["hashtags"],
        result="FAILED",
        evidence=f"Missing required hashtag(s): {', '.join(missing)}",
    )


def check_disclosure(
    caption: str,
    rules: CampaignRules,
    transcript_result: Optional[deepgram_adapter.TranscriptResult] = None,
    llm_spoken_disclosure: bool = False,
    llm_disclosure_evidence: str = "",
    stt_error: Optional[str] = None,
) -> RuleCheckResult:
    """Rule 1.6: Ad/campaign disclosure in caption or spoken transcript."""
    if not rules.requireCampaignDisclosure:
        return RuleCheckResult(
            ruleKey="disclosure",
            label=_RULE_LABELS["disclosure"],
            result="SKIPPED",
            evidence="Campaign disclosure not required",
        )

    norm_caption = normalize_text(caption)
    caption_tags = set(re.findall(r"#[a-z0-9_]+", norm_caption))
    matched_tags = sorted(caption_tags & _CAPTION_DISCLOSURE_HASHTAGS)
    if matched_tags:
        return RuleCheckResult(
            ruleKey="disclosure",
            label=_RULE_LABELS["disclosure"],
            result="PASSED",
            evidence=f"Disclosure tag {', '.join(matched_tags)} found in caption",
        )

    for phrase in _CAPTION_DISCLOSURE_PHRASES:
        if phrase in norm_caption:
            return RuleCheckResult(
                ruleKey="disclosure",
                label=_RULE_LABELS["disclosure"],
                result="PASSED",
                evidence=f"Disclosure phrase '{phrase}' found in caption",
            )

    if transcript_result is not None:
        spoken = deepgram_adapter.find_spoken_disclosure(transcript_result)
        if spoken is not None:
            term, ts = spoken
            return RuleCheckResult(
                ruleKey="disclosure",
                label=_RULE_LABELS["disclosure"],
                result="PASSED",
                evidence=f"Spoken disclosure '{term}' detected at {ts:.1f}s",
            )

    if llm_spoken_disclosure:
        return RuleCheckResult(
            ruleKey="disclosure",
            label=_RULE_LABELS["disclosure"],
            result="PASSED",
            evidence=llm_disclosure_evidence or "Spoken partnership disclosure detected in transcript",
        )

    if stt_error:
        return RuleCheckResult(
            ruleKey="disclosure",
            label=_RULE_LABELS["disclosure"],
            result="ERROR",
            evidence=f"No disclosure in caption and STT failed: {stt_error}",
        )

    return RuleCheckResult(
        ruleKey="disclosure",
        label=_RULE_LABELS["disclosure"],
        result="FAILED",
        evidence="No campaign disclosure (#ad, #publicitate, #parteneriat, or spoken statement) found",
    )


def check_brand_mentions(
    caption: str,
    rules: CampaignRules,
    transcript_result: Optional[deepgram_adapter.TranscriptResult] = None,
    stt_error: Optional[str] = None,
) -> RuleCheckResult:
    """Rule 1.4: Count brand mentions in caption + spoken transcript."""
    if rules.minBrandMentions == 0:
        return RuleCheckResult(
            ruleKey="brand_mentions",
            label=_RULE_LABELS["brand_mentions"],
            result="SKIPPED",
            evidence="Brand mentions not required (minBrandMentions=0)",
        )

    caption_hits = _count_brand_in_text(caption, rules.targetBrandName)
    spoken_timestamps: List[float] = []
    if transcript_result is not None and (transcript_result.transcript or transcript_result.words):
        spoken_matches = find_spoken_matches(
            transcript_result.words,
            transcript_result.transcript,
            rules.targetBrandName,
        )
        spoken_timestamps = [float(m["start"]) for m in spoken_matches]

    total_hits = caption_hits + len(spoken_timestamps)
    parts: List[str] = []
    if spoken_timestamps:
        ts_str = ", ".join(f"{t:.1f}s" for t in spoken_timestamps[:3])
        parts.append(f"{len(spoken_timestamps)}x in transcript ({ts_str})")
    if caption_hits:
        parts.append(f"{caption_hits}x in caption")
    detail = " + ".join(parts) if parts else "0 mentions found"

    if total_hits >= rules.minBrandMentions:
        return RuleCheckResult(
            ruleKey="brand_mentions",
            label=_RULE_LABELS["brand_mentions"],
            result="PASSED",
            evidence=f"Mentioned '{rules.targetBrandName}' {total_hits}x ({detail}; required {rules.minBrandMentions}x)",
        )

    if stt_error:
        return RuleCheckResult(
            ruleKey="brand_mentions",
            label=_RULE_LABELS["brand_mentions"],
            result="ERROR",
            evidence=f"Found {total_hits}x in caption (need {rules.minBrandMentions}x) and STT failed: {stt_error}",
        )

    return RuleCheckResult(
        ruleKey="brand_mentions",
        label=_RULE_LABELS["brand_mentions"],
        result="FAILED",
        evidence=f"Mentioned '{rules.targetBrandName}' {total_hits}x ({detail}; required {rules.minBrandMentions}x)",
    )


def check_metrics(
    rules: CampaignRules,
    metrics: Optional[PostMetrics],
    duration_sec: float,
) -> Tuple[RuleCheckResult, PostMetrics]:
    """Rule 1.1: Evaluate views floor & anti-fraud engagement ratio from PostMetrics."""
    if metrics is None:
        normalized = PostMetrics(
            views=None,
            likes=None,
            comments=None,
            durationSec=duration_sec,
            engagementRatio=None,
            fraudSuspected=False,
            measuredAt=None,
        )
        return (
            RuleCheckResult(
                ruleKey="metrics_views",
                label=_RULE_LABELS["metrics_views"],
                result="SKIPPED",
                evidence="No public post metrics attached (raw upload)",
            ),
            normalized,
        )

    views = metrics.views
    likes = metrics.likes
    comments = metrics.comments

    ratio: Optional[float] = None
    likes_note = ""
    if views is not None and views > 0:
        if likes is None:
            ratio = round((comments or 0) / views, 6)
            likes_note = " (likes hidden; comments-only ratio)"
        else:
            ratio = round((likes + (comments or 0)) / views, 6)

    ratio_below_floor = (
        rules.minEngagementRatio is not None
        and ratio is not None
        and ratio < rules.minEngagementRatio
    )
    fraud = bool(metrics.fraudSuspected) or ratio_below_floor

    normalized = PostMetrics(
        views=views,
        likes=likes,
        comments=comments,
        durationSec=duration_sec,
        engagementRatio=ratio,
        fraudSuspected=fraud,
        measuredAt=metrics.measuredAt,
    )

    if rules.minViews is None and rules.minEngagementRatio is None:
        return (
            RuleCheckResult(
                ruleKey="metrics_views",
                label=_RULE_LABELS["metrics_views"],
                result="SKIPPED",
                evidence="No minimum views or engagement ratio required",
            ),
            normalized,
        )

    if views is None:
        return (
            RuleCheckResult(
                ruleKey="metrics_views",
                label=_RULE_LABELS["metrics_views"],
                result="SKIPPED",
                evidence="No public post views available yet",
            ),
            normalized,
        )

    if fraud:
        ratio_pct = f"{ratio * 100:.2f}%" if ratio is not None else "n/a"
        return (
            RuleCheckResult(
                ruleKey="metrics_views",
                label=_RULE_LABELS["metrics_views"],
                result="FAILED",
                evidence=f"Anti-fraud check failed: {views:,} views, engagement ratio {ratio_pct}{likes_note}",
            ),
            normalized,
        )

    if rules.minViews is not None and views < rules.minViews:
        return (
            RuleCheckResult(
                ruleKey="metrics_views",
                label=_RULE_LABELS["metrics_views"],
                result="WAITING",
                evidence=f"{views:,} views < min {rules.minViews:,}; awaiting metrics re-check",
            ),
            normalized,
        )

    ratio_pct = f"{ratio * 100:.2f}%" if ratio is not None else "n/a"
    return (
        RuleCheckResult(
            ruleKey="metrics_views",
            label=_RULE_LABELS["metrics_views"],
            result="PASSED",
            evidence=f"{views:,} views | {ratio_pct} engagement ratio{likes_note}",
        ),
        normalized,
    )


# ---------------------------------------------------------------------------
# Phase 1 + Phase 3: Full Audit Orchestrator
# ---------------------------------------------------------------------------


def _sample_timestamps(
    duration_sec: float,
    pipeline_mode: PipelineMode,
    mention_timestamps: List[float],
) -> List[float]:
    dur = max(1.0, duration_sec)
    if pipeline_mode == "MUSIC_ONLY_FALLBACK" or not mention_timestamps:
        # Sample every 5 seconds starting at min(2.5, dur / 2), capped at 10 frames
        first = min(2.5, dur / 2.0)
        stamps: List[float] = []
        t = first
        while t < dur - 0.1 and len(stamps) < 10:
            stamps.append(round(t, 2))
            t += 5.0
        if not stamps:
            stamps.append(round(dur / 2.0, 2))
        return stamps

    # TRANSCRIPT_TARGETED: around brand mentions + anchor frames, deduped within 2s, cap 6
    candidates = list(mention_timestamps) + [min(2.0, dur / 3.0), dur / 2.0, max(0.5, dur - 2.0)]
    stamps = []
    for t in sorted(candidates):
        clamped = round(max(0.2, min(dur - 0.2, t)), 2)
        if not any(abs(clamped - existing) < 2.0 for existing in stamps):
            stamps.append(clamped)
        if len(stamps) >= 6:
            break
    return stamps


def _resolve_reference_logo(
    sponsor_logo_path_str: Optional[str],
    target_brand: str,
) -> Optional[Path]:
    del target_brand
    if sponsor_logo_path_str:
        p = config.resolve_media_path(sponsor_logo_path_str)
        if p.exists():
            return p
    return None


def _ordered_checks(results_by_key: Dict[RuleKey, RuleCheckResult]) -> List[RuleCheckResult]:
    return [results_by_key[key] for key in RULE_KEYS]  # type: ignore[index]


async def run_audit(
    submission: Submission,
    rules: CampaignRules,
    video_path_str: str,
    metrics: Optional[PostMetrics] = None,
    sponsor_logo_path_str: Optional[str] = None,
    influencer_handle: Optional[str] = None,
) -> AuditScorecard:
    """Execute Pillar II audit in MOCK_AI=true or MOCK_AI=false mode."""
    started = time.perf_counter()
    settings = config.get_settings()
    video_path = config.resolve_media_path(video_path_str)
    handle = influencer_handle or f"@{submission.influencerId}"
    video_url = config.to_media_url(video_path) if video_path.exists() else submission.videoUrl

    # 1. Always run deterministic code-only rules first
    duration_check, duration_sec, duration_err = check_duration(
        video_path=video_path,
        rules=rules,
        fallback_duration_sec=metrics.durationSec if metrics else 24.0,
        allow_missing_fallback=settings.mock_ai,
    )
    hashtags_check = check_hashtags(submission.caption, rules)
    metrics_check, norm_metrics = check_metrics(rules, metrics, duration_sec)

    results_by_key: Dict[RuleKey, RuleCheckResult] = {
        "metrics_views": metrics_check,
        "duration": duration_check,
        "hashtags": hashtags_check,
    }

    # 2. MOCK_AI=true deterministic path
    if settings.mock_ai:
        transcript = (
            f"Live energy with {rules.targetBrandName} all night! "
            "In parteneriat cu campania oficiala."
        )
        if rules.requiredSpokenPhrase:
            transcript = f"{transcript} {rules.requiredSpokenPhrase}."

        mock_tr = deepgram_adapter.TranscriptResult(
            transcript=transcript,
            words=[
                deepgram_adapter.TranscriptWord(word=w, start=round(0.8 + i * 0.4, 2), end=round(1.1 + i * 0.4, 2), confidence=0.98)
                for i, w in enumerate(transcript.split())
            ],
            duration_sec=duration_sec,
            cost_usd=0.0,
            has_audio=True,
            language="multi",
        )
        results_by_key["brand_mentions"] = check_brand_mentions(
            submission.caption, rules, transcript_result=mock_tr
        )
        results_by_key["disclosure"] = check_disclosure(
            submission.caption, rules, transcript_result=mock_tr
        )

        if rules.requiredSpokenPhrase:
            results_by_key["spoken_phrase"] = RuleCheckResult(
                ruleKey="spoken_phrase",
                label=_RULE_LABELS["spoken_phrase"],
                result="PASSED",
                evidence=f"Mock STT matched '{rules.requiredSpokenPhrase}' at 00:03.2",
            )
        else:
            results_by_key["spoken_phrase"] = RuleCheckResult(
                ruleKey="spoken_phrase",
                label=_RULE_LABELS["spoken_phrase"],
                result="SKIPPED",
                evidence="No required spoken phrase configured",
            )

        # Extract 1 real preview frame when video exists for stage realism
        frame_url = "/media/demo/volt.png"
        if video_path.exists():
            frame_out = settings.uploads_dir / "audit_frames" / submission.id / "frame_0.jpg"
            if await asyncio.to_thread(_extract_frame, video_path, min(2.5, max(0.2, duration_sec / 2.0)), frame_out):
                frame_url = config.to_media_url(frame_out)

        mock_det = LogoDetection(
            label=rules.targetBrandName,
            isCompetitor=False,
            confidence=0.95,
            box2d=(380, 310, 720, 620),
            screenAreaPct=10.54,
        )
        audited_frames = [
            AuditedFrame(
                timestampSec=round(min(2.5, max(0.2, duration_sec / 2.0)), 2),
                imageUrl=frame_url,
                detections=[mock_det] if rules.requireLogoVisibility else [],
            )
        ]
        avg_logo_pct = mock_det.screenAreaPct if rules.requireLogoVisibility else 0.0

        results_by_key["logo_visibility"] = (
            RuleCheckResult(
                ruleKey="logo_visibility",
                label=_RULE_LABELS["logo_visibility"],
                result="PASSED",
                evidence=f"[MOCK_AI] {rules.targetBrandName} detected (avg {avg_logo_pct:.1f}% screen area)",
            )
            if rules.requireLogoVisibility
            else RuleCheckResult(
                ruleKey="logo_visibility",
                label=_RULE_LABELS["logo_visibility"],
                result="SKIPPED",
                evidence="Logo visibility not required",
            )
        )

        sentiment: Sentiment = "POSITIVE"
        results_by_key["sentiment"] = (
            RuleCheckResult(
                ruleKey="sentiment",
                label=_RULE_LABELS["sentiment"],
                result="PASSED",
                evidence="[MOCK_AI] Positive brand/event sentiment",
            )
            if rules.blockNegativeSentiment
            else RuleCheckResult(
                ruleKey="sentiment",
                label=_RULE_LABELS["sentiment"],
                result="SKIPPED",
                evidence="Sentiment check not required",
            )
        )

        # Check banned competitors deterministically even in mock mode
        found_comp = [
            comp
            for comp in rules.bannedCompetitors
            if _count_brand_in_text(submission.caption, comp) > 0
        ]
        if not rules.blockHateSpeech and not rules.bannedCompetitors:
            results_by_key["brand_safety"] = RuleCheckResult(
                ruleKey="brand_safety",
                label=_RULE_LABELS["brand_safety"],
                result="SKIPPED",
                evidence="Brand safety checks not required",
            )
        elif found_comp:
            results_by_key["brand_safety"] = RuleCheckResult(
                ruleKey="brand_safety",
                label=_RULE_LABELS["brand_safety"],
                result="FAILED",
                evidence=f"Banned competitor mentioned in caption: {', '.join(found_comp)}",
            )
        else:
            results_by_key["brand_safety"] = RuleCheckResult(
                ruleKey="brand_safety",
                label=_RULE_LABELS["brand_safety"],
                result="PASSED",
                evidence="[MOCK_AI] No banned competitors or hate speech detected",
            )

        ordered = _ordered_checks(results_by_key)
        status = decide_status([c.result for c in ordered])
        emv = emv_eur(submission.platform, norm_metrics.views, norm_metrics.likes, norm_metrics.comments)
        latency_ms = max(1, int((time.perf_counter() - started) * 1000))

        return AuditScorecard(
            submissionId=submission.id,
            campaignId=submission.campaignId,
            influencerId=submission.influencerId,
            influencerHandle=handle,
            platform=submission.platform,
            videoUrl=video_url,
            caption=submission.caption,
            status=status,
            pipelineMode="TRANSCRIPT_TARGETED",
            metrics=norm_metrics,
            transcript=transcript,
            sentiment=sentiment,
            ruleChecks=ordered,
            auditedFrames=audited_frames,
            avgLogoAreaPct=avg_logo_pct,
            emvEur=emv,
            payoutGrossEur=Decimal("0"),
            feeEur=Decimal("0"),
            payoutReleasedEur=Decimal("0"),
            auditCostUsd=0.0,
            latencyMs=latency_ms,
            auditedAt=datetime.now(timezone.utc),
        )

    # 3. MOCK_AI=false real provider pipeline with strict fault isolation
    total_cost_usd = 0.0
    transcript_result: Optional[deepgram_adapter.TranscriptResult] = None
    stt_error: Optional[str] = None
    pipeline_mode: PipelineMode = "MUSIC_ONLY_FALLBACK"
    mention_timestamps: List[float] = []

    if duration_err is not None:
        stt_error = duration_err
    else:
        try:
            keyterms = _build_audit_keyterms(rules)
            transcript_result = await deepgram_adapter.transcribe_video(
                video_path=video_path,
                language="multi",
                keyterms=keyterms,
            )
            total_cost_usd += transcript_result.cost_usd
            if deepgram_adapter.is_music_only(transcript_result):
                pipeline_mode = "MUSIC_ONLY_FALLBACK"
            else:
                pipeline_mode = "TRANSCRIPT_TARGETED"
                mention_timestamps = [
                    float(m["start"])
                    for m in find_spoken_matches(
                        transcript_result.words,
                        transcript_result.transcript,
                        rules.targetBrandName,
                    )
                ]
        except Exception as exc:
            logger.warning("Deepgram STT failed for %s: %s", submission.id, exc)
            stt_error = str(exc)

    transcript_text = transcript_result.transcript if transcript_result else ""

    # Rule 1.2: spoken_phrase
    if not rules.requiredSpokenPhrase:
        results_by_key["spoken_phrase"] = RuleCheckResult(
            ruleKey="spoken_phrase",
            label=_RULE_LABELS["spoken_phrase"],
            result="SKIPPED",
            evidence="No required spoken phrase configured",
        )
    elif stt_error:
        results_by_key["spoken_phrase"] = RuleCheckResult(
            ruleKey="spoken_phrase",
            label=_RULE_LABELS["spoken_phrase"],
            result="ERROR",
            evidence=f"Speech-to-text failed: {stt_error}",
        )
    elif pipeline_mode == "MUSIC_ONLY_FALLBACK":
        results_by_key["spoken_phrase"] = RuleCheckResult(
            ruleKey="spoken_phrase",
            label=_RULE_LABELS["spoken_phrase"],
            result="FAILED",
            evidence=f"Music-only / insufficient speech (<5 words); required phrase '{rules.requiredSpokenPhrase}' not spoken",
        )
    else:
        assert transcript_result is not None
        phrase_matches = find_spoken_matches(
            transcript_result.words,
            transcript_result.transcript,
            rules.requiredSpokenPhrase,
        )
        if phrase_matches:
            best = max(phrase_matches, key=lambda m: (m["score"], -m["start"]))
            results_by_key["spoken_phrase"] = RuleCheckResult(
                ruleKey="spoken_phrase",
                label=_RULE_LABELS["spoken_phrase"],
                result="PASSED",
                evidence=(
                    f"Matched '{best['text']}' at {best['start']:.2f}s "
                    f"({best['matchType']}, score {best['score']:.2f})"
                ),
            )
        else:
            results_by_key["spoken_phrase"] = RuleCheckResult(
                ruleKey="spoken_phrase",
                label=_RULE_LABELS["spoken_phrase"],
                result="FAILED",
                evidence=f"Required phrase '{rules.requiredSpokenPhrase}' not found in transcript",
            )

    # Rule 1.4: brand_mentions
    results_by_key["brand_mentions"] = check_brand_mentions(
        submission.caption,
        rules,
        transcript_result=transcript_result,
        stt_error=stt_error,
    )

    # Gemini Text Sentiment & Safety (Rules 1.5, 1.6 spoken assist, 1.7 text safety)
    text_audit: Optional[gemini_adapter.TextAuditResult] = None
    text_error: Optional[str] = None
    try:
        text_audit = await gemini_adapter.audit_text_sentiment_and_safety(
            transcript=transcript_text,
            caption=submission.caption,
            target_brand=rules.targetBrandName,
            banned_competitors=rules.bannedCompetitors,
            block_hate_speech=rules.blockHateSpeech,
        )
        total_cost_usd += text_audit.cost_usd
    except Exception as exc:
        logger.warning("Gemini text audit failed for %s: %s", submission.id, exc)
        text_error = str(exc)

    # Rule 1.6: disclosure (caption + Deepgram + Gemini spoken assist)
    results_by_key["disclosure"] = check_disclosure(
        submission.caption,
        rules,
        transcript_result=transcript_result,
        llm_spoken_disclosure=bool(text_audit.spoken_disclosure_detected) if text_audit else False,
        llm_disclosure_evidence=text_audit.disclosure_evidence if text_audit else "",
        stt_error=stt_error,
    )

    # Rule 1.5: sentiment
    sentiment: Sentiment = text_audit.sentiment if text_audit else "NEUTRAL"
    if not rules.blockNegativeSentiment:
        results_by_key["sentiment"] = RuleCheckResult(
            ruleKey="sentiment",
            label=_RULE_LABELS["sentiment"],
            result="SKIPPED",
            evidence="Sentiment check not required",
        )
    elif text_error:
        results_by_key["sentiment"] = RuleCheckResult(
            ruleKey="sentiment",
            label=_RULE_LABELS["sentiment"],
            result="ERROR",
            evidence=f"Sentiment provider failed: {text_error}",
        )
    else:
        assert text_audit is not None
        results_by_key["sentiment"] = RuleCheckResult(
            ruleKey="sentiment",
            label=_RULE_LABELS["sentiment"],
            result="FAILED" if text_audit.sentiment == "NEGATIVE" else "PASSED",
            evidence=f"{text_audit.sentiment}: {text_audit.sentiment_evidence}",
        )

    # Sample frames & run Gemini Vision ONE frame at a time with reference logo
    audited_frames: List[AuditedFrame] = []
    vision_errors: List[str] = []
    unsafe_visual_reasons: List[str] = []
    competitor_boxes: List[str] = []

    if duration_err is not None:
        vision_errors.append(duration_err)
    else:
        timestamps = _sample_timestamps(duration_sec, pipeline_mode, mention_timestamps)
        ref_logo = _resolve_reference_logo(sponsor_logo_path_str, rules.targetBrandName)
        frame_paths: List[Tuple[float, Path]] = []
        for idx, ts in enumerate(timestamps):
            out_path = settings.uploads_dir / "audit_frames" / submission.id / f"frame_{idx}.jpg"
            ok = await asyncio.to_thread(_extract_frame, video_path, ts, out_path)
            if ok:
                frame_paths.append((ts, out_path))

        if not frame_paths:
            vision_errors.append("FFmpeg extracted 0 frames from video")
        else:
            sem = asyncio.Semaphore(4)

            async def _inspect_one(ts: float, fpath: Path) -> Tuple[float, Path, Optional[gemini_adapter.FrameAuditResult], Optional[str]]:
                async with sem:
                    try:
                        res = await gemini_adapter.audit_single_frame(
                            frame_path=fpath,
                            target_brand=rules.targetBrandName,
                            target_product=rules.targetProductName,
                            banned_competitors=rules.bannedCompetitors,
                            reference_logo_path=ref_logo,
                            block_hate_speech=rules.blockHateSpeech,
                        )
                        return ts, fpath, res, None
                    except Exception as exc:
                        return ts, fpath, None, str(exc)

            frame_results = await asyncio.gather(
                *[_inspect_one(ts, fpath) for ts, fpath in frame_paths]
            )
            for ts, fpath, fres, ferr in frame_results:
                if ferr is not None or fres is None:
                    vision_errors.append(ferr or "Unknown frame vision error")
                    audited_frames.append(
                        AuditedFrame(timestampSec=ts, imageUrl=config.to_media_url(fpath), detections=[])
                    )
                    continue
                total_cost_usd += fres.cost_usd
                if fres.unsafe_visual:
                    unsafe_visual_reasons.append(f"{ts:.1f}s: {fres.unsafe_reason or 'unsafe visual'}")
                for det in fres.detections:
                    if det.isCompetitor:
                        competitor_boxes.append(f"{det.label} at {ts:.1f}s")
                audited_frames.append(
                    AuditedFrame(
                        timestampSec=ts,
                        imageUrl=config.to_media_url(fpath),
                        detections=fres.detections,
                    )
                )

    # Aggregate target logo detections
    target_frame_areas: List[float] = []
    for af in audited_frames:
        frame_target_area = sum(d.screenAreaPct for d in af.detections if not d.isCompetitor)
        if frame_target_area > 0:
            target_frame_areas.append(min(100.0, frame_target_area))

    avg_logo_pct = round(sum(target_frame_areas) / len(target_frame_areas), 2) if target_frame_areas else 0.0
    all_vision_failed = len(audited_frames) == 0 or (len(vision_errors) >= len(audited_frames))

    # Rule 1.3: logo_visibility
    if not rules.requireLogoVisibility:
        results_by_key["logo_visibility"] = RuleCheckResult(
            ruleKey="logo_visibility",
            label=_RULE_LABELS["logo_visibility"],
            result="SKIPPED",
            evidence="Logo visibility not required",
        )
    elif all_vision_failed:
        results_by_key["logo_visibility"] = RuleCheckResult(
            ruleKey="logo_visibility",
            label=_RULE_LABELS["logo_visibility"],
            result="ERROR",
            evidence=f"Vision logo check failed: {vision_errors[0] if vision_errors else 'no frames'}",
        )
    elif target_frame_areas and avg_logo_pct >= rules.minLogoAreaPct:
        results_by_key["logo_visibility"] = RuleCheckResult(
            ruleKey="logo_visibility",
            label=_RULE_LABELS["logo_visibility"],
            result="PASSED",
            evidence=(
                f"{rules.targetBrandName} detected across {len(target_frame_areas)} frame(s) "
                f"(avg {avg_logo_pct:.2f}% screen area, min {rules.minLogoAreaPct:.1f}%)"
            ),
        )
    elif target_frame_areas:
        results_by_key["logo_visibility"] = RuleCheckResult(
            ruleKey="logo_visibility",
            label=_RULE_LABELS["logo_visibility"],
            result="FAILED",
            evidence=(
                f"{rules.targetBrandName} logo too small: avg {avg_logo_pct:.2f}% < min {rules.minLogoAreaPct:.1f}%"
            ),
        )
    else:
        results_by_key["logo_visibility"] = RuleCheckResult(
            ruleKey="logo_visibility",
            label=_RULE_LABELS["logo_visibility"],
            result="FAILED",
            evidence=f"{rules.targetBrandName} logo not detected across {len(audited_frames)} sampled frame(s)",
        )

    # Rule 1.7: brand_safety
    spoken_words = transcript_result.words if transcript_result else []
    code_competitors = [
        comp
        for comp in rules.bannedCompetitors
        if _count_brand_in_text(submission.caption, comp) > 0
        or (
            (transcript_text or spoken_words)
            and len(find_spoken_matches(spoken_words, transcript_text, comp)) > 0
        )
    ]
    llm_competitors = text_audit.competitor_mentions if text_audit else []
    safety_failures: List[str] = []
    if competitor_boxes:
        safety_failures.append(f"Competitor logo: {', '.join(competitor_boxes)}")
    if code_competitors or llm_competitors:
        merged = sorted(set(code_competitors + llm_competitors))
        safety_failures.append(f"Competitor mention: {', '.join(merged)}")
    if unsafe_visual_reasons:
        safety_failures.append(f"Unsafe visual: {'; '.join(unsafe_visual_reasons)}")
    if text_audit and text_audit.unsafe_text:
        safety_failures.append(f"Unsafe text: {text_audit.unsafe_reason or 'hate speech detected'}")

    if not rules.blockHateSpeech and not rules.bannedCompetitors:
        results_by_key["brand_safety"] = RuleCheckResult(
            ruleKey="brand_safety",
            label=_RULE_LABELS["brand_safety"],
            result="SKIPPED",
            evidence="Brand safety checks not required",
        )
    elif safety_failures:
        results_by_key["brand_safety"] = RuleCheckResult(
            ruleKey="brand_safety",
            label=_RULE_LABELS["brand_safety"],
            result="FAILED",
            evidence=" | ".join(safety_failures),
        )
    elif all_vision_failed or text_error:
        err_parts = []
        if all_vision_failed:
            err_parts.append(f"vision error: {vision_errors[0] if vision_errors else 'unavailable'}")
        if text_error:
            err_parts.append(f"text safety error: {text_error}")
        results_by_key["brand_safety"] = RuleCheckResult(
            ruleKey="brand_safety",
            label=_RULE_LABELS["brand_safety"],
            result="ERROR",
            evidence="Could not complete brand safety check (" + "; ".join(err_parts) + ")",
        )
    else:
        results_by_key["brand_safety"] = RuleCheckResult(
            ruleKey="brand_safety",
            label=_RULE_LABELS["brand_safety"],
            result="PASSED",
            evidence="Zero banned competitors or unsafe content in frames, transcript, and caption",
        )

    ordered = _ordered_checks(results_by_key)
    status = decide_status([c.result for c in ordered])
    emv = emv_eur(submission.platform, norm_metrics.views, norm_metrics.likes, norm_metrics.comments)
    latency_ms = max(1, int((time.perf_counter() - started) * 1000))

    return AuditScorecard(
        submissionId=submission.id,
        campaignId=submission.campaignId,
        influencerId=submission.influencerId,
        influencerHandle=handle,
        platform=submission.platform,
        videoUrl=video_url,
        caption=submission.caption,
        status=status,
        pipelineMode=pipeline_mode,
        metrics=norm_metrics,
        transcript=transcript_text,
        sentiment=sentiment,
        ruleChecks=ordered,
        auditedFrames=audited_frames,
        avgLogoAreaPct=avg_logo_pct,
        emvEur=emv,
        payoutGrossEur=Decimal("0"),
        feeEur=Decimal("0"),
        payoutReleasedEur=Decimal("0"),
        auditCostUsd=round(total_cost_usd, 6),
        latencyMs=latency_ms,
        auditedAt=datetime.now(timezone.utc),
    )
