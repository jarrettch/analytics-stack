"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
import {
  DrilldownTable,
  DrilldownTooltip,
  OverviewTable,
  OverviewTooltip,
  SegmentedToggle,
  SummaryStrip,
  type SummaryStats,
} from "./components";
import {
  formatAmount,
  formatCents,
  formatDeltaPp,
  formatUpdatedET,
  gameMetricValue,
  marketMetricValue,
  matchesStatus,
  metricLabel,
  type AmountUnit,
  type DrilldownMarket,
  type GameDetailPayload,
  type MarketGame,
  type Metric,
  type StatusFilter,
  type TreemapPayload,
  type Venue,
} from "./types";

const POLL_MS = 60_000;

const LEAGUE_COLOR_SLOT: Record<string, number> = {
  nfl: 0,
  nba: 1,
  nhl: 2,
  cfb: 3,
  cbb: 4,
  mlb: 5,
  wnba: 6,
  ufc: 7,
};

const STATUS_OPTIONS = [
  { value: "active", label: "Active" },
  { value: "live", label: "Live" },
  { value: "upcoming", label: "Upcoming" },
  { value: "all", label: "All" },
] as const;

const COLOR_OPTIONS = [
  { value: "diverging", label: "24h Move" },
  { value: "categorical", label: "Group" },
  { value: "sequential", label: "Heat" },
] as const;

interface SelectedGame {
  league: string;
  leagueLabel: string;
  game: MarketGame;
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

  const [selectedGame, setSelectedGame] = useState<SelectedGame | null>(null);
  const [drilldown, setDrilldown] = useState<GameDetailPayload | null>(null);
  const [drilldownLoading, setDrilldownLoading] = useState(false);
  const [drilldownError, setDrilldownError] = useState<string | null>(null);

  const overviewAbortRef = useRef<AbortController | null>(null);
  const overviewSeqRef = useRef(0);
  const drilldownAbortRef = useRef<AbortController | null>(null);
  const drilldownSeqRef = useRef(0);

  const apiBase = process.env.NEXT_PUBLIC_API_URL ?? "";

  const loadTreemap = useCallback(
    async (targetVenue: Venue, options?: { manual?: boolean; showLoader?: boolean }) => {
      overviewAbortRef.current?.abort();
      const controller = new AbortController();
      overviewAbortRef.current = controller;
      const seq = ++overviewSeqRef.current;

      if (options?.manual) setRefreshing(true);
      else if (options?.showLoader) setLoading(true);
      if (options?.manual || options?.showLoader) setError(null);

      try {
        const res = await fetch(`${apiBase}/api/markets/treemap?venue=${targetVenue}`, {
          signal: controller.signal,
        });
        if (!res.ok) throw new Error(`${targetVenue} feed returned ${res.status}`);
        const data = (await res.json()) as TreemapPayload;
        if (seq !== overviewSeqRef.current) return;
        setPayload(data);
        setError(null);
      } catch (err) {
        if (controller.signal.aborted || seq !== overviewSeqRef.current) return;
        setError(err instanceof Error ? err.message : "Could not load prediction market feed");
      } finally {
        if (seq === overviewSeqRef.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [apiBase],
  );

  const fetchDrilldown = useCallback(
    async (
      targetVenue: Venue,
      leagueId: string,
      gameId: string,
      options?: { background?: boolean },
    ) => {
      drilldownAbortRef.current?.abort();
      const controller = new AbortController();
      drilldownAbortRef.current = controller;
      const seq = ++drilldownSeqRef.current;

      if (options?.background) {
        setRefreshing(true);
      } else {
        setDrilldown(null);
        setDrilldownError(null);
        setDrilldownLoading(true);
      }

      try {
        const res = await fetch(
          `${apiBase}/api/markets/game/${targetVenue}/${encodeURIComponent(leagueId)}/${encodeURIComponent(gameId)}`,
          { signal: controller.signal },
        );
        if (!res.ok) throw new Error(`Game drill-down returned ${res.status}`);
        const detail = (await res.json()) as GameDetailPayload;
        if (seq !== drilldownSeqRef.current) return;
        setDrilldown(detail);
        setDrilldownError(null);
      } catch (err) {
        if (controller.signal.aborted || seq !== drilldownSeqRef.current) return;
        setDrilldownError(err instanceof Error ? err.message : "Could not load game markets");
      } finally {
        if (seq === drilldownSeqRef.current) {
          setDrilldownLoading(false);
          setRefreshing(false);
        }
      }
    },
    [apiBase],
  );

  const closeDrilldown = useCallback((leagueOverride?: string) => {
    drilldownAbortRef.current?.abort();
    drilldownSeqRef.current += 1;
    setSelectedGame(null);
    setDrilldown(null);
    setDrilldownError(null);
    setDrilldownLoading(false);
    // The aborted request no longer owns the sequence, so it won't clear this itself.
    setRefreshing(false);
    setSearch("");
    if (leagueOverride !== undefined) {
      setSelectedLeague(leagueOverride);
    }
  }, []);

  const openDrilldown = useCallback(
    (leagueId: string, leagueLabel: string, game: MarketGame) => {
      setSearch("");
      setSelectedGame({ league: leagueId, leagueLabel, game });
      void fetchDrilldown(venue, leagueId, game.id);
    },
    [venue, fetchDrilldown],
  );

  useEffect(() => {
    closeDrilldown("all");
    setPayload(null);
    void loadTreemap(venue, { showLoader: true });
    return () => {
      overviewAbortRef.current?.abort();
      drilldownAbortRef.current?.abort();
    };
  }, [venue, loadTreemap, closeDrilldown]);

  useEffect(() => {
    const timer = setInterval(() => {
      if (document.hidden) return;
      if (selectedGame) {
        void fetchDrilldown(venue, selectedGame.league, selectedGame.game.id, { background: true });
      } else {
        void loadTreemap(venue);
      }
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [venue, selectedGame, loadTreemap, fetchDrilldown]);

  const availableVenues: Venue[] = payload?.availableVenues?.length
    ? payload.availableVenues
    : ["polymarket"];
  const unit: AmountUnit =
    (selectedGame ? drilldown?.unit : payload?.unit) ??
    (venue === "kalshi" ? "contracts" : "usd");

  const drilldownHasOpenInterest = useMemo(
    () =>
      Boolean(
        drilldown?.categories.some((cat) =>
          cat.markets.some((m) => m.openInterest != null && m.openInterest > 0),
        ),
      ),
    [drilldown],
  );

  // Never show 24h volume under an "Open Int" label when a venue omits per-market OI.
  const openInterestDisabled = Boolean(selectedGame && drilldown && !drilldownHasOpenInterest);
  const activeMetric: Metric =
    openInterestDisabled && metric === "openInterest" ? "volume24h" : metric;

  const metricOptions = useMemo(
    () => [
      { value: "volume24h" as const, label: "24h Vol" },
      { value: "volume" as const, label: "Total Vol" },
      {
        value: "openInterest" as const,
        label: "Open Int",
        disabled: openInterestDisabled,
        title: openInterestDisabled
          ? "Per-market open interest is not available on Polymarket"
          : undefined,
      },
    ],
    [openInterestDisabled],
  );

  const query = search.trim().toLowerCase();

  const filteredLeagues = useMemo(() => {
    if (!payload) return [];
    return payload.leagues
      .filter((lg) => selectedLeague === "all" || lg.id === selectedLeague)
      .map((lg) => ({
        ...lg,
        games: lg.games.filter((g) => {
          if (!matchesStatus(g.status, statusFilter)) return false;
          if (gameMetricValue(g, activeMetric) <= 0) return false;
          if (!query) return true;
          return (
            g.title.toLowerCase().includes(query) ||
            g.shortLabel.toLowerCase().includes(query) ||
            lg.label.toLowerCase().includes(query)
          );
        }),
      }))
      .filter((lg) => lg.games.length > 0);
  }, [payload, selectedLeague, statusFilter, activeMetric, query]);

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
            value: gameMetricValue(g, activeMetric),
            delta: g.favorite?.priceChange24h ?? null,
            categoryKey: lg.id,
            colorSlot: LEAGUE_COLOR_SLOT[lg.id],
            badge: g.status === "live" ? "LIVE" : g.status === "ended" ? "END" : null,
            dimmed: g.status === "ended",
            data: g,
          };
        }),
      })),
    [filteredLeagues, activeMetric],
  );

  const drilldownGroups: TreemapGroup<DrilldownMarket>[] = useMemo(() => {
    if (!drilldown) return [];
    return drilldown.categories
      .map((cat) => ({
        id: cat.id,
        label: cat.label,
        items: cat.markets
          .filter((m) => {
            if (marketMetricValue(m, activeMetric) <= 0) return false;
            if (!query) return true;
            return (
              m.label.toLowerCase().includes(query) || cat.label.toLowerCase().includes(query)
            );
          })
          .map((m) => ({
            id: `${cat.id}:${m.id}`,
            label: m.label,
            sublabel: m.sublabel,
            value: marketMetricValue(m, activeMetric),
            delta: m.priceChange24h,
            categoryKey: cat.id,
            data: m,
          })),
      }))
      .filter((cat) => cat.items.length > 0);
  }, [drilldown, activeMetric, query]);

  const flatOverviewGames = useMemo(
    () =>
      filteredLeagues
        .flatMap((lg) => lg.games.map((game) => ({ league: lg, game })))
        .sort((a, b) => gameMetricValue(b.game, activeMetric) - gameMetricValue(a.game, activeMetric)),
    [filteredLeagues, activeMetric],
  );

  const flatDrilldownMarkets = useMemo(() => {
    if (!drilldown) return [];
    return drilldown.categories
      .flatMap((cat) => cat.markets.map((market) => ({ category: cat.label, market })))
      .filter(({ market, category }) => {
        if (marketMetricValue(market, activeMetric) <= 0) return false;
        if (!query) return true;
        return (
          market.label.toLowerCase().includes(query) || category.toLowerCase().includes(query)
        );
      })
      .sort(
        (a, b) =>
          marketMetricValue(b.market, activeMetric) - marketMetricValue(a.market, activeMetric),
      );
  }, [drilldown, activeMetric, query]);

  const summaryStats: SummaryStats = useMemo(() => {
    if (selectedGame && drilldown) {
      const total = flatDrilldownMarkets.reduce(
        (acc, row) => acc + marketMetricValue(row.market, activeMetric),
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
        topVal: top ? formatAmount(marketMetricValue(top.market, activeMetric), unit) : "--",
        moverName: biggestMove
          ? [biggestMove.market.label, biggestMove.market.sublabel].filter(Boolean).join(" · ")
          : "--",
        moverDelta: biggestMove ? biggestMove.market.priceChange24h : null,
      };
    }

    const total = flatOverviewGames.reduce(
      (acc, row) => acc + gameMetricValue(row.game, activeMetric),
      0,
    );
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
      topVal: top ? formatAmount(gameMetricValue(top.game, activeMetric), unit) : "--",
      moverName: biggestMove ? biggestMove.game.shortLabel : "--",
      moverDelta: biggestMove?.game.favorite?.priceChange24h ?? null,
    };
  }, [selectedGame, drilldown, flatDrilldownMarkets, flatOverviewGames, activeMetric, unit]);

  const formatVal = useCallback((v: number) => formatAmount(v, unit), [unit]);
  const renderOverviewTooltip = useCallback(
    (leaf: PlacedLeaf<MarketGame>) => <OverviewTooltip leaf={leaf} unit={unit} />,
    [unit],
  );
  const renderDrilldownTooltip = useCallback(
    (leaf: PlacedLeaf<DrilldownMarket>) => <DrilldownTooltip leaf={leaf} unit={unit} />,
    [unit],
  );

  const displayedUpdatedAt = selectedGame
    ? (drilldown?.updatedAt ?? payload?.updatedAt)
    : payload?.updatedAt;
  const activeRefreshBanner = selectedGame
    ? drilldown && drilldownError
      ? `Refresh failed (${drilldownError}). Showing last snapshot.`
      : null
    : payload && error
      ? `Refresh failed (${error}). Showing last snapshot.`
      : null;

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
              <span>Updated {formatUpdatedET(displayedUpdatedAt)} ET</span>
              <button
                type="button"
                onClick={() => {
                  if (selectedGame) {
                    void fetchDrilldown(venue, selectedGame.league, selectedGame.game.id, {
                      background: Boolean(drilldown),
                    });
                  } else {
                    void loadTreemap(venue, { manual: true });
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
            {availableVenues.length > 1 ? (
              <SegmentedToggle
                label="Venue"
                value={venue}
                options={availableVenues.map((v) => ({ value: v, label: v }))}
                onChange={setVenue}
                emphasizeActive
              />
            ) : (
              <span className="inline-flex items-center rounded-md border border-border bg-secondary px-3 py-1.5 font-mono text-[11px] font-semibold uppercase tracking-wider text-primary">
                {venue}
              </span>
            )}

            <SegmentedToggle
              label="Metric"
              value={activeMetric}
              options={metricOptions}
              onChange={setMetric}
            />

            {!selectedGame && (
              <SegmentedToggle
                label="Status"
                value={statusFilter}
                options={STATUS_OPTIONS}
                onChange={setStatusFilter}
              />
            )}

            <SegmentedToggle
              label="Color mode"
              value={colorMode}
              options={COLOR_OPTIONS}
              onChange={setColorMode}
            />
          </div>

          <div className="relative w-full sm:w-56">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={
                selectedGame ? "Filter markets or players..." : "Filter team or league..."
              }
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

        {/* League filter bar OR drill-down breadcrumb */}
        {selectedGame ? (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-card px-3 py-2 font-mono text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => closeDrilldown("all")}
                className="uppercase tracking-wider text-primary hover:underline"
              >
                All Leagues
              </button>
              <ChevronRight className="size-3.5 text-muted-foreground" />
              <button
                type="button"
                onClick={() => closeDrilldown(selectedGame.league)}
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
                onClick={() => closeDrilldown()}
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
                aria-pressed={selectedLeague === "all"}
                onClick={() => setSelectedLeague("all")}
                className={`rounded-sm border px-2 py-1 transition-colors ${
                  selectedLeague === "all"
                    ? "border-primary bg-primary/15 text-primary"
                    : "border-border bg-card text-muted-foreground hover:text-foreground"
                }`}
              >
                All (
                {payload.leagues.reduce(
                  (acc, lg) => acc + lg.games.filter((g) => matchesStatus(g.status, statusFilter)).length,
                  0,
                )}
                )
              </button>
              {payload.leagues.map((lg) => {
                const count = lg.games.filter((g) => matchesStatus(g.status, statusFilter)).length;
                if (count === 0) return null;
                return (
                  <button
                    key={lg.id}
                    type="button"
                    aria-pressed={selectedLeague === lg.id}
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

        <SummaryStrip stats={summaryStats} metric={activeMetric} unit={unit} />

        {/* Non-fatal warnings (partial league outage or failed background refresh) */}
        {activeRefreshBanner && (
          <div className="rounded-md border border-amber-500/30 bg-amber-500/5 px-3 py-1.5 font-mono text-[10px] text-amber-300">
            {activeRefreshBanner}
          </div>
        )}
        {payload && payload.errors.length > 0 && !selectedGame && (
          <div className="rounded-md border border-amber-500/30 bg-amber-500/5 px-3 py-1.5 font-mono text-[10px] text-amber-300">
            Partial feed: {payload.errors.join(" · ")}
          </div>
        )}

        {/* Main treemap */}
        {error && !payload ? (
          <div className="flex h-96 flex-col items-center justify-center gap-2 rounded-md border border-border bg-card font-mono text-xs text-rose-400">
            <span>{error}</span>
            <button
              type="button"
              onClick={() => void loadTreemap(venue, { manual: true })}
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
          drilldownLoading && !drilldown ? (
            <div className="flex h-[560px] flex-col items-center justify-center gap-2 rounded-md border border-border bg-card font-mono text-xs text-muted-foreground">
              <div className="size-4 animate-spin rounded-full border-2 border-primary border-t-transparent" />
              LOADING {selectedGame.game.shortLabel} MARKETS...
            </div>
          ) : drilldownError && !drilldown ? (
            <div className="flex h-96 flex-col items-center justify-center gap-2 rounded-md border border-border bg-card font-mono text-xs text-rose-400">
              <span>{drilldownError}</span>
              <button
                type="button"
                onClick={() =>
                  void fetchDrilldown(venue, selectedGame.league, selectedGame.game.id)
                }
                className="rounded-sm border border-border bg-secondary px-3 py-1 uppercase tracking-wider text-foreground hover:bg-accent"
              >
                Retry
              </button>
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

        {colorMode === "diverging" && (
          <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10px] text-muted-foreground">
            <div className="flex items-center gap-2">
              <span>Tile size = {metricLabel(activeMetric)}</span>
              <span>·</span>
              <span>
                {selectedGame
                  ? "Tile color = 24h move of the side shown (moneylines: 24h-ago favorite)"
                  : "Tile color = 24h move of the 24h-ago favorite (green: up, red: down)"}
              </span>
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

        {!selectedGame && (
          <OverviewTable
            rows={flatOverviewGames}
            metric={activeMetric}
            unit={unit}
            onSelectGame={openDrilldown}
          />
        )}

        {selectedGame && drilldown && (
          <DrilldownTable
            title={drilldown.title}
            rows={flatDrilldownMarkets}
            unit={unit}
            showOpenInterest={drilldownHasOpenInterest}
          />
        )}

        <footer className="border-t border-border pt-2 font-mono text-[10px] text-muted-foreground">
          Public market data from {venue === "kalshi" ? "Kalshi" : "Polymarket"} shown as-is for
          informational and entertainment use only. Not financial or wagering advice.
        </footer>
      </div>
    </main>
  );
}
