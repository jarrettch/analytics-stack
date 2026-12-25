"use client";

import { scaleLinear } from "d3-scale";
import { Scrolly } from "./Scrolly";

/** [contact point in inches, "f" | "b" | "o" for pitch type, 1 if missed] */
export type Swing = [number, string, number];

export interface SwingPeriod {
  label: string;
  contactPoint: number;
  batSpeed: number;
  breakingMissRate: number;
  swings: Swing[];
}

const WIDTH = 400;
const ROW = 73;
const LABEL = 20;
const BAND = 36;
const TICKS = [0, 20, 40, 60];
const FADE = "transition-opacity duration-500 motion-reduce:transition-none";

export function SwingChart({
  mode,
  periods,
  steps,
}: {
  mode: "swings" | "misses";
  periods: SwingPeriod[];
  steps: string[];
}) {
  const last = periods.length - 1;

  return (
    <Scrolly steps={steps}>
      {(step) => {
        const rowOpacity = (row: number) => {
          if (mode === "misses") {
            return step === 2 && row !== 0 && row !== last ? 0.15 : 1;
          }
          if (row > step) return 0;
          return row === step || row === 0 || step === last ? 1 : 0.4;
        };
        return (
          <SwingRows
            periods={periods}
            rowOpacity={rowOpacity}
            breakingOnly={mode === "misses"}
            showMisses={mode === "misses" && step >= 1}
          />
        );
      }}
    </Scrolly>
  );
}

function SwingRows({
  periods,
  rowOpacity,
  breakingOnly,
  showMisses,
}: {
  periods: SwingPeriod[];
  rowOpacity: (row: number) => number;
  breakingOnly: boolean;
  showMisses: boolean;
}) {
  const x = scaleLinear()
    .domain([-5, 70])
    .range([8, WIDTH - 8])
    .clamp(true);
  const bottom = periods.length * ROW;

  return (
    <figure>
      <Legend
        items={
          showMisses
            ? [
                ["bg-dodger/40", "Breaking ball, made contact"],
                ["bg-number", "Breaking ball, missed"],
              ]
            : breakingOnly
              ? [
                  ["bg-dodger", "Breaking ball"],
                  ["bg-dodger/15", "Other pitch"],
                ]
              : [["bg-dodger/50", "One swing"]]
        }
      />
      <svg
        viewBox={`0 0 ${WIDTH} ${bottom + 38}`}
        className="mt-2 max-h-[56svh] w-full lg:max-h-[82vh]"
        role="img"
        aria-label={periods
          .map((p) =>
            breakingOnly
              ? `${p.label}: missed ${Math.round(p.breakingMissRate * 100)}% of swings at breaking balls`
              : `${p.label}: contact point ${p.contactPoint} inches, bat speed ${p.batSpeed} mph`,
          )
          .join(". ")}
      >
        {TICKS.map((tick) => (
          <g key={tick}>
            <line
              x1={x(tick)}
              x2={x(tick)}
              y1={LABEL}
              y2={bottom}
              className="stroke-line"
            />
            <text
              x={x(tick)}
              y={bottom + 14}
              textAnchor="middle"
              className="fill-muted text-[12px]"
            >
              {tick}
            </text>
          </g>
        ))}
        <text
          x={WIDTH / 2}
          y={bottom + 32}
          textAnchor="middle"
          className="fill-muted text-[12px]"
        >
          Inches in front of his body
        </text>

        {periods.map((period, row) => (
          <g
            key={period.label}
            transform={`translate(0 ${row * ROW})`}
            style={{ opacity: rowOpacity(row) }}
            className={FADE}
          >
            <text x={8} y={13} className="fill-ink text-[14px] font-semibold">
              {period.label}
            </text>
            <text
              x={WIDTH - 8}
              y={13}
              textAnchor="end"
              className="fill-ink text-[14px] font-semibold"
            >
              {breakingOnly
                ? showMisses &&
                  `missed ${Math.round(period.breakingMissRate * 100)}%`
                : `${period.batSpeed} mph`}
            </text>
            <Dots period={period} x={x} {...{ breakingOnly, showMisses }} />
            {!breakingOnly && (
              <g>
                <line
                  x1={x(period.contactPoint)}
                  x2={x(period.contactPoint)}
                  y1={LABEL}
                  y2={LABEL + BAND}
                  className="stroke-ink"
                  strokeWidth={2}
                />
                <text
                  x={x(period.contactPoint)}
                  y={LABEL + BAND + 13}
                  textAnchor="middle"
                  className="fill-ink stroke-white text-[13px] font-semibold"
                  strokeWidth={4}
                  paintOrder="stroke"
                >
                  {period.contactPoint.toFixed(1)} in
                </text>
              </g>
            )}
          </g>
        ))}
      </svg>
    </figure>
  );
}

function Dots({
  period,
  x,
  breakingOnly,
  showMisses,
}: {
  period: SwingPeriod;
  x: (inches: number) => number;
  breakingOnly: boolean;
  showMisses: boolean;
}) {
  // Spreads dots evenly down the row. The height carries no meaning.
  const dots = period.swings.map(([inches, pitch, missed], i) => ({
    cx: x(inches),
    cy: LABEL + 3 + ((i * 0.618034) % 1) * (BAND - 6),
    kind: pitch !== "b" ? "other" : missed ? "missed" : "contact",
    i,
  }));
  const layer = (kind: string, r: number, className: string) => (
    <g
      className={`${className} transition-[opacity,fill] duration-500 motion-reduce:transition-none`}
    >
      {dots
        .filter((dot) => dot.kind === kind)
        .map(({ cx, cy, i }) => (
          <circle key={i} cx={cx} cy={cy} r={r} />
        ))}
    </g>
  );

  return (
    <>
      {layer(
        "other",
        2,
        breakingOnly
          ? showMisses
            ? "fill-dodger opacity-0"
            : "fill-dodger opacity-10"
          : "fill-dodger opacity-40",
      )}
      {layer(
        "contact",
        breakingOnly ? 2.6 : 2,
        breakingOnly && !showMisses
          ? "fill-dodger opacity-80"
          : "fill-dodger opacity-40",
      )}
      {layer(
        "missed",
        breakingOnly ? 2.6 : 2,
        showMisses
          ? "fill-number opacity-90"
          : breakingOnly
            ? "fill-dodger opacity-80"
            : "fill-dodger opacity-40",
      )}
    </>
  );
}

export function Legend({ items }: { items: [string, string][] }) {
  return (
    <ul className="flex min-h-6 flex-wrap gap-x-5 gap-y-1 text-sm text-muted">
      {items.map(([color, label]) => (
        <li key={label} className="flex items-center gap-2">
          <span className={`size-2.5 rounded-full ${color}`} />
          {label}
        </li>
      ))}
    </ul>
  );
}
