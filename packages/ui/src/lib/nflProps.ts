/** Logic for the NFL props at a glance board. See apps/api/specs/props_page.md. */

export type NflPropMarket =
  | "player_passing_yards"
  | "player_rushing_yards"
  | "player_receiving_yards"
  | "player_receptions"
  | "player_rushing_attempts"
  | "player_passing_attempts"
  | "player_passing_completions"
  | "player_passing_touchdowns"

export type NflPropBookName = "draftkings" | "fanduel"

export interface NflPropBook {
  line: number
  over: number | null
  under: number | null
  seenAt: string
  /** False when the newest sweep no longer had this line. */
  posted: boolean
}

export interface NflPropGame {
  week: number
  round: string
  date: string
  opponent: string
  home: boolean
  /** Null when the player logged no stats that week. */
  result: number | null
  /** DraftKings' closing line. Null when none was saved. */
  close: number | null
  closeAgeMinutes: number | null
}

export interface NflPropRow {
  player: string
  /** Position and team are null when the player couldn't be matched to either team. */
  position: string | null
  team: string | null
  market: NflPropMarket
  books: Partial<Record<NflPropBookName, NflPropBook>>
  primaryBook: NflPropBookName
  /** Ties share a rank. fewestRank is missing until the API that sends it is deployed. */
  allowed: { perGame: number; rank: number; fewestRank?: number; teams: number } | null
  /** The team's last 10 games, oldest first. */
  games: NflPropGame[]
}

export interface NflPropTeam {
  abbreviation: string
  name: string
}

export interface NflPropsGameSummary {
  gameId: string
  matchupKey: string
  date: string
  time: string
  week: number
  weekLabel: string
  seasonType: string
  gameStatus: number
}

export interface NflPropsListGame extends NflPropsGameSummary {
  hasLines: boolean
}

export interface NflPropsDetail extends NflPropsGameSummary {
  away: NflPropTeam
  home: NflPropTeam
  linesSeenAt: string | null
  historyAvailable: boolean
  rows: NflPropRow[]
}

/** Compare each result with that week's own line, or with today's. */
export type NflPropMode = "week" | "now"
export type NflPropSort = "line" | "rate" | "soft"
export type NflPropView = "all" | NflPropMarket

/** Display order. It also decides which stat stands in when a player's main one isn't posted. */
export const NFL_PROP_MARKETS: Record<NflPropMarket, { label: string; short: string }> = {
  player_passing_yards: { label: "Passing yards", short: "pass yds" },
  player_rushing_yards: { label: "Rushing yards", short: "rush yds" },
  player_receiving_yards: { label: "Receiving yards", short: "rec yds" },
  player_receptions: { label: "Receptions", short: "rec" },
  player_rushing_attempts: { label: "Carries", short: "carries" },
  player_passing_attempts: { label: "Pass attempts", short: "pass att" },
  player_passing_completions: { label: "Completions", short: "comp" },
  player_passing_touchdowns: { label: "Passing TDs", short: "pass TD" },
}
const MARKET_ORDER = Object.keys(NFL_PROP_MARKETS) as NflPropMarket[]
const MAIN_MARKET: Record<string, NflPropMarket> = {
  QB: "player_passing_yards",
  RB: "player_rushing_yards",
  WR: "player_receiving_yards",
  TE: "player_receiving_yards",
}

/** A close last seen longer before kickoff than this gets a note. */
const OLD_CLOSE_MINUTES = 180
const PLAYOFF_ROUNDS: Record<string, { short: string; label: string }> = {
  WC: { short: "WC", label: "Wild card round" },
  DIV: { short: "DV", label: "Divisional round" },
  CON: { short: "CC", label: "Conference championship" },
  SB: { short: "SB", label: "Super Bowl" },
}

export const rowId = (row: NflPropRow) => `${row.player}|${row.market}`
export const weekShort = (game: NflPropGame) => PLAYOFF_ROUNDS[game.round]?.short ?? String(game.week)
export const weekLabel = (game: NflPropGame) => PLAYOFF_ROUNDS[game.round]?.label ?? `Week ${game.week}`
export const primaryLine = (row: NflPropRow) => row.books[row.primaryBook]!

/** Uses a real minus sign, which lines up with digits. */
export const signed = (value: number) => `${value < 0 ? "\u2212" : "+"}${Math.abs(value)}`
export const plain = (value: number) => `${value < 0 ? "\u2212" : ""}${Math.abs(value)}`

/** How far past the line a game finished. Null without both a result and a line; 0 is a push. */
export function margin(row: NflPropRow, game: NflPropGame, mode: NflPropMode): number | null {
  const line = mode === "now" ? primaryLine(row).line : game.close
  return game.result === null || line === null ? null : game.result - line
}

/** Overs out of games decided either way. Pushes are in neither number. */
export function overCount(row: NflPropRow, mode: NflPropMode): { overs: number; decided: number } {
  const decided = row.games.map((game) => margin(row, game, mode)).filter((m) => m !== null && m !== 0) as number[]
  return { overs: decided.filter((m) => m > 0).length, decided: decided.length }
}

/** Rows for a view: one main stat per player, or everyone with the chosen stat. */
export function rowsForView(rows: NflPropRow[], view: NflPropView): NflPropRow[] {
  if (view !== "all") return rows.filter((row) => row.market === view)
  const priority = (row: NflPropRow) =>
    row.position !== null && MAIN_MARKET[row.position] === row.market ? -1 : MARKET_ORDER.indexOf(row.market)
  const main = new Map<string, NflPropRow>()
  for (const row of rows) {
    const current = main.get(row.player)
    if (!current || priority(row) < priority(current)) main.set(row.player, row)
  }
  return [...main.values()]
}

export function postedMarkets(rows: NflPropRow[]): NflPropMarket[] {
  return MARKET_ORDER.filter((market) => rows.some((row) => row.market === market))
}

/**
 * How many past results have that week's line. "few" is a stat we only recently
 * began collecting. Measured as a share, so week 2 of a season isn't "few".
 */
export function weeklyLines(rows: NflPropRow[]): "most" | "few" | "none" {
  const played = rows.flatMap((row) => row.games).filter((game) => game.result !== null)
  const withLine = played.filter((game) => game.close !== null).length
  if (played.length > 0 && withLine === 0) return "none"
  return withLine * 2 >= played.length ? "most" : "few"
}

export function sortRows(rows: NflPropRow[], sort: NflPropSort, mode: NflPropMode): NflPropRow[] {
  const line = (row: NflPropRow) => primaryLine(row).line
  const rate = (row: NflPropRow) => {
    const { overs, decided } = overCount(row, mode)
    return decided ? overs / decided : -1
  }
  const by: Record<NflPropSort, (a: NflPropRow, b: NflPropRow) => number> = {
    line: (a, b) => MARKET_ORDER.indexOf(a.market) - MARKET_ORDER.indexOf(b.market),
    rate: (a, b) => rate(b) - rate(a),
    soft: (a, b) => (a.allowed?.rank ?? Infinity) - (b.allowed?.rank ?? Infinity) || 0,
  }
  return [...rows].sort((a, b) => by[sort](a, b) || line(b) - line(a) || a.player.localeCompare(b.player))
}

/** The margin that fills a bar, per stat: the 90th percentile across the whole game. */
export function barCaps(rows: NflPropRow[], mode: NflPropMode): Partial<Record<NflPropMarket, number>> {
  const caps: Partial<Record<NflPropMarket, number>> = {}
  for (const market of postedMarkets(rows)) {
    const sizes = rows
      .filter((row) => row.market === market)
      .flatMap((row) => row.games.map((game) => margin(row, game, mode)))
      .filter((m): m is number => m !== null && m !== 0)
      .map(Math.abs)
      .sort((a, b) => a - b)
    if (sizes.length) caps[market] = sizes[Math.ceil(sizes.length * 0.9) - 1]
  }
  return caps
}

function ordinal(n: number): string {
  const teen = n % 100 > 10 && n % 100 < 14
  return `${n}${teen ? "th" : (["th", "st", "nd", "rd"][n % 10] ?? "th")}`
}

/** "3rd most" or "2nd fewest". The top five at either end get a tone. */
export function allowedRank(
  { rank, fewestRank, teams }: { rank: number; fewestRank?: number; teams: number },
): { text: string; tone: "most" | "fewest" | null } {
  const fromBottom = fewestRank ?? teams + 1 - rank
  const place = (n: number, word: string) => (n === 1 ? word : `${ordinal(n)} ${word}`)
  return {
    text: rank <= fromBottom ? place(rank, "most") : place(fromBottom, "fewest"),
    tone: rank <= 5 ? "most" : fromBottom <= 5 ? "fewest" : null,
  }
}

/** One game in words, for the tooltip and screen readers. */
export function describeGame(row: NflPropRow, game: NflPropGame, mode: NflPropMode): string {
  const when = `${weekLabel(game)} ${game.home ? "vs" : "at"} ${game.opponent}`
  if (game.result === null) return `${when}: no stats logged`
  const result = `${when}: ${plain(game.result)} ${NFL_PROP_MARKETS[row.market].short}`
  const m = margin(row, game, mode)
  if (m === null) return `${result}, no line saved`
  const line = mode === "now" ? primaryLine(row).line : game.close
  return `${result}, line ${line} (${m === 0 ? "push" : signed(m)})`
}

export function oldCloses(row: NflPropRow): NflPropGame[] {
  return row.games.filter((game) => (game.closeAgeMinutes ?? 0) > OLD_CLOSE_MINUTES)
}

/** The next game to kick off, preferring one with lines. Games arrive in kickoff order. */
export function openingGame(games: NflPropsListGame[]): NflPropsListGame | undefined {
  const upcoming = games.filter((game) => game.gameStatus === 1)
  return upcoming.find((game) => game.hasLines) ?? upcoming[0] ?? games.filter((game) => game.hasLines).at(-1) ?? games[0]
}
