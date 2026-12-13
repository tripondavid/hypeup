import type { Campaign, EventRule } from "@contracts/types";
import { cents } from "./format";

/** One of an event's rules with its own videos, price and money. The first has no id: it is stored on the event itself. */
export type Rule = Omit<EventRule, "id"> & { id?: string };

export function eventRules(event: Campaign): Rule[] {
  const extra = event.extraRules ?? [];
  // The event's money is the total of all its rules.
  const own = (key: "budgetEur" | "escrowRemainingEur" | "committedEur") => cents(event[key] - extra.reduce((sum, rule) => sum + rule[key], 0));
  return [{
    name: event.ruleName || "Rule 1", maxVideos: event.maxVideos, payoutPerVideoEur: event.payoutPerVideoEur, rules: event.rules,
    budgetEur: own("budgetEur"), escrowRemainingEur: own("escrowRemainingEur"), committedEur: own("committedEur"),
  }, ...extra];
}

/** The rule a video or an offer is for. */
export const ruleOf = (event: Campaign, ruleId?: string) => eventRules(event).find(rule => rule.id === ruleId) ?? eventRules(event)[0];
export const freeMoney = (rule: Pick<Rule, "escrowRemainingEur" | "committedEur">) => cents(rule.escrowRemainingEur - rule.committedEur);
