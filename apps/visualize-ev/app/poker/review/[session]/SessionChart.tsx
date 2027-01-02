"use client";

import { useMemo, useRef, useState } from "react";

import { money } from "../format";
import type { Hand } from "../types";

/** Palette slots 1 and 2 (dataviz reference palette, dark steps). */
const ACTUAL = "#338ced";
const EV = "#e76624";
const W = 720;
const H = 200;
const PAD = { top: 14, right: 92, bottom: 22, left: 48 };

type Point = { i: number; hand: Hand; actual: number; ev: number };

/**
 * Hero's running result beside the running all-in EV, hand by hand, over
 * hands whose result is known. The two lines part only at all-ins that were
 * valued; everywhere else they move together.
 */
export function SessionChart({ hands, onPick }: { hands: Hand[]; onPick: (hand: Hand) => void }) {
  const points = useMemo(() => {
    let actual = 0;
    let ev = 0;
    const out: Point[] = [];
    for (const hand of hands) {
      const net = hand.result.hero_net;
      if (net === null) continue;
      actual += Math.round(net * 100);
      ev += Math.round((hand.equity?.hero_ev_net ?? net) * 100);
      out.push({ i: out.length, hand, actual: actual / 100, ev: ev / 100 });
    }
    return out;
  }, [hands]);
  const [hover, setHover] = useState<Point | null>(null);
  const svg = useRef<SVGSVGElement>(null);

  if (points.length < 2) return null;
  const values = points.flatMap((p) => [p.actual, p.ev]).concat(0);
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  const x = (i: number) => PAD.left + (i / (points.length - 1)) * (W - PAD.left - PAD.right);
  const y = (v: number) => PAD.top + ((hi - v) / span) * (H - PAD.top - PAD.bottom);
  const path = (key: "actual" | "ev") => points.map((p, k) => `${k ? "L" : "M"}${x(p.i).toFixed(1)},${y(p[key]).toFixed(1)}`).join("");
  const last = points[points.length - 1]!;
  // End labels, pushed apart when the lines finish close together.
  let [ya, ye] = [y(last.actual), y(last.ev)];
  if (Math.abs(ya - ye) < 14) {
    const mid = (ya + ye) / 2;
    const up = last.actual >= last.ev;
    ya = mid + (up ? -7 : 7);
    ye = mid + (up ? 7 : -7);
  }

  const pick = (clientX: number) => {
    const box = svg.current?.getBoundingClientRect();
    if (!box) return null;
    const sx = ((clientX - box.left) / box.width) * W;
    const k = Math.round(((sx - PAD.left) / (W - PAD.left - PAD.right)) * (points.length - 1));
    return points[Math.max(0, Math.min(points.length - 1, k))] ?? null;
  };

  return (
    <figure className="relative">
      <figcaption className="mb-1 flex items-center gap-4 font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
        <span>Running result, hand by hand</span>
        <span className="flex items-center gap-1.5">
          <svg width="14" height="2" aria-hidden>
            <line x1="0" y1="1" x2="14" y2="1" stroke={ACTUAL} strokeWidth="2" />
          </svg>
          Actual
        </span>
        <span className="flex items-center gap-1.5" title="Each all-in before the river valued at hero's equity when every other player in the pot showed">
          <svg width="14" height="2" aria-hidden>
            <line x1="0" y1="1" x2="14" y2="1" stroke={EV} strokeWidth="2" />
          </svg>
          All-in EV
        </span>
      </figcaption>
      <svg
        ref={svg}
        viewBox={`0 0 ${W} ${H}`}
        className="w-full touch-none select-none"
        role="img"
        aria-label={`Running result ${money(last.actual, true)}, all-in EV ${money(last.ev, true)} over ${points.length} hands`}
        onPointerMove={(e) => setHover(pick(e.clientX))}
        onPointerLeave={() => setHover(null)}
        onClick={(e) => {
          const p = pick(e.clientX);
          if (p) onPick(p.hand);
        }}
      >
        {/* The top and bottom of the range, unless one sits on zero's label. */}
        {[hi, lo].filter((v) => Math.abs(y(v) - y(0)) >= 12).map((v) => (
          <g key={v}>
            <line x1={PAD.left} x2={W - PAD.right} y1={y(v)} y2={y(v)} stroke="hsl(var(--border))" strokeWidth="1" />
            <text x={PAD.left - 6} y={y(v) + 3} textAnchor="end" className="fill-muted-foreground font-mono text-[10px]">
              {money(v, true)}
            </text>
          </g>
        ))}
        <line x1={PAD.left} x2={W - PAD.right} y1={y(0)} y2={y(0)} stroke="hsl(var(--muted-foreground))" strokeWidth="1.5" strokeDasharray="6 4" />
        <text x={PAD.left - 6} y={y(0) + 3} textAnchor="end" className="fill-muted-foreground font-mono text-[10px]">
          0
        </text>
        <path d={path("ev")} fill="none" stroke={EV} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
        <path d={path("actual")} fill="none" stroke={ACTUAL} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
        <text x={W - PAD.right + 6} y={ya + 3} className="fill-foreground font-mono text-[10px]">
          {money(last.actual, true)} actual
        </text>
        <text x={W - PAD.right + 6} y={ye + 3} className="fill-foreground font-mono text-[10px]">
          {money(last.ev, true)} EV
        </text>
        <text x={PAD.left} y={H - 6} className="fill-muted-foreground font-mono text-[10px]">
          hand 1
        </text>
        <text x={W - PAD.right} y={H - 6} textAnchor="end" className="fill-muted-foreground font-mono text-[10px]">
          {points.length}
        </text>
        {hover && (
          <g pointerEvents="none">
            <line x1={x(hover.i)} x2={x(hover.i)} y1={PAD.top} y2={H - PAD.bottom} stroke="hsl(var(--muted-foreground))" strokeWidth="1" />
            <circle cx={x(hover.i)} cy={y(hover.actual)} r="4" fill={ACTUAL} stroke="hsl(var(--background))" strokeWidth="2" />
            <circle cx={x(hover.i)} cy={y(hover.ev)} r="4" fill={EV} stroke="hsl(var(--background))" strokeWidth="2" />
          </g>
        )}
      </svg>
      {hover && (
        <div
          className="pointer-events-none absolute top-6 rounded-md border border-border bg-background/95 px-2 py-1.5 font-mono text-[11px] shadow"
          style={{ left: `${Math.min(70, (x(hover.i) / W) * 100)}%` }}
        >
          <div className="text-muted-foreground">
            hand {hover.i + 1} · {hover.hand.table_name}
          </div>
          <div className="flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-3" style={{ background: ACTUAL }} />
            <strong className="tabular-nums">{money(hover.actual, true)}</strong>
            <span className="text-muted-foreground">actual</span>
          </div>
          <div className="flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-3" style={{ background: EV }} />
            <strong className="tabular-nums">{money(hover.ev, true)}</strong>
            <span className="text-muted-foreground">all-in EV</span>
          </div>
        </div>
      )}
    </figure>
  );
}
