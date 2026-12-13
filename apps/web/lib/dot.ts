import type { BlindOffer, Campaign, EventResults, PriceGuide, Submission } from "@contracts/types";
import { cents, eur } from "./format";
import { range, size } from "./price-tips";
import { freeMoney } from "./event-rules";

type Kind = "price" | "budget" | "funding" | "review" | "offers" | "failures" | "progress" | "repeat";
export type Topic = {
  kind: Kind; label: string; text: string; why: string; next: string;
  alert?: boolean; facts?: string; eventId?: string; link?: { label: string; href: string };
};
export type Draft = { price: number; videos: number; total?: number; multiple?: boolean; followers?: number; free?: number };
const num = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

export function draftPriceComparison(question: string, guide: PriceGuide | undefined, draft: Draft, previousPrice?: number) {
  const q = question.trim().toLowerCase();
  if (/^(what if|try|at)\b/.test(q) || /\d+\s+(?:\w+\s+)?(?:videos|clips|followers)\b/.test(q)) return;
  const amount = q.match(/(?:\bprice of\s+|\bi meant\s+|\b(?:is|would)\s+|€\s*)(?:€\s*)?(\d{1,7}(?:[.,]\d{1,2})?)(?![\d.,])/);
  const judgment = /\b(high|low|fair|reasonable|overpay\w*|expensive|cheap|good price|right price|what should i pay)\b/.test(q);
  const correction = amount && /\b(i meant|my price|per video)\b/.test(q);
  const followup = /^\s*(really|are you sure|why|how do you know)\s*[?!.]*$/.test(q);
  if (!judgment && !correction && !followup) return;
  const price = amount ? Number(amount[1].replace(",", ".")) : previousPrice ?? draft.price;
  if (!(price > 0) || (followup && previousPrice === undefined)) return;
  const comparison = draftTopics(guide, { ...draft, price, total: undefined,
    multiple: amount ? false : draft.multiple, videos: 1 }).find(topic => topic.kind === "price");
  const text = comparison?.text ?? (guide?.niche
    ? "There aren’t enough comparable offers or events to judge that price."
    : "Select an event category to compare that price with similar events.");
  return { price, text, facts: comparison?.facts ?? text };
}

export function draftTopics(guide: PriceGuide | undefined, draft: Draft): Topic[] {
  const { price, videos, multiple, followers, free } = draft;
  const offer = followers !== undefined;
  const row = guide?.creators.find(c => offer && followers >= c.minFollowers && (!c.maxFollowers || followers <= c.maxFollowers));
  const band = offer ? row?.accepted : guide?.events;
  const topics: Topic[] = [];
  if (!(Number.isFinite(price) && price > 0 && Number.isInteger(videos) && videos > 0)) return topics;
  const total = draft.total ?? cents(price * videos);
  if (guide?.niche && band && band.samples >= 15 && band.brands >= 5) {
    const low = price < band.lowEur, high = price > band.highEur;
    const comparison = offer && row ? `accepted ${guide.niche} offers for creators with ${size(row)} followers` : `${guide.niche} events`;
    const edge = low ? band.lowEur : band.highEur;
    const unit = multiple ? "average price" : "price";
    const text = `Your ${unit} of ${eur(price)} per video is ${low ? "below" : high ? "above" : "within"} the usual ${range(band)} for ${comparison}.`;
    const canFit = Math.floor(Math.round(total * 100) / Math.round(edge * 100));
    const option = low && canFit > 0 ? ` Keeping ${eur(total)} would cover ${num(canFit, "video")} at that price.` : "";
    topics.push({ kind: "price", label: "Compare prices", alert: low || high,
      text: text + (low ? " If you keep it, I’d leave extra time for replies." : ""),
      facts: [
        `Draft ${unit} per video: ${eur(price)}`,
        `Comparable marketplace range per video: ${range(band)}`,
        `Relationship to range: ${low ? "below" : high ? "above" : "within"}`,
        `Comparison group: ${comparison}`,
      ].join("\n"),
      why: `I compared the middle half of ${band.samples} ${offer ? "accepted offers" : "events"} from ${band.brands} other brands over the past year. ${multiple ? "Your average is weighted by the number of videos in each rule." : "These prices are per video."}`,
      next: !low && !high ? "You’re inside the range. Check whether the workload matches the price." :
        offer ? `Consider ${eur(edge)} per video.${free !== undefined && edge > free ? " That would exceed the available rule budget." : " Review the message before you send it."}` :
        `At ${eur(edge)} per video, ${num(videos, "video")} would cost ${eur(cents(edge * videos))}.${option}${multiple ? " This assumes the same price across rules." : ""}` });
  }
  const short = free !== undefined && total > free;
  topics.push({ kind: "budget", label: offer ? "Available funds" : "Total budget", alert: short,
    text: offer ? `The offer is ${eur(total)}.${free !== undefined ? " This rule has " + eur(free) + " available." : ""}` :
      `${num(videos, "video")} at ${multiple ? "an average of " : ""}${eur(price)} each comes to ${eur(total)}.`,
    why: offer ? "Money promised in other offers is already set aside." : "The budget covers all requested videos. The platform fee comes out of each payout.",
    next: short ? `Reduce the offer or review the ${eur(cents(total - free!))} shortfall before sending.` :
      offer ? "The money is reserved when you send the offer." : "Change the price or video count to see the total update. Nothing is reserved until you create the event." });
  return short ? topics.reverse() : topics;
}

type Context = {
  campaigns: Campaign[]; videos: Submission[]; offers?: BlindOffer[]; results?: EventResults[]; overview?: boolean;
};
export function activityTopics({ campaigns, videos, offers, results, overview }: Context): Topic[] {
  const topics: Topic[] = [];
  for (const event of campaigns) {
    const rows = videos.filter(v => v.campaignId === event.id);
    const open = event.status === "OPEN";
    if (overview && !open) continue;
    const firstTopic = topics.length;
    const base = `/brand/events/${encodeURIComponent(event.id)}`;
    const prefix = overview ? event.title + " · " : "";
    const link = (label: string, tab: string) => ({ label, href: base + "?tab=" + tab });
    const waiting = rows.filter(v => v.status === "VERIFIED" && v.payoutStatus === "AWAITING_BUDGET").length;
    const review = rows.filter(v => v.status === "NEEDS_REVIEW").length;
    const rejected = rows.filter(v => v.status === "REJECTED").length;
    const paid = rows.filter(v => v.payoutStatus === "PAID").length;
    const result = results?.find(r => r.campaignId === event.id);
    const reason = result?.videosRejected === rejected ? result.topRejectionReasons[0] : undefined;
    if (waiting) topics.push({ kind: "funding", label: "Unpaid videos", alert: open,
      text: `${prefix}${num(waiting, "video")} passed verification but still need${waiting === 1 ? "s" : ""} funding.`,
      why: "These videos are explicitly marked as awaiting budget. Creator limits and pending reviews are counted separately.",
      next: open ? "Check the affected rule before adding funds. Each rule has its own budget." : "Review the event’s payment history.",
      link: link("Review payouts", "videos") });
    if (review) topics.push({ kind: "review", label: "Manual review", alert: open,
      text: `${prefix}${num(review, "video")} need${review === 1 ? "s" : ""} your review.`,
      why: "An automated check couldn’t finish. This is different from failing a requirement.",
      next: "Watch each flagged video before deciding.", link: link("See videos", "videos") });
    if (rejected) topics.push({ kind: "failures", label: "Rejected videos", alert: open && !!reason && reason.count >= 2 && reason.count * 2 >= rejected,
      text: prefix + (reason ? `${reason.count} of ${rejected} rejected videos failed the “${reason.label}” check.` :
        `${rejected} of ${rows.length} submissions were rejected.`),
      why: "One submission can fail multiple checks. These are counts of videos, not individual creators.",
      next: reason && /phrase|spoken/i.test(reason.label) ? "Show the exact line creators should say, with a short example in your invitation." :
        reason && /hashtag/i.test(reason.label) ? "Include a ready-to-copy caption with the required hashtags." :
        "Review the failed checks and give creators a concrete example of what passes.", link: link("Check the brief", "brief") });
    if (offers) {
      const sent = offers.filter(o => o.campaignId === event.id);
      const n = (status: BlindOffer["status"]) => sent.filter(o => o.status === status).length;
      const pending = n("PENDING"), answered = n("ACCEPTED") + n("DECLINED");
      if (sent.length || !overview) topics.push({ kind: "offers", label: "Offer replies",
        alert: open && pending >= 2 && pending * 2 >= sent.length,
        text: prefix + (sent.length ? `${pending} of ${sent.length} offers still pending. ${n("ACCEPTED")} accepted, ${n("DECLINED")} declined and ${n("WITHDRAWN")} withdrawn.` : "No direct offers have been sent yet."),
        why: `${answered} offers have a decision. A pending offer is not a refusal. I don’t have response timestamps.`,
        next: "Check outstanding invitations before committing more funds.", link: link("See influencers", "influencers") });
    }
    const slots = event.maxVideos + (event.extraRules ?? []).reduce((s, r) => s + r.maxVideos, 0);
    const slow = open && rows.length > 0 && rows.length * 3 <= slots && !waiting && freeMoney(event) > 0;
    if (!overview || slow) topics.push({ kind: "progress", label: "Video volume", alert: slow,
      text: `${prefix}${num(rows.length, "submission")} for ${num(slots, "video slot")}. ${paid} paid so far.`,
      why: "Submissions include repeat attempts. Slots are the configured capacity across rules.",
      next: open ? "Check the brief and available funds before inviting more creators." : "Use this event as a reference for your next brief.",
      link: link("See influencers", "influencers") });
    if (!overview && open) topics.push({ kind: "budget", label: "Available budget",
      text: `${eur(freeMoney(event))} is available across this event’s rules. ${eur(event.committedEur)} is reserved for offers.`,
      why: "Available funds are the remaining escrow less outstanding commitments.",
      next: "Check the specific rule balance before making another offer." });
    for (let index = firstTopic; index < topics.length; index++) topics[index].eventId = event.id;
  }
  if (overview) {
    const pairs = new Map<string, Set<string>>();
    for (const v of videos) if (v.payoutStatus === "PAID") {
      const events = pairs.get(v.influencerId) ?? new Set<string>();
      events.add(v.campaignId);
      pairs.set(v.influencerId, events);
    }
    const again = [...pairs.values()].filter(events => events.size > 1).length;
    topics.push({ kind: "repeat", label: "Repeat creators", text: pairs.size ? `Of the ${num(pairs.size, "creator")} you’ve paid, ${again} earned payouts at more than one event.` : "There are no paid creators to compare across your events yet.",
      why: "I counted distinct paid events for each creator across your account. Multiple videos in one event count once.",
      next: "Review their previous work against the next brief before inviting them back." });
  }
  const priority: Kind[] = ["funding","review","failures","offers","progress","budget","repeat","price"];
  topics.sort((a,b) => Number(!!b.alert) - Number(!!a.alert) || priority.indexOf(a.kind) - priority.indexOf(b.kind));
  return topics.filter((t, i) => topics.findIndex(other => t.kind === other.kind) === i);
}

const intents: [Kind, RegExp][] = [
  ["failures", /reject|fail|brief|phrase|hashtag/], ["review", /manual|review/],
  ["funding", /unpaid|waiting for (funds|budget)|top up/], ["repeat", /repeat|again|returning/],
  ["price", /price|usual|typical|compar|expensive|cheap|too low|too high|range/],
  ["budget", /budget|available|fund|total|cost|money/], ["offers", /offer|answer|repl|accept|declin|pending/],
  ["progress", /progress|volume|submi|videos|paid/],
];

export function reply(question: string, topics: Topic[], current?: Topic, draft?: Draft) {
  const q = question.toLowerCase().trim();
  const say = (text: string, topic = current) => ({ text, topic });
  if (/how (fast|long|quick)|speed|slower|response time|reply time/.test(q)) {
    return say("I can’t estimate reply times. HypeUp records when an offer was sent and its current status, but not when the creator answered.");
  }
  const price = q.match(/^(?:what if (?:i (?:pay|offer) )?|try |at )?€?(\d{1,7}(?:[.,]\d{1,2})?)\s*(?:eur|€|per video)?\??$/);
  if (price && draft && draft.videos > 0) {
    const value = Number(price[1].replace(",", "."));
    if (value < 1) return say("Try a price of at least €1 per video.");
    const total = cents(value * draft.videos);
    return say(`At ${eur(value)} each, ${num(draft.videos, "video")} would cost ${eur(total)}.${draft.free !== undefined && total > draft.free ? " That exceeds this rule’s available funds." : ""} I haven’t changed your draft.`);
  }
  const kind = intents.find(([, pattern]) => pattern.test(q))?.[0];
  const match = topics.find(t => t.kind === kind);
  if (kind && !match) {
    if (kind === "price") return say("I don’t have a reliable comparison here. Check a tagged event draft or an offer with enough comparable marketplace data.");
    return say("I don’t see that signal in the available data on this screen.");
  }
  const selected = match ?? current;
  if (selected && /why|how do you know|based on|source|explain/.test(q)) return say(selected.why, selected);
  if (selected && /next|what should|suggest|recommend|fix|help me/.test(q)) return say(selected.next, selected);
  if (match) return say(match.text, match);
  return say("I can answer questions about the figures on this screen. Ask me about prices, offers, or the current tip.");
}
