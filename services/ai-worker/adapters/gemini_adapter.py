"""Gemini multimodal vision, text safety/sentiment, and clip-tagging adapter."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from google import genai
from google.genai import types
from PIL import Image
from pydantic import BaseModel, Field

import config
from contracts.schemas import TAGS, ClipMode, ClipReasonTag, LogoDetection, Sentiment, Tag

# Gemini Flash-Lite verified pricing (USD per 1M tokens)
_INPUT_USD_PER_1M = 0.30
_OUTPUT_USD_PER_1M = 2.50


class _RawBox(BaseModel):
    label: str
    isCompetitor: bool = False
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    box2d: List[int] = Field(description="[ymin, xmin, ymax, xmax] normalized 0..1000")


class _FrameAuditSchema(BaseModel):
    detections: List[_RawBox] = Field(default_factory=list)
    unsafeVisual: bool = False
    unsafeVisualReason: str = ""
    productMatchNote: str = ""


class _TextAuditSchema(BaseModel):
    sentiment: Sentiment = "NEUTRAL"
    sentimentEvidence: str = ""
    unsafeText: bool = False
    unsafeTextReason: str = ""
    competitorMentions: List[str] = Field(default_factory=list)
    spokenDisclosureDetected: bool = False
    disclosureEvidence: str = ""


class _ClipTagItem(BaseModel):
    windowId: str
    reasonTag: ClipReasonTag
    title: str
    hookText: str
    keep: bool = True


class _ClipClassifySchema(BaseModel):
    items: List[_ClipTagItem] = Field(default_factory=list)


class _SuggestTagsSchema(BaseModel):
    tags: List[str] = Field(default_factory=list)


@dataclass(frozen=True)
class FrameAuditResult:
    detections: List[LogoDetection]
    unsafe_visual: bool
    unsafe_reason: str
    product_match_note: str
    cost_usd: float
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class TextAuditResult:
    sentiment: Sentiment
    sentiment_evidence: str
    unsafe_text: bool
    unsafe_reason: str
    competitor_mentions: List[str]
    spoken_disclosure_detected: bool
    disclosure_evidence: str
    cost_usd: float
    input_tokens: int
    output_tokens: int


_USAGE_TOTALS: Dict[str, Any] = {
    "calls": 0,
    "input_tokens": 0,
    "candidates_tokens": 0,
    "thoughts_tokens": 0,
    "output_tokens": 0,
    "cost_usd": 0.0,
}


def reset_usage_telemetry() -> None:
    """Reset accumulated Gemini token & cost counters."""
    _USAGE_TOTALS.update(
        {
            "calls": 0,
            "input_tokens": 0,
            "candidates_tokens": 0,
            "thoughts_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
        }
    )


def get_usage_telemetry() -> Dict[str, Any]:
    """Return a snapshot of accumulated Gemini token & cost counters."""
    return {**_USAGE_TOTALS, "cost_usd": round(float(_USAGE_TOTALS["cost_usd"]), 6)}


def _compute_cost(usage_metadata: Any) -> tuple[float, int, int]:
    if usage_metadata is None:
        return 0.0, 0, 0
    in_tok = int(getattr(usage_metadata, "prompt_token_count", 0) or 0)
    cand_tok = int(getattr(usage_metadata, "candidates_token_count", 0) or 0)
    think_tok = int(getattr(usage_metadata, "thoughts_token_count", 0) or 0)
    out_tok = cand_tok + think_tok
    cost = (in_tok / 1_000_000.0) * _INPUT_USD_PER_1M + (out_tok / 1_000_000.0) * _OUTPUT_USD_PER_1M
    _USAGE_TOTALS["calls"] += 1
    _USAGE_TOTALS["input_tokens"] += in_tok
    _USAGE_TOTALS["candidates_tokens"] += cand_tok
    _USAGE_TOTALS["thoughts_tokens"] += think_tok
    _USAGE_TOTALS["output_tokens"] += out_tok
    _USAGE_TOTALS["cost_usd"] += cost
    return round(cost, 6), in_tok, out_tok


def _get_client() -> tuple[genai.Client, str]:
    s = config.get_settings()
    if not s.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured")
    return genai.Client(api_key=s.gemini_api_key), s.gemini_model


def _sanitize_detections(raw_boxes: List[_RawBox]) -> List[LogoDetection]:
    cleaned: List[LogoDetection] = []
    for box in raw_boxes:
        if len(box.box2d) != 4:
            continue
        ymin, xmin, ymax, xmax = [max(0, min(1000, int(round(c)))) for c in box.box2d]
        if ymin >= ymax or xmin >= xmax:
            continue
        area_pct = round(((ymax - ymin) * (xmax - xmin)) / 1_000_000.0 * 100.0, 2)
        conf = max(0.0, min(1.0, float(box.confidence)))
        cleaned.append(
            LogoDetection(
                label=box.label.strip() or "brand_logo",
                isCompetitor=bool(box.isCompetitor),
                confidence=round(conf, 3),
                box2d=(ymin, xmin, ymax, xmax),
                screenAreaPct=max(0.0, min(100.0, area_pct)),
            )
        )
    return cleaned


async def audit_single_frame(
    frame_path: Path,
    target_brand: str,
    target_product: Optional[str] = None,
    banned_competitors: Optional[List[str]] = None,
    reference_logo_path: Optional[Path] = None,
    block_hate_speech: bool = True,
) -> FrameAuditResult:
    """Inspect ONE video frame alongside an optional sponsor reference logo image."""
    client, model = _get_client()
    competitors = banned_competitors or []

    frame_img = Image.open(frame_path).convert("RGB")
    contents: List[Any] = []
    has_ref = reference_logo_path is not None and reference_logo_path.exists()
    if has_ref:
        ref_img = Image.open(reference_logo_path).convert("RGB")
        contents.append(f"Reference sponsor logo for {target_brand}:")
        contents.append(ref_img)

    product_clause = f" Target product (best effort): {target_product}." if target_product else ""
    competitor_clause = (
        f" Banned competitors to flag with isCompetitor=true: {', '.join(competitors)}."
        if competitors
        else ""
    )
    safety_clause = (
        " Also inspect the frame for hate symbols, Nazi/extremist imagery, or racism; "
        "set unsafeVisual=true and explain in unsafeVisualReason if present."
        if block_hate_speech
        else ""
    )
    ref_clause = (
        " Only report detections you can clearly see in the video frame (never return boxes from the reference logo)."
        if has_ref
        else " Detect zero-shot from the video frame alone (no reference logo provided). Return empty detections if not clearly visible."
    )

    prompt = (
        f"Inspect this single video frame for visible logos, wordmarks, signage, or branded products belonging to '{target_brand}'. "
        f"{product_clause}{competitor_clause}{safety_clause} "
        f"Return bounding boxes as box2d=[ymin, xmin, ymax, xmax] normalized in 0..1000.{ref_clause}"
    )
    contents.append("Video frame to inspect:")
    contents.append(frame_img)
    contents.append(prompt)

    response = await client.aio.models.generate_content(
        model=model,
        contents=contents,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=_FrameAuditSchema,
            temperature=0.1,
        ),
    )
    parsed = response.parsed
    if parsed is None:
        parsed = _FrameAuditSchema.model_validate_json(response.text)

    detections = _sanitize_detections(parsed.detections)
    cost_usd, in_tok, out_tok = _compute_cost(response.usage_metadata)
    return FrameAuditResult(
        detections=detections,
        unsafe_visual=bool(parsed.unsafeVisual) if block_hate_speech else False,
        unsafe_reason=(parsed.unsafeVisualReason or "").strip(),
        product_match_note=(parsed.productMatchNote or "").strip(),
        cost_usd=cost_usd,
        input_tokens=in_tok,
        output_tokens=out_tok,
    )


async def audit_text_sentiment_and_safety(
    transcript: str,
    caption: str,
    target_brand: str,
    banned_competitors: Optional[List[str]] = None,
    block_hate_speech: bool = True,
) -> TextAuditResult:
    """Evaluate sentiment, hate/safety, competitor mentions, and spoken disclosure over transcript + caption."""
    client, model = _get_client()
    competitors = banned_competitors or []

    prompt = (
        f"You are auditing an influencer marketing video for brand '{target_brand}'.\n"
        f"Video caption: {caption!r}\n"
        f"Spoken transcript (may be empty if music-only): {transcript!r}\n"
        f"Banned competitors: {competitors}\n\n"
        "Tasks:\n"
        "1. sentiment: POSITIVE, NEUTRAL, or NEGATIVE regarding the brand/event, with short sentimentEvidence.\n"
        "2. unsafeText: true ONLY if hate speech, racism, extremism, or slurs appear in transcript or caption.\n"
        "3. competitorMentions: list any banned competitor names mentioned.\n"
        "4. spokenDisclosureDetected: true if the spoken transcript explicitly discloses an ad, sponsorship, or paid partnership (Romanian or English), else false.\n"
    )
    response = await client.aio.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=_TextAuditSchema,
            temperature=0.1,
        ),
    )
    parsed = response.parsed
    if parsed is None:
        parsed = _TextAuditSchema.model_validate_json(response.text)

    cost_usd, in_tok, out_tok = _compute_cost(response.usage_metadata)
    return TextAuditResult(
        sentiment=parsed.sentiment,
        sentiment_evidence=(parsed.sentimentEvidence or "").strip() or f"Detected {parsed.sentiment} tone",
        unsafe_text=bool(parsed.unsafeText) if block_hate_speech else False,
        unsafe_reason=(parsed.unsafeTextReason or "").strip(),
        competitor_mentions=[c.strip() for c in parsed.competitorMentions if c.strip()],
        spoken_disclosure_detected=bool(parsed.spokenDisclosureDetected),
        disclosure_evidence=(parsed.disclosureEvidence or "").strip(),
        cost_usd=cost_usd,
        input_tokens=in_tok,
        output_tokens=out_tok,
    )


async def classify_clip_candidates(
    candidates: List[Dict[str, Any]],
    mode: ClipMode,
    brand_name: Optional[str] = None,
    sponsor_logo_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Classify candidate clip windows into categorical ClipReasonTag + hookText (never numeric scores).

    Each candidate dict can include: windowId, startSec, endSec, transcript, framePaths (List[str|Path]).
    """
    client, model = _get_client()
    contents: List[Any] = []

    if sponsor_logo_path is not None and sponsor_logo_path.exists():
        contents.append(f"Sponsor reference logo for {brand_name or 'brand'}:")
        contents.append(Image.open(sponsor_logo_path).convert("RGB"))

    for cand in candidates:
        win_id = str(cand.get("windowId", "w0"))
        start_s = cand.get("startSec", 0)
        end_s = cand.get("endSec", 0)
        transcript = cand.get("transcript", "")
        contents.append(f"Candidate {win_id} ({start_s}s - {end_s}s). Transcript: {transcript!r}")
        for fp in cand.get("framePaths", [])[:2]:
            p = Path(fp)
            if p.exists():
                contents.append(Image.open(p).convert("RGB"))

    mode_note = (
        f"Mode is SPONSOR (prioritize windows where {brand_name or 'the sponsor'} is visible with reasonTag='SPONSOR_VISIBLE')."
        if mode == "SPONSOR"
        else "Mode is HIGHLIGHTS (pick the strongest concert/event moments)."
    )
    contents.append(
        f"{mode_note} For each candidate windowId, return ONE categorical reasonTag from "
        "[CROWD_PEAK, SPONSOR_VISIBLE, CHORUS_DROP, FIREWORKS, ARTIST_SPEECH, ARTIST_MOMENT, HUMAN_CONNECTION, MEME_POTENTIAL], "
        "a concise title, a punchy 2-6 word opening hookText, and keep=true/false. Do NOT output numeric scores."
    )

    response = await client.aio.models.generate_content(
        model=model,
        contents=contents,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=_ClipClassifySchema,
            temperature=0.2,
        ),
    )
    _compute_cost(response.usage_metadata)
    parsed = response.parsed
    if parsed is None:
        parsed = _ClipClassifySchema.model_validate_json(response.text)

    return [item.model_dump() for item in parsed.items]


async def suggest_tags_llm(
    title: str,
    description: str,
    target_audience: Optional[str] = None,
) -> List[Tag]:
    """Select 2-5 matching campaign tags strictly from contracts.schemas.TAGS."""
    client, model = _get_client()
    prompt = (
        f"Choose 2 to 5 tags that best fit this brand event from ONLY this exact list: {TAGS}.\n"
        f"Title: {title}\n"
        f"Description: {description}\n"
        f"Target audience: {target_audience or 'general'}\n"
    )
    response = await client.aio.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=_SuggestTagsSchema,
            temperature=0.1,
        ),
    )
    _compute_cost(response.usage_metadata)
    parsed = response.parsed
    if parsed is None:
        parsed = _SuggestTagsSchema.model_validate_json(response.text)

    valid: List[Tag] = []
    for raw in parsed.tags:
        norm = raw.strip().lower()
        if norm in TAGS and norm not in valid:
            valid.append(norm)  # type: ignore[arg-type]
    return valid
