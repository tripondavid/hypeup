"""HYPEUP shared contracts (pydantic v2). Keep in sync with types.ts (same names, same fields).

Conventions and glossary: contracts/README.md. Routes: contracts/api.md.
  Money: Decimal in Python, serialized to JSON as a number with at most 2 decimals.
  Dates: timezone-aware datetimes, serialized as ISO 8601 UTC ("2026-12-12T18:30:00Z").
  "Campaign" in code = the "event" a brand creates in the UI. Source video for clipping = "footage".
"""
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, List, Literal, Optional, Tuple, get_args

from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
    PlainSerializer,
    field_validator,
    model_validator,
)

CENT = Decimal("0.01")


def _eur_json(value: Decimal) -> float:
    return float(value.quantize(CENT, rounding=ROUND_HALF_UP))


def _utc_json(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


# Money in EUR: exact Decimal arithmetic in Python, plain JSON number on the wire.
Eur = Annotated[Decimal, Field(ge=0), PlainSerializer(_eur_json, return_type=float, when_used="json")]
IsoDateTime = Annotated[AwareDatetime, PlainSerializer(_utc_json, return_type=str, when_used="json")]


def to_cents(value: Decimal) -> Decimal:
    """Round a money amount to cents (half up). Use for fees and payouts."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


AccountRole = Literal["BRAND", "INFLUENCER", "ADMIN"]  # ADMIN: HypeUp team (team_users table), Platform page only
# NEEDS_REVIEW: no rule failed but at least one could not be checked (provider error); a person decides.
# AWAITING_METRICS: content rules passed; views are re-checked daily until they reach minViews or Submission.metricsDeadline.
AuditStatus = Literal["PENDING", "AUDITING", "AWAITING_METRICS", "VERIFIED", "REJECTED", "NEEDS_REVIEW"]
# MUSIC_ONLY_FALLBACK: no speech found; spoken rules use the caption where allowed (see Pillar II doc).
PipelineMode = Literal["TRANSCRIPT_TARGETED", "MUSIC_ONLY_FALLBACK"]
# WITHDRAWN: the brand took back an offer before the influencer answered (frees its money).
OfferStatus = Literal["PENDING", "ACCEPTED", "DECLINED", "WITHDRAWN"]
CampaignStatus = Literal["OPEN", "CLOSED"]
SocialPlatform = Literal["TIKTOK", "INSTAGRAM"]
LedgerEntryType = Literal["LOCK", "FEE", "RELEASE", "REFUND"]
# Payment state of a VERIFIED submission. AWAITING_BUDGET: passed but the budget is used up; paid after the brand tops up.
PayoutStatus = Literal["PAID", "AWAITING_BUDGET", "LIMIT_REACHED"]
# SKIPPED: rule not required by the brand or not applicable (e.g. no public post yet). ERROR: check could not run.
# WAITING: metrics rule only; views below minViews for now, re-checked until the deadline, then PASSED or FAILED.
RuleResult = Literal["PASSED", "FAILED", "SKIPPED", "ERROR", "WAITING"]
Sentiment = Literal["POSITIVE", "NEUTRAL", "NEGATIVE"]

# Pillar I
ClipMode = Literal["HIGHLIGHTS", "SPONSOR"]
ClipReasonTag = Literal[
    "CROWD_PEAK",
    "SPONSOR_VISIBLE",
    "CHORUS_DROP",
    "FIREWORKS",
    "ARTIST_SPEECH",  # artist speaks to the crowd
    "ARTIST_MOMENT",  # artist enters, leaves, or an emotional moment
    "HUMAN_CONNECTION",  # interaction between people, e.g. mic handed to a fan
    "MEME_POTENTIAL",  # setup and reaction that could be shared as a meme
]
AspectRatio = Literal["9:16", "1:1", "16:9"]
ReframeMethod = Literal["CENTER_CROP", "SUBJECT_CROP", "LOGO_AWARE_CROP", "FIT_BLUR_PAD"]
ClipOrigin = Literal["AI", "MANUAL"]
ClipStatus = Literal["READY", "ANALYZING", "RENDERING", "FAILED"]
ClipVisibility = Literal["PRIVATE_BRAND", "SHARED_WITH_CREATORS"]

# One predefined tag list shared by influencer profiles and events (Pillar III).
# PROVISIONAL contents: edit here and in types.ts together.
Tag = Literal[
    "music", "festival", "nightlife", "concerts", "lifestyle", "fashion", "beauty", "fitness",
    "sports", "food", "travel", "tech", "gaming", "comedy", "students", "family",
]
TAGS: List[str] = list(get_args(Tag))

# One key per Pillar II rule 1.1-1.9; every AuditScorecard has exactly one RuleCheckResult per key.
RuleKey = Literal[
    "metrics_views",  # 1.1 views, likes, comments + engagement ratio
    "spoken_phrase",  # 1.2 required phrase said
    "logo_visibility",  # 1.3 logo / product placement
    "brand_mentions",  # 1.4 brand mentioned n times
    "sentiment",  # 1.5 sentiment
    "disclosure",  # 1.6 says the video is for the campaign
    "brand_safety",  # 1.7 no hate / extremism / banned competitors (video + caption)
    "duration",  # 1.8 clip duration
    "hashtags",  # 1.9 required hashtags in caption
]
RULE_KEYS: List[str] = list(get_args(RuleKey))

Ratio = Annotated[float, Field(ge=0, le=1)]
Pct = Annotated[float, Field(ge=0, le=100)]
Count = Annotated[int, Field(ge=0)]


def _unique(values: List[str], what: str) -> List[str]:
    if len(set(values)) != len(values):
        raise ValueError(f"duplicate {what}")
    return values


class User(BaseModel):
    id: str
    role: AccountRole
    displayName: str
    email: Optional[str] = None
    avatarUrl: Optional[str] = None


class CampaignRules(BaseModel):
    minViews: Optional[Count] = None  # unset = metrics rule SKIPPED
    minEngagementRatio: Optional[Ratio] = None  # unset = not checked
    requiredSpokenPhrase: Optional[str] = None
    targetBrandName: str
    targetProductName: Optional[str] = None  # 1.3 product to match, best effort
    minBrandMentions: Count = 1  # 0 = not required; counted in transcript + caption
    requireLogoVisibility: bool = True
    minLogoAreaPct: Pct = 2.0
    blockNegativeSentiment: bool = True  # passes on POSITIVE or NEUTRAL
    requireCampaignDisclosure: bool = True
    bannedCompetitors: List[str] = []
    blockHateSpeech: bool = True
    minDurationSec: Count = 7
    maxDurationSec: Count = 60
    requiredHashtags: List[str] = []

    @model_validator(mode="after")
    def _durations(self):
        if self.minDurationSec > self.maxDurationSec:
            raise ValueError("minDurationSec must be <= maxDurationSec")
        return self


class EventRule(BaseModel):
    """Another rule of an event: its own checks, price, number of videos and money. Money never moves between rules."""
    id: str
    name: str
    maxVideos: Annotated[int, Field(ge=1)]
    payoutPerVideoEur: Annotated[Eur, Field(gt=0)]  # gross price per video, before the platform fee
    budgetEur: Eur  # maxVideos x payoutPerVideoEur at creation, plus top-ups of this rule
    escrowRemainingEur: Eur  # 0..budgetEur, not yet paid out
    committedEur: Eur = Decimal("0")  # held for this rule's PENDING/ACCEPTED offers not yet paid
    rules: CampaignRules


class Campaign(BaseModel):
    """The "event" a brand creates (Pillar III). Only BRAND accounts create them."""
    id: str
    brandId: str  # User.id of the owning brand
    orgName: str
    logoUrl: str
    coverUrl: Optional[str] = None  # banner chosen by the brand; None = the web shows a default picture
    title: str
    description: str
    websiteUrl: str
    targetAudience: Optional[str] = None
    tags: List[Tag]
    status: CampaignStatus = "OPEN"
    budgetEur: Eur  # everything the brand paid in, over all rules: maxVideos x payoutPerVideoEur at creation, plus top-ups
    escrowRemainingEur: Eur  # 0..budgetEur, not yet paid out
    committedEur: Eur = Decimal("0")  # held for PENDING/ACCEPTED offers not yet paid; free = escrowRemaining - committed
    maxVideos: Annotated[int, Field(ge=1)]
    maxVideosPerInfluencer: Annotated[int, Field(ge=1)] = 1  # enforced when a submission is VERIFIED
    payoutPerVideoEur: Annotated[Eur, Field(gt=0)]  # gross price per video, before the platform fee
    rules: CampaignRules
    ruleName: Optional[str] = None  # maxVideos, payoutPerVideoEur and rules above are the first rule's; this is its name
    extraRules: List[EventRule] = []  # the event's other rules; the first rule's money = the event's totals minus theirs
    createdAt: IsoDateTime
    endsAt: IsoDateTime  # no new submissions or offers after it; then CLOSED and unused budget refunded

    _tags = field_validator("tags")(lambda cls, v: _unique(v, "tags"))

    @model_validator(mode="after")
    def _money(self):
        if self.escrowRemainingEur > self.budgetEur:
            raise ValueError("escrowRemainingEur cannot exceed budgetEur")
        if self.committedEur > self.escrowRemainingEur:
            raise ValueError("committedEur cannot exceed escrowRemainingEur")
        if self.endsAt <= self.createdAt:
            raise ValueError("endsAt must be after createdAt")
        if self.maxVideosPerInfluencer > self.maxVideos:
            raise ValueError("maxVideosPerInfluencer cannot exceed maxVideos")
        return self


class Influencer(BaseModel):
    """One profile per platform account; (platform, handle) is unique."""
    id: str
    userId: str  # User.id of the influencer account
    handle: str
    platform: SocialPlatform
    zone: str  # city
    tags: List[Tag]
    followers: Count
    avgViews: Count
    engagementRatio: Ratio
    avatarUrl: str
    walletBalanceEur: Eur = Decimal("0")  # simulated payouts received (net of fee)

    _tags = field_validator("tags")(lambda cls, v: _unique(v, "tags"))


class BlindOffer(BaseModel):
    """Brand -> chosen influencer: offeredPayoutEur for each of videoCount videos.

    An accepted offer's price replaces payoutPerVideoEur for submissions that reference it. Sending it is the brand's
    approval of the price: refused (BUDGET_EXHAUSTED) if offeredPayoutEur x videoCount exceeds the free budget,
    otherwise added to Campaign.committedEur until paid, declined, or the event ends. The influencer may upload
    several videos for it in parallel; the first ones that pass are paid until videosPaid == videoCount (complete;
    later videos get payoutStatus LIMIT_REACHED). Status stays ACCEPTED when complete.
    """
    id: str
    campaignId: str
    influencerId: str
    influencerHandle: str  # display only
    offeredPayoutEur: Annotated[Eur, Field(gt=0)]  # gross per video, before the platform fee
    message: str
    status: OfferStatus
    createdAt: IsoDateTime
    videoCount: Annotated[int, Field(ge=1)] = 1  # videos the offer pays for
    ruleId: Optional[str] = None  # EventRule the offer is for and paid from; absent = the event's first rule
    videosPaid: Count = 0  # complete when videosPaid == videoCount

    @model_validator(mode="after")
    def _videos(self):
        if self.videosPaid > self.videoCount:
            raise ValueError("videosPaid cannot exceed videoCount")
        if self.videosPaid and self.status != "ACCEPTED":
            raise ValueError("only an ACCEPTED offer can have paid videos")
        return self


def _validate_box2d(v: Tuple[int, int, int, int]) -> Tuple[int, int, int, int]:
    ymin, xmin, ymax, xmax = v
    if not all(0 <= c <= 1000 for c in v):
        raise ValueError("box2d values must be within 0..1000")
    if ymin >= ymax or xmin >= xmax:
        raise ValueError("box2d must be [ymin, xmin, ymax, xmax] with min < max")
    return v


class LogoDetection(BaseModel):
    label: str
    isCompetitor: bool
    confidence: Ratio
    box2d: Tuple[int, int, int, int]  # [ymin, xmin, ymax, xmax] in 0..1000, min < max
    screenAreaPct: Pct

    @field_validator("box2d")
    @classmethod
    def _box(cls, v):
        return _validate_box2d(v)


class AuditedFrame(BaseModel):
    timestampSec: Annotated[float, Field(ge=0)]
    imageUrl: str
    detections: List[LogoDetection]


class RuleCheckResult(BaseModel):
    ruleKey: RuleKey
    label: str
    result: RuleResult
    evidence: str


class Submission(BaseModel):
    """What an influencer sends to a campaign (Pillar II, requirement 2)."""
    id: str
    campaignId: str
    influencerId: str
    offerId: Optional[str] = None  # accepted BlindOffer this video fulfils
    ruleId: Optional[str] = None  # EventRule the video was made for; absent = the event's first rule
    platform: SocialPlatform
    videoUrl: str
    postUrl: Optional[str] = None  # absent = metrics rule SKIPPED
    caption: str  # checked by rules 1.4, 1.6, 1.7 and 1.9
    submittedAt: IsoDateTime
    status: AuditStatus
    metricsDeadline: Optional[IsoDateTime] = None  # while AWAITING_METRICS: min(submittedAt + METRICS_RECHECK_MAX_DAYS, endsAt)
    payoutStatus: Optional[PayoutStatus] = None  # set once VERIFIED

    @model_validator(mode="after")
    def _states(self):
        if self.status == "AWAITING_METRICS" and self.metricsDeadline is None:
            raise ValueError("AWAITING_METRICS needs metricsDeadline")
        if self.payoutStatus is not None and self.status != "VERIFIED":
            raise ValueError("payoutStatus is only set on a VERIFIED submission")
        return self


class PostMetrics(BaseModel):
    views: Optional[Count] = None  # None = unknown (raw upload, no public post yet)
    likes: Optional[Count] = None  # None = hidden by the creator (Instagram returns -1)
    comments: Optional[Count] = None
    durationSec: Annotated[float, Field(ge=0)]
    engagementRatio: Optional[Annotated[float, Field(ge=0)]] = None  # None when views is None or 0
    fraudSuspected: bool
    measuredAt: Optional[IsoDateTime] = None  # when the numbers were scraped; absent for a raw upload

    @field_validator("likes", mode="before")
    @classmethod
    def _hidden_likes(cls, v):
        return None if v == -1 else v

    @model_validator(mode="after")
    def _ratio(self):
        if not self.views and self.engagementRatio is not None:
            raise ValueError("engagementRatio must be null when views is null or 0")
        return self


def decide_status(results: List[RuleResult]) -> AuditStatus:
    """Any FAILED -> REJECTED; otherwise any ERROR -> NEEDS_REVIEW; otherwise any WAITING -> AWAITING_METRICS; otherwise VERIFIED."""
    if "FAILED" in results:
        return "REJECTED"
    if "ERROR" in results:
        return "NEEDS_REVIEW"
    if "WAITING" in results:
        return "AWAITING_METRICS"
    return "VERIFIED"


def emv_eur(platform: str, views: Optional[int], likes: Optional[int], comments: Optional[int]) -> Decimal:
    """Earned media value: views/1000 x CPM (EUR 6 TikTok, EUR 9 Instagram) + likes x 0.10 + comments x 1.00."""
    cpm = Decimal("6") if platform == "TIKTOK" else Decimal("9")
    value = Decimal(views or 0) / 1000 * cpm + Decimal(likes or 0) * Decimal("0.10") + Decimal(comments or 0)
    return to_cents(value)


def _check_rule_set(checks: List[RuleCheckResult]) -> None:
    keys = [c.ruleKey for c in checks]
    if sorted(keys) != sorted(RULE_KEYS):
        missing = sorted(set(RULE_KEYS) - set(keys))
        dupes = sorted({k for k in keys if keys.count(k) > 1})
        raise ValueError(f"need exactly one result per rule key; missing={missing} duplicates={dupes}")
    waiting = [c.ruleKey for c in checks if c.result == "WAITING" and c.ruleKey != "metrics_views"]
    if waiting:
        raise ValueError(f"only metrics_views can be WAITING, got {waiting}")


class AuditScorecard(BaseModel):
    """Decision: any FAILED -> REJECTED; otherwise any ERROR -> NEEDS_REVIEW; otherwise any WAITING -> AWAITING_METRICS; otherwise VERIFIED."""
    submissionId: str
    campaignId: str
    influencerId: str
    influencerHandle: str  # display only
    platform: SocialPlatform
    videoUrl: str
    caption: str
    status: AuditStatus
    pipelineMode: PipelineMode
    metrics: PostMetrics
    transcript: str
    sentiment: Sentiment
    ruleChecks: List[RuleCheckResult]
    auditedFrames: List[AuditedFrame]
    avgLogoAreaPct: Pct
    emvEur: Eur
    payoutGrossEur: Eur  # taken from escrow; 0 unless VERIFIED and paid (see Submission.payoutStatus)
    feeEur: Eur  # platform commission, charged only on a released payout
    payoutReleasedEur: Eur  # net to the influencer = payoutGrossEur - feeEur
    auditCostUsd: Annotated[float, Field(ge=0)]
    latencyMs: Count
    auditedAt: IsoDateTime

    @model_validator(mode="after")
    def _consistency(self):
        _check_rule_set(self.ruleChecks)
        if self.status in ("AWAITING_METRICS", "VERIFIED", "REJECTED", "NEEDS_REVIEW"):
            expected = decide_status([c.result for c in self.ruleChecks])
            if self.status != expected:
                raise ValueError(f"status {self.status} contradicts rule results (expected {expected})")
        if self.payoutGrossEur != self.feeEur + self.payoutReleasedEur:
            raise ValueError("payoutGrossEur must equal feeEur + payoutReleasedEur")
        if self.status != "VERIFIED" and self.payoutGrossEur != 0:
            raise ValueError("only a VERIFIED submission can release a payout")
        return self


class Footage(BaseModel):
    """Source recording uploaded for clipping (Pillar I)."""
    id: str
    campaignId: str
    videoUrl: str
    durationSec: Annotated[float, Field(gt=0)]
    uploadedAt: IsoDateTime


class TranscriptWord(BaseModel):
    """Word-level timestamp relative to clip startSec."""
    word: str
    start: Annotated[float, Field(ge=0)]
    end: Annotated[float, Field(ge=0)]
    confidence: Ratio = 1.0


class TrackedDetection(BaseModel):
    """Logo/brand detection associated with a persistent trackId in source 0..1000 coords."""
    trackId: Annotated[int, Field(ge=1)]
    label: str
    isCompetitor: bool = False
    confidence: Ratio
    box2d: Tuple[int, int, int, int]
    screenAreaPct: Pct

    @field_validator("box2d")
    @classmethod
    def _box(cls, v):
        return _validate_box2d(v)


class TrackedBoxSample(BaseModel):
    """Frame sample of tracked brand/competitor boxes at clip-relative tSec."""
    tSec: Annotated[float, Field(ge=0)]
    detections: List[TrackedDetection] = Field(default_factory=list)


class CropKeyframe(BaseModel):
    """Source-pixel crop window at clip-relative tSec."""
    tSec: Annotated[float, Field(ge=0)]
    x: Annotated[float, Field(ge=0)]
    y: Annotated[float, Field(ge=0)]
    w: Annotated[float, Field(gt=0)]
    h: Annotated[float, Field(gt=0)]


class ReframeGeometry(BaseModel):
    """Exact source-to-output geometry so frontend X-Ray Canvas aligns boxes without drift."""
    srcWidth: Annotated[int, Field(gt=0)]
    srcHeight: Annotated[int, Field(gt=0)]
    dstWidth: Annotated[int, Field(gt=0)]
    dstHeight: Annotated[int, Field(gt=0)]
    method: ReframeMethod
    cropTrack: List[CropKeyframe] = Field(default_factory=list)


# How long a clip may be, in seconds.
MIN_CLIP_SEC = 0.5
MAX_CLIP_SEC = 60.0


class EventClip(BaseModel):
    id: str
    campaignId: str
    footageId: str
    title: str
    mode: ClipMode
    reasonTag: ClipReasonTag
    startSec: Annotated[float, Field(ge=0)]  # in the footage; endSec - startSec is 0.5..60 (AI picks 7..15)
    endSec: float
    # Hook (P I sheet item 5, "hooks at the beginning"): a short text burned over the first 1-3 s of the clip,
    # e.g. "Wait for the drop", so viewers stop scrolling. The AI suggests it, the user can edit it
    # (PATCH /clips/{id} re-renders), FFmpeg drawtext renders it. None = no hook.
    hookText: Optional[str] = None
    reason: Optional[str] = None  # one sentence for the user: why this moment was picked. None = not known
    # The spoken phrase this clip was cut for (live phrase search: one clip per time it was said). None = picked by
    # `mode` alone. Lets the web say why two clips cover the same moment: one for the phrase, one for Highlights.
    phrase: Optional[str] = None
    aspectRatio: AspectRatio = "9:16"
    reframe: ReframeMethod
    clipUrl: str
    origin: ClipOrigin = "AI"
    status: ClipStatus = "READY"
    visibility: ClipVisibility = "SHARED_WITH_CREATORS"
    transcriptSnippet: Optional[str] = None
    transcriptWords: List[TranscriptWord] = Field(default_factory=list)
    trackedBoxes: List[TrackedBoxSample] = Field(default_factory=list)
    reframeGeometry: Optional[ReframeGeometry] = None

    @model_validator(mode="after")
    def _length(self):
        length = self.endSec - self.startSec
        if not MIN_CLIP_SEC - 0.05 <= length <= MAX_CLIP_SEC + 0.05:
            raise ValueError(f"clip length {length:.2f}s must be {MIN_CLIP_SEC:g}..{MAX_CLIP_SEC:g}s")
        return self


class OrganicLead(BaseModel):
    """An existing post that already promotes the brand (Pillar II popular clips check), found for one campaign."""
    id: str
    campaignId: str
    handle: str
    platform: SocialPlatform
    videoUrl: str
    views: Count
    likes: Optional[Count] = None  # None = hidden
    comments: Count
    ruleChecks: List[RuleCheckResult]  # the campaign's rules run on this post
    estimatedMissedEur: Eur  # EMV of the post, same formula as AuditScorecard.emvEur
    suggestedInviteText: str
    foundAt: IsoDateTime

    @field_validator("likes", mode="before")
    @classmethod
    def _hidden_likes(cls, v):
        return None if v == -1 else v

    @model_validator(mode="after")
    def _rules(self):
        _check_rule_set(self.ruleChecks)
        return self


class LedgerEntry(BaseModel):
    """Simulated held-funds ledger row (Pillar II).

    LOCK: budget paid by the brand and held when the campaign is created; a top-up writes another LOCK.
    RELEASE: net payout to the influencer when a submission is VERIFIED (at most one per submission).
    FEE: platform commission on that payout, same submission; only charged when a video is accomplished.
    REFUND: unused budget returned to the brand when the campaign closes (no fee on it).
    """
    id: str
    campaignId: str
    submissionId: Optional[str] = None  # RELEASE and FEE
    influencerId: Optional[str] = None  # RELEASE only
    type: LedgerEntryType
    amountEur: Annotated[Eur, Field(gt=0)]
    createdAt: IsoDateTime

    @model_validator(mode="after")
    def _links(self):
        if self.type in ("RELEASE", "FEE") and not self.submissionId:
            raise ValueError(f"{self.type} needs submissionId")
        if self.type == "RELEASE" and not self.influencerId:
            raise ValueError("RELEASE needs influencerId")
        return self


class RejectionReason(BaseModel):
    label: str  # the failed rule's label, e.g. "Brand mentions"
    count: Count  # rejected videos that failed it


class EventResults(BaseModel):
    """What an event achieved so far, for the brand (GET /campaigns/{id}/results). All from stored data; no network.

    Money: spent = RELEASE + FEE; held = still in the event (part may be set aside for offers); returned = REFUND.
    blockedEur: the price of videos that were rejected, i.e. money the rule checks kept from paying for them.
    Views and EMV come from paid videos' scorecards; they are only as real as the metrics source (cache in the demo).
    """
    campaignId: Optional[str] = None  # None in BrandAnalytics.totals (all the brand's events)
    title: Optional[str] = None  # the event's title; None in totals
    videosReceived: Count
    videosPaid: Count
    videosRejected: Count
    videosWaiting: Count  # checking, waiting for views or review, or passed but not paid yet (budget or limit)
    creators: Count  # different influencers who sent at least one video
    budgetEur: Eur  # every LOCK: the starting budget plus top-ups
    spentEur: Eur
    heldEur: Eur
    returnedEur: Eur
    costPerPaidVideoEur: Optional[Eur] = None  # None until a video is paid
    blockedEur: Eur
    topRejectionReasons: List[RejectionReason]  # most common first, at most 3
    avgCheckSec: Optional[float] = None  # mean time of a rule check; None before the first check
    views: Optional[Count] = None  # paid videos with known views; None when none are known
    emvEur: Eur  # earned media value of paid videos (emv_eur)
    emvPerEuroSpent: Optional[float] = None  # emvEur / spentEur, 2 decimals; None until something is spent and views are known
    costPer1000ViewsEur: Optional[Eur] = None  # spentEur per 1,000 known views
    recordings: Count  # footage uploaded to the event
    clips: Count


class TimelinePoint(BaseModel):
    """One day on the Analytics charts. Video counts are by the day the video was sent, with its current outcome."""
    date: str  # YYYY-MM-DD (UTC)
    videos: Count  # received (brand) or sent (influencer) that day
    paid: Count
    rejected: Count
    waiting: Count
    amountEur: Eur  # brand: spent that day (payouts + fees); influencer: earned that day (net)


class TagCount(BaseModel):
    tag: Tag
    events: Count  # events that use the tag
    creators: Count  # creator profiles with the tag


class PlatformCount(BaseModel):
    platform: SocialPlatform
    creators: Count
    videos: Count  # videos received from that platform


class DataInventory(BaseModel):
    """What HypeUp stores, counted. The "quantify our data" view for the team."""
    accounts: Count  # brand and influencer accounts
    creatorProfiles: Count
    events: Count
    offers: Count
    videos: Count
    scorecards: Count  # one per checked video: every rule result, metrics, frames
    transcripts: Count  # scorecards with a spoken transcript
    recordings: Count
    clips: Count
    ledgerRows: Count
    storageMb: float  # uploaded and generated media on disk


class CreatorRank(BaseModel):
    influencerId: str
    handle: str
    platform: SocialPlatform
    videosSent: Count
    videosPaid: Count
    earnedEur: Eur  # net, in the period
    passRatePct: Optional[float] = None


class BrandRank(BaseModel):
    brandId: str
    name: str
    events: Count
    videosPaid: Count
    spentEur: Eur  # payouts + fees in the period


class EventRank(BaseModel):
    campaignId: str
    title: str
    brandName: str
    videosReceived: Count
    videosPaid: Count
    spentEur: Eur


class UnitEconomics(BaseModel):
    """What the AI checks cost against what HypeUp earns, in the period. AI cost is in USD (as the providers bill it);
    fees are in EUR. They are shown side by side, not converted."""
    checks: Count  # videos checked by the AI (scorecards)
    aiCostUsd: float  # sum of AuditScorecard.auditCostUsd
    aiCostPerCheckUsd: Optional[float] = None
    aiCostPerPaidVideoUsd: Optional[float] = None  # every check (also rejected ones) divided by paid videos
    feePerPaidVideoEur: Optional[Eur] = None  # platform fee earned per paid video
    checksPerPaidVideo: Optional[float] = None  # how many videos are checked for each one that gets paid


class MarketplaceFunnel(BaseModel):
    """From events to paid videos, in the period, and the money that moved through HypeUp."""
    events: Count  # events (all, or created in the period)
    eventsWithVideos: Count
    videosReceived: Count
    videosPassed: Count  # passed every rule (VERIFIED), paid or not yet
    videosPaid: Count
    gmvEur: Eur  # gross merchandise value: everything brands paid out for videos (payouts + fees)
    takeRatePct: Optional[float] = None  # fees / GMV
    medianHoursToFirstVideo: Optional[float] = None  # event created -> first video, for events with videos


class DataCoverage(BaseModel):
    """How complete and trustworthy the data is, and how much of it creators agreed to share. Percentages 0..100."""
    creators: Count
    verifiedCreators: Count  # connected TikTok or YouTube (and were told brands see these numbers)
    verifiedPct: Optional[float] = None
    videosChecked: Count
    withMeasuredViewsPct: Optional[float] = None  # checked videos with view numbers (post link or connected account)
    withTranscriptPct: Optional[float] = None  # checked videos with spoken words
    clips: Count
    clipsWithTranscriptPct: Optional[float] = None
    creatorsWithTagsPct: Optional[float] = None  # profiles complete enough for matching


class BenchmarkRow(BaseModel):
    """Market numbers for one segment (a niche tag, a city or a platform), from paid and checked videos in the period.
    Privacy floor: a segment with fewer than `PlatformAnalytics.benchmarkMinCreators` creators is `hidden` and carries
    no numbers, so no single creator's price or results can be read from it."""
    dimension: Literal["TAG", "CITY", "PLATFORM"]
    segment: str  # e.g. "nightlife", "Bucharest", "TIKTOK"
    hidden: bool = False
    creators: Optional[Count] = None  # creators with videos in the segment (absent when hidden)
    videos: Optional[Count] = None
    passRatePct: Optional[float] = None  # passed / (passed + rejected)
    medianCostPerPaidVideoEur: Optional[Eur] = None  # what brands paid per video, fee included
    avgViews: Optional[Count] = None  # paid videos with measured views
    costPer1000ViewsEur: Optional[Eur] = None
    topRejectionReason: Optional[str] = None


class PlatformAnalytics(BaseModel):
    """GET /platform/analytics?days= (HypeUp team only). Same period rule as the other Analytics pages."""
    brands: Count
    creators: Count
    events: Count
    openEvents: Count
    videosReceived: Count
    videosPaid: Count
    videosRejected: Count
    videosWaiting: Count
    passRatePct: Optional[float] = None  # passed / (passed + rejected)
    avgCheckSec: Optional[float] = None
    budgetEur: Eur  # every budget and top-up brands put in (all time)
    heldEur: Eur  # still held in open and closed events
    paidToCreatorsEur: Eur  # RELEASE in the period
    feesEur: Eur  # platform revenue in the period (FEE)
    refundedEur: Eur  # returned to brands (all time)
    clips: Count
    recordings: Count
    topRejectionReasons: List[RejectionReason]
    topTags: List[TagCount]  # most used first, at most 6
    platforms: List[PlatformCount]
    data: DataInventory
    timeline: List["TimelinePoint"]  # amountEur = platform fees that day
    topCreators: List[CreatorRank] = Field(default_factory=list)  # by earnings, then paid videos; at most 5
    topBrands: List[BrandRank] = Field(default_factory=list)  # by spend; at most 5
    topEvents: List[EventRank] = Field(default_factory=list)  # by paid videos, then received; at most 5
    economics: Optional[UnitEconomics] = None
    funnel: Optional[MarketplaceFunnel] = None
    coverage: Optional[DataCoverage] = None
    benchmarks: List[BenchmarkRow] = Field(default_factory=list)  # every segment with videos in the period
    benchmarkMinCreators: Count = 5  # privacy floor for showing a segment's numbers


class BrandAnalytics(BaseModel):
    """The brand's Analytics page (GET /brands/me/analytics?days=&campaignId=).

    Filters: days (7, 30 or 90; absent = all time) limits videos, payouts and the timeline to that period; campaignId
    limits everything to one event. Budget, held and returned are always the current amounts.
    """
    totals: EventResults
    events: List[EventResults]  # newest event first
    timeline: List[TimelinePoint]  # one point per day, oldest first


class InfluencerEventAnalytics(BaseModel):
    campaignId: str
    title: str
    videosSent: Count
    videosPaid: Count
    videosRejected: Count
    earnedEur: Eur  # net, after the platform fee


class InfluencerAnalytics(BaseModel):
    """The influencer's Analytics page (GET /influencers/me/analytics). From stored data only."""
    earnedEur: Eur  # every RELEASE to this influencer (net of fee)
    videosSent: Count
    videosPaid: Count
    videosRejected: Count
    videosWaiting: Count  # checking, waiting for views or review, or passed but not paid yet
    videosAwaitingBudget: Count  # passed; paid when the brand adds budget
    passRatePct: Optional[float] = None  # passed / (passed + rejected), 0..100, 1 decimal; None before any decision
    avgEarnedPerPaidVideoEur: Optional[Eur] = None
    topRejectionReasons: List[RejectionReason]  # what to fix, most common first, at most 3
    views: Optional[Count] = None  # paid videos with known views
    emvEur: Eur  # earned media value of paid videos
    events: List[InfluencerEventAnalytics]  # events with at least one video, most recent video first
    timeline: List[TimelinePoint]  # one point per day, oldest first (same days/campaignId filters as the brand page)


class VerifiedAccount(BaseModel):
    """A social account the creator connected with OAuth (fork): the handle and audience come from the platform itself."""
    platform: Literal["TIKTOK", "YOUTUBE"]
    handle: str  # "@name"
    audience: Optional[Count] = None  # TikTok followers or YouTube subscribers; None when the platform hides it


class SuggestedInfluencer(BaseModel):
    influencer: Influencer
    score: Ratio
    reasons: List[str]  # e.g. ["3 of 4 tags", "Bucharest", "6.1% engagement"]
    verified: List[VerifiedAccount] = Field(default_factory=list)  # connected TikTok / YouTube, shown to brands


class PriceRange(BaseModel):
    """The middle half of what several other brands paid per video. Only given with enough events or offers behind it."""
    lowEur: Eur
    highEur: Eur
    samples: Count  # events or accepted offers
    brands: Count


class MarketPrice(BaseModel):
    """Published typical prices for one video, in US dollars, mostly US deals (apps/api/hypeup_api/prices.py)."""
    offerUsd: Count
    askUsd: Count


class CreatorPrices(BaseModel):
    """Prices for creators of one size."""
    minFollowers: Count
    maxFollowers: Optional[Count] = None  # unset = no upper limit
    accepted: Optional[PriceRange] = None  # offers these creators accepted in the niche
    market: MarketPrice


class PriceGuide(BaseModel):
    niche: Optional[Tag] = None  # the tag compared with; unset = not enough events from other brands
    events: Optional[PriceRange] = None
    creators: List[CreatorPrices]  # smallest first
