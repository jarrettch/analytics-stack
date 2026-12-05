// PLO5 preflop rankings: decodes the web files `build_dataset` writes
// (packages/plo-engine/src/bin/build_dataset.rs) and ranks hands by the
// spec's score. Spec: apps/api/specs/plo5_preflop_trainer.md.

/** The web-file layout this code reads; `build_dataset`'s WEB_FORMAT. */
export const PLO5_WEB_FORMAT = 1

export const PLO5_RAW_HANDS = 2_598_960

const HAND_RECORD_BYTES = 14
const RANKS = "23456789TJQKA"
/** Card index = rank × 4 + suit, suits in `c d h s` order. */
const SUITS = "cdhs"

export type Plo5Tier = "exact" | "approximate" | "unvalidated"

export interface Plo5Scenario {
  key: string
  players: number
  range: number
  tier: Plo5Tier
  se_max: number
  se_bound: number
  n_min: number
  file: string
  bytes: number
  sha256: string
}

export interface Plo5Manifest {
  format: number
  dataset_version: string
  engine_commit: string
  created_at: string
  classes: number
  scale: number
  hands: {
    file: string
    record_bytes: number
    bytes: number
    sha256: string
    suit_patterns: string[]
    /** Deals behind each hand's nut frequency. */
    nut_trials: number
  }
  ranges: { pct: number; classes: number; combos: number; cutoff: number; dealing: string }[]
  scenarios: Plo5Scenario[]
  excluded: { key: string; players: number; range: number }[]
  excluded_reason: string
}

/** Every hand class, decoded from `hands.bin`, indexed by class id. */
export interface Plo5Hands {
  count: number
  /** Five card indices per hand, canonical order. */
  cards: Uint8Array
  combos: Uint8Array
  suitPattern: Uint8Array
  /** 1 double-suited, 2 nut suit, 4 trips. */
  flags: Uint8Array
  topRank: Uint8Array
  /** 255 when unpaired. */
  pairRank: Uint8Array
  connected: Uint8Array
  danglers: Uint8Array
  nutFreq: Float32Array
  suitPatterns: string[]
}

export const FLAG_DOUBLE_SUITED = 1
export const FLAG_NUT_SUIT = 2
export const FLAG_TRIPS = 4
export const NO_PAIR = 255

export function parseManifest(json: unknown): Plo5Manifest {
  const m = json as Plo5Manifest
  if (!m || typeof m !== "object" || m.format !== PLO5_WEB_FORMAT) {
    throw new Error(`unsupported dataset format ${(m as { format?: unknown })?.format}; expected ${PLO5_WEB_FORMAT}`)
  }
  if (m.hands?.record_bytes !== HAND_RECORD_BYTES || !Array.isArray(m.scenarios)) {
    throw new Error("dataset manifest is malformed")
  }
  return m
}

export function decodeHands(buf: ArrayBuffer, manifest: Plo5Manifest): Plo5Hands {
  const n = manifest.classes
  if (buf.byteLength !== n * HAND_RECORD_BYTES) {
    throw new Error(`hands.bin is ${buf.byteLength} bytes, expected ${n * HAND_RECORD_BYTES}`)
  }
  const b = new Uint8Array(buf)
  const view = new DataView(buf)
  const h: Plo5Hands = {
    count: n,
    cards: new Uint8Array(n * 5),
    combos: new Uint8Array(n),
    suitPattern: new Uint8Array(n),
    flags: new Uint8Array(n),
    topRank: new Uint8Array(n),
    pairRank: new Uint8Array(n),
    connected: new Uint8Array(n),
    danglers: new Uint8Array(n),
    nutFreq: new Float32Array(n),
    suitPatterns: manifest.hands.suit_patterns,
  }
  for (let i = 0; i < n; i++) {
    const o = i * HAND_RECORD_BYTES
    h.cards.set(b.subarray(o, o + 5), i * 5)
    h.combos[i] = b[o + 5]!
    h.suitPattern[i] = b[o + 6]!
    h.flags[i] = b[o + 7]!
    h.topRank[i] = b[o + 8]!
    h.pairRank[i] = b[o + 9]!
    h.connected[i] = b[o + 10]!
    h.danglers[i] = b[o + 11]!
    h.nutFreq[i] = view.getUint16(o + 12, true) / manifest.scale
  }
  return h
}

export function decodeEquity(buf: ArrayBuffer, manifest: Plo5Manifest): Float32Array {
  const n = manifest.classes
  if (buf.byteLength !== n * 2) throw new Error(`equity file is ${buf.byteLength} bytes, expected ${n * 2}`)
  const view = new DataView(buf)
  const out = new Float32Array(n)
  for (let i = 0; i < n; i++) out[i] = view.getUint16(i * 2, true) / manifest.scale
  return out
}

/** The scenario file for a table size and range, if the dataset serves it. */
export function findScenario(manifest: Plo5Manifest, players: number, range: number): Plo5Scenario | undefined {
  return manifest.scenarios.find((s) => s.players === players && s.range === range)
}

export function isExcluded(manifest: Plo5Manifest, players: number, range: number): boolean {
  return manifest.excluded.some((s) => s.players === players && s.range === range)
}

export function cardString(index: number): string {
  return RANKS[index >> 2]! + SUITS[index & 3]!
}

export function handString(hands: Plo5Hands, id: number): string {
  let s = ""
  for (let k = 0; k < 5; k++) s += cardString(hands.cards[id * 5 + k]!)
  return s
}

export function rankChar(rank: number): string {
  return RANKS[rank] ?? ""
}

/** Spec: Ranking formula. Weights are config; these are its starting values. */
export const STACK_WEIGHTS = {
  100: { eq: 0.7, nut: 0.3 },
  200: { eq: 0.4, nut: 0.6 },
} as const

export type StackDepth = keyof typeof STACK_WEIGHTS

export interface Plo5Ranking {
  /** Class ids, best score first; ties go to the lower id. */
  order: Uint32Array
  /** Score per class id. */
  score: Float32Array
  /**
   * Per class id: share of raw hands scoring at least as well (0–1]. Hands
   * with equal scores share a value.
   */
  topPct: Float32Array
  /** Per class id: 1 + the number of classes scoring strictly better. */
  position: Uint32Array
  /** `cumulative[j]`: raw hands in `order[0..=j]`. */
  cumulative: Float64Array
}

export function rankHands(hands: Plo5Hands, equity: Float32Array, weights: { eq: number; nut: number }): Plo5Ranking {
  const n = hands.count
  const score = new Float32Array(n)
  for (let i = 0; i < n; i++) score[i] = weights.eq * equity[i]! + weights.nut * hands.nutFreq[i]!
  const order = new Uint32Array(n)
  for (let i = 0; i < n; i++) order[i] = i
  order.sort((a, b) => score[b]! - score[a]! || a - b)
  const cumulative = new Float64Array(n)
  let total = 0
  for (let j = 0; j < n; j++) {
    total += hands.combos[order[j]!]!
    cumulative[j] = total
  }
  const topPct = new Float32Array(n)
  const position = new Uint32Array(n)
  // Walk each group of equal scores: all members share its last cumulative.
  for (let start = 0; start < n; ) {
    let end = start
    while (end + 1 < n && score[order[end + 1]!] === score[order[start]!]) end++
    for (let j = start; j <= end; j++) {
      topPct[order[j]!] = cumulative[end]! / PLO5_RAW_HANDS
      position[order[j]!] = start + 1
    }
    start = end + 1
  }
  return { order, score, topPct, position, cumulative }
}

/** Share of raw hands whose score is at least `s`. */
export function shareScoringAtLeast(ranking: Plo5Ranking, s: number): number {
  // Last position in `order` with score >= s.
  let lo = 0
  let hi = ranking.order.length
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    if (ranking.score[ranking.order[mid]!]! >= s) lo = mid + 1
    else hi = mid
  }
  return lo === 0 ? 0 : ranking.cumulative[lo - 1]! / PLO5_RAW_HANDS
}

/**
 * An upper bound on the standard error of one hand's score from sampling:
 * the equity part uses the scenario's largest SE, the nut part the binomial
 * SE of that hand's nut frequency. Adding the two bounds the SE of the sum
 * whatever their correlation. It says nothing about dealing bias.
 */
export function scoreSeBound(
  hands: Plo5Hands, id: number, weights: { eq: number; nut: number }, equitySeMax: number, nutTrials: number,
): number {
  const p = hands.nutFreq[id]!
  return weights.eq * equitySeMax + weights.nut * Math.sqrt((p * (1 - p)) / nutTrials)
}

export type Plo5SortKey = "score" | "equity" | "nuts"

/** Class ids sorted by `key`, ties broken by score order. */
export function sortHands(
  ranking: Plo5Ranking, hands: Plo5Hands, equity: Float32Array, key: Plo5SortKey, descending: boolean,
): Uint32Array {
  let out: Uint32Array
  if (key === "score") {
    out = ranking.order.slice()
  } else {
    const value = key === "equity" ? equity : hands.nutFreq
    out = ranking.order.slice()
    // Stable sort keeps score order within equal values.
    out.sort((a, b) => value[b]! - value[a]!)
  }
  return descending ? out : out.reverse()
}

/** Canonical hand string → class id. */
export function buildLookup(hands: Plo5Hands): Map<string, number> {
  const map = new Map<string, number>()
  for (let i = 0; i < hands.count; i++) map.set(handString(hands, i), i)
  return map
}

const SUIT_PERMS: number[][] = (() => {
  const out: number[][] = []
  const permute = (rest: number[], acc: number[]) => {
    if (rest.length === 0) out.push(acc)
    rest.forEach((s, i) => permute([...rest.slice(0, i), ...rest.slice(i + 1)], [...acc, s]))
  }
  permute([0, 1, 2, 3], [])
  return out
})()

/** Parses five cards like `AsAhKsQhJd` (any order, any case for suits). */
export function parseHand(text: string): number[] | null {
  const t = text.replace(/[\s,]/g, "")
  if (t.length !== 10) return null
  const cards: number[] = []
  for (let k = 0; k < 10; k += 2) {
    const r = RANKS.indexOf(t[k]!.toUpperCase())
    const s = SUITS.indexOf(t[k + 1]!.toLowerCase())
    if (r < 0 || s < 0) return null
    cards.push(r * 4 + s)
  }
  return new Set(cards).size === 5 ? cards : null
}

/**
 * The class id of any five cards. The dataset's strings are canonical forms
 * (cards high to low, suits `s h d c` within a rank), so one of the 24 suit
 * relabelings of the hand, sorted that way, is in the lookup.
 */
export function findClass(lookup: Map<string, number>, cards: number[]): number | undefined {
  for (const perm of SUIT_PERMS) {
    const relabeled = cards.map((c) => (c & ~3) | perm[c & 3]!).sort((a, b) => b - a)
    const id = lookup.get(relabeled.map(cardString).join(""))
    if (id !== undefined) return id
  }
  return undefined
}

export interface Plo5Filters {
  /** Ranks the hand must contain, with multiplicity: `AAK`, `KQJT`. */
  ranks: string
  doubleSuited: boolean
  nutSuit: boolean
  paired: "any" | "paired" | "unpaired"
  /** Four or more ranks inside one straight window. */
  rundown: boolean
  noDanglers: boolean
}

export const NO_FILTERS: Plo5Filters = {
  ranks: "", doubleSuited: false, nutSuit: false, paired: "any", rundown: false, noDanglers: false,
}

/** Rank counts a query asks for, or null if it has a non-rank character. */
export function parseRankQuery(text: string): Uint8Array | null {
  const need = new Uint8Array(13)
  for (const ch of text.replace(/\s/g, "").toUpperCase()) {
    const r = RANKS.indexOf(ch)
    if (r < 0) return null
    need[r]!++
  }
  return need
}

const rankScratch = new Uint8Array(13)

export function matchesFilters(hands: Plo5Hands, id: number, f: Plo5Filters, rankNeed: Uint8Array | null): boolean {
  const flags = hands.flags[id]!
  if (f.doubleSuited && !(flags & FLAG_DOUBLE_SUITED)) return false
  if (f.nutSuit && !(flags & FLAG_NUT_SUIT)) return false
  const paired = hands.pairRank[id] !== NO_PAIR
  if (f.paired === "paired" && !paired) return false
  if (f.paired === "unpaired" && paired) return false
  if (f.rundown && hands.connected[id]! < 4) return false
  if (f.noDanglers && hands.danglers[id]! > 0) return false
  if (rankNeed) {
    rankScratch.fill(0)
    for (let k = 0; k < 5; k++) rankScratch[hands.cards[id * 5 + k]! >> 2]!++
    for (let r = 0; r < 13; r++) if (rankScratch[r]! < rankNeed[r]!) return false
  }
  return true
}
