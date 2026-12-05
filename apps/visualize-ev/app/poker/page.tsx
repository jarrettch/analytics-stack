"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { ArrowDown, ArrowLeft, ArrowUp, ChevronLeft, ChevronRight, Spade } from "lucide-react";
import {
  FLAG_DOUBLE_SUITED, FLAG_NUT_SUIT, FLAG_TRIPS, NO_FILTERS, NO_PAIR, PLO5_RAW_HANDS, STACK_WEIGHTS,
  buildLookup, cardString, decodeEquity, decodeHands, findClass, findScenario, isExcluded, matchesFilters,
  parseHand, parseManifest, parseRankQuery, rankChar, rankHands, scoreSeBound, shareScoringAtLeast, sortHands,
  type Plo5Filters, type Plo5Hands, type Plo5Manifest, type Plo5Scenario, type Plo5SortKey, type Plo5Tier,
  type StackDepth,
} from "@repo/ui";
import { PLO5_DATA_URL, PLO5_DATASET_VERSION } from "./dataset";

const PAGE_SIZE = 50;
const PLAYERS = [2, 3, 4, 5, 6];
const RANGES = [100, 90, 70, 50, 30, 20, 10, 5];
const SUIT_COLORS = ["text-emerald-400", "text-sky-400", "text-red-400", "text-foreground"]; // c d h s
/** Rank ranges span this many standard errors either side of a hand's score. */
const RANK_RANGE_SE = 2;

type Loaded = { manifest: Plo5Manifest; hands: Plo5Hands; lookup: Map<string, number> };
type LoadState = { kind: "loading" } | { kind: "ready"; data: Loaded } | { kind: "error"; message: string };

async function sha256Hex(buf: ArrayBuffer): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", buf);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

/**
 * Fetches a data file and checks it against the manifest's hash. Each dataset
 * version lives under its own path and never changes, so cached copies are
 * safe; a mismatch is retried once past the cache in case a host served an
 * old copy.
 */
async function fetchChecked(file: string, sha256: string): Promise<ArrayBuffer> {
  for (const cache of ["default", "reload"] as RequestCache[]) {
    const res = await fetch(`${PLO5_DATA_URL}/${file}`, { cache });
    if (!res.ok) throw new Error(`${file}: HTTP ${res.status}`);
    const buf = await res.arrayBuffer();
    if ((await sha256Hex(buf)) === sha256) return buf;
  }
  throw new Error(`${file} doesn't match the dataset manifest`);
}

const equityCache = new Map<string, Promise<Float32Array>>();
function loadEquity(manifest: Plo5Manifest, s: Plo5Scenario): Promise<Float32Array> {
  const key = `${manifest.dataset_version}/${s.key}`;
  let p = equityCache.get(key);
  if (!p) {
    p = fetchChecked(s.file, s.sha256).then((buf) => decodeEquity(buf, manifest));
    p.catch(() => equityCache.delete(key));
    equityCache.set(key, p);
  }
  return p;
}

const pct = (x: number, digits = 1) => `${(x * 100).toFixed(digits)}%`;
/** A top-X% share, precise enough to tell the best hands apart. */
const topPct = (x: number) => `${(x * 100).toPrecision(x < 0.0001 ? 1 : 3)}%`;

function Hand({ hands, id }: { hands: Plo5Hands; id: number }) {
  return (
    <span className="font-mono text-sm font-semibold tracking-tight">
      {Array.from(hands.cards.subarray(id * 5, id * 5 + 5), (c, k) => (
        <span key={k} className={SUIT_COLORS[c & 3]}>
          {cardString(c)}
        </span>
      ))}
    </span>
  );
}

function Shape({ hands, id }: { hands: Plo5Hands; id: number }) {
  const flags = hands.flags[id]!;
  const pair = hands.pairRank[id]!;
  const tags: string[] = [flags & FLAG_DOUBLE_SUITED ? "ds" : "ss"];
  if (flags & FLAG_NUT_SUIT) tags.push("nut suit");
  if (pair !== NO_PAIR) tags.push(flags & FLAG_TRIPS ? "trips+" : `${rankChar(pair)}${rankChar(pair)}`);
  if (hands.connected[id]! >= 4) tags.push(`${hands.connected[id]}-conn`);
  const danglers = hands.danglers[id]!;
  if (danglers > 0) tags.push(`${danglers} dangler${danglers > 1 ? "s" : ""}`);
  return (
    <span className="flex flex-wrap gap-1">
      {tags.map((t) => (
        <span key={t} className="rounded-sm bg-secondary px-1 font-mono text-[9px] uppercase tracking-wider text-muted-foreground">
          {t}
        </span>
      ))}
    </span>
  );
}

function Toggle({ on, onClick, disabled, title, children }: {
  on: boolean; onClick: () => void; disabled?: boolean; title?: string; children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      title={title}
      className={`h-7 rounded-md px-2 font-mono text-[11px] tabular-nums transition-colors disabled:cursor-not-allowed disabled:opacity-30 ${
        on ? "bg-primary text-primary-foreground" : "bg-secondary text-muted-foreground hover:text-foreground"
      }`}
    >
      {children}
    </button>
  );
}

function Control({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="w-16 font-mono text-[10px] uppercase tracking-widest text-muted-foreground">{label}</span>
      {children}
    </div>
  );
}

function SortHeader({ label, sortKey, sort, onSort, title }: {
  label: string; sortKey: Plo5SortKey; sort: { key: Plo5SortKey; desc: boolean }; onSort: (k: Plo5SortKey) => void;
  title?: string;
}) {
  const active = sort.key === sortKey;
  const Arrow = sort.desc ? ArrowDown : ArrowUp;
  return (
    <th className="px-3 py-2 text-right" title={title} aria-sort={active ? (sort.desc ? "descending" : "ascending") : "none"}>
      <button
        type="button"
        onClick={() => onSort(sortKey)}
        className={`inline-flex items-center gap-1 uppercase tracking-wider ${active ? "text-foreground" : "hover:text-foreground"}`}
      >
        {label}
        {active && <Arrow className="size-3" />}
      </button>
    </th>
  );
}

const TIER_NOTES: Partial<Record<Plo5Tier, string>> = {
  approximate:
    "Approximate: opponents are dealt one at a time, which can bias multiway equity. In a 7-hand check the largest " +
    "differences from exact dealing were 0.1–0.7 points depending on range and table size; other hands may differ " +
    "more. Standard errors and rank ranges below cover sampling noise only.",
  unvalidated:
    "Unvalidated multiway estimate: this table size is past what we could check against exact dealing, so its bias " +
    "is unknown. Standard errors and rank ranges below cover sampling noise only.",
};

export default function PokerRankingsPage() {
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [players, setPlayers] = useState(6);
  const [range, setRange] = useState(100);
  const [stack, setStack] = useState<StackDepth>(100);
  const [nutWeight, setNutWeight] = useState<number>(STACK_WEIGHTS[100].nut);
  const [filters, setFilters] = useState<Plo5Filters>(NO_FILTERS);
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<{ key: Plo5SortKey; desc: boolean }>({ key: "score", desc: true });
  const [page, setPage] = useState(0);
  const [cutoffPct, setCutoffPct] = useState(20);
  const [equity, setEquity] = useState<{ key: string; values: Float32Array } | null>(null);
  const [equityError, setEquityError] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      const res = await fetch(`${PLO5_DATA_URL}/manifest.json`, { cache: "no-cache" });
      if (!res.ok) throw new Error(`manifest.json: HTTP ${res.status}`);
      const manifest = parseManifest(await res.json());
      if (manifest.dataset_version !== PLO5_DATASET_VERSION) {
        throw new Error(`data is dataset ${manifest.dataset_version}; this page expects ${PLO5_DATASET_VERSION}`);
      }
      const hands = decodeHands(await fetchChecked(manifest.hands.file, manifest.hands.sha256), manifest);
      setState({ kind: "ready", data: { manifest, hands, lookup: buildLookup(hands) } });
    })().catch((e: unknown) => setState({ kind: "error", message: e instanceof Error ? e.message : String(e) }));
  }, []);

  const data = state.kind === "ready" ? state.data : null;
  const scenario = data ? findScenario(data.manifest, players, range) : undefined;
  const weights = useMemo(() => ({ eq: 1 - nutWeight, nut: nutWeight }), [nutWeight]);

  useEffect(() => {
    if (!data || !scenario) return;
    let live = true;
    setEquityError(null);
    loadEquity(data.manifest, scenario)
      .then((values) => live && setEquity({ key: scenario.key, values }))
      .catch((e: unknown) => live && setEquityError(e instanceof Error ? e.message : String(e)));
    return () => {
      live = false;
    };
  }, [data, scenario]);

  const equityValues = equity && equity.key === scenario?.key ? equity.values : null;
  const ranking = useMemo(
    () => (data && equityValues ? rankHands(data.hands, equityValues, weights) : null),
    [data, equityValues, weights],
  );
  const sorted = useMemo(
    () => (data && ranking && equityValues ? sortHands(ranking, data.hands, equityValues, sort.key, sort.desc) : null),
    [data, ranking, equityValues, sort],
  );

  const searchedHand = useMemo(() => {
    const cards = parseHand(search);
    return cards && data ? (findClass(data.lookup, cards) ?? null) : null;
  }, [search, data]);
  const rankQuery = useMemo(() => {
    if (searchedHand !== null) return null;
    const q = parseRankQuery(search);
    return q && q.some((n) => n > 0) ? q : null;
  }, [search, searchedHand]);
  const badSearch = search.trim() !== "" && searchedHand === null && rankQuery === null;

  const rows = useMemo(() => {
    if (!data || !sorted) return [];
    if (searchedHand !== null) return [searchedHand];
    const plain = rankQuery === null && JSON.stringify(filters) === JSON.stringify(NO_FILTERS);
    if (plain) return sorted;
    const out: number[] = [];
    for (const id of sorted) if (matchesFilters(data.hands, id, filters, rankQuery)) out.push(id);
    return out;
  }, [data, sorted, filters, rankQuery, searchedHand]);

  const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const shown = Array.from(rows.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE));

  const cutoffRows = useMemo(() => {
    if (!ranking) return [];
    // First hand in score order whose share reaches the cutoff, with neighbors.
    const target = cutoffPct / 100;
    let lo = 0;
    let hi = ranking.order.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (ranking.cumulative[mid]! / PLO5_RAW_HANDS >= target) hi = mid;
      else lo = mid + 1;
    }
    return Array.from(ranking.order.slice(Math.max(0, lo - 3), lo + 4));
  }, [ranking, cutoffPct]);

  /** Top-X% range a hand could fall in, given its score's sampling error. */
  const rankRange = (id: number): [number, number] | null => {
    if (!data || !ranking || !scenario) return null;
    const se = scoreSeBound(data.hands, id, weights, scenario.se_max, data.manifest.hands.nut_trials);
    const s = ranking.score[id]!;
    return [shareScoringAtLeast(ranking, s + RANK_RANGE_SE * se), shareScoringAtLeast(ranking, s - RANK_RANGE_SE * se)];
  };

  const setFilter = (patch: Partial<Plo5Filters>) => {
    setFilters((f) => ({ ...f, ...patch }));
    setPage(0);
  };
  const choosePlayers = (p: number) => {
    setPlayers(p);
    // Keep the range if this size serves it, else fall back to random hands.
    if (data && !findScenario(data.manifest, p, range)) setRange(100);
    setPage(0);
  };
  const chooseStack = (s: StackDepth) => {
    setStack(s);
    setNutWeight(STACK_WEIGHTS[s].nut);
  };
  const onSort = (key: Plo5SortKey) => {
    setSort((cur) => (cur.key === key ? { key, desc: !cur.desc } : { key, desc: true }));
    setPage(0);
  };

  const rangeTitle = (r: number): string | undefined => {
    if (!data || findScenario(data.manifest, players, r)) return undefined;
    if (isExcluded(data.manifest, players, r)) return `Excluded at ${players} players: ${data.manifest.excluded_reason}`;
    return `Not computed at ${players} players (tight ranges cover 2–3 players)`;
  };

  return (
    <main className="min-h-screen bg-background px-4 py-6">
      <div className="mx-auto max-w-5xl">
        <header className="mb-5">
          <div className="flex items-center gap-3">
            <Link
              href="/"
              aria-label="Back to sports terminal"
              className="grid size-8 shrink-0 place-items-center rounded-md bg-secondary text-muted-foreground transition-colors hover:text-foreground"
            >
              <ArrowLeft className="size-4" />
            </Link>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <Spade className="size-5 shrink-0 text-primary" />
                <h1 className="truncate font-sans text-lg font-bold text-foreground">PLO5 Preflop Rankings</h1>
              </div>
              <p className="mt-0.5 font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                {data
                  ? `${data.manifest.classes.toLocaleString()} hands · dataset ${data.manifest.dataset_version}`
                  : "Study tool"}
              </p>
            </div>
          </div>
          <div className="mt-3 h-px w-full bg-border" />
        </header>

        {state.kind === "loading" && (
          <div className="flex flex-col items-center justify-center py-20 font-mono text-xs text-muted-foreground">
            <div className="mb-2 size-4 animate-spin rounded-full border-2 border-primary border-t-transparent" />
            LOADING HANDS...
          </div>
        )}
        {state.kind === "error" && (
          <p className="py-20 text-center font-mono text-xs uppercase text-red-400">{state.message}</p>
        )}

        {data && (
          <>
            <section className="mb-4 flex flex-col gap-2 rounded-lg border border-border bg-card p-3">
              <Control label="Players">
                {PLAYERS.map((p) => (
                  <Toggle key={p} on={players === p} onClick={() => choosePlayers(p)}>
                    {p}
                  </Toggle>
                ))}
              </Control>
              <Control label="Opponents">
                {RANGES.map((r) => (
                  <Toggle
                    key={r}
                    on={range === r}
                    disabled={!findScenario(data.manifest, players, r)}
                    title={rangeTitle(r)}
                    onClick={() => {
                      setRange(r);
                      setPage(0);
                    }}
                  >
                    {r === 100 ? "random" : `top ${r}%`}
                  </Toggle>
                ))}
              </Control>
              <Control label="Stack">
                {([100, 200] as StackDepth[]).map((s) => (
                  <Toggle key={s} on={stack === s} onClick={() => chooseStack(s)}>
                    {s}bb
                  </Toggle>
                ))}
                <input
                  type="range"
                  min={0}
                  max={1}
                  step={0.05}
                  value={nutWeight}
                  onChange={(e) => setNutWeight(Number(e.target.value))}
                  aria-label="Nut frequency weight"
                  className="ml-2 w-28 accent-primary"
                />
                <span className="font-mono text-[10px] tabular-nums text-muted-foreground">
                  score = {weights.eq.toFixed(2)} × equity + {weights.nut.toFixed(2)} × nut freq
                </span>
              </Control>
              <Control label="Filter">
                <input
                  value={search}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    setPage(0);
                  }}
                  placeholder="AsAhKsQhJd or ranks: AAK"
                  aria-label="Find a hand or filter by ranks"
                  className={`h-7 w-56 rounded-md border bg-background px-2 font-mono text-xs text-foreground placeholder:text-muted-foreground focus:outline-none ${
                    badSearch ? "border-red-400" : "border-border focus:border-primary"
                  }`}
                />
                <Toggle on={filters.doubleSuited} onClick={() => setFilter({ doubleSuited: !filters.doubleSuited })}>
                  double-suited
                </Toggle>
                <Toggle on={filters.nutSuit} onClick={() => setFilter({ nutSuit: !filters.nutSuit })}>
                  nut suit
                </Toggle>
                <Toggle on={filters.rundown} onClick={() => setFilter({ rundown: !filters.rundown })}>
                  rundown
                </Toggle>
                <Toggle
                  on={filters.paired !== "any"}
                  onClick={() =>
                    setFilter({ paired: filters.paired === "any" ? "paired" : filters.paired === "paired" ? "unpaired" : "any" })
                  }
                >
                  {filters.paired === "unpaired" ? "unpaired" : "paired"}
                </Toggle>
                <Toggle on={filters.noDanglers} onClick={() => setFilter({ noDanglers: !filters.noDanglers })}>
                  no danglers
                </Toggle>
              </Control>
            </section>

            {scenario && TIER_NOTES[scenario.tier] && (
              <p
                className={`mb-4 rounded-md border px-3 py-2 font-mono text-[11px] ${
                  scenario.tier === "unvalidated"
                    ? "border-amber-500/40 bg-amber-500/10 text-amber-300"
                    : "border-border bg-secondary/40 text-muted-foreground"
                }`}
              >
                {TIER_NOTES[scenario.tier]}
              </p>
            )}
            {equityError && <p className="mb-4 font-mono text-xs text-red-400">{equityError}</p>}

            {ranking && scenario && equityValues && (
              <>
                <section className="mb-4 rounded-lg border border-border bg-card p-3">
                  <div className="flex flex-wrap items-center gap-3">
                    <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
                      Hands at the top {cutoffPct}% line
                    </span>
                    <input
                      type="range"
                      min={1}
                      max={99}
                      value={cutoffPct}
                      onChange={(e) => setCutoffPct(Number(e.target.value))}
                      aria-label="Top X% cutoff"
                      className="w-56 accent-primary"
                    />
                  </div>
                  <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1">
                    {cutoffRows.map((id) => (
                      <span key={id} className="flex items-baseline gap-1.5">
                        <Hand hands={data.hands} id={id} />
                        <span className="font-mono text-[10px] tabular-nums text-muted-foreground">
                          {topPct(ranking.topPct[id]!)}
                        </span>
                      </span>
                    ))}
                  </div>
                </section>

                <div className="overflow-x-auto rounded-lg border border-border">
                  <table className="w-full text-left">
                    <thead className="bg-secondary/50 font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
                      <tr>
                        <th className="px-3 py-2 text-right">#</th>
                        <th
                          className="px-3 py-2 text-right"
                          title={`Share of all dealt hands that score at least this well. Below: the range it could fall in, ±${RANK_RANGE_SE} standard errors of sampling noise on the score (no dealing bias).`}
                        >
                          Top
                        </th>
                        <th className="px-3 py-2">Hand</th>
                        <SortHeader label="Score" sortKey="score" sort={sort} onSort={onSort} />
                        <SortHeader
                          label="Equity"
                          sortKey="equity"
                          sort={sort}
                          onSort={onSort}
                          title={`Largest equity standard error in this scenario: ${(scenario.se_max * 100).toFixed(2)} points (sampling only)`}
                        />
                        <SortHeader
                          label="Nuts"
                          sortKey="nuts"
                          sort={sort}
                          onSort={onSort}
                          title="Share of boards where this hand holds the nuts (vs random boards)"
                        />
                        <th className="px-3 py-2">Shape</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {shown.map((id) => {
                        const spread = rankRange(id);
                        return (
                          <tr key={id} className={id === searchedHand ? "bg-primary/10" : "hover:bg-secondary/30"}>
                            <td className="px-3 py-1.5 text-right font-mono text-xs tabular-nums text-muted-foreground">
                              {ranking.position[id]!.toLocaleString()}
                            </td>
                            <td className="px-3 py-1.5 text-right font-mono text-xs tabular-nums text-muted-foreground">
                              {topPct(ranking.topPct[id]!)}
                              {spread && (
                                <div className="text-[9px] text-muted-foreground/70">
                                  {topPct(spread[0])}–{topPct(spread[1])}
                                </div>
                              )}
                            </td>
                            <td className="px-3 py-1.5">
                              <Hand hands={data.hands} id={id} />
                            </td>
                            <td className="px-3 py-1.5 text-right font-mono text-xs tabular-nums text-foreground">
                              {ranking.score[id]!.toFixed(4)}
                            </td>
                            <td className="px-3 py-1.5 text-right font-mono text-xs tabular-nums text-foreground">
                              {pct(equityValues[id]!, 2)}
                            </td>
                            <td className="px-3 py-1.5 text-right font-mono text-xs tabular-nums text-foreground">
                              {pct(data.hands.nutFreq[id]!)}
                            </td>
                            <td className="px-3 py-1.5">
                              <Shape hands={data.hands} id={id} />
                            </td>
                          </tr>
                        );
                      })}
                      {shown.length === 0 && (
                        <tr>
                          <td colSpan={7} className="px-3 py-8 text-center font-mono text-xs uppercase text-muted-foreground">
                            No hands match
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>

                <div className="mt-3 flex items-center justify-between font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
                  <span>{rows.length.toLocaleString()} hands</span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setPage((p) => Math.max(0, p - 1))}
                      disabled={page === 0}
                      aria-label="Previous page"
                      className="grid size-7 place-items-center rounded-md bg-secondary disabled:opacity-30"
                    >
                      <ChevronLeft className="size-3.5" />
                    </button>
                    <span className="tabular-nums">
                      {page + 1} / {pages.toLocaleString()}
                    </span>
                    <button
                      type="button"
                      onClick={() => setPage((p) => Math.min(pages - 1, p + 1))}
                      disabled={page >= pages - 1}
                      aria-label="Next page"
                      className="grid size-7 place-items-center rounded-md bg-secondary disabled:opacity-30"
                    >
                      <ChevronRight className="size-3.5" />
                    </button>
                  </div>
                </div>

                <p className="mt-6 font-mono text-[10px] leading-relaxed text-muted-foreground">
                  Study tool only; not for use during play. Equity is showdown share from at least{" "}
                  {scenario.n_min.toLocaleString()} simulated deals per hand against random hands or the top X% (ranked
                  by 4-way equity vs random). It ignores betting, position, rake and postflop play, and the stack toggle
                  only reweights the score. Nut frequency counts boards where no two unseen cards beat the hand. The
                  small range under each Top % is where the hand could land from sampling noise alone.
                </p>
              </>
            )}
            {scenario && !equityValues && !equityError && (
              <p className="py-10 text-center font-mono text-xs uppercase text-muted-foreground">Loading equities...</p>
            )}
          </>
        )}
      </div>
    </main>
  );
}
