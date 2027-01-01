import { describe, expect, it } from "vitest"
import { layoutGroupedTreemap, squarify, type TreemapGroup } from "./treemapLayout"

describe("squarify", () => {
  it("preserves total area and keeps rectangles inside bounds", () => {
    const bounds = { x: 0, y: 0, width: 800, height: 500 }
    const nodes = [
      { weight: 50, payload: "a" },
      { weight: 30, payload: "b" },
      { weight: 15, payload: "c" },
      { weight: 5, payload: "d" },
    ]
    const placed = squarify(nodes, bounds)
    expect(placed).toHaveLength(4)

    const totalArea = placed.reduce((acc, r) => acc + r.width * r.height, 0)
    expect(totalArea).toBeCloseTo(bounds.width * bounds.height, 4)

    for (const r of placed) {
      expect(r.x).toBeGreaterThanOrEqual(-1e-6)
      expect(r.y).toBeGreaterThanOrEqual(-1e-6)
      expect(r.x + r.width).toBeLessThanOrEqual(bounds.width + 1e-6)
      expect(r.y + r.height).toBeLessThanOrEqual(bounds.height + 1e-6)
    }

    // Largest weight gets half the total area.
    const largest = placed.find((r) => r.payload === "a")!
    expect(largest.width * largest.height).toBeCloseTo(bounds.width * bounds.height * 0.5, 4)
  })

  it("ignores non-positive and NaN weights", () => {
    const placed = squarify(
      [
        { weight: 0, payload: "zero" },
        { weight: -10, payload: "neg" },
        { weight: Number.NaN, payload: "nan" },
        { weight: 10, payload: "ok" },
      ],
      { x: 0, y: 0, width: 200, height: 100 },
    )
    expect(placed).toHaveLength(1)
    expect(placed[0]!.payload).toBe("ok")
    expect(placed[0]!.width).toBeCloseTo(200, 4)
    expect(placed[0]!.height).toBeCloseTo(100, 4)
  })
})

describe("layoutGroupedTreemap", () => {
  it("lays out multiple groups with shares summing to 1", () => {
    const groups: TreemapGroup[] = [
      {
        id: "nfl",
        label: "NFL",
        items: [
          { id: "g1", label: "BAL @ CIN", value: 2400 },
          { id: "g2", label: "WAS @ JAX", value: 600 },
        ],
      },
      {
        id: "nba",
        label: "NBA",
        items: [
          { id: "g3", label: "MIA @ OKC", value: 1000 },
        ],
      },
      {
        id: "empty",
        label: "Empty",
        items: [{ id: "g4", label: "Zero", value: 0 }],
      },
    ]

    const placed = layoutGroupedTreemap(groups, 1000, 600)
    expect(placed).toHaveLength(2)

    const nfl = placed.find((g) => g.id === "nfl")!
    const nba = placed.find((g) => g.id === "nba")!
    expect(nfl.shareOfTotal).toBeCloseTo(0.75, 5)
    expect(nba.shareOfTotal).toBeCloseTo(0.25, 5)
    expect(nfl.headerHeight).toBe(22)
    expect(nfl.leaves).toHaveLength(2)
    expect(nfl.leaves[0]!.shareOfGroup).toBeCloseTo(0.8, 5)
    expect(nfl.leaves[1]!.shareOfGroup).toBeCloseTo(0.2, 5)
  })

  it("drops headers cleanly when showGroupHeaders is false", () => {
    const placed = layoutGroupedTreemap(
      [{ id: "all", label: "All", items: [{ id: "a", label: "A", value: 10 }] }],
      400,
      300,
      { showGroupHeaders: false },
    )
    expect(placed[0]!.headerHeight).toBe(0)
  })
})
