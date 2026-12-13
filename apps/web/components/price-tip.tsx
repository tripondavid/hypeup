"use client";

import { useEffect, useState } from "react";
import { Lightbulb, X } from "@phosphor-icons/react";
import type { PriceGuide, Tag } from "@contracts/types";
import { api } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { range, size, type PriceTip } from "@/lib/price-tips";

/** Usual prices for the event's niche. A failed load only means no tips. */
export function usePriceGuide(tags: Tag[]): PriceGuide | undefined {
  return useLoad(async () => tags.length ? api.priceGuide(tags) : undefined, tags.join()).data;
}

/** The value once it has stopped changing, so a tip never appears halfway through typing a price. */
function useSettled<T>(value: T, ms = 700) {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

/** Shows the tip for this price. Once closed it stays closed, whatever the price becomes. */
export function PriceHint({ price, tipFor }: { price: number; tipFor: (price: number) => PriceTip | undefined }) {
  const settled = useSettled(price);
  const [closed, setClosed] = useState(false);
  const tip = !closed && Object.is(settled, price) ? tipFor(price) : undefined;
  return <div role="status" hidden={!tip}>{tip && <div className="tip">
    <Lightbulb size={18} aria-hidden />
    <p><strong>{tip.title}</strong>{tip.text}<small>{tip.basis}{tip.source && <> <a href={tip.source} target="_blank" rel="noreferrer">Source: Cheerful</a></>}</small></p>
    <button type="button" aria-label="Close tip" title="Close" onClick={() => setClosed(true)}><X size={14} aria-hidden /></button>
  </div>}</div>;
}

/** "For creators this size, expect to pay about this much." Sizes without enough accepted offers are left out. */
export function PricesBySize({ guide }: { guide?: PriceGuide }) {
  const rows = guide?.creators.filter(row => row.accepted) ?? [];
  if (!guide?.niche || !rows.length) return null;
  const offers = rows.reduce((sum, row) => sum + row.accepted!.samples, 0);
  return <div className="size-prices">
    <h3>Usual price by creator size</h3>
    <dl>{rows.map(row => <div key={row.minFollowers}><dt>{size(row)} followers</dt><dd>{range(row.accepted!)}</dd></div>)}</dl>
    <p className="muted">Per video, from {offers} offers that creators accepted for other brands’ {guide.niche} events.</p>
  </div>;
}
