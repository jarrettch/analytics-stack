import { describe, expect, it } from "vitest"

import {
  NO_FILTERS, NO_PAIR, PLO5_RAW_HANDS, buildLookup, decodeEquity, decodeHands, findClass, findScenario, handString,
  isExcluded, matchesFilters, parseHand, parseManifest, parseRankQuery, rankHands, scoreSeBound, shareScoringAtLeast,
  sortHands, type Plo5Manifest,
} from "./plo5Rankings"

const card = (s: string) => "23456789TJQKA".indexOf(s[0]!) * 4 + "cdhs".indexOf(s[1]!)

/** Three classes written the way build_dataset writes them. */
const ROWS = [
  // cards, combos, pattern, flags, top, pair, connected, danglers, nut
  { hand: "AsAhKsQhJd", combos: 12, pattern: 1, flags: 3, top: 12, pair: 12, conn: 4, dang: 0, nut: 0.08 },
  { hand: "JsTh9s8h7d", combos: 12, pattern: 1, flags: 1, top: 9, pair: NO_PAIR, conn: 5, dang: 0, nut: 0.06 },
  { hand: "Kd5s4h3s2h", combos: 24, pattern: 1, flags: 1, top: 11, pair: NO_PAIR, conn: 4, dang: 1, nut: 0.01 },
]

const manifest = parseManifest({
  format: 1,
  dataset_version: "test",
  engine_commit: "abc",
  created_at: "2026-12-03T00:00:00Z",
  classes: ROWS.length,
  scale: 10000,
  hands: { file: "hands.bin", record_bytes: 14, bytes: ROWS.length * 14, sha256: "", suit_patterns: ["2111", "221"], nut_trials: 20000 },
  ranges: [],
  scenarios: [
    { key: "4w_r100", players: 4, range: 100, tier: "exact", se_max: 0, se_bound: 0, n_min: 1, file: "x", bytes: 6, sha256: "" },
  ],
  excluded: [{ key: "5w_r30", players: 5, range: 30 }],
  excluded_reason: "test",
}) as Plo5Manifest

function handsBuffer(): ArrayBuffer {
  const buf = new ArrayBuffer(ROWS.length * 14)
  const b = new Uint8Array(buf)
  const v = new DataView(buf)
  ROWS.forEach((r, i) => {
    const o = i * 14
    for (let k = 0; k < 5; k++) b[o + k] = card(r.hand.slice(k * 2, k * 2 + 2))
    b.set([r.combos, r.pattern, r.flags, r.top, r.pair, r.conn, r.dang], o + 5)
    v.setUint16(o + 12, Math.round(r.nut * 10000), true)
  })
  return buf
}

function equityBuffer(values: number[]): ArrayBuffer {
  const buf = new ArrayBuffer(values.length * 2)
  values.forEach((x, i) => new DataView(buf).setUint16(i * 2, Math.round(x * 10000), true))
  return buf
}

const hands = decodeHands(handsBuffer(), manifest)

describe("decoding", () => {
  it("reads hand records", () => {
    expect(handString(hands, 0)).toBe("AsAhKsQhJd")
    expect(handString(hands, 2)).toBe("Kd5s4h3s2h")
    expect(hands.combos[2]).toBe(24)
    expect(hands.nutFreq[0]).toBeCloseTo(0.08, 6)
    expect(hands.pairRank[1]).toBe(NO_PAIR)
  })

  it("rejects files of the wrong size or format", () => {
    expect(() => decodeHands(new ArrayBuffer(13), manifest)).toThrow()
    expect(() => decodeEquity(new ArrayBuffer(4), manifest)).toThrow()
    expect(() => parseManifest({ ...manifest, format: 2 })).toThrow(/format/)
  })

  it("finds scenarios and exclusions", () => {
    expect(findScenario(manifest, 4, 100)?.key).toBe("4w_r100")
    expect(findScenario(manifest, 5, 30)).toBeUndefined()
    expect(isExcluded(manifest, 5, 30)).toBe(true)
  })
})

describe("ranking", () => {
  it("orders by weighted score and accumulates combos", () => {
    const eq = decodeEquity(equityBuffer([0.3, 0.32, 0.2]), manifest)
    // Equity only: JT987 first.
    const r = rankHands(hands, eq, { eq: 1, nut: 0 })
    expect(Array.from(r.order)).toEqual([1, 0, 2])
    expect(r.position[1]).toBe(1)
    expect(r.topPct[0]).toBeCloseTo(24 / PLO5_RAW_HANDS, 9)
    // Nut-heavy weights put the aces first.
    expect(rankHands(hands, eq, { eq: 0.1, nut: 0.9 }).order[0]).toBe(0)
  })

  it("lists ties by class id but gives them one share and position", () => {
    const eq = decodeEquity(equityBuffer([0.5, 0.5, 0.4]), manifest)
    const r = rankHands(hands, eq, { eq: 1, nut: 0 })
    expect(Array.from(r.order)).toEqual([0, 1, 2])
    // Both tied hands: 12 + 12 combos score at least this well.
    expect(r.topPct[0]).toBeCloseTo(24 / PLO5_RAW_HANDS, 9)
    expect(r.topPct[1]).toBe(r.topPct[0])
    expect([r.position[0], r.position[1], r.position[2]]).toEqual([1, 1, 3])
  })

  it("finds the share of hands scoring at least a value", () => {
    const eq = decodeEquity(equityBuffer([0.3, 0.32, 0.2]), manifest)
    const r = rankHands(hands, eq, { eq: 1, nut: 0 })
    expect(shareScoringAtLeast(r, 0.5)).toBe(0)
    expect(shareScoringAtLeast(r, 0.3)).toBeCloseTo(24 / PLO5_RAW_HANDS, 9)
    expect(shareScoringAtLeast(r, 0)).toBeCloseTo(48 / PLO5_RAW_HANDS, 9)
  })

  it("sorts by equity or nut frequency either way", () => {
    const eq = decodeEquity(equityBuffer([0.3, 0.32, 0.2]), manifest)
    const r = rankHands(hands, eq, { eq: 0.5, nut: 0.5 })
    expect(Array.from(sortHands(r, hands, eq, "equity", true))).toEqual([1, 0, 2])
    expect(Array.from(sortHands(r, hands, eq, "nuts", true))).toEqual([0, 1, 2])
    expect(Array.from(sortHands(r, hands, eq, "nuts", false))).toEqual([2, 1, 0])
  })

  it("bounds score SE by the weighted parts", () => {
    // 0.7 × 0.003 + 0.3 × sqrt(0.08 × 0.92 / 20000)
    expect(scoreSeBound(hands, 0, { eq: 0.7, nut: 0.3 }, 0.003, 20000)).toBeCloseTo(
      0.7 * 0.003 + 0.3 * Math.sqrt((0.08 * 0.92) / 20000), 6)
  })
})

describe("hand lookup", () => {
  const lookup = buildLookup(hands)

  it("finds a class from any suit relabeling and card order", () => {
    expect(findClass(lookup, parseHand("AsAhKsQhJd")!)).toBe(0)
    expect(findClass(lookup, parseHand("AdAcKdQcJh")!)).toBe(0)
    expect(findClass(lookup, parseHand("7s 8d 9c Td Jc")!)).toBe(1)
    // Same ranks, different suit structure: a different class.
    expect(findClass(lookup, parseHand("AsAhKdQcJs")!)).toBeUndefined()
  })

  it("rejects malformed hands", () => {
    expect(parseHand("AsAhKs")).toBeNull()
    expect(parseHand("AsAsKsQhJd")).toBeNull()
    expect(parseHand("AxAhKsQhJd")).toBeNull()
  })
})

describe("filters", () => {
  const match = (f: Partial<typeof NO_FILTERS>) =>
    [0, 1, 2].filter((id) => matchesFilters(hands, id, { ...NO_FILTERS, ...f }, parseRankQuery(f.ranks ?? "")))

  it("filters by rank multiset", () => {
    expect(match({ ranks: "AA" })).toEqual([0])
    expect(match({ ranks: "kq" })).toEqual([0])
    expect(match({ ranks: "T9" })).toEqual([1])
    expect(parseRankQuery("AX")).toBeNull()
  })

  it("filters by features", () => {
    expect(match({ nutSuit: true })).toEqual([0])
    expect(match({ paired: "unpaired" })).toEqual([1, 2])
    expect(match({ noDanglers: true })).toEqual([0, 1])
    expect(match({ rundown: true, doubleSuited: true })).toEqual([0, 1, 2])
  })
})
