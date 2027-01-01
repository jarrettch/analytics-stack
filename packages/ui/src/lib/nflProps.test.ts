import { describe, expect, it } from "vitest"

import {
  allowedRank, barCaps, describeGame, margin, oldCloses, openingGame, overCount, postedMarkets,
  rowsForView, sortRows, weekShort, weeklyLines, type NflPropGame, type NflPropMarket, type NflPropRow, type NflPropsListGame,
} from "./nflProps"

const game = (result: number | null, close: number | null, extra: Partial<NflPropGame> = {}): NflPropGame => ({
  week: 1, round: "REG", date: "2026-09-13", opponent: "CHI", home: false, result, close, closeAgeMinutes: close === null ? null : 20, ...extra,
})
const row = (player: string, position: string | null, market: NflPropMarket, line: number, games: NflPropGame[] = [], rank?: number): NflPropRow => ({
  player, position, team: position && "MIN", market, primaryBook: "draftkings", games,
  books: { draftkings: { line, over: -110, under: -110, seenAt: "2027-01-01T00:00:00Z", posted: true } },
  allowed: rank ? { perGame: 100, rank, teams: 32 } : null,
})

describe("comparing results with a line", () => {
  // Over its own line but under today's, a push, no line, no stats, under.
  const jefferson = row("Justin Jefferson", "WR", "player_receiving_yards", 85.5, [
    game(80, 74.5), game(70, 70), game(90, null), game(null, 60.5), game(50, 72.5),
  ])

  it("uses that week's line or the current one", () => {
    expect(jefferson.games.map((g) => margin(jefferson, g, "week"))).toEqual([5.5, 0, null, null, -22.5])
    expect(jefferson.games.map((g) => margin(jefferson, g, "now"))).toEqual([-5.5, -15.5, 4.5, null, -35.5])
  })

  it("leaves pushes, missing lines and missed weeks out of both numbers", () => {
    expect(overCount(jefferson, "week")).toEqual({ overs: 1, decided: 2 })
    expect(overCount(jefferson, "now")).toEqual({ overs: 1, decided: 4 })
  })

  it("says what happened in words", () => {
    const say = (i: number) => describeGame(jefferson, jefferson.games[i]!, "week")
    expect(say(0)).toBe("Week 1 at CHI: 80 rec yds, line 74.5 (+5.5)")
    expect(say(1)).toContain("(push)")
    expect(say(2)).toContain("no line saved")
    expect(say(3)).toBe("Week 1 at CHI: no stats logged")
    expect(say(4)).toContain("(\u221222.5)")
  })

  it("names playoff rounds instead of counting past week 18", () => {
    const wildCard = game(80, 74.5, { week: 19, round: "WC", home: true })
    expect(weekShort(wildCard)).toBe("WC")
    expect(describeGame(jefferson, wildCard, "week")).toMatch(/^Wild card round vs CHI/)
  })

  it("flags closes last seen over three hours before kickoff", () => {
    const old = game(1, 1, { closeAgeMinutes: 181 })
    expect(oldCloses(row("A", "WR", "player_receptions", 1, [game(1, 1, { closeAgeMinutes: 180 }), old, game(1, null)]))).toEqual([old])
  })
})

describe("choosing rows", () => {
  const rows = [
    row("Runner", "RB", "player_receiving_yards", 20.5),
    row("Runner", "RB", "player_rushing_yards", 60.5),
    row("Passing Back", "RB", "player_receptions", 3.5),
    row("Passing Back", "RB", "player_receiving_yards", 25.5),
    row("Passer", "QB", "player_rushing_yards", 30.5),
    row("Passer", "QB", "player_passing_yards", 240.5),
    row("Unmatched", null, "player_receptions", 2.5),
  ]

  it("shows every player once, falling back when the main stat isn't posted", () => {
    expect(rowsForView(rows, "all").map((r) => [r.player, r.market])).toEqual([
      ["Runner", "player_rushing_yards"], ["Passing Back", "player_receiving_yards"],
      ["Passer", "player_passing_yards"], ["Unmatched", "player_receptions"],
    ])
  })

  it("shows everyone with a chosen stat, and only offers posted stats", () => {
    expect(rowsForView(rows, "player_rushing_yards").map((r) => r.player)).toEqual(["Runner", "Passer"])
    expect(postedMarkets(rows)).toEqual(["player_passing_yards", "player_rushing_yards", "player_receiving_yards", "player_receptions"])
  })

  it("tells a newly collected stat from the early weeks of a season", () => {
    const carries = (games: NflPropGame[]) => weeklyLines([row("A", "RB", "player_rushing_attempts", 15.5, games)])
    expect(carries(Array(10).fill(game(10, null)))).toBe("none")
    expect(carries([...Array(6).fill(game(10, null)), ...Array(4).fill(game(10, 9.5))])).toBe("few")
    expect(carries([...Array(5).fill(game(10, null)), ...Array(5).fill(game(10, 9.5))])).toBe("most")
    expect(carries([game(10, 9.5)])).toBe("most")
    expect(carries([game(null, null)])).toBe("most")
  })
})

describe("sorting", () => {
  const a = row("A", "WR", "player_receiving_yards", 50.5, [game(60, 50.5), game(10, 50.5)], 30)
  const b = row("B", "WR", "player_receiving_yards", 40.5, [game(60, 50.5)], 2)
  const c = row("C", "WR", "player_receiving_yards", 70.5)
  const passer = row("P", "QB", "player_passing_yards", 30.5, [], 10)
  const names = (rows: NflPropRow[]) => rows.map((r) => r.player).join("")

  it("sorts by line within each stat, over rate, or softest matchup", () => {
    expect(names(sortRows([a, b, c, passer], "line", "week"))).toBe("PCAB")
    expect(names(sortRows([c, a, b], "rate", "week"))).toBe("BAC")
    expect(names(sortRows([c, a, b], "soft", "week"))).toBe("BAC")
  })
})

it("caps bars at the 90th percentile per stat and skips stats with nothing to compare", () => {
  const big = row("A", "WR", "player_receiving_yards", 50, [...Array(9).fill(game(60, 50)), game(250, 50)])
  const noLines = row("A", "WR", "player_receptions", 5, [game(6, null)])
  expect(barCaps([big, noLines], "week")).toEqual({ player_receiving_yards: 10 })
  expect(barCaps([row("B", "WR", "player_receiving_yards", 50, [...Array(18).fill(game(60, 50)), game(250, 50), game(61, 50)])], "week"))
    .toEqual({ player_receiving_yards: 10 })
})

it("words defense ranks from the nearer end and marks only the top five", () => {
  const rank = (n: number) => allowedRank({ rank: n, teams: 32 })
  expect(rank(1)).toEqual({ text: "most", tone: "most" })
  expect(rank(5)).toEqual({ text: "5th most", tone: "most" })
  expect(rank(6)).toEqual({ text: "6th most", tone: null })
  expect(rank(12).text).toBe("12th most")
  expect(rank(27)).toEqual({ text: "6th fewest", tone: null })
  expect(rank(31)).toEqual({ text: "2nd fewest", tone: "fewest" })
  expect(rank(32)).toEqual({ text: "fewest", tone: "fewest" })
  // Three teams tied for 3rd fewest.
  expect(allowedRank({ rank: 28, fewestRank: 3, teams: 32 })).toEqual({ text: "3rd fewest", tone: "fewest" })
})

it("opens on the next game with lines, then the next game, then the last one played", () => {
  const list = (gameId: string, gameStatus: number, hasLines: boolean) => ({ gameId, gameStatus, hasLines }) as NflPropsListGame
  const pick = (games: NflPropsListGame[]) => openingGame(games)?.gameId
  expect(pick([list("1", 3, true), list("2", 2, true), list("3", 1, false), list("4", 1, true)])).toBe("4")
  expect(pick([list("1", 3, true), list("3", 1, false)])).toBe("3")
  expect(pick([list("1", 3, true), list("2", 3, true)])).toBe("2")
  expect(pick([])).toBeUndefined()
})
