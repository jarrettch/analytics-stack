"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  ArrowLeft,
  ChevronRight,
  ExternalLink,
  LayoutGrid,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import {
  Treemap,
  type PlacedLeaf,
  type TreemapColorMode,
  type TreemapGroup,
} from "@repo/ui";

type Venue = "kalshi" | "polymarket";
type Metric = "volume24h" | "volume" | "openInterest";
type StatusFilter = "active" | "live" | "upcoming" | "all";
type GameStatus = "live" | "upcoming" | "ended";

interface MarketOutcome {
  name: string;
  ticker?: string | null;
  price: number | null;
  priceChange24h: number | null;
  volume?: number | null;
  volume24h?: number | null;
  openInterest?: number | null;
}

interface MarketGame {
  id: string;
  eventKey: string;
  league: string;
  title: string;
  shortLabel: string;
  status: GameStatus;
  startTime: string | null;
  score: string | null;
  period: string | null;
  volume: number;
  volume24h: number;
  openInterest: number;
  liquidity: number | null;
  marketsCount: number;
  favorite: MarketOutcome | null;
  outcomes: MarketOutcome[];
  url: string | null;
}

interface MarketLeague {
  id: string;
  label: string;
  games: MarketGame[];
}

interface TreemapPayload {
  venue: Venue;
  availableVenues?: Venue[];
  unit: "contracts" | "usd";
  updatedAt: string;
  leagues: MarketLeague[];
  errors: string[];
}

interface DrilldownMarket {
  id: string;
  label: string;
  sublabel: string | null;
  marketType: string;
  price: number | null;
  priceChange24h: number | null;
  volume: number;
  volume24h: number;
  openInterest: number | null;
}

interface DrilldownCategory {
  id: string;
  label: string;
  markets: DrilldownMarket[];
}

interface GameDetailPayload {
  venue: Venue;
  unit: "contracts" | "usd";
  league: string;
  gameId: string;
  title: string;
  status: GameStatus;
  startTime: string | null;
  score: string | null;
  period: string | null;
  updatedAt: string;
  totalVolume: number;
  totalVolume24h: number;
  totalOpenInterest: number;
  url: string | null;
  categories: DrilldownCategory[];
}

const POLL_MS = 60_000;

function formatAmount(value: number, unit: "contracts" | "usd"): string {
  const prefix = unit === "usd" ? "$" : "";
  if (value >= 1_000_000) return `${prefix}${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 1_000) return `${prefix}${(value / 1_000).toFixed(1)}K`;
  return `${prefix}${Math.round(value).toLocaleString("en-US")}`;
}

function formatCents(price: number | null | undefined): string {
  if (price == null || !Number.isFinite(price)) return "--";
  return `${Math.round(price * 100)}¢`;
}

function formatDeltaPp(delta: number | null | undefined): string {
  if (delta == null || !Number.isFinite(delta)) return "--";
  const pts = delta * 100;
  const sign = pts > 0 ? "+" : "";
  return `${sign}${pts.toFixed(1)}pp`;
}

function formatUpdatedET(iso: string | null): string {
  if (!iso) return "--";
  return new Date(iso).toLocaleTimeString("en-US", {
    timeZone: "America/New_York",
    hour: "numeric",
    minute: "2-digit",
  });
}

function formatStartET(iso: string | null): string {
  if (!iso) return "";
  return new Date(iso).toLocaleString("en-US", {
    timeZone: "America/New_York",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function metricLabel(metric: Metric): string {
  if (metric === "volume24h") return "24h Vol";
  if (metric === "openInterest") return "Open Int";
  return "Total Vol";
}

function gameMetricValue(game: MarketGame, metric: Metric): number {
  if (metric === "volume24h") return game.volume24h;
  if (metric === "openInterest") return game.openInterest;
  return game.volume;
}

function marketMetricValue(mkt: DrilldownMarket, metric: Metric): number {
  if (metric === "volume24h") return mkt.volume24h;
  if (metric === "openInterest") return mkt.openInterest ?? mkt.volume24h;
  return mkt.volume;
}

function matchesStatus(status: GameStatus, filter: StatusFilter): boolean {
  if (filter === "all") return true;
  if (filter === "active") return status !== "ended";
  return status === filter;
}

export default function MarketsPage() {
  const [venue, setVenue] = useState<Venue>("polymarket");
  const [metric, setMetric] = useState<Metric>("volume24h");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("active");
  const [colorMode, setColorMode] = useState<TreemapColorMode>("diverging");
  const [selectedLeague, setSelectedLeague] = useState<string>("all");
  const [search, setSearch] = useState("");

  const [payload, setPayload] = useState<TreemapPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [selectedGame, setSelectedGame] = useState<{
    league: string;
    leagueLabel: string;
    game: MarketGame;
  } | null>(null);
  const [drilldown, setDrilldown] = useState<GameDetailPayload | null>(null);
  const [drilldownLoading, setDrilldownLoading] = useState(false);
  const [drilldownError, setDrilldownError] = useState<string | null>(null);

  const apiBase = process.env.NEXT_PUBLIC_API_URL ?? "";

  const loadTreemap = useCallback(
    async (targetVenue: Venue, options?: { manual?: boolean; showLoader?: boolean }) => {
      if (options?.manual) setRefreshing(true);
      else if (options?.showLoader) setLoading(true);
      setError(null);

      try {
        const res = await fetch(`${apiBase}/api/markets/treemap?venue=${targetVenue}`);
        if (!res.ok) throw new Error(`${targetVenue} feed returned ${res.status}`);
        const data = (await res.json()) as TreemapPayload;
        setPayload(data);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Could not load prediction market feed");
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [apiBase],
  );

  useEffect(() => {
    setSelectedGame(null);
    setDrilldown(null);
    setDrilldownError(null);
    setSelectedLeague("all");
    loadTreemap(venue, { showLoader: true });
  }, [venue, loadTreemap]);

  useEffect(() => {
    const timer = setInterval(() => {
      if (!document.hidden && !selectedGame) {
        loadTreemap(venue);
      }
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [venue, selectedGame, loadTreemap]);

  const openDrilldown = useCallback(
    async (leagueId: string, leagueLabel: string, game: MarketGame) => {
      setSelectedGame({ league: leagueId, leagueLabel, game });
      setDrilldown(null);
      setDrilldownError(null);
      setDrilldownLoading(true);
      try {
        const res = await fetch(
          `${apiBase}/api/markets/game/${venue}/${encodeURIComponent(leagueId)}/${encodeURIComponent(game.id)}`,
        );
        if (!res.ok) throw new Error(`Game drill-down returned ${res.status}`);
        const detail = (await res.json()) as GameDetailPayload;
        setDrilldown(detail);
      } catch (err) {
        setDrilldownError(err instanceof Error ? err.message : "Could not load game markets");
      } finally {
        setDrilldownLoading(false);
      }
    },
    [apiBase, venue],
  );

  const availableVenues: Venue[] = payload?.availableVenues?.length
    ? payload.availableVenues
    : ["polymarket"];
  const unit: "contracts" | "usd" = payload?.unit ?? (venue === "kalshi" ? "contracts" : "usd");
  const query = search.trim().toLowerCase();

  // Filtered slate games for overview mode.
  const filteredLeagues = useMemo(() => {
    if (!payload) return [];
    return payload.leagues
      .filter((lg) => selectedLeague === "all" || lg.id === selectedLeague)
      .map((lg) => ({
        ...lg,
        games: lg.games.filter((g) => {
          if (!matchesStatus(g.status, statusFilter)) return false;
          if (gameMetricValue(g, metric) <= 0) return false;
          if (!query) return true;
          return (
            g.title.toLowerCase().includes(query) ||
            g.shortLabel.toLowerCase().includes(query) ||
            lg.label.toLowerCase().includes(query)
          );
        }),
      }))
      .filter((lg) => lg.games.length > 0);
  }, [payload, selectedLeague, statusFilter, metric, query]);

  const overviewGroups: TreemapGroup<MarketGame>[] = useMemo(
    () =>
      filteredLeagues.map((lg) => ({
        id: lg.id,
        label: lg.label,
        items: lg.games.map((g) => {
          const favText = g.favorite
            ? `${g.favorite.name} ${formatCents(g.favorite.price)}`
            : null;
          const liveSuffix = g.score ? `${g.score}${g.period ? ` ${g.period}` : ""}` : null;
          return {
            id: `${lg.id}:${g.id}`,
            label: g.shortLabel,
            sublabel: liveSuffix ?? favText,
            value: gameMetricValue(g, metric),
            delta: g.favorite?.priceChange24h ?? null,
            categoryKey: lg.id,
            badge: g.status === "live" ? "LIVE" : g.status === "ended" ? "END" : null,
            dimmed: g.status === "ended",
            data: g,
          };
        }),
      })),
    [filteredLeagues, metric],
  );

  const drilldownGroups: TreemapGroup<DrilldownMarket>[] = useMemo(() => {
    if (!drilldown) return [];
    return drilldown.categories
      .map((cat) => ({
        id: cat.id,
        label: cat.label,
        items: cat.markets
          .filter((m) => {
            if (marketMetricValue(m, metric) <= 0) return false;
            if (!query) return true;
            return (
              m.label.toLowerCase().includes(query) ||
              cat.label.toLowerCase().includes(query)
            );
          })
          .map((m) => ({
            id: `${cat.id}:${m.id}`,
            label: m.label,
            sublabel: m.sublabel,
            value: marketMetricValue(m, metric),
            delta: m.priceChange24h,
            categoryKey: cat.id,
            data: m,
          })),
      }))
      .filter((cat) => cat.items.length > 0);
  }, [drilldown, metric, query]);

  const flatOverviewGames = useMemo(
    () =>
      filteredLeagues
        .flatMap((lg) => lg.games.map((game) => ({ league: lg, game })))
        .sort((a, b) => gameMetricValue(b.game, metric) - gameMetricValue(a.game, metric)),
    [filteredLeagues, metric],
  );

  const flatDrilldownMarkets = useMemo(() => {
    if (!drilldown) return [];
    return drilldown.categories
      .flatMap((cat) => cat.markets.map((market) => ({ category: cat.label, market })))
      .filter(({ market, category }) => {
        if (marketMetricValue(market, metric) <= 0) return false;
        if (!query) return true;
        return (
          market.label.toLowerCase().includes(query) ||
          category.toLowerCase().includes(query)
        );
      })
      .sort((a, b) => marketMetricValue(b.market, metric) - marketMetricValue(a.market, metric));
  }, [drilldown, metric, query]);

  const summaryStats = useMemo(() => {
    if (selectedGame && drilldown) {
      const total = flatDrilldownMarkets.reduce(
        (acc, row) => acc + marketMetricValue(row.market, metric),
        0,
      );
      const top = flatDrilldownMarkets[0];
      const biggestMove = [...flatDrilldownMarkets]
        .filter((row) => row.market.priceChange24h != null)
        .sort(
          (a, b) =>
            Math.abs(b.market.priceChange24h ?? 0) - Math.abs(a.market.priceChange24h ?? 0),
        )[0];
      return {
        total,
        countLabel: "Markets",
        count: flatDrilldownMarkets.length,
        topName: top ? top.market.label : "--",
        topVal: top ? formatAmount(marketMetricValue(top.market, metric), unit) : "--",
        moverName: biggestMove ? biggestMove.market.label : "--",
        moverDelta: biggestMove ? biggestMove.market.priceChange24h : null,
      };
    }

    const total = flatOverviewGames.reduce((acc, row) => acc + gameMetricValue(row.game, metric), 0);
    const top = flatOverviewGames[0];
    const biggestMove = [...flatOverviewGames]
      .filter((row) => row.game.favorite?.priceChange24h != null)
      .sort(
        (a, b) =>
          Math.abs(b.game.favorite?.priceChange24h ?? 0) -
          Math.abs(a.game.favorite?.priceChange24h ?? 0),
      )[0];
    return {
      total,
      countLabel: "Games",
      count: flatOverviewGames.length,
      topName: top ? top.game.shortLabel : "--",
      topVal: top ? formatAmount(gameMetricValue(top.game, metric), unit) : "--",
      moverName: biggestMove ? biggestMove.game.shortLabel : "--",
      moverDelta: biggestMove?.game.favorite?.priceChange24h ?? null,
    };
  }, [selectedGame, drilldown, flatDrilldownMarkets, flatOverviewGames, metric, unit]);

  const formatVal = useCallback((v: number) => formatAmount(v, unit), [unit]);

  const renderOverviewTooltip = useCallback(
    (leaf: PlacedLeaf<MarketGame>) => {
      const g = leaf.item.data;
      if (!g) return null;
      return (
        <div className="space-y-1.5 font-mono text-[11px]">
          <div className="flex items-center justify-between gap-2 text-[10px] uppercase tracking-wider">
            <span className="text-primary">{leaf.groupLabel}</span>
            <span
              className={
                g.status === "live"
                  ? "text-emerald-400"
                  : g.status === "ended"
                    ? "text-muted-foreground"
                    : "text-foreground/70"
              }
            >
              {g.status}
            </span>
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
                      <span
                        className={`ml-1.5 text-[10px] ${
                          o.priceChange24h > 0
                            ? "text-emerald-400"
                            : o.priceChange24h < 0
                              ? "text-rose-400"
                              : "text-muted-foreground"
                        }`}
                      >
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
    },
    [unit],
  );

  const renderDrilldownTooltip = useCallback(
    (leaf: PlacedLeaf<DrilldownMarket>) => {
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
            <span className="text-right text-foreground">{formatCents(m.price)}</span>
            <span className="text-muted-foreground">24h Move</span>
            <span
              className={`text-right ${
                (m.priceChange24h ?? 0) > 0
                  ? "text-emerald-400"
                  : (m.priceChange24h ?? 0) < 0
                    ? "text-rose-400"
                    : "text-muted-foreground"
              }`}
            >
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
    },
    [unit],
  );

  return (
    <main className="min-h-screen bg-background px-4 py-6">
      <div className="mx-auto max-w-6xl space-y-4">
        {/* Header */}
        <div>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <Link
                href="/"
                className="flex items-center gap-1.5 font-mono text-xs uppercase tracking-wider text-muted-foreground transition-colors hover:text-foreground"
              >
                <ArrowLeft className="size-4" />
                All Games
              </Link>
              <span className="text-border">/</span>
              <LayoutGrid className="size-4 text-primary" />
              <h1 className="font-sans text-lg font-bold text-foreground">
                Market Volume Treemap
              </h1>
              <span className="rounded-sm border border-border bg-secondary px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-primary">
                {unit === "contracts" ? "Contracts ($1 notional)" : "USD Volume"}
              </span>
            </div>

            <div className="flex items-center gap-3 font-mono text-[10px] text-muted-foreground">
              <span>Updated {formatUpdatedET(payload?.updatedAt ?? null)} ET</span>
              <button
                type="button"
                onClick={() => {
                  if (selectedGame) {
                    openDrilldown(
                      selectedGame.league,
                      selectedGame.leagueLabel,
                      selectedGame.game,
                    );
                  } else {
                    loadTreemap(venue, { manual: true });
                  }
                }}
                disabled={refreshing || drilldownLoading}
                className="inline-flex items-center gap-1 rounded-sm border border-border bg-secondary px-2 py-1 uppercase tracking-wider text-foreground transition-colors hover:bg-accent disabled:opacity-50"
              >
                <RefreshCw
                  className={`size-3 ${refreshing || drilldownLoading ? "animate-spin" : ""}`}
                />
                Refresh
              </button>
            </div>
          </div>
          <div className="mt-2 h-px w-full bg-border" />
        </div>

        {/* Controls */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            {/* Venue toggle (shown only when more than one venue is enabled) */}
            {availableVenues.length > 1 ? (
              <div className="inline-flex rounded-md border border-border bg-secondary p-0.5 font-mono text-[11px] uppercase tracking-wider">
                {availableVenues.map((v) => (
                  <button
                    key={v}
                    type="button"
                    onClick={() => setVenue(v)}
                    className={`rounded-sm px-3 py-1 transition-colors ${
                      venue === v
                        ? "bg-primary font-semibold text-primary-foreground"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {v}
                  </button>
                ))}
              </div>
            ) : (
              <span className="inline-flex items-center rounded-md border border-border bg-secondary px-3 py-1.5 font-mono text-[11px] font-semibold uppercase tracking-wider text-primary">
                {venue}
              </span>
            )}

            {/* Metric toggle */}
            <div className="inline-flex rounded-md border border-border bg-secondary p-0.5 font-mono text-[10px] uppercase tracking-wider">
              {(["volume24h", "volume", "openInterest"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setMetric(m)}
                  className={`rounded-sm px-2.5 py-1 transition-colors ${
                    metric === m
                      ? "bg-accent text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {metricLabel(m)}
                </button>
              ))}
            </div>

            {/* Status toggle (overview only) */}
            {!selectedGame && (
              <div className="inline-flex rounded-md border border-border bg-secondary p-0.5 font-mono text-[10px] uppercase tracking-wider">
                {(["active", "live", "upcoming", "all"] as const).map((s) => (
                  <button
                    key={s}
                    type="button"
                    onClick={() => setStatusFilter(s)}
                    className={`rounded-sm px-2 py-1 transition-colors ${
                      statusFilter === s
                        ? "bg-accent text-foreground"
                        : "text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {s}
                  </button>
                ))}
              </div>
            )}

            {/* Color mode */}
            <div className="inline-flex rounded-md border border-border bg-secondary p-0.5 font-mono text-[10px] uppercase tracking-wider">
              {(
                [
                  ["diverging", "24h Move"],
                  ["categorical", "Group"],
                  ["sequential", "Heat"],
                ] as const
              ).map(([mode, label]) => (
                <button
                  key={mode}
                  type="button"
                  onClick={() => setColorMode(mode)}
                  className={`rounded-sm px-2 py-1 transition-colors ${
                    colorMode === mode
                      ? "bg-accent text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {/* Search */}
          <div className="relative w-full sm:w-56">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={selectedGame ? "Filter markets or players..." : "Filter team or league..."}
              className="w-full rounded-md border border-border bg-card py-1.5 pl-8 pr-7 font-mono text-xs text-foreground placeholder:text-muted-foreground focus:border-primary focus:outline-none"
            />
            {search && (
              <button
                type="button"
                onClick={() => setSearch("")}
                aria-label="Clear filter"
                className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
              >
                <X className="size-3.5" />
              </button>
            )}
          </div>
        </div>

        {/* League filter bar OR Drill-down breadcrumb */}
        {selectedGame ? (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-card px-3 py-2 font-mono text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => {
                  setSelectedGame(null);
                  setDrilldown(null);
                  setSearch("");
                }}
                className="uppercase tracking-wider text-primary hover:underline"
              >
                All Leagues
              </button>
              <ChevronRight className="size-3.5 text-muted-foreground" />
              <button
                type="button"
                onClick={() => {
                  setSelectedLeague(selectedGame.league);
                  setSelectedGame(null);
                  setDrilldown(null);
                  setSearch("");
                }}
                className="uppercase tracking-wider text-muted-foreground hover:text-foreground"
              >
                {selectedGame.leagueLabel}
              </button>
              <ChevronRight className="size-3.5 text-muted-foreground" />
              <span className="font-sans font-semibold text-foreground">
                {drilldown?.title ?? selectedGame.game.title}
              </span>
              {selectedGame.game.status === "live" && (
                <span className="ml-1 rounded-sm bg-emerald-500/15 px-1.5 py-0.5 text-[10px] uppercase text-emerald-400">
                  Live
                </span>
              )}
            </div>

            <div className="flex items-center gap-3">
              {(drilldown?.url ?? selectedGame.game.url) && (
                <a
                  href={(drilldown?.url ?? selectedGame.game.url) as string}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-[10px] uppercase tracking-wider text-muted-foreground hover:text-primary"
                >
                  Open on {venue}
                  <ExternalLink className="size-3" />
                </a>
              )}
              <button
                type="button"
                onClick={() => {
                  setSelectedGame(null);
                  setDrilldown(null);
                  setSearch("");
                }}
                className="rounded-sm border border-border bg-secondary px-2 py-0.5 text-[10px] uppercase tracking-wider text-foreground hover:bg-accent"
              >
                Back to Slate
              </button>
            </div>
          </div>
        ) : (
          payload &&
          payload.leagues.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider">
              <button
                type="button"
                onClick={() => setSelectedLeague("all")}
                className={`rounded-sm border px-2 py-1 transition-colors ${
                  selectedLeague === "all"
                    ? "border-primary bg-primary/15 text-primary"
                    : "border-border bg-card text-muted-foreground hover:text-foreground"
                }`}
              >
                All ({payload.leagues.reduce((acc, lg) => acc + lg.games.filter((g) => matchesStatus(g.status, statusFilter)).length, 0)})
              </button>
              {payload.leagues.map((lg) => {
                const count = lg.games.filter((g) => matchesStatus(g.status, statusFilter)).length;
                if (count === 0) return null;
                return (
                  <button
                    key={lg.id}
                    type="button"
                    onClick={() => setSelectedLeague(lg.id === selectedLeague ? "all" : lg.id)}
                    className={`rounded-sm border px-2 py-1 transition-colors ${
                      selectedLeague === lg.id
                        ? "border-primary bg-primary/15 text-primary"
                        : "border-border bg-card text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {lg.label} ({count})
                  </button>
                );
              })}
            </div>
          )
        )}

        {/* Summary strip */}
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          <div className="rounded-md border border-border bg-card px-3 py-2">
            <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
              Displayed {metricLabel(metric)}
            </div>
            <div className="mt-0.5 font-mono text-base font-bold tabular-nums text-foreground">
              {formatAmount(summaryStats.total, unit)}
            </div>
          </div>
          <div className="rounded-md border border-border bg-card px-3 py-2">
            <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
              {summaryStats.countLabel}
            </div>
            <div className="mt-0.5 font-mono text-base font-bold tabular-nums text-foreground">
              {summaryStats.count}
            </div>
          </div>
          <div className="rounded-md border border-border bg-card px-3 py-2">
            <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
              Largest Tile
            </div>
            <div className="mt-0.5 truncate font-sans text-xs font-semibold text-foreground">
              {summaryStats.topName}
            </div>
            <div className="font-mono text-[11px] tabular-nums text-primary">
              {summaryStats.topVal}
            </div>
          </div>
          <div className="rounded-md border border-border bg-card px-3 py-2">
            <div className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
              Biggest 24h Move
            </div>
            <div className="mt-0.5 truncate font-sans text-xs font-semibold text-foreground">
              {summaryStats.moverName}
            </div>
            <div
              className={`font-mono text-[11px] tabular-nums ${
                (summaryStats.moverDelta ?? 0) > 0
                  ? "text-emerald-400"
                  : (summaryStats.moverDelta ?? 0) < 0
                    ? "text-rose-400"
                    : "text-muted-foreground"
              }`}
            >
              {formatDeltaPp(summaryStats.moverDelta)}
            </div>
          </div>
        </div>

        {/* Partial feed warnings */}
        {payload && payload.errors.length > 0 && !selectedGame && (
          <div className="rounded-md border border-amber-500/30 bg-amber-500/5 px-3 py-1.5 font-mono text-[10px] text-amber-300">
            Partial feed: {payload.errors.join(" · ")}
          </div>
        )}

        {/* Main treemap area */}
        {error ? (
          <div className="flex h-96 flex-col items-center justify-center gap-2 rounded-md border border-border bg-card font-mono text-xs text-rose-400">
            <span>{error}</span>
            <button
              type="button"
              onClick={() => loadTreemap(venue, { manual: true })}
              className="rounded-sm border border-border bg-secondary px-3 py-1 uppercase tracking-wider text-foreground hover:bg-accent"
            >
              Retry
            </button>
          </div>
        ) : loading && !payload ? (
          <div className="flex h-[560px] flex-col items-center justify-center gap-2 rounded-md border border-border bg-card font-mono text-xs text-muted-foreground">
            <div className="size-4 animate-spin rounded-full border-2 border-primary border-t-transparent" />
            LOADING {venue.toUpperCase()} MARKETS...
          </div>
        ) : selectedGame ? (
          drilldownLoading ? (
            <div className="flex h-[560px] flex-col items-center justify-center gap-2 rounded-md border border-border bg-card font-mono text-xs text-muted-foreground">
              <div className="size-4 animate-spin rounded-full border-2 border-primary border-t-transparent" />
              LOADING {selectedGame.game.shortLabel} MARKETS...
            </div>
          ) : drilldownError ? (
            <div className="flex h-96 items-center justify-center rounded-md border border-border bg-card font-mono text-xs text-rose-400">
              {drilldownError}
            </div>
          ) : (
            <Treemap
              groups={drilldownGroups}
              colorMode={colorMode}
              height={540}
              formatValue={formatVal}
              formatDelta={formatDeltaPp}
              renderTooltip={renderDrilldownTooltip}
              emptyMessage="No markets with volume for this metric."
            />
          )
        ) : (
          <Treemap
            groups={overviewGroups}
            colorMode={colorMode}
            height={560}
            formatValue={formatVal}
            formatDelta={formatDeltaPp}
            onSelectGroup={(group) =>
              setSelectedLeague((prev) => (prev === group.id ? "all" : group.id))
            }
            onSelectLeaf={(leaf) => {
              if (leaf.item.data) {
                openDrilldown(leaf.groupId, leaf.groupLabel, leaf.item.data);
              }
            }}
            renderTooltip={renderOverviewTooltip}
            emptyMessage="No games match the current filters. Try switching status to All."
          />
        )}

        {/* Color legend */}
        {colorMode === "diverging" && (
          <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10px] text-muted-foreground">
            <div className="flex items-center gap-2">
              <span>Tile size = {metricLabel(metric)}</span>
              <span>·</span>
              <span>Tile color = favorite 24h probability shift</span>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="text-rose-400">-25pp</span>
              <span className="h-2.5 w-5 rounded-[1px] bg-rose-600/70" />
              <span className="h-2.5 w-5 rounded-[1px] bg-rose-600/35" />
              <span className="h-2.5 w-5 rounded-[1px] bg-zinc-800" />
              <span className="h-2.5 w-5 rounded-[1px] bg-emerald-600/35" />
              <span className="h-2.5 w-5 rounded-[1px] bg-emerald-600/70" />
              <span className="text-emerald-400">+25pp</span>
            </div>
          </div>
        )}

        {/* Ranked ledger below treemap */}
        {!selectedGame && flatOverviewGames.length > 0 && (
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
                    <th className="px-3 py-2">Favorite</th>
                    <th className="px-3 py-2 text-right">24h Move</th>
                    <th className="px-3 py-2 text-right">24h Vol</th>
                    <th className="px-3 py-2 text-right">Total Vol</th>
                    <th className="px-3 py-2 text-right">Open Int</th>
                  </tr>
                </thead>
                <tbody>
                  {flatOverviewGames.slice(0, 25).map(({ league, game }) => (
                    <tr
                      key={`${league.id}:${game.id}`}
                      onClick={() => openDrilldown(league.id, league.label, game)}
                      className="cursor-pointer border-t border-border transition-colors hover:bg-secondary/70"
                    >
                      <td className="px-3 py-2 font-bold text-primary">{league.label}</td>
                      <td className="px-3 py-2 font-sans font-medium text-foreground">
                        {game.title}
                      </td>
                      <td className="px-3 py-2 text-[10px] uppercase">
                        <span
                          className={
                            game.status === "live"
                              ? "text-emerald-400"
                              : game.status === "ended"
                                ? "text-muted-foreground"
                                : "text-foreground/75"
                          }
                        >
                          {game.status}
                        </span>
                      </td>
                      <td className="px-3 py-2 tabular-nums text-foreground/90">
                        {game.favorite
                          ? `${game.favorite.name} (${formatCents(game.favorite.price)})`
                          : "--"}
                      </td>
                      <td
                        className={`px-3 py-2 text-right tabular-nums ${
                          (game.favorite?.priceChange24h ?? 0) > 0
                            ? "text-emerald-400"
                            : (game.favorite?.priceChange24h ?? 0) < 0
                              ? "text-rose-400"
                              : "text-muted-foreground"
                        }`}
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
        )}

        {selectedGame && drilldown && flatDrilldownMarkets.length > 0 && (
          <div className="overflow-hidden rounded-md border border-border bg-card">
            <div className="flex items-center justify-between border-b border-border bg-secondary px-3 py-2 font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
              <span>Top Markets inside {drilldown.title}</span>
              <span>{flatDrilldownMarkets.length} active lines</span>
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
                  </tr>
                </thead>
                <tbody>
                  {flatDrilldownMarkets.slice(0, 30).map(({ category, market }) => (
                    <tr key={`${category}:${market.id}`} className="border-t border-border">
                      <td className="px-3 py-2 text-primary">{category}</td>
                      <td className="px-3 py-2 font-sans font-medium text-foreground">
                        {market.label}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-foreground">
                        {formatCents(market.price)}
                      </td>
                      <td
                        className={`px-3 py-2 text-right tabular-nums ${
                          (market.priceChange24h ?? 0) > 0
                            ? "text-emerald-400"
                            : (market.priceChange24h ?? 0) < 0
                              ? "text-rose-400"
                              : "text-muted-foreground"
                        }`}
                      >
                        {formatDeltaPp(market.priceChange24h)}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-foreground">
                        {formatAmount(market.volume24h, unit)}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-muted-foreground">
                        {formatAmount(market.volume, unit)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </main>
  );
}
