"use client";

import type { PlacedLeaf } from "@repo/ui";
import {
  deltaToneClass,
  formatAmount,
  formatCents,
  formatDeltaPp,
  formatStartET,
  metricLabel,
  statusToneClass,
  type AmountUnit,
  type DrilldownMarket,
  type MarketGame,
  type MarketLeague,
  type Metric,
} from "./types";

export interface ToggleOption<T extends string> {
  value: T;
  label: string;
  disabled?: boolean;
  title?: string;
}

export function SegmentedToggle<T extends string>({
  label,
  value,
  options,
  onChange,
  emphasizeActive = false,
}: {
  label: string;
  value: T;
  options: readonly ToggleOption<T>[];
  onChange: (next: T) => void;
  emphasizeActive?: boolean;
}) {
  return (
    <div
      role="group"
      aria-label={label}
      className="inline-flex rounded-md border border-border bg-secondary p-0.5 font-mono text-[10px] uppercase tracking-wider"
    >
      {options.map((opt) => {
        const active = value === opt.value;
        return (
          <button
            key={opt.value}
            type="button"
            disabled={opt.disabled}
            title={opt.title}
            aria-pressed={active}
            onClick={() => onChange(opt.value)}
            className={`rounded-sm px-2.5 py-1 transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
              active
                ? emphasizeActive
                  ? "bg-primary font-semibold text-primary-foreground"
                  : "bg-accent text-foreground"
                : "text-muted-foreground hover:text-foreground"
            }`}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}

export interface SummaryStats {
  total: number;
  countLabel: string;
  count: number;
  topName: string;
  topVal: string;
  moverName: string;
  moverDelta: number | null;
}

export function SummaryStrip({
  stats,
  metric,
  unit,
}: {
  stats: SummaryStats;
  metric: Metric;
  unit: AmountUnit;
}) {
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
      <div className="rounded-md border border-border bg-card px-3 py-2">
        <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
          Displayed {metricLabel(metric)}
        </div>
        <div className="mt-0.5 font-mono text-base font-bold tabular-nums text-foreground">
          {formatAmount(stats.total, unit)}
        </div>
      </div>
      <div className="rounded-md border border-border bg-card px-3 py-2">
        <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
          {stats.countLabel}
        </div>
        <div className="mt-0.5 font-mono text-base font-bold tabular-nums text-foreground">
          {stats.count}
        </div>
      </div>
      <div className="rounded-md border border-border bg-card px-3 py-2">
        <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
          Largest Tile
        </div>
        <div className="mt-0.5 truncate font-sans text-xs font-semibold text-foreground">
          {stats.topName}
        </div>
        <div className="font-mono text-[11px] tabular-nums text-primary">{stats.topVal}</div>
      </div>
      <div className="rounded-md border border-border bg-card px-3 py-2">
        <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
          Biggest 24h Move
        </div>
        <div className="mt-0.5 truncate font-sans text-xs font-semibold text-foreground">
          {stats.moverName}
        </div>
        <div className={`font-mono text-[11px] tabular-nums ${deltaToneClass(stats.moverDelta)}`}>
          {formatDeltaPp(stats.moverDelta)}
        </div>
      </div>
    </div>
  );
}

export function OverviewTooltip({
  leaf,
  unit,
}: {
  leaf: PlacedLeaf<MarketGame>;
  unit: AmountUnit;
}) {
  const g = leaf.item.data;
  if (!g) return null;
  return (
    <div className="space-y-1.5 font-mono text-[11px]">
      <div className="flex items-center justify-between gap-2 text-[10px] uppercase tracking-wider">
        <span className="text-primary">{leaf.groupLabel}</span>
        <span className={statusToneClass(g.status)}>{g.status}</span>
      </div>
      <div className="font-sans text-xs font-semibold text-foreground">{g.title}</div>
      {g.startTime && (
        <div className="text-[10px] text-muted-foreground">{formatStartET(g.startTime)} ET</div>
      )}
      {g.outcomes.length > 0 && (
        <div className="space-y-0.5 border-t border-border pt-1">
          {g.outcomes.slice(0, 2).map((o) => (
            <div key={o.name} className="flex items-center justify-between gap-2 tabular-nums">
              <span className="truncate text-foreground/90">{o.name}</span>
              <span className="shrink-0">
                <span className="text-foreground">{formatCents(o.price)}</span>
                {o.priceChange24h != null && (
                  <span className={`ml-1.5 text-[10px] ${deltaToneClass(o.priceChange24h)}`}>
                    {formatDeltaPp(o.priceChange24h)}
                  </span>
                )}
              </span>
            </div>
          ))}
        </div>
      )}
      <div className="grid grid-cols-2 gap-x-3 gap-y-0.5 border-t border-border pt-1 text-[10px] tabular-nums">
        <span className="text-muted-foreground">24h Vol</span>
        <span className="text-right text-foreground">{formatAmount(g.volume24h, unit)}</span>
        <span className="text-muted-foreground">Total Vol</span>
        <span className="text-right text-foreground">{formatAmount(g.volume, unit)}</span>
        <span className="text-muted-foreground">Open Int</span>
        <span className="text-right text-foreground">{formatAmount(g.openInterest, unit)}</span>
      </div>
      <div className="pt-0.5 text-[9px] uppercase tracking-wider text-primary/80">
        Click to drill into spreads, totals & props
      </div>
    </div>
  );
}

export function DrilldownTooltip({
  leaf,
  unit,
}: {
  leaf: PlacedLeaf<DrilldownMarket>;
  unit: AmountUnit;
}) {
  const m = leaf.item.data;
  if (!m) return null;
  return (
    <div className="space-y-1.5 font-mono text-[11px]">
      <div className="flex items-center justify-between gap-2 text-[10px] uppercase tracking-wider text-primary">
        <span>{leaf.groupLabel}</span>
        <span>{(leaf.shareOfTotal * 100).toFixed(1)}%</span>
      </div>
      <div className="font-sans text-xs font-semibold text-foreground">{m.label}</div>
      <div className="grid grid-cols-2 gap-x-3 gap-y-0.5 border-t border-border pt-1 text-[10px] tabular-nums">
        <span className="text-muted-foreground">Price</span>
        <span className="text-right text-foreground">{m.sublabel ?? formatCents(m.price)}</span>
        <span className="text-muted-foreground">24h Move</span>
        <span className={`text-right ${deltaToneClass(m.priceChange24h)}`}>
          {formatDeltaPp(m.priceChange24h)}
        </span>
        <span className="text-muted-foreground">24h Vol</span>
        <span className="text-right text-foreground">{formatAmount(m.volume24h, unit)}</span>
        <span className="text-muted-foreground">Total Vol</span>
        <span className="text-right text-foreground">{formatAmount(m.volume, unit)}</span>
        {m.openInterest != null && (
          <>
            <span className="text-muted-foreground">Open Int</span>
            <span className="text-right text-foreground">
              {formatAmount(m.openInterest, unit)}
            </span>
          </>
        )}
      </div>
    </div>
  );
}

export function OverviewTable({
  rows,
  metric,
  unit,
  onSelectGame,
}: {
  rows: Array<{ league: MarketLeague; game: MarketGame }>;
  metric: Metric;
  unit: AmountUnit;
  onSelectGame: (leagueId: string, leagueLabel: string, game: MarketGame) => void;
}) {
  if (rows.length === 0) return null;
  return (
    <div className="overflow-hidden rounded-md border border-border bg-card">
      <div className="flex items-center justify-between border-b border-border bg-secondary px-3 py-2 font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
        <span>Top Games by {metricLabel(metric)}</span>
        <span>Click any row to inspect markets</span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[640px] text-left font-mono text-xs">
          <thead className="border-b border-border text-[10px] uppercase tracking-wider text-muted-foreground">
            <tr>
              <th className="px-3 py-2">League</th>
              <th className="px-3 py-2">Matchup</th>
              <th className="px-3 py-2">Status</th>
              <th className="px-3 py-2">24h-ago Favorite</th>
              <th className="px-3 py-2 text-right">24h Move</th>
              <th className="px-3 py-2 text-right">24h Vol</th>
              <th className="px-3 py-2 text-right">Total Vol</th>
              <th className="px-3 py-2 text-right">Open Int</th>
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, 25).map(({ league, game }) => (
              <tr
                key={`${league.id}:${game.id}`}
                onClick={() => onSelectGame(league.id, league.label, game)}
                className="cursor-pointer border-t border-border transition-colors hover:bg-secondary/70"
              >
                <td className="px-3 py-2 font-bold text-primary">{league.label}</td>
                <td className="px-3 py-2 font-sans font-medium text-foreground">{game.title}</td>
                <td className="px-3 py-2 text-[10px] uppercase">
                  <span className={statusToneClass(game.status)}>{game.status}</span>
                </td>
                <td className="px-3 py-2 tabular-nums text-foreground/90">
                  {game.favorite
                    ? `${game.favorite.name} (${formatCents(game.favorite.price)})`
                    : "--"}
                </td>
                <td
                  className={`px-3 py-2 text-right tabular-nums ${deltaToneClass(
                    game.favorite?.priceChange24h,
                  )}`}
                >
                  {formatDeltaPp(game.favorite?.priceChange24h)}
                </td>
                <td className="px-3 py-2 text-right tabular-nums text-foreground">
                  {formatAmount(game.volume24h, unit)}
                </td>
                <td className="px-3 py-2 text-right tabular-nums text-muted-foreground">
                  {formatAmount(game.volume, unit)}
                </td>
                <td className="px-3 py-2 text-right tabular-nums text-muted-foreground">
                  {formatAmount(game.openInterest, unit)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function DrilldownTable({
  title,
  rows,
  unit,
  showOpenInterest,
}: {
  title: string;
  rows: Array<{ category: string; market: DrilldownMarket }>;
  unit: AmountUnit;
  showOpenInterest: boolean;
}) {
  if (rows.length === 0) return null;
  return (
    <div className="overflow-hidden rounded-md border border-border bg-card">
      <div className="flex items-center justify-between border-b border-border bg-secondary px-3 py-2 font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
        <span>Top Markets inside {title}</span>
        <span>{rows.length} active lines</span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[600px] text-left font-mono text-xs">
          <thead className="border-b border-border text-[10px] uppercase tracking-wider text-muted-foreground">
            <tr>
              <th className="px-3 py-2">Category</th>
              <th className="px-3 py-2">Market</th>
              <th className="px-3 py-2 text-right">Price</th>
              <th className="px-3 py-2 text-right">24h Move</th>
              <th className="px-3 py-2 text-right">24h Vol</th>
              <th className="px-3 py-2 text-right">Total Vol</th>
              {showOpenInterest && <th className="px-3 py-2 text-right">Open Int</th>}
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, 30).map(({ category, market }) => (
              <tr key={`${category}:${market.id}`} className="border-t border-border">
                <td className="px-3 py-2 text-primary">{category}</td>
                <td className="px-3 py-2 font-sans font-medium text-foreground">{market.label}</td>
                <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums text-foreground">
                  {market.sublabel ?? formatCents(market.price)}
                </td>
                <td
                  className={`px-3 py-2 text-right tabular-nums ${deltaToneClass(
                    market.priceChange24h,
                  )}`}
                >
                  {formatDeltaPp(market.priceChange24h)}
                </td>
                <td className="px-3 py-2 text-right tabular-nums text-foreground">
                  {formatAmount(market.volume24h, unit)}
                </td>
                <td className="px-3 py-2 text-right tabular-nums text-muted-foreground">
                  {formatAmount(market.volume, unit)}
                </td>
                {showOpenInterest && (
                  <td className="px-3 py-2 text-right tabular-nums text-muted-foreground">
                    {market.openInterest != null ? formatAmount(market.openInterest, unit) : "--"}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
