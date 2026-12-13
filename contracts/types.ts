// HYPEUP shared contracts. Keep in sync with schemas.py (same names, same fields).
// Conventions and glossary: contracts/README.md. Routes: contracts/api.md.
//   Money: EUR as a JSON number with at most 2 decimals; the api computes it with Python Decimal.
//   Dates: ISO 8601 UTC strings, e.g. "2026-12-12T18:30:00Z".
//   "Campaign" in code = the "event" a brand creates in the UI. Source video for clipping = "footage".

export type IsoDateTime = string;
export type Eur = number;

export type AccountRole = 'BRAND' | 'INFLUENCER' | 'ADMIN'; // ADMIN: HypeUp team, Platform page only
// NEEDS_REVIEW: no rule failed but at least one could not be checked (provider error); a person decides.
// AWAITING_METRICS: content rules passed; views are re-checked daily until they reach minViews or Submission.metricsDeadline.
export type AuditStatus = 'PENDING' | 'AUDITING' | 'AWAITING_METRICS' | 'VERIFIED' | 'REJECTED' | 'NEEDS_REVIEW';
// MUSIC_ONLY_FALLBACK: no speech found; spoken rules use the caption where allowed (see Pillar II doc).
export type PipelineMode = 'TRANSCRIPT_TARGETED' | 'MUSIC_ONLY_FALLBACK';
// WITHDRAWN: the brand took back an offer before the influencer answered (frees its money).
export type OfferStatus = 'PENDING' | 'ACCEPTED' | 'DECLINED' | 'WITHDRAWN';
export type CampaignStatus = 'OPEN' | 'CLOSED';
export type SocialPlatform = 'TIKTOK' | 'INSTAGRAM';
export type LedgerEntryType = 'LOCK' | 'FEE' | 'RELEASE' | 'REFUND';
// Payment state of a VERIFIED submission. AWAITING_BUDGET: passed but the event's budget is used up; paid after the brand tops up.
export type PayoutStatus = 'PAID' | 'AWAITING_BUDGET' | 'LIMIT_REACHED';
// SKIPPED: rule not required by the brand or not applicable (e.g. no public post yet). ERROR: check could not run.
// WAITING: metrics rule only; views below minViews for now, re-checked until the deadline, then PASSED or FAILED.
export type RuleResult = 'PASSED' | 'FAILED' | 'SKIPPED' | 'ERROR' | 'WAITING';
export type Sentiment = 'POSITIVE' | 'NEUTRAL' | 'NEGATIVE';

// Pillar I
export type ClipMode = 'HIGHLIGHTS' | 'SPONSOR';
export type ClipReasonTag =
  | 'CROWD_PEAK'
  | 'SPONSOR_VISIBLE'
  | 'CHORUS_DROP'
  | 'FIREWORKS'
  | 'ARTIST_SPEECH'     // artist speaks to the crowd
  | 'ARTIST_MOMENT'     // artist enters, leaves, or an emotional moment
  | 'HUMAN_CONNECTION'  // interaction between people, e.g. mic handed to a fan
  | 'MEME_POTENTIAL';   // setup and reaction that could be shared as a meme
export type AspectRatio = '9:16' | '1:1' | '16:9';
export type ReframeMethod = 'CENTER_CROP' | 'SUBJECT_CROP' | 'LOGO_AWARE_CROP' | 'FIT_BLUR_PAD';
export type ClipOrigin = 'AI' | 'MANUAL';
export type ClipStatus = 'READY' | 'ANALYZING' | 'RENDERING' | 'FAILED';
export type ClipVisibility = 'PRIVATE_BRAND' | 'SHARED_WITH_CREATORS';

// One predefined tag list shared by influencer profiles and events (Pillar III).
// PROVISIONAL contents: edit here and in schemas.py together.
export const TAGS = [
  'music', 'festival', 'nightlife', 'concerts', 'lifestyle', 'fashion', 'beauty', 'fitness',
  'sports', 'food', 'travel', 'tech', 'gaming', 'comedy', 'students', 'family',
] as const;
export type Tag = (typeof TAGS)[number];

// One key per Pillar II rule 1.1–1.9; every AuditScorecard has exactly one RuleCheckResult per key.
export const RULE_KEYS = [
  'metrics_views',   // 1.1 views, likes, comments + engagement ratio
  'spoken_phrase',   // 1.2 required phrase said
  'logo_visibility', // 1.3 logo / product placement
  'brand_mentions',  // 1.4 brand mentioned n times
  'sentiment',       // 1.5 sentiment
  'disclosure',      // 1.6 says the video is for the campaign
  'brand_safety',    // 1.7 no hate / extremism / banned competitors (video + caption)
  'duration',        // 1.8 clip duration
  'hashtags',        // 1.9 required hashtags in caption
] as const;
export type RuleKey = (typeof RULE_KEYS)[number];

export interface User {
  id: string;
  role: AccountRole;
  displayName: string;
  email?: string;
  avatarUrl?: string;
}

export interface CampaignRules {
  minViews?: number; // unset = metrics rule SKIPPED
  minEngagementRatio?: number; // 0..1, (likes + comments) / views anti-fraud floor; unset = not checked
  requiredSpokenPhrase?: string;
  targetBrandName: string;
  targetProductName?: string; // 1.3 product to match, best effort
  minBrandMentions: number; // 0 = not required; counted in transcript + caption
  requireLogoVisibility: boolean;
  minLogoAreaPct: number; // 0..100
  blockNegativeSentiment: boolean; // passes on POSITIVE or NEUTRAL
  requireCampaignDisclosure: boolean;
  bannedCompetitors: string[];
  blockHateSpeech: boolean;
  minDurationSec: number; // <= maxDurationSec
  maxDurationSec: number;
  requiredHashtags: string[];
}

// The "event" a brand creates (Pillar III). Only BRAND accounts create them.
/** Another rule of an event: its own checks, price, number of videos and money. Money never moves between rules. */
export interface EventRule {
  id: string;
  name: string;
  maxVideos: number;
  payoutPerVideoEur: Eur; // gross price per video, before the platform fee
  budgetEur: Eur; // maxVideos × payoutPerVideoEur at creation, plus top-ups of this rule
  escrowRemainingEur: Eur; // 0..budgetEur, not yet paid out
  committedEur: Eur; // held for this rule's PENDING/ACCEPTED offers not yet paid
  rules: CampaignRules;
}

export interface Campaign {
  id: string;
  brandId: string; // User.id of the owning brand
  orgName: string;
  logoUrl: string;
  coverUrl?: string; // banner chosen by the brand; absent = the web shows a default picture
  title: string;
  description: string;
  websiteUrl: string;
  targetAudience?: string;
  tags: Tag[];
  status: CampaignStatus;
  budgetEur: Eur; // everything the brand paid in, over all rules: maxVideos × payoutPerVideoEur at creation, plus top-ups; fee comes out of each payout
  escrowRemainingEur: Eur; // 0..budgetEur, not yet paid out
  committedEur: Eur; // 0..escrowRemainingEur, held for PENDING/ACCEPTED offers not yet paid; free budget = escrowRemainingEur − committedEur
  maxVideos: number;
  maxVideosPerInfluencer: number; // 1..maxVideos; enforced when a submission is VERIFIED
  payoutPerVideoEur: Eur; // gross price per video, before the platform fee
  rules: CampaignRules;
  ruleName?: string; // maxVideos, payoutPerVideoEur and rules above are the first rule's; this is its name
  extraRules?: EventRule[]; // the event's other rules; the first rule's money = the event's totals − theirs
  createdAt: IsoDateTime;
  endsAt: IsoDateTime; // after createdAt; no new submissions or offers after it, then CLOSED and unused budget refunded
}

// One profile per platform account; (platform, handle) is unique.
export interface Influencer {
  id: string;
  userId: string; // User.id of the influencer account
  handle: string;
  platform: SocialPlatform;
  zone: string; // city
  tags: Tag[];
  followers: number;
  avgViews: number;
  engagementRatio: number; // 0..1
  avatarUrl: string;
  walletBalanceEur: Eur; // simulated payouts received (net of fee)
}

// Brand → chosen influencer: offeredPayoutEur for each of videoCount videos. An accepted offer's price replaces
// payoutPerVideoEur for submissions that reference it. Sending it is the brand's approval of the price: refused
// (BUDGET_EXHAUSTED) if offeredPayoutEur × videoCount exceeds the free budget, otherwise added to
// Campaign.committedEur until paid, declined, or the event ends. The influencer may upload several videos for it in
// parallel; the first ones that pass are paid until videosPaid = videoCount (the offer is then complete; later videos
// get payoutStatus LIMIT_REACHED). Status stays ACCEPTED when complete.
export interface BlindOffer {
  id: string;
  campaignId: string;
  influencerId: string;
  influencerHandle: string; // display only
  offeredPayoutEur: Eur; // gross per video, before the platform fee
  message: string;
  status: OfferStatus;
  createdAt: IsoDateTime;
  videoCount?: number; // videos the offer pays for; absent = 1
  ruleId?: string; // EventRule the offer is for and paid from; absent = the event's first rule
  videosPaid?: number; // 0..videoCount; absent = 0. Complete when videosPaid === videoCount
}

export interface LogoDetection {
  label: string;
  isCompetitor: boolean;
  confidence: number; // 0..1
  box2d: [number, number, number, number]; // [ymin, xmin, ymax, xmax] normalized 0..1000, min < max
  screenAreaPct: number; // 0..100
}

export interface AuditedFrame {
  timestampSec: number;
  imageUrl: string;
  detections: LogoDetection[];
}

export interface RuleCheckResult {
  ruleKey: RuleKey;
  label: string;
  result: RuleResult;
  evidence: string;
}

// What an influencer sends to a campaign (Pillar II, requirement 2).
export interface Submission {
  id: string;
  campaignId: string;
  influencerId: string;
  offerId?: string; // accepted BlindOffer this video fulfils
  ruleId?: string; // EventRule the video was made for; absent = the event's first rule
  platform: SocialPlatform;
  videoUrl: string;
  postUrl?: string; // public TikTok/Instagram post, used for metrics; absent = metrics rule SKIPPED
  caption: string; // checked by rules 1.4, 1.6, 1.7 and 1.9
  submittedAt: IsoDateTime;
  status: AuditStatus;
  metricsDeadline?: IsoDateTime; // set while AWAITING_METRICS: min(submittedAt + METRICS_RECHECK_MAX_DAYS, Campaign.endsAt)
  payoutStatus?: PayoutStatus; // set once VERIFIED
}

export interface PostMetrics {
  views: number | null; // null = unknown (raw upload, no public post yet)
  likes: number | null; // null = hidden by the creator (Instagram returns -1)
  comments: number | null;
  durationSec: number;
  engagementRatio: number | null; // null when views is null or 0; uses comments only when likes are hidden
  fraudSuspected: boolean;
  measuredAt?: IsoDateTime; // when the numbers were scraped; absent for a raw upload
}

// Decision: any FAILED → REJECTED; otherwise any ERROR → NEEDS_REVIEW; otherwise any WAITING → AWAITING_METRICS; otherwise VERIFIED.
export interface AuditScorecard {
  submissionId: string;
  campaignId: string;
  influencerId: string;
  influencerHandle: string; // display only
  platform: SocialPlatform;
  videoUrl: string;
  caption: string;
  status: AuditStatus;
  pipelineMode: PipelineMode;
  metrics: PostMetrics;
  transcript: string;
  sentiment: Sentiment;
  ruleChecks: RuleCheckResult[];
  auditedFrames: AuditedFrame[];
  avgLogoAreaPct: number;
  emvEur: Eur; // views/1000 × CPM (€6 TikTok, €9 Instagram) + likes × €0.10 + comments × €1.00
  payoutGrossEur: Eur; // taken from escrow; 0 unless VERIFIED and paid (see Submission.payoutStatus)
  feeEur: Eur; // platform commission, charged only on a released payout
  payoutReleasedEur: Eur; // net to the influencer = payoutGrossEur − feeEur
  auditCostUsd: number;
  latencyMs: number;
  auditedAt: IsoDateTime;
}

// Source recording uploaded for clipping (Pillar I).
export interface Footage {
  id: string;
  campaignId: string;
  videoUrl: string;
  durationSec: number;
  uploadedAt: IsoDateTime;
}

export interface TranscriptWord {
  word: string;
  start: number; // clip-relative seconds
  end: number;   // clip-relative seconds
  confidence?: number;
}

export interface TrackedDetection {
  trackId: number;
  label: string;
  isCompetitor: boolean;
  confidence: number; // 0..1
  box2d: [number, number, number, number]; // [ymin, xmin, ymax, xmax] normalized 0..1000 in source frame
  screenAreaPct: number; // 0..100
}

export interface TrackedBoxSample {
  tSec: number; // clip-relative seconds
  detections: TrackedDetection[];
}

export interface CropKeyframe {
  tSec: number; // clip-relative seconds
  x: number;    // source crop left in pixels
  y: number;    // source crop top in pixels
  w: number;    // source crop width in pixels
  h: number;    // source crop height in pixels
}

export interface ReframeGeometry {
  srcWidth: number;
  srcHeight: number;
  dstWidth: number;
  dstHeight: number;
  method: ReframeMethod;
  cropTrack: CropKeyframe[];
}

export interface EventClip {
  id: string;
  campaignId: string;
  footageId: string;
  title: string;
  mode: ClipMode;
  reasonTag: ClipReasonTag;
  startSec: number; // in the footage; endSec − startSec is 0.5..60 (AI picks 7..15)
  endSec: number;
  // Hook (P I sheet item 5, "hooks at the beginning"): a short text burned over the first 1–3 s of the clip,
  // e.g. "Wait for the drop 🔥", so viewers stop scrolling. The AI suggests it, the user can edit it
  // (PATCH /clips/{id} re-renders), FFmpeg drawtext renders it. Omitted = no hook.
  hookText?: string;
  reason?: string; // one sentence for the user: why this moment was picked. Omitted = not known
  // The spoken phrase this clip was cut for (live phrase search: one clip per time it was said). Omitted = picked by
  // `mode` alone. Lets the web say why two clips cover the same moment: one for the phrase, one for Highlights.
  phrase?: string;
  aspectRatio: AspectRatio;
  reframe: ReframeMethod;
  clipUrl: string;
  origin?: ClipOrigin;
  status?: ClipStatus;
  visibility?: ClipVisibility;
  transcriptSnippet?: string;
  transcriptWords?: TranscriptWord[];
  trackedBoxes?: TrackedBoxSample[];
  reframeGeometry?: ReframeGeometry;
}

// An existing post that already promotes the brand (Pillar II popular clips check), found for one campaign.
export interface OrganicLead {
  id: string;
  campaignId: string;
  handle: string;
  platform: SocialPlatform;
  videoUrl: string;
  views: number;
  likes: number | null; // null = hidden
  comments: number;
  ruleChecks: RuleCheckResult[]; // the campaign's rules run on this post
  estimatedMissedEur: Eur; // EMV of the post, same formula as AuditScorecard.emvEur
  suggestedInviteText: string;
  foundAt: IsoDateTime;
}

// Simulated held-funds ledger (Pillar II). One row per money movement; shown in the UI transactions table.
// LOCK: budget paid by the brand and held when the campaign is created; a top-up writes another LOCK.
// RELEASE: net payout to the influencer when a submission is VERIFIED (at most one per submission).
// FEE: platform commission on that payout, same submission; only charged when a video is accomplished.
// REFUND: unused budget returned to the brand when the campaign closes (no fee on it).
export interface LedgerEntry {
  id: string;
  campaignId: string;
  submissionId?: string; // RELEASE and FEE
  influencerId?: string; // RELEASE only
  type: LedgerEntryType;
  amountEur: Eur; // > 0
  createdAt: IsoDateTime;
}

export interface RejectionReason {
  label: string; // the failed rule's label, e.g. "Brand mentions"
  count: number; // rejected videos that failed it
}

// What an event achieved so far, for the brand (GET /campaigns/{id}/results). All from stored data.
// Money: spent = RELEASE + FEE; held = still in the event; returned = REFUND. blockedEur = price of rejected videos,
// i.e. money the rule checks kept from paying. Views and EMV come from paid videos' scorecards (cached metrics in the demo).
export interface EventResults {
  campaignId?: string; // omitted in BrandAnalytics.totals (all the brand's events)
  title?: string; // the event's title; omitted in totals
  videosReceived: number;
  videosPaid: number;
  videosRejected: number;
  videosWaiting: number; // checking, waiting for views or review, or passed but not paid yet
  creators: number; // different influencers who sent at least one video
  budgetEur: Eur; // starting budget plus top-ups
  spentEur: Eur;
  heldEur: Eur;
  returnedEur: Eur;
  costPerPaidVideoEur?: Eur; // omitted until a video is paid
  blockedEur: Eur;
  topRejectionReasons: RejectionReason[]; // most common first, at most 3
  avgCheckSec?: number; // omitted before the first check
  views?: number; // paid videos with known views; omitted when none are known
  emvEur: Eur; // earned media value of paid videos
  emvPerEuroSpent?: number; // emvEur / spentEur; omitted until something is spent and views are known
  costPer1000ViewsEur?: Eur;
  recordings: number;
  clips: number;
}

// The brand's Analytics page (GET /brands/me/analytics): totals over all its events, then one row per event.
// One day on the Analytics charts. Video counts are by the day the video was sent, with its current outcome.
export interface TimelinePoint {
  date: string; // YYYY-MM-DD (UTC)
  videos: number; // received (brand) or sent (influencer) that day
  paid: number;
  rejected: number;
  waiting: number;
  amountEur: Eur; // brand: spent that day; influencer: earned that day (net)
}

export interface TagCount { tag: Tag; events: number; creators: number }
export interface PlatformCount { platform: SocialPlatform; creators: number; videos: number }

// What HypeUp stores, counted (the team's "quantify our data" view).
export interface DataInventory {
  accounts: number; creatorProfiles: number; events: number; offers: number; videos: number;
  scorecards: number; // one per checked video
  transcripts: number; // scorecards with a spoken transcript
  recordings: number; clips: number; ledgerRows: number;
  storageMb: number; // uploaded and generated media on disk
}

export interface CreatorRank { influencerId: string; handle: string; platform: SocialPlatform; videosSent: number; videosPaid: number; earnedEur: Eur; passRatePct?: number }
export interface BrandRank { brandId: string; name: string; events: number; videosPaid: number; spentEur: Eur }
export interface EventRank { campaignId: string; title: string; brandName: string; videosReceived: number; videosPaid: number; spentEur: Eur }

// AI cost (USD, as billed) against platform fees (EUR) in the period; shown side by side, not converted.
export interface UnitEconomics {
  checks: number; aiCostUsd: number; aiCostPerCheckUsd?: number; aiCostPerPaidVideoUsd?: number;
  feePerPaidVideoEur?: Eur; checksPerPaidVideo?: number;
}
// From events to paid videos, and the money that moved through HypeUp (GMV = payouts + fees).
export interface MarketplaceFunnel {
  events: number; eventsWithVideos: number; videosReceived: number; videosPassed: number; videosPaid: number;
  gmvEur: Eur; takeRatePct?: number; medianHoursToFirstVideo?: number;
}
// How complete and trustworthy the data is, and how much creators agreed to share (percentages 0..100).
export interface DataCoverage {
  creators: number; verifiedCreators: number; verifiedPct?: number; videosChecked: number;
  withMeasuredViewsPct?: number; withTranscriptPct?: number; clips: number; clipsWithTranscriptPct?: number; creatorsWithTagsPct?: number;
}

// Market numbers for one segment (niche tag, city or platform). Segments under benchmarkMinCreators creators are
// hidden and carry no numbers, so no single creator's price or results can be read from them.
export interface BenchmarkRow {
  dimension: "TAG" | "CITY" | "PLATFORM";
  segment: string;
  hidden?: boolean;
  creators?: number; videos?: number; passRatePct?: number;
  medianCostPerPaidVideoEur?: Eur; // what brands paid per video, fee included
  avgViews?: number; costPer1000ViewsEur?: Eur; topRejectionReason?: string;
}

// GET /platform/analytics?days= (HypeUp team only).
export interface PlatformAnalytics {
  brands: number; creators: number; events: number; openEvents: number;
  videosReceived: number; videosPaid: number; videosRejected: number; videosWaiting: number;
  passRatePct?: number; avgCheckSec?: number;
  budgetEur: Eur; // all budgets and top-ups (all time)
  heldEur: Eur;
  paidToCreatorsEur: Eur; // in the period
  feesEur: Eur; // platform revenue in the period
  refundedEur: Eur; // all time
  clips: number; recordings: number;
  topRejectionReasons: RejectionReason[];
  topTags: TagCount[]; // at most 6
  platforms: PlatformCount[];
  data: DataInventory;
  timeline: TimelinePoint[]; // amountEur = platform fees that day
  topCreators: CreatorRank[]; // by earnings, then paid videos; at most 5 (all in the period)
  topBrands: BrandRank[]; // by spend; at most 5
  topEvents: EventRank[]; // by paid videos, then received; at most 5
  economics?: UnitEconomics;
  funnel?: MarketplaceFunnel;
  coverage?: DataCoverage;
  benchmarks: BenchmarkRow[]; // every segment with videos in the period
  benchmarkMinCreators: number; // privacy floor for showing a segment's numbers
}

// Filters (query): days = 7 | 30 | 90 (absent = all time) and campaignId. Budget, held and returned stay current amounts.
export interface BrandAnalytics {
  totals: EventResults;
  events: EventResults[]; // newest event first
  timeline: TimelinePoint[]; // one point per day, oldest first
}

export interface InfluencerEventAnalytics {
  campaignId: string;
  title: string;
  videosSent: number;
  videosPaid: number;
  videosRejected: number;
  earnedEur: Eur; // net, after the platform fee
}

// The influencer's Analytics page (GET /influencers/me/analytics). From stored data only.
export interface InfluencerAnalytics {
  earnedEur: Eur; // net of fee
  videosSent: number;
  videosPaid: number;
  videosRejected: number;
  videosWaiting: number; // checking, waiting for views or review, or passed but not paid yet
  videosAwaitingBudget: number; // passed; paid when the brand adds budget
  passRatePct?: number; // passed / (passed + rejected), 0..100; omitted before any decision
  avgEarnedPerPaidVideoEur?: Eur;
  topRejectionReasons: RejectionReason[]; // what to fix, most common first, at most 3
  views?: number; // paid videos with known views
  emvEur: Eur;
  events: InfluencerEventAnalytics[]; // most recent video first
  timeline: TimelinePoint[]; // one point per day, oldest first (same days/campaignId filters)
}

// Pillar III suggestion results (see api.md).
// A social account the creator connected with OAuth (fork): handle and audience come from the platform itself.
export interface VerifiedAccount {
  platform: "TIKTOK" | "YOUTUBE";
  handle: string; // "@name"
  audience?: number; // TikTok followers or YouTube subscribers; omitted when hidden
}

export interface SuggestedInfluencer {
  influencer: Influencer;
  score: number; // 0..1
  reasons: string[]; // e.g. ["3 of 4 tags", "Bucharest", "6.1% engagement"]
  verified?: VerifiedAccount[]; // connected TikTok / YouTube, shown to brands
}

/** The middle half of what several other brands paid per video. Only given with enough events or offers behind it. */
export interface PriceRange {
  lowEur: Eur;
  highEur: Eur;
  samples: number; // events or accepted offers
  brands: number;
}

/** Prices for creators of one size. */
export interface CreatorPrices {
  minFollowers: number;
  maxFollowers?: number; // unset = no upper limit
  accepted?: PriceRange; // offers these creators accepted in the niche
  market: { offerUsd: number; askUsd: number }; // published typical prices for one video, mostly US deals
}

export interface PriceGuide {
  niche?: Tag; // the tag compared with; unset = not enough events from other brands
  events?: PriceRange;
  creators: CreatorPrices[]; // smallest first
}
