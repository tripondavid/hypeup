import {
  RULE_KEYS, type AuditScorecard, type BlindOffer, type Campaign, type CampaignRules, type EventClip, type Footage, type Influencer,
  type LedgerEntry, type ReframeMethod, type RuleCheckResult, type RuleKey, type RuleResult, type Submission, type User,
} from "@contracts/types";
import campaigns from "@contracts/fixtures/campaigns.json";
import influencers from "@contracts/fixtures/influencers.json";
import ledger from "@contracts/fixtures/ledger.json";
import users from "@contracts/fixtures/users.json";
import { RULE_NAMES } from "./format";

export type Db = {
  users: User[]; campaigns: Campaign[]; influencers: Influencer[]; offers: BlindOffer[]; submissions: Submission[];
  scorecards: AuditScorecard[]; ledger: LedgerEntry[]; footage: Footage[]; clips: EventClip[]; durations: Record<string, number>;
  clipJobs?: Record<string, { readyAt: number; reframeOverride?: ReframeMethod }>;
};

// Where the VOLT logo really is in festival-fixture.mp4, measured on the frames.
export const LOGO_AREA = 4.2;
export const FRAMES: AuditScorecard["auditedFrames"] = [
  { timestampSec: 3, imageUrl: "/demo/frame-3.jpg", detections: [] },
  ...[22, 27].map(timestampSec => ({
    timestampSec, imageUrl: `/demo/frame-${timestampSec}.jpg`,
    detections: [{ label: "VOLT", isCompetitor: false, confidence: 0.97, box2d: [539, 12, 725, 236] as [number, number, number, number], screenAreaPct: LOGO_AREA }],
  })),
];

/** Earned media value, same formula as emv_eur in contracts/schemas.py. */
export function emv(platform: Influencer["platform"], views: number | null, likes: number | null, comments: number | null) {
  return Math.round(((views ?? 0) / 1000 * (platform === "TIKTOK" ? 6 : 9) + (likes ?? 0) * 0.1 + (comments ?? 0)) * 100) / 100;
}

const DAY = 86_400_000;
const RULES: CampaignRules = {
  targetBrandName: "VOLT", minBrandMentions: 1, requireLogoVisibility: true, minLogoAreaPct: 2, blockNegativeSentiment: true,
  requireCampaignDisclosure: true, bannedCompetitors: [], blockHateSpeech: true, minDurationSec: 7, maxDurationSec: 60,
  requiredHashtags: ["#VOLT"], minViews: 10000,
};

// The same start state the api seeds. The api serves demo media at /media/demo, this app has its own copy in public/demo.
const shared = JSON.parse(JSON.stringify({ users, influencers, campaigns, ledger }).replaceAll("/media/demo/", "/demo/")) as
  Pick<Db, "users" | "influencers" | "campaigns" | "ledger">;

type Sent = {
  name: string; caption: string; days: number; views: number; status: Submission["status"]; payoutStatus?: Submission["payoutStatus"];
  changed?: Partial<Record<RuleKey, [RuleResult, string]>>;
};
// A second event that only exists offline, with one video per state, so the brand's event page shows them all.
const SENT: Sent[] = [
  { name: "elena", caption: "Late snacks at the VOLT bar #VOLT #ad", days: -0.8, views: 11800, status: "NEEDS_REVIEW",
    changed: { sentiment: ["ERROR", "The speech service didn’t answer"] } },
  { name: "maria", caption: "Front row with VOLT #VOLT #ad", days: -1.2, views: 6400, status: "AWAITING_METRICS",
    changed: { metrics_views: ["WAITING", "6,400 of 10,000 views so far"] } },
  { name: "vlad", caption: "The drop at VOLT Campus Kickoff #VOLT #ad", days: -2, views: 13900, status: "VERIFIED", payoutStatus: "AWAITING_BUDGET" },
  { name: "radu", caption: "First beat, first VOLT #VOLT #ad", days: -4, views: 24800, status: "VERIFIED", payoutStatus: "PAID" },
];

export function seed(now: number): Db {
  const at = (days: number) => new Date(now + days * DAY).toISOString();
  const campus: Campaign = {
    id: "cmp_campus_volt", brandId: "usr_brand_volt", orgName: "VOLT Energy", logoUrl: "/demo/volt.png", title: "VOLT Campus Kickoff",
    description: "Show how VOLT opened the student party season. Film the crowd, the stage and the VOLT bar.",
    websiteUrl: "https://example.com/volt-campus", targetAudience: "Students in Romania, 18-25", tags: ["students", "music", "nightlife"],
    status: "OPEN", budgetEur: 80, escrowRemainingEur: 0, committedEur: 0, maxVideos: 1, maxVideosPerInfluencer: 1, payoutPerVideoEur: 80,
    rules: RULES, createdAt: at(-6), endsAt: at(8),
  };
  const db: Db = {
    ...structuredClone(shared), offers: [], submissions: [], scorecards: [], footage: [], clips: [], durations: {}, clipJobs: {},
  };
  db.campaigns.push(campus);
  db.ledger.push({ id: "led_lock_campus", campaignId: campus.id, type: "LOCK", amountEur: 80, createdAt: campus.createdAt });
  for (const row of SENT) addSent(db, campus, row, at);
  return db;
}

function addSent(db: Db, campaign: Campaign, { name, caption, days, views, status, payoutStatus, changed = {} }: Sent, at: (days: number) => string) {
  const influencer = db.influencers.find(row => row.userId === `usr_inf_${name}`)!;
  const { platform } = influencer;
  const id = `sub_${name}`, videoUrl = "/demo/festival-fixture.mp4", auditedAt = at(days + 0.01);
  const paid = payoutStatus === "PAID";
  const likes = Math.round(views * 0.07), comments = Math.round(views * 0.004);
  const checks: Record<RuleKey, [RuleResult, string]> = {
    metrics_views: ["PASSED", `${views.toLocaleString("en-GB")} views, 10,000 needed`],
    spoken_phrase: ["SKIPPED", "No phrase required"],
    logo_visibility: ["PASSED", `VOLT seen in 2 of 3 frames, ${LOGO_AREA}% of the screen`],
    brand_mentions: ["PASSED", "Mentioned in the caption"],
    sentiment: ["PASSED", "Positive"],
    disclosure: ["PASSED", "Caption has #ad"],
    brand_safety: ["PASSED", "Nothing banned found"],
    duration: ["PASSED", "48 s, 7–60 s allowed"],
    hashtags: ["PASSED", "Caption has #VOLT"],
    ...changed,
  };
  db.submissions.push({
    id, campaignId: campaign.id, influencerId: influencer.id, platform, videoUrl, caption, submittedAt: at(days), status,
    postUrl: `https://www.${platform.toLowerCase()}.com/${influencer.handle}`,
    ...(status === "AWAITING_METRICS" && { metricsDeadline: at(days + 5) }), ...(payoutStatus && { payoutStatus }),
  });
  db.scorecards.push({
    submissionId: id, campaignId: campaign.id, influencerId: influencer.id, influencerHandle: influencer.handle, platform, videoUrl, caption, status,
    pipelineMode: "TRANSCRIPT_TARGETED", transcript: "Suntem la Campus Kickoff cu VOLT!", sentiment: "POSITIVE",
    metrics: { views, likes, comments, durationSec: 48, engagementRatio: 0.074, fraudSuspected: false, measuredAt: auditedAt },
    ruleChecks: RULE_KEYS.map((ruleKey): RuleCheckResult => ({ ruleKey, label: RULE_NAMES[ruleKey], result: checks[ruleKey][0], evidence: checks[ruleKey][1] })),
    auditedFrames: FRAMES, avgLogoAreaPct: LOGO_AREA, emvEur: emv(platform, views, likes, comments),
    payoutGrossEur: paid ? 80 : 0, feeEur: paid ? 8 : 0, payoutReleasedEur: paid ? 72 : 0, auditCostUsd: 0, latencyMs: 5000, auditedAt,
  });
  if (!paid) return;
  influencer.walletBalanceEur += 72;
  db.ledger.push(
    { id: `led_${name}_release`, campaignId: campaign.id, submissionId: id, influencerId: influencer.id, type: "RELEASE", amountEur: 72, createdAt: auditedAt },
    { id: `led_${name}_fee`, campaignId: campaign.id, submissionId: id, type: "FEE", amountEur: 8, createdAt: auditedAt },
  );
}
