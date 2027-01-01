export interface TreemapItem<T = unknown> {
  id: string
  label: string
  sublabel?: string | null
  value: number
  /** Signed movement value (e.g. -0.25 to +0.25) used in diverging color mode. */
  delta?: number | null
  /** Optional category key used in categorical color mode. */
  categoryKey?: string
  /** Optional stable palette slot so colors do not shift when filtering or re-ranking. */
  colorSlot?: number
  /** Optional short status badge such as "LIVE" or "END". */
  badge?: string | null
  dimmed?: boolean
  data?: T
}

export interface TreemapGroup<T = unknown> {
  id: string
  label: string
  sublabel?: string | null
  items: TreemapItem<T>[]
}

export interface LayoutRect {
  x: number
  y: number
  width: number
  height: number
}

export interface PlacedLeaf<T = unknown> extends LayoutRect {
  item: TreemapItem<T>
  groupId: string
  groupLabel: string
  shareOfGroup: number
  shareOfTotal: number
}

export interface PlacedGroup<T = unknown> extends LayoutRect {
  id: string
  label: string
  sublabel?: string | null
  totalValue: number
  shareOfTotal: number
  headerHeight: number
  leaves: PlacedLeaf<T>[]
}

export interface TreemapLayoutOptions {
  groupGap?: number
  tileGap?: number
  headerHeight?: number
  showGroupHeaders?: boolean
}

interface WeightedNode<T> {
  weight: number
  payload: T
}

function worstAspectRatio(rowAreas: number[], sideLength: number): number {
  if (rowAreas.length === 0 || sideLength <= 0) return Infinity
  const sum = rowAreas.reduce((acc, v) => acc + v, 0)
  if (sum <= 0) return Infinity
  const maxArea = Math.max(...rowAreas)
  const minArea = Math.min(...rowAreas)
  const sideSq = sideLength * sideLength
  const sumSq = sum * sum
  return Math.max((sideSq * maxArea) / sumSq, sumSq / (sideSq * minArea))
}

/**
 * Classic squarified treemap layout (Bruls, Huizing, van Wijk 2000).
 * Keeps tiles close to square while preserving area proportional to weight.
 */
export function squarify<T>(
  nodes: WeightedNode<T>[],
  bounds: LayoutRect,
): Array<LayoutRect & { payload: T }> {
  const valid = nodes
    .filter((n) => Number.isFinite(n.weight) && n.weight > 0)
    .sort((a, b) => b.weight - a.weight)

  if (valid.length === 0 || bounds.width <= 0 || bounds.height <= 0) {
    return []
  }

  const totalWeight = valid.reduce((acc, n) => acc + n.weight, 0)
  const totalArea = bounds.width * bounds.height
  const scale = totalArea / totalWeight
  const scaled = valid.map((n) => ({ area: n.weight * scale, payload: n.payload }))

  const placed: Array<LayoutRect & { payload: T }> = []
  let x = bounds.x
  let y = bounds.y
  let width = bounds.width
  let height = bounds.height

  const commitRow = (row: Array<{ area: number; payload: T }>) => {
    const rowSum = row.reduce((acc, item) => acc + item.area, 0)
    if (rowSum <= 0) return

    if (width >= height) {
      // Lay out a vertical column on the left edge.
      const colWidth = height > 0 ? rowSum / height : 0
      let cursorY = y
      for (const entry of row) {
        const tileHeight = colWidth > 0 ? entry.area / colWidth : 0
        placed.push({ x, y: cursorY, width: colWidth, height: tileHeight, payload: entry.payload })
        cursorY += tileHeight
      }
      x += colWidth
      width = Math.max(0, width - colWidth)
    } else {
      // Lay out a horizontal row on the top edge.
      const rowHeight = width > 0 ? rowSum / width : 0
      let cursorX = x
      for (const entry of row) {
        const tileWidth = rowHeight > 0 ? entry.area / rowHeight : 0
        placed.push({ x: cursorX, y, width: tileWidth, height: rowHeight, payload: entry.payload })
        cursorX += tileWidth
      }
      y += rowHeight
      height = Math.max(0, height - rowHeight)
    }
  }

  let row: Array<{ area: number; payload: T }> = []
  let rowAreas: number[] = []

  for (const item of scaled) {
    if (row.length === 0) {
      row = [item]
      rowAreas = [item.area]
      continue
    }
    const shortSide = Math.min(width, height)
    const currentWorst = worstAspectRatio(rowAreas, shortSide)
    const nextAreas = [...rowAreas, item.area]
    const nextWorst = worstAspectRatio(nextAreas, shortSide)

    if (nextWorst <= currentWorst) {
      row.push(item)
      rowAreas = nextAreas
    } else {
      commitRow(row)
      row = [item]
      rowAreas = [item.area]
    }
  }

  if (row.length > 0) {
    commitRow(row)
  }

  return placed
}

function insetRect(rect: LayoutRect, pad: number): LayoutRect {
  const half = pad / 2
  const width = Math.max(0, rect.width - pad)
  const height = Math.max(0, rect.height - pad)
  return {
    x: rect.x + half,
    y: rect.y + half,
    width,
    height,
  }
}

export function layoutGroupedTreemap<T>(
  groups: TreemapGroup<T>[],
  width: number,
  height: number,
  options: TreemapLayoutOptions = {},
): PlacedGroup<T>[] {
  if (width <= 0 || height <= 0) return []

  const groupGap = options.groupGap ?? 4
  const tileGap = options.tileGap ?? 2
  const showGroupHeaders = options.showGroupHeaders ?? true
  const configuredHeaderHeight = showGroupHeaders ? (options.headerHeight ?? 22) : 0

  const cleanedGroups = groups
    .map((group) => {
      const validItems = group.items.filter((item) => Number.isFinite(item.value) && item.value > 0)
      const totalValue = validItems.reduce((acc, item) => acc + item.value, 0)
      return { ...group, items: validItems, totalValue }
    })
    .filter((group) => group.totalValue > 0)

  if (cleanedGroups.length === 0) return []

  const grandTotal = cleanedGroups.reduce((acc, group) => acc + group.totalValue, 0)
  const outerRects = squarify(
    cleanedGroups.map((group) => ({ weight: group.totalValue, payload: group })),
    { x: 0, y: 0, width, height },
  )

  return outerRects.map((outer) => {
    const group = outer.payload
    const box = cleanedGroups.length > 1 ? insetRect(outer, groupGap) : outer
    const headerHeight =
      configuredHeaderHeight > 0 && box.height >= configuredHeaderHeight + 24 && box.width >= 48
        ? configuredHeaderHeight
        : 0

    const bodyRect: LayoutRect = {
      x: box.x + (tileGap > 0 ? 1 : 0),
      y: box.y + headerHeight + (tileGap > 0 ? 1 : 0),
      width: Math.max(0, box.width - (tileGap > 0 ? 2 : 0)),
      height: Math.max(0, box.height - headerHeight - (tileGap > 0 ? 2 : 0)),
    }

    const leafRects = squarify(
      group.items.map((item) => ({ weight: item.value, payload: item })),
      bodyRect,
    )

    const leaves: PlacedLeaf<T>[] = leafRects.map((leaf) => {
      const inset = tileGap > 0 && leaf.width > tileGap + 4 && leaf.height > tileGap + 4
        ? insetRect(leaf, tileGap)
        : leaf
      return {
        x: inset.x,
        y: inset.y,
        width: inset.width,
        height: inset.height,
        item: leaf.payload,
        groupId: group.id,
        groupLabel: group.label,
        shareOfGroup: leaf.payload.value / group.totalValue,
        shareOfTotal: leaf.payload.value / grandTotal,
      }
    })

    return {
      id: group.id,
      label: group.label,
      sublabel: group.sublabel,
      x: box.x,
      y: box.y,
      width: box.width,
      height: box.height,
      totalValue: group.totalValue,
      shareOfTotal: group.totalValue / grandTotal,
      headerHeight,
      leaves,
    }
  })
}
