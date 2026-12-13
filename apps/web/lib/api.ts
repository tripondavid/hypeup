import type {
  AspectRatio, BlindOffer, BrandAnalytics, Campaign, CampaignRules, ClipMode, ClipVisibility, EventClip, EventRule, Footage,
  AuditScorecard, Influencer, InfluencerAnalytics, LedgerEntry, PlatformAnalytics, PriceGuide, ReframeMethod, SocialPlatform, Submission,
  SuggestedInfluencer, Tag, User,
} from "@contracts/types";
import { ApiError } from "./errors";
import { MockApi } from "./mock";

/** A rule with its own budget: maxVideos × payoutPerVideoEur. */
export type NewRule = Pick<EventRule, "name" | "maxVideos" | "payoutPerVideoEur" | "rules">;
export type NewCampaign = Pick<Campaign, "title" | "description" | "websiteUrl" | "targetAudience" | "tags" | "maxVideos"
  | "maxVideosPerInfluencer" | "payoutPerVideoEur" | "endsAt" | "ruleName"> & { rules: CampaignRules; extraRules?: NewRule[] };
export type NewSubmission = { campaignId: string; platform: SocialPlatform; caption: string; postUrl?: string; offerId?: string; ruleId?: string };
export type NewOffer = { campaignId: string; influencerId: string; offeredPayoutEur: number; message: string; ruleId?: string };

export type MakeClipsOptions = { aspectRatio?: AspectRatio; maxClips?: number; phrase?: string };
export type ManualClipInput = {
  startSec: number; endSec: number; title?: string; aspectRatio?: AspectRatio; mode?: ClipMode; hookText?: string;
  autoAnalyze?: boolean;
};
export type AnalyzeClipInput = { snapToSentences?: boolean; reframeOverride?: ReframeMethod };
export type EditClipInput = {
  title?: string; reason?: string; hookText?: string; startSec?: number; endSec?: number; aspectRatio?: AspectRatio;
  reframe?: ReframeMethod; reanalyze?: boolean;
};
/** A connected TikTok account (fork experiment, see docs/deployment.md). Tokens never reach the browser. */
export type TikTokConnection = {
  connected: boolean; username?: string; displayName?: string; avatarUrl?: string; followers?: number; likes?: number;
  videoCount?: number; isVerified?: boolean; connectedAt?: string;
};

export type YouTubeConnection = {
  connected: boolean; channelId?: string; title?: string; handle?: string; avatarUrl?: string; subscribers?: number;
  views?: number; videoCount?: number; connectedAt?: string;
};

/** Analytics filters: a period of 7, 30 or 90 days (absent = all time) and one event (absent = all events). */
export type AnalyticsFilter = { days?: 7 | 30 | 90; campaignId?: string };
const query = (filter?: AnalyticsFilter) => {
  const params = new URLSearchParams();
  if (filter?.days) params.set("days", String(filter.days));
  if (filter?.campaignId) params.set("campaignId", filter.campaignId);
  return params.size ? `?${params}` : "";
};

export type PublishResult = {
  platform: "TIKTOK" | "YOUTUBE"; status: "IN_TIKTOK_INBOX" | "PRIVATE_ON_YOUTUBE"; externalId: string; url?: string; note: string;
};

export type PublishStatus = { platform: "TIKTOK" | "YOUTUBE"; state: "PROCESSING" | "READY" | "FAILED"; detail: string; message: string };

/** Every screen talks to this. Routes: contracts/api.md. */
export interface Api {
  login(userId: string): Promise<{ token: string; user: User }>;
  me(): Promise<{ user: User; influencer?: Influencer }>;
  suggestTags(input: { title: string; description: string; targetAudience?: string }): Promise<Tag[]>;
  /** What other brands in the niche usually pay. */
  priceGuide(tags: Tag[]): Promise<PriceGuide>;
  createCampaign(logo: File, data: NewCampaign): Promise<Campaign>;
  campaigns(mine?: boolean): Promise<Campaign[]>;
  campaign(id: string): Promise<Campaign>;
  /** The event's own banner image, for everyone who sees the event. */
  setCover(id: string, cover: File): Promise<Campaign>;
  /** Adds another rule and holds its budget. */
  addRule(id: string, rule: NewRule): Promise<Campaign>;
  /** ruleId: the rule that gets the money; absent = the first. */
  topUp(id: string, amountEur: number, addVideos?: number, ruleId?: string): Promise<Campaign>;
  suggestedInfluencers(campaignId: string): Promise<SuggestedInfluencer[]>;
  influencers(): Promise<Influencer[]>;
  sendOffer(offer: NewOffer): Promise<BlindOffer>;
  offers(campaignId?: string): Promise<BlindOffer[]>;
  answerOffer(id: string, answer: "accept" | "decline"): Promise<BlindOffer>;
  /** Brand only, while the influencer hasn't answered. Frees the money set aside. */
  withdrawOffer(id: string): Promise<BlindOffer>;
  submit(video: File, data: NewSubmission): Promise<Submission>;
  submission(id: string): Promise<Submission>;
  /** null until the audit finishes. */
  scorecard(submissionId: string): Promise<AuditScorecard | null>;
  recheckViews(submissionId: string): Promise<Submission>;
  /** The brand decides a video whose checks couldn't all run. Approving pays it. */
  review(submissionId: string, approve: boolean): Promise<Submission>;
  submissions(campaignId: string): Promise<Submission[]>;
  ledger(campaignId: string): Promise<LedgerEntry[]>;
  myLedger(): Promise<LedgerEntry[]>;
  /** Influencer: every video they sent, to any event, newest first. */
  mySubmissions(): Promise<Submission[]>;
  brandAnalytics(filter?: AnalyticsFilter): Promise<BrandAnalytics>;
  influencerAnalytics(filter?: AnalyticsFilter): Promise<InfluencerAnalytics>;
  /** HypeUp team only: the whole marketplace. */
  /** Brand: a recording's clips for editing programs (xml, edl, zip); anyone allowed to see a clip: its subtitles (srt). */
  exportClips(kind: ExportKind, id: string): Promise<void>;
  platformAnalytics(filter?: AnalyticsFilter): Promise<PlatformAnalytics>;
  uploadFootage(campaignId: string, video: File): Promise<Footage>;
  footage(campaignId: string): Promise<Footage[]>;
  makeClips(footageId: string, mode: ClipMode, options?: MakeClipsOptions): Promise<EventClip[]>;
  createManualClip(footageId: string, body: ManualClipInput): Promise<EventClip>;
  analyzeClip(clipId: string, body?: AnalyzeClipInput): Promise<EventClip>;
  clips(campaignId: string): Promise<EventClip[]>;
  editClip(id: string, change: EditClipInput): Promise<EventClip>;
  setClipVisibility(clipId: string, visibility: ClipVisibility): Promise<EventClip>;
  tiktokStatus(): Promise<TikTokConnection>;
  /** Where to send the browser to approve on TikTok. */
  tiktokStart(): Promise<{ authorizeUrl: string }>;
  tiktokDisconnect(): Promise<TikTokConnection>;
  youtubeStatus(): Promise<YouTubeConnection>;
  youtubeStart(): Promise<{ authorizeUrl: string }>;
  youtubeDisconnect(): Promise<YouTubeConnection>;
  /** Influencer: send one of their videos, or an event clip, to their TikTok drafts or YouTube (private). */
  /** What this server offers: Clerk sign-in, one-click demo accounts, synthetic demo data. No sign-in needed. */
  authConfig(): Promise<{ clerk: boolean; demoLogin: boolean; syntheticDemo?: boolean }>;
  publish(input: { platform: "TIKTOK" | "YOUTUBE"; submissionId?: string; clipId?: string; caption?: string }): Promise<PublishResult>;
  /** What TikTok or YouTube did with an upload: still processing, ready, or failed with the reason. */
  publishStatus(platform: "TIKTOK" | "YOUTUBE", externalId: string): Promise<PublishStatus>;
  /** Clerk sign-up, once: brand or influencer. */
  onboard(input: { role: "BRAND" | "INFLUENCER"; displayName: string; email?: string }): Promise<{ user: User; influencer?: Influencer }>;
  deleteClip(id: string): Promise<void>;
}

const BASE = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");
// Offline demo data unless the api is switched on explicitly.
export const isMock = process.env.NEXT_PUBLIC_USE_MOCK !== "false";

// sessionStorage: a brand tab and an influencer tab can stay signed in side by side.
const SESSION = "hypeup-session";
/** clerk: signed in with Clerk; the token then comes fresh from Clerk on every call (Clerk tokens last ~1 minute). */
export type Session = { token: string; user: User; clerk?: boolean };
export const clearSession = () => sessionStorage.removeItem(SESSION);

/** Set by the Clerk bridge while someone is signed in with Clerk (fork). */
let tokenProvider: (() => Promise<string | null>) | null = null;
export const setTokenProvider = (provider: typeof tokenProvider) => { tokenProvider = provider; };
/** Clerk sign-in is offered when the web app has a Clerk publishable key. */
export const clerkEnabled = Boolean(process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY);
export function readSession(): Session | null {
  try { return JSON.parse(sessionStorage.getItem(SESSION) ?? "null"); } catch { return null; }
}
export const writeSession = (session: Session) => sessionStorage.setItem(SESSION, JSON.stringify(session));

/** Files served by the api come back as /media/... paths. */
export const serverUrl = (url: string) => url.startsWith("/media/") ? BASE + url : url;

export type ExportKind = "xml" | "edl" | "zip" | "srt";

/** Downloads an export file (signed in, so not a plain link) and hands it to the browser as a file. */
async function download(path: string) {
  const token = readSession()?.token;
  let response: Response;
  try {
    response = await fetch(BASE + path, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  } catch {
    throw new ApiError(0, "OFFLINE", "Can’t reach the HypeUp server. Check that it’s running, then try again.");
  }
  if (!response.ok) {
    const error = (await response.json().catch(() => null))?.error;
    throw new ApiError(response.status, error?.code ?? "HTTP_ERROR", error?.message ?? `The server answered with an error (${response.status}).`);
  }
  const name = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "")?.[1] ?? "hypeup-export";
  const url = URL.createObjectURL(await response.blob());
  const link = Object.assign(document.createElement("a"), { href: url, download: name });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

async function call<T>(method: string, path: string, body?: object | FormData, options?: Pick<RequestInit, "cache" | "signal">): Promise<T> {
  const token = (await tokenProvider?.()) || readSession()?.token;
  const form = body instanceof FormData;
  let response: Response;
  try {
    response = await fetch(BASE + path, {
      ...options,
      method,
      headers: { ...(token && { Authorization: `Bearer ${token}` }), ...(body && !form && { "Content-Type": "application/json" }) },
      body: form ? body : body && JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "OFFLINE", "Can’t reach the HypeUp server. Check that it’s running, then try again.");
  }
  const reply = await response.json().catch(() => null);
  options?.signal?.throwIfAborted();
  if (!response.ok) {
    const error = reply?.error;
    throw new ApiError(response.status, error?.code ?? "HTTP_ERROR", error?.message ?? `The server answered with an error (${response.status}).`, error?.details);
  }
  return reply as T;
}

const id = encodeURIComponent;
function upload(field: string, file: File, data?: object) {
  const form = new FormData();
  form.set(field, file);
  if (data) form.set("data", JSON.stringify(data));
  return form;
}

const httpApi: Api = {
  login: userId => call("POST", "/auth/login", { userId }),
  me: () => call("GET", "/me"),
  suggestTags: async input => (await call<{ tags: Tag[] }>("POST", "/suggestions/tags", input)).tags,
  priceGuide: tags => call("GET", `/suggestions/prices?${new URLSearchParams(tags.map(tag => ["tag", tag]))}`),
  createCampaign: (logo, data) => call("POST", "/campaigns", upload("logo", logo, data)),
  campaigns: mine => call("GET", mine ? "/campaigns?mine=true" : "/campaigns"),
  campaign: key => call("GET", `/campaigns/${id(key)}`),
  setCover: (key, cover) => call("POST", `/campaigns/${id(key)}/cover`, upload("cover", cover)),
  addRule: (key, rule) => call("POST", `/campaigns/${id(key)}/rules`, rule),
  topUp: (key, amountEur, addVideos, ruleId) => call("POST", `/campaigns/${id(key)}/top-up`, { amountEur, ...(addVideos !== undefined && { addVideos }), ...(ruleId && { ruleId }) }),
  suggestedInfluencers: key => call("GET", `/campaigns/${id(key)}/suggested-influencers`),
  influencers: () => call("GET", "/influencers"),
  sendOffer: offer => call("POST", "/offers", offer),
  offers: key => call("GET", key ? `/offers?campaignId=${id(key)}` : "/offers"),
  answerOffer: (key, answer) => call("POST", `/offers/${id(key)}/${answer}`),
  withdrawOffer: key => call("POST", `/offers/${id(key)}/withdraw`),
  submit: (video, data) => call("POST", "/submissions", upload("video", video, data)),
  submission: key => call("GET", `/submissions/${id(key)}`),
  scorecard: key => call<AuditScorecard>("GET", `/submissions/${id(key)}/scorecard`).catch(error => {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }),
  recheckViews: key => call("POST", `/submissions/${id(key)}/recheck-metrics`),
  review: (key, approve) => call("POST", `/submissions/${id(key)}/review`, { approve }),
  submissions: key => call("GET", `/campaigns/${id(key)}/submissions`),
  ledger: key => call("GET", `/campaigns/${id(key)}/ledger`),
  myLedger: () => call("GET", "/influencers/me/ledger"),
  mySubmissions: () => call("GET", "/influencers/me/submissions"),
  brandAnalytics: filter => call("GET", "/brands/me/analytics" + query(filter)),
  influencerAnalytics: filter => call("GET", "/influencers/me/analytics" + query(filter)),
  exportClips: (kind, id) => download(kind === "srt" ? `/clips/${id}/export/srt` : `/footage/${id}/export/${kind}`),
  platformAnalytics: filter => call("GET", "/platform/analytics" + query({ days: filter?.days })),
  uploadFootage: (key, video) => call("POST", `/campaigns/${id(key)}/footage`, upload("video", video)),
  footage: key => call("GET", `/campaigns/${id(key)}/footage`),
  makeClips: (key, mode, options) => call<EventClip[]>("POST", `/footage/${id(key)}/clips`, { mode, ...options }),
  createManualClip: (key, body) => call("POST", `/footage/${id(key)}/clips/manual`, body),
  analyzeClip: (key, body) => call("POST", `/clips/${id(key)}/analyze`, body ?? {}),
  clips: key => call<EventClip[]>("GET", `/campaigns/${id(key)}/clips`, undefined, {
    cache: "no-store", signal: AbortSignal.timeout(10_000),
  }),
  editClip: (key, change) => call("PATCH", `/clips/${id(key)}`, change),
  setClipVisibility: (key, visibility) => call("PATCH", `/clips/${id(key)}/visibility`, { visibility }),
  tiktokStatus: () => call("GET", "/oauth/tiktok/status"),
  tiktokStart: () => call("GET", "/oauth/tiktok/start"),
  tiktokDisconnect: () => call("DELETE", "/oauth/tiktok"),
  youtubeStatus: () => call("GET", "/oauth/youtube/status"),
  youtubeStart: () => call("GET", "/oauth/youtube/start"),
  youtubeDisconnect: () => call("DELETE", "/oauth/youtube"),
  publish: input => call("POST", "/publish", input),
  authConfig: () => call("GET", "/auth/config"),
  publishStatus: (platform, externalId) => call("GET", `/publish/${platform}/${encodeURIComponent(externalId)}/status`),
  onboard: input => call("POST", "/auth/onboard", input),
  deleteClip: key => call("DELETE", `/clips/${id(key)}`),
};

export const api: Api = isMock ? new MockApi(() => readSession()?.token) : httpApi;
