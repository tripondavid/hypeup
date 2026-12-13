import { TAGS, type Tag, type PriceRange, type RejectionReason } from "@contracts/types";
import type { Api, AnalyticsFilter } from "./api";
import { eur } from "./format";
import { range, size } from "./price-tips";

// A question selects one of these reads. Never send message text as a query or a request body.
type Reads = Pick<Api, "priceGuide" | "brandAnalytics" | "platformAnalytics" | "offers" | "campaigns">;
type Metric = "prices" | "spend" | "failures" | "offers" | "videos" | "refunds" | "repeat" | "fees" | "brands" | "creators";
export type Query = { metric: Metric; tags: Tag[]; days?: AnalyticsFilter["days"]; followers?: number; allEvents?: boolean; videos?: number };
export type Scope = { team?: boolean; tags?: Tag[]; campaignId?: string; days?: AnalyticsFilter["days"]; followers?: number };
export type Answer = { text: string; basis?: string; query?: Query };

const enough = (band?: PriceRange): band is PriceRange => !!band && band.brands >= 5 && band.samples >= 15;
const reasons = (rows: RejectionReason[], n: number) => !n ? "No rejections in this selection." :
  rows.length ? `Across ${n} rejected videos, the most common failed checks were ${rows.map(r => r.label + " (" + r.count + ")").join(", ")}. A video can fail several checks.` :
  `${n} videos were rejected. No breakdown by check is available.`;

function parseMetric(q: string, team: boolean, niche: boolean): Metric | undefined {
  if (/reject|fail|which checks|reasons|rule problems/.test(q)) return "failures";
  if (/fees|platform revenue/.test(q)) return "fees";
  if (/top brands|biggest spenders|which brands/.test(q)) return "brands";
  if (/top creators|top influencers|highest earn/.test(q)) return "creators";
  if (/refund|returned|unused|unspent/.test(q)) return "refunds";
  if (/repeat|returning creator|rebook|paid again/.test(q)) return "repeat";
  if (/acceptance|accept rate|declin|pending|answered|how many offers|offers sent|offer replies/.test(q)) return "offers";
  if (/spend|spent|payouts|paid out|how much (did|have) (we|i)/.test(q)) return "spend";
  if (/price|pricing|benchmark|usually|typical|range|followers|how much.*(pay|offer|accept)|what.*(pay|charge|accept)/.test(q)
      || (niche && /budget|cost|rate/.test(q))) return "prices";
  if (/video|submitted|submission|performance|approved|pass rate|paid clips/.test(q)) return "videos";
  if (team && /revenue|earnings/.test(q)) return "fees";
}

export async function queryDot(api: Reads, input: string, scope: Scope, previous?: Query): Promise<Answer | undefined> {
  const q = input.trim().toLowerCase();
  if (/response time|reply time|how (fast|quick|long)|slower|how soon|speed of/.test(q))
    return { text: "HypeUp records when offers are sent and their status. I can check the answers so far, but I can’t measure time to reply." };
  if (/^(what if (?:i )?(?:pay |offer )?€?\d|try €?\d|at €?\d)/.test(q)) return;
  if (/^(why\??|why is that\??|how do you know\??|what next\??|what should i do\??)$/.test(q)) return;
  const tags = TAGS.filter(t => new RegExp(`\\b${t.replace(/s$/, "")}s?\\b`).test(q));
  const period = q.match(/\b(\d+)\s*days?\b/);
  const supported = period && [7, 30, 90].includes(+period[1]);
  if ((period && !supported) || /yesterday|today|last year|this year|this week|this month/.test(q))
    return { text: "I can check the last 7, 30 or 90 days, or all time. Marketplace price ranges cover the past year." };
  const days = period ? Number(period[1]) as 7 | 30 | 90 : /last week/.test(q) ? 7 :
    /last month/.test(q) ? 30 : /last quarter/.test(q) ? 90 : undefined;
  const allTime = /all time|all-time|\bever\b/.test(q);
  const followup = !!previous && (!!tags.length || !!days || allTime || /^(and |what about|how about)|all events|this event|followers|all sizes|all tiers/.test(q));
  const explicitMetric = parseMetric(q, !!scope.team, !!tags.length);
  const metric = explicitMetric ?? (followup ? previous?.metric : tags.length ? "prices" : undefined);
  if (!metric) return;
  const continued = followup && previous?.metric === metric;
  const f = q.match(/\b(\d+(?:[.,]\d+)?)\s*(k|m)\b|\b(\d[\d,]*)\s*followers/);
  const followers = f ? (f[3] ? Number(f[3].replaceAll(",", "")) : Number(f[1].replace(",", ".")) * (f[2] === "m" ? 1e6 : 1e3)) :
    /all sizes|all tiers|event prices/.test(q) ? undefined : previous?.metric === "prices" ? previous.followers : scope.followers;
  const query: Query = { metric, tags: tags.length ? tags : continued ? previous!.tags : [],
    days: allTime ? undefined : days ?? (continued ? previous?.days : scope.days), followers,
    allEvents: /all (my |our )?(events|campaigns)/.test(q) || (continued && previous?.allEvents && !/this event/.test(q)) };
  const campaignId = query.allEvents ? undefined : scope.campaignId;
  if (metric === "prices") {
    if (scope.team) return { text: "Niche price comparisons are available in the brand workspace." };
    if (days || allTime) return { text: "The price guide only supports a rolling year. Ask for a niche such as tech." };
    query.days = undefined;
    if (!query.tags.length) query.tags = scope.tags?.slice(0, 1) ?? [];
    if (!query.tags.length) return { text: "Which niche? Try “Tech prices” or “Music prices for 20k followers”.", query };
    if (query.tags.length > 3) return { text: "Compare up to three niches at a time." };
    const quantity = q.match(/\b(\d{1,5})\s+(?:[a-z]+\s+)?(?:videos?|clips?)\b/);
    query.videos = quantity ? Number(quantity[1]) : followup ? previous?.videos : undefined;
    const lines = await Promise.all(query.tags.map(async tag => {
      const guide = await api.priceGuide([tag]);
      if (guide.niche !== tag || !enough(guide.events)) return `${tag} · Not enough comparable events for a range.`;
      const rows = guide.creators.filter(row => followers === undefined ||
        (followers >= row.minFollowers && (!row.maxFollowers || followers <= row.maxFollowers)));
      const bands = rows.flatMap(r => enough(r.accepted) ? [`${size(r)} followers · ${range(r.accepted)} (${r.accepted.samples} accepted offers, ${r.accepted.brands} brands)`] : []);
      const overall = `${tag} · ${range(guide.events)} per video across ${guide.events.samples} events from ${guide.events.brands} other brands.`;
      const estimate = query.videos && followers === undefined ?
        [`For ${query.videos} videos that works out to ${eur(query.videos * guide.events.lowEur)}–${eur(query.videos * guide.events.highEur)} in total.`] : [];
      const cohort = followers === undefined ? overall : `${tag} · Requested creator size: ${followers.toLocaleString("en-US")} followers.`;
      return [cohort, ...estimate, ...(bands.length ? bands : ["Too few accepted offers for a creator-size comparison."])].join("\n");
    }));
    return { text: lines.join("\n\n"), basis: "Marketplace · Past year · Middle 50% per video · Excludes your brand", query };
  }
  if (query.tags.length && metric !== "offers" && metric !== "repeat")
    return { text: "I can filter prices and your offers by niche. For this metric, try asking about all events or open a specific event." };
  const window = query.days ? `Last ${query.days} days` : "All time";
  const filter = { days: query.days, campaignId };
  if (scope.team) {
    if (metric === "offers" || metric === "repeat" || query.tags.length) return { text: "Offer history is scoped to the signed-in brand. I can check platform fees, videos and failed checks here." };
    const p = await api.platformAnalytics({ days: query.days });
    const text = metric === "fees" ? `HypeUp recorded ${eur(p.feesEur)} in fees on ${p.videosPaid} paid videos.` :
      metric === "spend" ? `Creators received ${eur(p.paidToCreatorsEur)}. Platform fees were ${eur(p.feesEur)}.` :
      metric === "refunds" ? `Brands received ${eur(p.refundedEur)} in refunds.` :
      metric === "failures" ? reasons(p.topRejectionReasons,p.videosRejected) :
      metric === "brands" ? p.topBrands.map(r => r.name + " · " + eur(r.spentEur)).join("\n") :
      metric === "creators" ? p.topCreators.map(r => r.handle + " · " + eur(r.earnedEur)).join("\n") :
      `${p.videosReceived} submissions, ${p.videosPaid} paid, ${p.videosRejected} rejected and ${p.videosWaiting} waiting.`;
    return { text: text || "No results for this period.", basis: "Team · Platform analytics · " + window, query };
  }
  if (["brands","creators","fees"].includes(metric) || /platform.wide|across (all )?brands|other brands|competitor|marketplace/.test(q))
    return { text: "I can compare anonymous marketplace price ranges. Other brands’ activity and team reports are private." };
  const source = campaignId ? "Your event" : "Your brand";
  if (metric === "offers" || metric === "repeat") {
    const target = metric === "repeat" ? undefined : campaignId;
    const [offers, events] = await Promise.all([api.offers(target), query.tags.length ? api.campaigns(true) : undefined]);
    const ids = events && new Set(events.filter(e => query.tags.some(t => e.tags.includes(t))).map(e => e.id));
    const since = query.days ? Date.now() - query.days * 86400000 : -Infinity;
    const items = offers.filter(o => (!ids || ids.has(o.campaignId)) && Date.parse(o.createdAt) >= since);
    const basis = [target ? "Your event" : "Your brand",query.tags.join(" or "),window,items.length+" offers sent"].filter(Boolean).join(" · ");
    if (metric === "repeat") {
      const booked = new Map<string,Set<string>>();
      for (const o of items) if (o.status === "ACCEPTED") {
        const events = booked.get(o.influencerId) ?? new Set<string>();
        events.add(o.campaignId);
        booked.set(o.influencerId, events);
      }
      return { text: booked.size ? `${[...booked.values()].filter(s=>s.size>1).length} of ${booked.size} creators accepted offers for more than one of your events. This excludes open calls.` : "No accepted offers in this selection.", basis, query };
    }
    const count = (status: string) => items.filter(o=>o.status===status).length;
    const yes = count("ACCEPTED"), decided = yes + count("DECLINED");
    return { text: (decided ? `${yes} of ${decided} answered offers were accepted (${Math.round(100*yes/decided)}%).` : "No answered offers yet.") +
      ` ${count("PENDING")} pending and ${count("WITHDRAWN")} withdrawn.`, basis, query };
  }
  const { totals: t, events } = await api.brandAnalytics(filter);
  const text = metric === "spend" ? `You spent ${eur(t.spentEur)} on ${t.videosPaid} paid videos.` :
    metric === "refunds" ? `${eur(t.returnedEur)} was returned to your brand.` :
    metric === "failures" ? reasons(t.topRejectionReasons,t.videosRejected) :
    `${t.videosReceived} submissions, ${t.videosPaid} paid, ${t.videosRejected} rejected and ${t.videosWaiting} waiting.`;
  return { text, basis: `${source} · ${window} · ${events.length} event${events.length===1?"":"s"}`, query };
}
