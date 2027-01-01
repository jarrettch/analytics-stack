import { describe, expect, it } from "vitest"
import { renderToStaticMarkup } from "react-dom/server"

import { NflPropsBoard } from "./NflPropsBoard"
import type { NflPropGame, NflPropRow, NflPropsDetail } from "./lib/nflProps"

const games = (close: number | null): NflPropGame[] => [1, 2, 3, 4, 5].map((week) => ({
  week, round: "REG", date: `2026-10-0${week}`, opponent: "CHI", home: true, result: 80, close, closeAgeMinutes: close && 20,
}))
const row = (overrides: Partial<NflPropRow> = {}): NflPropRow => ({
  player: "Justin Jefferson", position: "WR", team: "MIN", market: "player_receiving_yards", primaryBook: "draftkings",
  books: { draftkings: { line: 85.5, over: -110, under: -110, seenAt: "2027-01-01T00:00:00Z", posted: true } },
  allowed: { perGame: 170, rank: 2, teams: 32 }, games: games(74.5), ...overrides,
})
const render = (rows: NflPropRow[], overrides: Partial<NflPropsDetail> = {}) => renderToStaticMarkup(
  <NflPropsBoard detail={{
    gameId: "1", matchupKey: "MIN@GB", date: "2027-01-03", time: "1:00 PM ET", week: 17, weekLabel: "WK17",
    seasonType: "regular-season", gameStatus: 1, linesSeenAt: null, historyAvailable: true,
    away: { abbreviation: "MIN", name: "Minnesota Vikings" }, home: { abbreviation: "GB", name: "Green Bay Packers" },
    rows, ...overrides,
  }} />,
)

describe("NflPropsBoard", () => {
  it("compares with each week's line once enough are saved", () => {
    expect(render([row()])).toContain("5 of 5 over")
  })

  it("compares with the current line, and says so, when past lines are missing", () => {
    const html = render([row({ games: games(null) })])
    expect(html).toContain("0 of 5 over")
    expect(html).toContain("We have no past lines")
  })

  it("marks a pulled line and names FanDuel when it's the only book", () => {
    const fanduel = { line: 84.5, over: -110, under: -110, seenAt: "2027-01-01T00:00:00Z", posted: false }
    const html = render([row({ primaryBook: "fanduel", books: { fanduel } })])
    expect(html).toContain("Pulled")
    expect(html).toContain("FanDuel")
  })

  it("keeps unmatched players, and doesn't blame matching when results are down", () => {
    const unmatched = row({ player: "Somebody Unknown", team: null, position: null, allowed: null, games: [] })
    expect(render([row(), unmatched])).toContain("Players we couldn&#x27;t match")
    const down = render([unmatched], { historyAvailable: false })
    expect(down).toContain("Past results and matchups aren&#x27;t loading")
    expect(down).not.toContain("couldn&#x27;t match")
  })

  it("explains an empty game", () => {
    expect(render([])).toContain("No lines for this game yet")
  })
})
