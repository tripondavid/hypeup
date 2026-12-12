"use client";

import { useState } from "react";
import type { TimelinePoint } from "@contracts/types";
import { eur } from "@/lib/format";

// Validated categorical slots (dataviz reference palette, light): CVD ΔE 12.6, normal ΔE 28.1 between neighbours.
// Orange and aqua are under 3:1 on white, so every chart here has a legend and a table view.
const OUTCOMES = [
  { key: "paid", label: "Paid", color: "#257de0" },
  { key: "rejected", label: "Rejected", color: "#f47230" },
  { key: "waiting", label: "Waiting", color: "#00b894" },
] as const;
const MONEY = "#6a4ce2";
const W = 420, H = 170, LEFT = 40, BOTTOM = 22, TOP = 8;  // drawn near its on-screen size, so text stays legible

const day = (iso: string, long = false) => new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB",
  long ? { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" } : { day: "numeric", month: "short", timeZone: "UTC" });

/** Rounded top corners only, so a bar stays anchored to the baseline. */
function topBar(x: number, y: number, w: number, h: number, r = 4) {
  const rr = Math.min(r, h, w / 2);
  return `M${x},${y + h} V${y + rr} Q${x},${y} ${x + rr},${y} H${x + w - rr} Q${x + w},${y} ${x + w},${y + rr} V${y + h} Z`;
}

function niceMax(value: number) {
  if (value <= 10) return Math.max(4, Math.ceil(value / 2) * 2);  // even, so the middle gridline is a whole number
  const step = 10 ** Math.floor(Math.log10(value));
  return Math.ceil(value / step) * step;
}

type Series = { key: string; label: string; color: string; value: (p: TimelinePoint) => number };

/** Bars per day: one series, or stacked series with a 2px surface gap. Hover or focus a day for its numbers. */
function DayBars({ points, series, format, title }: {
  points: TimelinePoint[]; series: Series[]; format: (n: number) => string; title: string;
}) {
  const [hover, setHover] = useState<number>();
  const [table, setTable] = useState(false);
  const plotW = W - LEFT, plotH = H - TOP - BOTTOM;
  const totals = points.map(p => series.reduce((sum, s) => sum + s.value(p), 0));
  const max = niceMax(Math.max(...totals, 0));
  const slot = plotW / Math.max(points.length, 1);
  const barW = Math.max(2, Math.min(28, slot * 0.7));
  const y = (v: number) => TOP + plotH - (v / max) * plotH;
  const labelEvery = Math.ceil(points.length / 6);
  const shown = hover !== undefined ? points[hover] : undefined;

  return <figure className="chart">
    <div className="between">
      <figcaption>{title}</figcaption>
      <div className="row">
        {series.length > 1 && <ul className="chart-legend">{series.map(s =>
          <li key={s.key}><span style={{ background: s.color }} aria-hidden />{s.label}</li>)}</ul>}
        <button type="button" className="text-button" onClick={() => setTable(!table)}>{table ? "Show chart" : "Show table"}</button>
      </div>
    </div>
    {table ? <div className="table-scroll"><table>
      <thead><tr><th>Day</th>{series.map(s => <th key={s.key} className="amount">{s.label}</th>)}</tr></thead>
      <tbody>{points.filter((_, i) => totals[i] > 0).reverse().map(p => <tr key={p.date}>
        <td>{day(p.date, true)}</td>{series.map(s => <td key={s.key} className="amount">{format(s.value(p))}</td>)}
      </tr>)}</tbody>
    </table>{totals.every(t => t === 0) && <p className="muted">Nothing in this period.</p>}</div>
    : <div className="chart-plot" onPointerLeave={() => setHover(undefined)}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${title}, ${points.length} days. Use Show table for the numbers.`}>
        {[0, 0.5, 1].map(f => <g key={f}>
          <line x1={LEFT} x2={W} y1={y(max * f)} y2={y(max * f)} className="chart-grid" />
          <text x={LEFT - 6} y={y(max * f) + 4} textAnchor="end" className="chart-axis">{format(max * f)}</text>
        </g>)}
        {points.map((p, i) => {
          const x = LEFT + i * slot + (slot - barW) / 2;
          let base = 0;
          const parts = series.map(s => ({ s, v: s.value(p) })).filter(part => part.v > 0);
          return <g key={p.date} opacity={hover === undefined || hover === i ? 1 : 0.45}>
            {parts.map((part, j) => {
              const y0 = y(base), y1 = y(base + part.v);
              base += part.v;
              const gap = j > 0 ? 2 : 0;  // 2px surface gap between stacked segments
              const h = Math.max(0, y0 - y1 - gap);
              return j === parts.length - 1
                ? <path key={part.s.key} d={topBar(x, y1, barW, h)} fill={part.s.color} />
                : <rect key={part.s.key} x={x} y={y1 + gap} width={barW} height={h} fill={part.s.color} />;
            })}
            {i % labelEvery === 0 && <text x={x + barW / 2} y={H - 6} textAnchor="middle" className="chart-axis">{day(p.date)}</text>}
            <rect x={LEFT + i * slot} y={TOP} width={slot} height={plotH} fill="transparent"
              onPointerEnter={() => setHover(i)} onPointerMove={() => setHover(i)} />
          </g>;
        })}
      </svg>
      {shown && <div className="chart-tip" style={{
        left: `${((LEFT + (hover! + 0.5) * slot) / W) * 100}%`,
        // beside the hovered bar, never on top of it: to its left in the right half, to its right otherwise
        transform: hover! > points.length / 2 ? `translateX(calc(-100% - ${barW / 2 + 8}px))` : `translateX(${barW / 2 + 8}px)`,
      }}>
        <p className="muted">{day(shown.date, true)}</p>
        {series.map(s => <p key={s.key}><span style={{ background: s.color }} aria-hidden /><strong>{format(s.value(shown))}</strong> {s.label.toLowerCase()}</p>)}
      </div>}
    </div>}
  </figure>;
}

const whole = (n: number) => Number.isInteger(n) ? String(n) : n.toFixed(1);

/** Videos per day by outcome (stacked). */
export function VideosChart({ points, verb = "received" }: { points: TimelinePoint[]; verb?: string }) {
  return <DayBars points={points} title={`Videos ${verb} per day`} format={whole}
    series={OUTCOMES.map(o => ({ key: o.key, label: o.label, color: o.color, value: (p: TimelinePoint) => p[o.key] }))} />;
}

/** Money per day (one series, no legend). */
export function MoneyChart({ points, title }: { points: TimelinePoint[]; title: string }) {
  return <DayBars points={points} title={title} format={n => eur(n)}
    series={[{ key: "amount", label: "Amount", color: MONEY, value: p => p.amountEur }]} />;
}
