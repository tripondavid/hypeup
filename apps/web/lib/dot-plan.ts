import { TAGS } from "@contracts/types";

// Only fixed queries can leave the interpreter. No model-supplied prose, IDs,
// URLs, data expressions or database syntax ever reach the report executor.
export const reports = {
  prices: "usual prices", offers: "offer acceptance", failures: "rejection reasons",
  spend: "spend", videos: "video results", refunds: "refunds", repeat: "repeat bookings",
  fees: "platform fees", brands: "top brands", creators: "top creators", local: "",
} as const;
const teamOnly = new Set(["fees","brands","creators"]);
const keys = ["report","days","tags","followers","videos"];
export const planSchema = {
  type: "object", additionalProperties: false, required: keys, properties: {
    report: { type:"string", enum:Object.keys(reports) },
    days: { type:"integer", enum:[-1,0,7,30,90] },
    tags: { type:"array", items:{ type:"string", enum:[...TAGS] }, maxItems:3 },
    followers: { type:"integer", minimum:0, maximum:1000000000 },
    videos: { type:"integer", minimum:0, maximum:5000 },
  },
};

export function validatePlan(input: unknown, team: boolean): string | null {
  if (!input || typeof input !== "object" || Object.keys(input).some(k => !keys.includes(k))) return null;
  const { report, days, tags, followers, videos } = input as Record<string, unknown>;
  if (typeof report !== "string" || !Object.hasOwn(reports,report) || report === "local") return null;
  if (team ? ["offers","repeat","prices"].includes(report) : teamOnly.has(report)) return null;
  if (typeof days !== "number" || !planSchema.properties.days.enum.includes(days)) return null;
  if (!Array.isArray(tags) || tags.length>3 || !tags.every(t=>TAGS.includes(t))) return null;
  if (typeof followers !== "number" || !Number.isInteger(followers) || followers<0 || followers>1e9) return null;
  if (typeof videos !== "number" || !Number.isInteger(videos) || videos<0 || videos>5000) return null;
  if (report !== "prices" && (followers || videos)) return null;
  const phrase = reports[report as keyof typeof reports];
  return [phrase, ...tags, days === -1 ? "all time" : days ? `last ${days} days` : "",
    followers ? `${followers} followers` : "", videos ? `${videos} videos` : ""].filter(Boolean).join(" ");
}

export function usesKnownNumbers(answer: string, context: string): boolean {
  const numbers = (text: string) => Array.from(text.matchAll(/\d+(?:,\d{3})*(?:\.\d+)?(?:\s*[km](?![a-z]))?/gi), ([value]) => {
    const formatted = value.replace(/[,\s]/g, "").toLowerCase();
    const amount = parseFloat(formatted);
    return formatted.endsWith("k") ? amount * 1000 : formatted.endsWith("m") ? amount * 1000000 : amount;
  });
  const known = new Set(numbers(context));
  return numbers(answer).every(value => known.has(value));
}
