"use client"

import { useEffect, useMemo, useState } from "react"
import {
  NFL_PROP_MARKETS, allowedRank, barCaps, describeGame, margin, oldCloses, overCount, plain,
  postedMarkets, primaryLine, rowId, rowsForView, signed, sortRows, weekLabel, weekShort, weeklyLines,
  type NflPropBook, type NflPropGame, type NflPropMarket, type NflPropMode, type NflPropRow, type NflPropSort,
  type NflPropView, type NflPropsDetail,
} from "./lib/nflProps"
import { cn } from "./lib/utils"

// Checked for color-blind separation and contrast on the black background.
const OVER = "#d98200"
const UNDER = "#3f8fe0"
const NEUTRAL = "#6b6b6b"
const TONE = { most: "font-semibold text-[#4cc76a]", fewest: "font-semibold text-[#ff6b62]" }

const MODES: [NflPropMode, string][] = [["week", "Each week's line"], ["now", "Current line"]]
const SORTS: [NflPropSort, string][] = [["line", "Line"], ["rate", "Over rate"], ["soft", "Softest matchup"]]
const BOOKS = [["draftkings", "DraftKings"], ["fanduel", "FanDuel"]] as const
/** Lines arrive twice an hour in the 90 minutes before kickoff. */
const REFRESH_MS = 5 * 60_000

const STRIP_STEP = 16
const STRIP_HEIGHT = 46
const ROW_GRID =
  "grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1 px-3 sm:grid-cols-[minmax(0,1fr)_60px_160px_42px_88px] sm:items-center sm:gap-x-2"

type Tip = { text: string; x: number; y: number }

function easternTime(iso: string): string {
  return new Date(iso).toLocaleString("en-US", {
    timeZone: "America/New_York", weekday: "long", hour: "numeric", minute: "2-digit",
  }) + " ET"
}

function resultColor(value: number | null): string {
  return value === null || value === 0 ? NEUTRAL : value > 0 ? OVER : UNDER
}

function Segment<T extends string>({ label, options, value, onChange, disabled }: {
  label: string; options: [T, string][]; value: T; onChange: (value: T) => void; disabled?: T
}) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap items-center gap-1">
      {options.map(([id, text]) => (
        <button
          key={id}
          type="button"
          aria-pressed={value === id}
          disabled={disabled === id}
          onClick={() => onChange(id)}
          className={cn(
            "min-h-10 rounded-md px-3 text-sm font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-not-allowed disabled:opacity-40",
            value === id ? "bg-primary text-primary-foreground" : "bg-secondary text-muted-foreground enabled:hover:text-foreground",
          )}
        >
          {text}
        </button>
      ))}
    </div>
  )
}

/** Ten small bars, up for over and down for under. The opened row has the same facts in words. */
function Strip({ row, mode, cap, onTip }: {
  row: NflPropRow; mode: NflPropMode; cap: number | undefined; onTip: (tip: Tip | null) => void
}) {
  const middle = STRIP_HEIGHT / 2
  return (
    <svg
      aria-hidden
      width={STRIP_STEP * 10}
      height={STRIP_HEIGHT}
      className="block"
      onPointerLeave={() => onTip(null)}
    >
      <path d={`M0 ${middle}H${STRIP_STEP * 10}`} stroke="#555" />
      {row.games.map((game, i) => {
        const x = i * STRIP_STEP
        const m = margin(row, game, mode)
        const size = m && cap ? Math.max(2, Math.min(1, Math.abs(m) / cap) * 20) : 0
        const y = m !== null && m > 0 ? middle - 1 - size : middle + 1
        return (
          <g key={game.date}>
            {game.result !== null && m === null && <circle cx={x + 8} cy={middle} r={3.5} fill={NEUTRAL} />}
            {m === 0 && <rect x={x + 2} y={middle - 2} width={12} height={4} fill={NEUTRAL} />}
            {size > 0 && <rect x={x + 2} y={y} width={12} height={size} rx={2} fill={resultColor(m)} />}
            {size > 0 && Math.abs(m!) > cap! && (
              <rect x={x + 1} y={m! > 0 ? y + 4 : y + size - 6} width={14} height={2} className="fill-card" />
            )}
            <rect
              x={x}
              width={STRIP_STEP}
              height={STRIP_HEIGHT}
              fill="transparent"
              onPointerMove={(event) => {
                if (event.pointerType === "mouse") onTip({ text: describeGame(row, game, mode), x: event.clientX, y: event.clientY })
              }}
            />
          </g>
        )
      })}
    </svg>
  )
}

const CHART_HEIGHT = 168
const hasCloses = (row: NflPropRow) => row.games.some((game) => game.close !== null)

function GameChart({ row, mode }: { row: NflPropRow; mode: NflPropMode }) {
  const line = primaryLine(row).line
  const top = Math.max(line, 1, ...row.games.flatMap((game) => [game.result ?? 0, game.close ?? 0]))
  const at = (value: number) => (Math.max(0, value) / top) * CHART_HEIGHT
  return (
    <div role="img" aria-label={row.games.map((game) => describeGame(row, game, mode)).join(". ")}>
      <div className="relative mt-7 flex border-b border-[#555]" style={{ height: CHART_HEIGHT }}>
        {row.games.map((game) => {
          const bar = game.result === null ? 0 : Math.max(2, at(game.result))
          const lineAt = game.close === null ? null : at(game.close)
          // Clear the line marker when it sits just above the bar.
          const labelAt = lineAt !== null && lineAt >= bar - 2 && lineAt - bar < 18 ? lineAt + 3 : bar + 1
          return (
            <div key={game.date} className="relative flex-1">
              {game.result !== null && (
                <div
                  className="absolute left-1/2 w-3/5 max-w-6 -translate-x-1/2 rounded-t-[3px]"
                  style={{ height: bar, bottom: 0, backgroundColor: resultColor(margin(row, game, mode)) }}
                />
              )}
              {lineAt !== null && (
                <div className="absolute inset-x-[3px] h-[2.5px] bg-white ring-2 ring-[#0d0d0d]" style={{ bottom: lineAt - 1 }} />
              )}
              <span
                className="absolute inset-x-0 text-center font-mono text-[13px] font-semibold leading-4 tabular-nums"
                style={{ bottom: game.result === null ? 2 : labelAt }}
              >
                {game.result === null
                  ? <span className="font-normal text-muted-foreground">–</span>
                  : <span className="relative z-10 bg-[#0d0d0d] px-0.5">{plain(game.result)}</span>}
              </span>
            </div>
          )
        })}
        <div className="pointer-events-none absolute inset-x-0 border-t-2 border-dashed border-primary/80" style={{ bottom: at(line) - 1 }} />
      </div>
      <div className="flex pt-1 text-center font-mono text-xs leading-4 text-muted-foreground">
        {row.games.map((game, index) => (
          <div key={game.date} className="min-w-0 flex-1">
            <div>{weekShort(game)}</div>
            <div className="max-sm:text-[10px]">{game.home ? "" : "@"}{game.opponent}</div>
            {/* On phones a line like 222.5 is wider than its column, so every other one drops a row. */}
            {hasCloses(row) && (
              <div className={cn("whitespace-nowrap text-foreground max-sm:text-[10px]", index % 2 === 1 && "max-sm:mt-3.5")}>
                <span className="max-sm:-mx-3">{game.close ?? "–"}</span>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-[13px] text-muted-foreground">{label}</dt>
      <dd className="font-semibold">{children}</dd>
    </div>
  )
}

function BookPrice({ book }: { book: NflPropBook | undefined }) {
  if (!book) return <span className="font-normal text-muted-foreground">Not posted</span>
  return (
    <span className="font-mono tabular-nums">
      {book.line}{" "}
      <span className="text-[13px] font-normal text-muted-foreground">
        {[
          book.over !== null && `o ${signed(book.over)}`,
          book.under !== null && `u ${signed(book.under)}`,
          !book.posted && `pulled, last seen ${easternTime(book.seenAt)}`,
        ].filter(Boolean).join(", ")}
      </span>
    </span>
  )
}

function Detail({ row, opponent, mode, id }: { row: NflPropRow; opponent: string | null; mode: NflPropMode; id: string }) {
  const played = row.games.filter((game) => game.result !== null)
  const old = oldCloses(row)
  const count = (mode: NflPropMode) => {
    const { overs, decided } = overCount(row, mode)
    return decided ? `${overs} of ${decided}` : "No games to compare"
  }
  return (
    <div id={id} className="border-b border-border bg-[#0d0d0d] px-3 pb-4 pt-3">
      {played.length > 0 ? (
        <>
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-muted-foreground">
            <span>{NFL_PROP_MARKETS[row.market].label} by week</span>
            {hasCloses(row) && (
              <span className="flex items-center gap-1.5"><i className="h-[3px] w-4 bg-white" />DraftKings line that week, also the bottom number</span>
            )}
            <span className="flex items-center gap-1.5">
              <i className="w-4 border-t-2 border-dashed border-primary" />Current line, {primaryLine(row).line}
            </span>
          </div>
          <GameChart row={row} mode={mode} />
          {old.length > 0 && (
            <p className="mt-2 text-[13px] text-muted-foreground">
              {old.map((game) => `${weekLabel(game)}'s line was last seen ${Math.round(game.closeAgeMinutes! / 60)} hours before kickoff`).join(". ")}.
              {" "}It may have moved after that.
            </p>
          )}
        </>
      ) : (
        <p className="text-sm text-muted-foreground">No past results for {row.player}.</p>
      )}
      <dl className="mt-3 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
        {played.length > 0 && (
          <>
            <Fact label="Over each week's line">{count("week")}</Fact>
            <Fact label="Over the current line">{count("now")}</Fact>
            <Fact label="Average result">
              <span className="font-mono tabular-nums">
                {plain(Number((played.reduce((sum, game) => sum + game.result!, 0) / played.length).toFixed(1)))}
              </span>
            </Fact>
          </>
        )}
        {row.allowed && (
          <Fact label={`${opponent} allows to ${row.position}s`}><Allowed allowed={row.allowed} inline /></Fact>
        )}
        {BOOKS.map(([book, name]) => (
          <div key={book} className="col-span-2"><Fact label={name}><BookPrice book={row.books[book]} /></Fact></div>
        ))}
      </dl>
    </div>
  )
}

function Allowed({ allowed, inline }: { allowed: NonNullable<NflPropRow["allowed"]>; inline?: boolean }) {
  const { text, tone } = allowedRank(allowed)
  return (
    <>
      <span className={cn("font-mono font-semibold tabular-nums", !inline && "text-[15px]")}>{allowed.perGame.toFixed(1)}</span>{" "}
      <span className={cn("text-[13px]", !inline && "sm:block sm:leading-4", tone ? TONE[tone] : "font-normal text-muted-foreground")}>{text}</span>
    </>
  )
}

function PropRow({ row, opponent, mode, cap, open, onToggle, onTip }: {
  row: NflPropRow; opponent: string | null; mode: NflPropMode; cap: number | undefined; open: boolean
  onToggle: () => void; onTip: (tip: Tip | null) => void
}) {
  const line = primaryLine(row)
  const { overs, decided } = overCount(row, mode)
  const detailId = `prop-${rowId(row).replace(/[^a-z0-9]+/gi, "-")}`
  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? detailId : undefined}
        onClick={onToggle}
        className={cn(
          ROW_GRID,
          "w-full border-b border-secondary py-2.5 text-left transition-colors hover:bg-secondary focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary sm:py-1",
          open && "bg-secondary",
        )}
      >
        <span>
          <span className="block text-[15px] font-semibold leading-5">{row.player}</span>
          <span className="block text-[13px] leading-4 text-muted-foreground">{row.position}</span>
        </span>
        <span className="max-sm:text-right">
          <span className={cn("font-mono text-[15px] font-semibold tabular-nums", !line.posted && "text-muted-foreground line-through")}>{line.line}</span>
          <span className="block text-[13px] leading-4 text-muted-foreground max-sm:ml-1 max-sm:inline">{NFL_PROP_MARKETS[row.market].short}</span>
          {row.primaryBook === "fanduel" && <span className="block text-xs leading-4 text-muted-foreground">FanDuel</span>}
          {!line.posted && <span className="block text-xs leading-4 text-muted-foreground">Pulled</span>}
        </span>
        <Strip row={row} mode={mode} cap={cap} onTip={onTip} />
        <span className="max-sm:self-center max-sm:text-right">
          <span className="font-mono text-[15px] font-semibold tabular-nums" aria-hidden>{decided ? `${overs}/${decided}` : "–"}</span>
          <span className="sr-only">{decided ? `${overs} of ${decided} over` : "no games to compare"}</span>
          {decided > 0 && <span className="ml-1 text-[13px] text-muted-foreground sm:hidden" aria-hidden>over</span>}
        </span>
        {row.allowed ? (
          <span className="max-sm:col-span-2">
            <span className="text-[13px] text-muted-foreground sm:sr-only">{opponent} allows </span>
            <Allowed allowed={row.allowed} />
          </span>
        ) : <span className="max-sm:hidden" />}
      </button>
      {open && <Detail row={row} opponent={opponent} mode={mode} id={detailId} />}
    </>
  )
}

function Legend() {
  const swatch = "h-3 w-2.5 rounded-sm"
  return (
    <div className="mb-4 flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-muted-foreground">
      <span className="flex items-center gap-1.5"><i className={swatch} style={{ backgroundColor: OVER }} />Finished over</span>
      <span className="flex items-center gap-1.5"><i className={swatch} style={{ backgroundColor: UNDER }} />Finished under</span>
      <span className="flex items-center gap-1.5"><i className="size-2 rounded-full" style={{ backgroundColor: NEUTRAL }} />Played, no line saved</span>
      <span className="flex items-center gap-1.5"><i className="h-1 w-3" style={{ backgroundColor: NEUTRAL }} />Push</span>
      <span>Blank: no stats that week</span>
      <span>Taller bar: further from the line</span>
      <span><b className={TONE.most}>Green</b>: defense allows top 5 most</span>
      <span><b className={TONE.fewest}>Red</b>: top 5 fewest</span>
    </div>
  )
}

export function NflPropsBoard({ detail }: { detail: NflPropsDetail }) {
  const { rows, away, home } = detail
  const [chosenView, setView] = useState<NflPropView>("all")
  const [chosenMode, setMode] = useState<NflPropMode | null>(null)
  const [sort, setSort] = useState<NflPropSort>("line")
  const [open, setOpen] = useState<string | null>(null)
  const [tip, setTip] = useState<Tip | null>(null)

  const markets = useMemo(() => postedMarkets(rows), [rows])
  // A stat can disappear on a refresh or a change of game.
  const view = chosenView === "all" || markets.includes(chosenView) ? chosenView : "all"
  const shown = useMemo(() => rowsForView(rows, view), [rows, view])
  const weekly = weeklyLines(shown)
  const mode = weekly === "none" ? "now" : chosenMode ?? (weekly === "most" ? "week" : "now")
  const caps = useMemo(() => barCaps(rows, mode), [rows, mode])

  if (rows.length === 0) {
    return (
      <p className="rounded-md border border-border bg-card px-4 py-10 text-center text-sm text-muted-foreground">
        {detail.gameStatus === 1
          ? "No lines for this game yet. We collect lines in the 90 minutes before games start."
          : "We have no lines for this game."}
      </p>
    )
  }

  const groups = [
    { team: away, opponent: home.abbreviation, rows: shown.filter((row) => row.team === away.abbreviation) },
    { team: home, opponent: away.abbreviation, rows: shown.filter((row) => row.team === home.abbreviation) },
    { team: null, opponent: null, rows: shown.filter((row) => row.team === null) },
  ].filter((group) => group.rows.length > 0)
  const viewOptions: [NflPropView, string][] = [
    ["all", "All players"],
    ...markets.map((market): [NflPropMarket, string] => [market, NFL_PROP_MARKETS[market].label]),
  ]

  return (
    <div>
      <div className="mb-3 flex flex-col gap-3 border-y border-border py-3">
        <Segment label="Stat" options={viewOptions} value={view} onChange={setView} />
        <div className="flex flex-wrap gap-x-6 gap-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[13px] text-muted-foreground" aria-hidden>Compare with</span>
            <Segment label="Compare with" options={MODES} value={mode} onChange={setMode} disabled={weekly === "none" ? "week" : undefined} />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[13px] text-muted-foreground" aria-hidden>Sort by</span>
            <Segment label="Sort by" options={SORTS} value={sort} onChange={setSort} />
          </div>
        </div>
        {weekly !== "most" && mode === "now" && detail.historyAvailable && (
          <p className="text-[13px] text-muted-foreground">
            {weekly === "none" ? "We have no past lines for this stat yet" : "We only have a few past lines for this stat so far"}, so results are compared with the current line.
          </p>
        )}
      </div>
      {!detail.historyAvailable && (
        <p className="mb-3 rounded-md border border-border bg-card px-3 py-2 text-sm">
          Past results and matchups aren&apos;t loading right now. The lines below are still right.
        </p>
      )}
      {detail.historyAvailable && <Legend />}

      <div className="grid items-start gap-5 min-[1120px]:grid-cols-2">
        {groups.map(({ team, opponent, rows: groupRows }) => {
          const games: NflPropGame[] = groupRows.find((row) => row.games.length > 0)?.games ?? []
          return (
            <section key={team?.abbreviation ?? "other"} className="overflow-hidden rounded-md border border-border bg-card">
              <div className="flex flex-wrap items-baseline justify-between gap-3 px-3 py-2.5">
                <h2 className="text-lg font-semibold">{team?.name ?? (detail.historyAvailable ? "Players we couldn't match" : "All players")}</h2>
                <span className="text-sm text-muted-foreground">{groupRows.length} {groupRows.length === 1 ? "player" : "players"}</span>
              </div>
              <div className={cn(ROW_GRID, "border-y border-border py-1.5 text-[13px] text-muted-foreground max-sm:hidden")} aria-hidden>
                <span>Player</span>
                <span>Line</span>
                <span className="flex text-center font-mono text-[11px] tracking-tighter">
                  {games.map((game) => <span key={game.date} style={{ width: STRIP_STEP }}>{weekShort(game)}</span>)}
                </span>
                <span>Over</span>
                <span>{opponent && `${opponent} allows`}</span>
              </div>
              {sortRows(groupRows, sort, mode).map((row) => {
                const id = rowId(row)
                return (
                  <PropRow
                    key={id} row={row} opponent={opponent} mode={mode} cap={caps[row.market]} open={open === id}
                    onToggle={() => setOpen(open === id ? null : id)} onTip={setTip}
                  />
                )
              })}
            </section>
          )
        })}
      </div>

      <footer className="mt-5 max-w-[86ch] space-y-2 text-[13px] text-muted-foreground">
        <p>
          Past lines are the last DraftKings line collected before each kickoff. Each stat has its own bar scale, and a small
          gap near the tip marks a bar that runs past it. &ldquo;Allows&rdquo; is the opposing defense&apos;s regular-season
          average per game to all players at that position.
        </p>
        <p>
          Player stats:{" "}
          <a href="https://github.com/nflverse/nflverse-data" className="text-foreground underline underline-offset-2">nflverse</a>, CC BY 4.0.
          These are past results, not projections. For entertainment only.
        </p>
      </footer>
      {tip && (
        <div
          className="pointer-events-none fixed z-50 max-w-60 rounded-md border border-[#444] bg-[#1c1c1c] px-2.5 py-1.5 text-[13px]"
          style={{ left: Math.min(tip.x + 12, window.innerWidth - 250), top: Math.min(tip.y + 14, window.innerHeight - 70) }}
        >
          {tip.text}
        </div>
      )}
    </div>
  )
}

type LoadState = { gameId: string; detail?: NflPropsDetail; failed?: boolean }

/** Loads one game's props, and keeps lines current until kickoff. */
export function NflPropsPanel({ gameId, apiBaseUrl = "" }: { gameId: string; apiBaseUrl?: string }) {
  const [state, setState] = useState<LoadState>({ gameId })
  const [attempt, setAttempt] = useState(0)
  const detail = state.gameId === gameId ? state.detail : undefined
  const failed = state.gameId === gameId && state.failed
  const upcoming = detail?.gameStatus === 1

  useEffect(() => {
    const controller = new AbortController()
    fetch(`${apiBaseUrl}/api/nfl/props/${encodeURIComponent(gameId)}`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error(`Props feed returned ${response.status}`)
        const detail = (await response.json()) as NflPropsDetail
        if (!controller.signal.aborted) setState({ gameId, detail })
      })
      .catch((error) => {
        if (controller.signal.aborted) return
        console.error("Failed to load NFL props:", error)
        // A failed refresh leaves the last copy on screen.
        setState((previous) => ({ gameId, detail: previous.gameId === gameId ? previous.detail : undefined, failed: true }))
      })
    return () => controller.abort()
  }, [apiBaseUrl, gameId, attempt])

  useEffect(() => {
    if (!upcoming) return
    const timer = setInterval(() => {
      if (!document.hidden) setAttempt((n) => n + 1)
    }, REFRESH_MS)
    return () => clearInterval(timer)
  }, [upcoming, gameId])

  if (failed && !detail) {
    return (
      <div role="alert" className="rounded-md border border-border bg-card px-4 py-10 text-center font-sans text-sm">
        <p>Couldn&apos;t load props for this game.</p>
        <button
          type="button"
          onClick={() => { setState({ gameId }); setAttempt((n) => n + 1) }}
          className="mt-3 min-h-10 rounded-md bg-secondary px-4 font-medium transition-colors hover:bg-accent"
        >
          Try again
        </button>
      </div>
    )
  }
  if (!detail) {
    return (
      <div role="status" className="flex min-h-[60vh] flex-col items-center pt-20 font-sans text-sm text-muted-foreground">
        <div className="mb-2 size-4 animate-spin rounded-full border-2 border-primary border-t-transparent" />
        Loading props
      </div>
    )
  }
  return (
    <div className="font-sans">
      {detail.linesSeenAt && (
        <p className="mb-3 text-sm text-muted-foreground">
          {detail.gameStatus === 1
            ? `Lines as of ${easternTime(detail.linesSeenAt)}.`
            : `Lines stopped at kickoff. Last seen ${easternTime(detail.linesSeenAt)}.`}
          {failed && " The latest refresh failed, so these may be out of date."}
        </p>
      )}
      <NflPropsBoard key={gameId} detail={detail} />
    </div>
  )
}
