"use client"

import { useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react"
import {
  layoutGroupedTreemap,
  type PlacedGroup,
  type PlacedLeaf,
  type TreemapGroup,
  type TreemapItem,
} from "./lib/treemapLayout"

export type TreemapColorMode = "diverging" | "sequential" | "categorical"

export interface TreemapProps<T = unknown> {
  groups: TreemapGroup<T>[]
  colorMode?: TreemapColorMode
  /** Max absolute delta for saturating diverging color intensity (default 0.25 = 25pp). */
  maxAbsDelta?: number
  height?: number
  showGroupHeaders?: boolean
  formatValue?: (value: number) => string
  formatDelta?: (delta: number) => string
  onSelectLeaf?: (leaf: PlacedLeaf<T>) => void
  onSelectGroup?: (group: PlacedGroup<T>) => void
  renderTooltip?: (leaf: PlacedLeaf<T>) => ReactNode
  emptyMessage?: string
  className?: string
}

// 12 well-spaced hues so every league/category gets a distinct dark-mode tint.
const CATEGORICAL_HUES = [38, 198, 152, 272, 346, 178, 22, 224, 92, 312, 54, 130]

function hashString(input: string): number {
  let hash = 0
  for (let i = 0; i < input.length; i += 1) {
    hash = (hash * 31 + input.charCodeAt(i)) | 0
  }
  return Math.abs(hash)
}

export function tileStyleForLeaf<T>(
  leaf: PlacedLeaf<T>,
  colorMode: TreemapColorMode,
  maxAbsDelta: number,
  isHovered: boolean,
  categoryIndex?: number,
): CSSProperties {
  const dimmed = Boolean(leaf.item.dimmed)
  const opacity = dimmed ? 0.55 : 1

  if (colorMode === "categorical") {
    const key = leaf.item.categoryKey ?? leaf.groupId
    const slot = categoryIndex ?? hashString(key)
    const hue = CATEGORICAL_HUES[slot % CATEGORICAL_HUES.length]!
    return {
      backgroundColor: `hsla(${hue}, 42%, ${isHovered ? 24 : 17}%, ${opacity})`,
      borderColor: isHovered ? `hsla(${hue}, 80%, 58%, 0.9)` : `hsla(${hue}, 45%, 34%, 0.65)`,
    }
  }

  if (colorMode === "sequential") {
    const intensity = Math.min(1, Math.pow(leaf.shareOfTotal * 3.5, 0.55))
    const lightness = 10 + Math.round(intensity * 18)
    const sat = Math.round(20 + intensity * 55)
    return {
      backgroundColor: `hsla(38, ${sat}%, ${isHovered ? lightness + 5 : lightness}%, ${opacity})`,
      borderColor: isHovered ? "hsl(38, 100%, 55%)" : `hsla(38, ${sat}%, ${lightness + 12}%, 0.55)`,
    }
  }

  // Diverging mode: emerald for positive delta, crimson for negative, slate-charcoal for flat/missing.
  const delta = leaf.item.delta
  if (delta == null || Math.abs(delta) < 0.005) {
    return {
      backgroundColor: isHovered ? "rgba(38, 42, 50, 0.95)" : `rgba(22, 24, 29, ${opacity})`,
      borderColor: isHovered ? "hsl(38, 100%, 50%)" : "rgba(64, 68, 78, 0.65)",
    }
  }

  const strength = Math.min(1, Math.abs(delta) / Math.max(maxAbsDelta, 0.01))
  const alpha = (0.18 + strength * 0.54) * opacity
  if (delta > 0) {
    return {
      backgroundColor: `rgba(16, 140, 96, ${isHovered ? Math.min(0.88, alpha + 0.12) : alpha})`,
      borderColor: isHovered ? "rgb(52, 211, 153)" : `rgba(52, 211, 153, ${0.25 + strength * 0.4})`,
    }
  }

  return {
    backgroundColor: `rgba(175, 42, 58, ${isHovered ? Math.min(0.88, alpha + 0.12) : alpha})`,
    borderColor: isHovered ? "rgb(251, 113, 133)" : `rgba(248, 113, 113, ${0.25 + strength * 0.4})`,
  }
}

function defaultFormatValue(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}K`
  return value.toFixed(0)
}

function defaultFormatDelta(delta: number): string {
  const pts = delta * 100
  const sign = pts > 0 ? "+" : ""
  return `${sign}${pts.toFixed(1)}pp`
}

export function Treemap<T = unknown>({
  groups,
  colorMode = "diverging",
  maxAbsDelta = 0.25,
  height = 560,
  showGroupHeaders = true,
  formatValue = defaultFormatValue,
  formatDelta = defaultFormatDelta,
  onSelectLeaf,
  onSelectGroup,
  renderTooltip,
  emptyMessage = "No data matches the current filters.",
  className = "",
}: TreemapProps<T>) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [containerWidth, setContainerWidth] = useState(0)
  const [hovered, setHovered] = useState<{
    leaf: PlacedLeaf<T>
    x: number
    y: number
  } | null>(null)

  useEffect(() => {
    const el = containerRef.current
    if (!el) return
    const update = () => {
      const next = Math.floor(el.getBoundingClientRect().width)
      if (next > 0) setContainerWidth(next)
    }
    update()

    if (typeof ResizeObserver === "undefined") return
    const observer = new ResizeObserver(update)
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  const effectiveWidth = containerWidth > 0 ? containerWidth : 960
  const placedGroups = useMemo(
    () =>
      layoutGroupedTreemap(groups, effectiveWidth, height, {
        groupGap: 6,
        tileGap: 2,
        headerHeight: 24,
        showGroupHeaders,
      }),
    [groups, effectiveWidth, height, showGroupHeaders],
  )

  const categoryIndexMap = useMemo(() => {
    const map = new Map<string, number>()
    for (const group of placedGroups) {
      for (const leaf of group.leaves) {
        const key = leaf.item.categoryKey ?? leaf.groupId
        if (!map.has(key)) {
          map.set(key, map.size)
        }
      }
    }
    return map
  }, [placedGroups])

  const hasLeaves = placedGroups.some((g) => g.leaves.length > 0)

  const updatePointer = (event: React.MouseEvent, leaf: PlacedLeaf<T>) => {
    const rect = containerRef.current?.getBoundingClientRect()
    if (!rect) return
    setHovered({
      leaf,
      x: event.clientX - rect.left,
      y: event.clientY - rect.top,
    })
  }

  return (
    <div
      ref={containerRef}
      style={{ height }}
      className={`relative w-full overflow-hidden rounded-md border border-border bg-card select-none ${className}`}
      onMouseLeave={() => setHovered(null)}
    >
      {!hasLeaves ? (
        <div className="flex h-full items-center justify-center font-mono text-xs uppercase tracking-wider text-muted-foreground">
          {emptyMessage}
        </div>
      ) : (
        placedGroups.map((group) => (
          <div
            key={group.id}
            style={{
              left: group.x,
              top: group.y,
              width: group.width,
              height: group.height,
            }}
            className="absolute overflow-hidden rounded-sm border border-border/80 bg-black/50 transition-[left,top,width,height] duration-200"
          >
            {group.headerHeight > 0 && (
              <div
                style={{ height: group.headerHeight }}
                onClick={() => onSelectGroup?.(group)}
                className={`flex items-center justify-between gap-2 border-b border-border/70 bg-secondary/90 px-2 font-mono text-[10px] uppercase tracking-wider ${
                  onSelectGroup ? "cursor-pointer hover:bg-accent" : ""
                }`}
              >
                <span className="truncate font-bold text-primary">{group.label}</span>
                {group.width >= 135 && (
                  <span className="shrink-0 tabular-nums text-muted-foreground">
                    {formatValue(group.totalValue)}
                  </span>
                )}
              </div>
            )}

            {group.leaves.map((leaf) => {
              const relLeft = leaf.x - group.x
              const relTop = leaf.y - group.y
              const isHovered = hovered?.leaf.item.id === leaf.item.id
              const catKey = leaf.item.categoryKey ?? leaf.groupId
              const style = tileStyleForLeaf(
                leaf,
                colorMode,
                maxAbsDelta,
                isHovered,
                leaf.item.colorSlot ?? categoryIndexMap.get(catKey),
              )
              const interactive = Boolean(onSelectLeaf)

              const isLarge = leaf.width >= 118 && leaf.height >= 68
              const isMedium = leaf.width >= 66 && leaf.height >= 40
              const isSmall = leaf.width >= 38 && leaf.height >= 20

              return (
                <button
                  key={leaf.item.id}
                  type="button"
                  onClick={() => onSelectLeaf?.(leaf)}
                  onMouseEnter={(e) => updatePointer(e, leaf)}
                  onMouseMove={(e) => updatePointer(e, leaf)}
                  onFocus={() =>
                    setHovered({
                      leaf,
                      x: Math.min(effectiveWidth - 20, leaf.x + leaf.width / 2),
                      y: Math.min(height - 20, leaf.y + leaf.height / 2),
                    })
                  }
                  onBlur={() => setHovered(null)}
                  style={{
                    left: relLeft,
                    top: relTop,
                    width: leaf.width,
                    height: leaf.height,
                    ...style,
                  }}
                  aria-label={`${leaf.item.label}: ${formatValue(leaf.item.value)}`}
                  className={`absolute flex flex-col justify-between overflow-hidden rounded-[2px] border p-1.5 text-left transition-[left,top,width,height,background-color,border-color] duration-200 focus:outline-none focus:ring-1 focus:ring-primary ${
                    interactive ? "cursor-pointer" : "cursor-default"
                  }`}
                >
                  {isLarge ? (
                    <>
                      <div className="flex items-start justify-between gap-1">
                        <div className="min-w-0">
                          <div className="line-clamp-2 font-sans text-xs font-semibold leading-tight text-foreground">
                            {leaf.item.label}
                          </div>
                          {leaf.item.sublabel && (
                            <div className="mt-0.5 truncate font-mono text-[10px] text-foreground/75">
                              {leaf.item.sublabel}
                            </div>
                          )}
                        </div>
                        {leaf.item.badge && (
                          <span
                            className={`shrink-0 rounded-sm px-1 py-0.5 font-mono text-[9px] uppercase tracking-wider ${
                              leaf.item.badge === "LIVE"
                                ? "bg-emerald-500/20 text-emerald-300"
                                : "bg-black/40 text-muted-foreground"
                            }`}
                          >
                            {leaf.item.badge}
                          </span>
                        )}
                      </div>
                      <div className="flex items-baseline justify-between gap-1 font-mono text-[11px] tabular-nums">
                        <span className="font-bold text-foreground">{formatValue(leaf.item.value)}</span>
                        {leaf.item.delta != null && Math.abs(leaf.item.delta) >= 0.005 && (
                          <span
                            className={`text-[10px] ${
                              leaf.item.delta > 0 ? "text-emerald-300" : "text-rose-300"
                            }`}
                          >
                            {formatDelta(leaf.item.delta)}
                          </span>
                        )}
                      </div>
                    </>
                  ) : isMedium ? (
                    <>
                      <div className="truncate font-sans text-[11px] font-semibold leading-tight text-foreground">
                        {leaf.item.label}
                      </div>
                      <div className="flex items-baseline justify-between gap-1 font-mono text-[10px] tabular-nums text-foreground/85">
                        <span>{formatValue(leaf.item.value)}</span>
                        {leaf.height >= 54 && leaf.item.delta != null && Math.abs(leaf.item.delta) >= 0.005 && (
                          <span className={leaf.item.delta > 0 ? "text-emerald-300" : "text-rose-300"}>
                            {formatDelta(leaf.item.delta)}
                          </span>
                        )}
                      </div>
                    </>
                  ) : isSmall ? (
                    <div className="truncate font-mono text-[9px] font-medium leading-none text-foreground/90">
                      {leaf.item.label}
                    </div>
                  ) : null}
                </button>
              )
            })}
          </div>
        ))
      )}

      {hovered && (
        <div
          style={{
            left:
              hovered.x > effectiveWidth - 280
                ? Math.max(8, hovered.x - 270)
                : Math.max(8, hovered.x + 14),
            ...(hovered.y > height * 0.58
              ? { bottom: Math.max(8, height - hovered.y + 14) }
              : { top: Math.max(8, hovered.y + 14) }),
          }}
          className="pointer-events-none absolute z-30 w-64 rounded-md border border-border bg-popover/95 p-2.5 shadow-xl backdrop-blur-sm"
        >
          {renderTooltip ? (
            renderTooltip(hovered.leaf)
          ) : (
            <DefaultTooltip leaf={hovered.leaf} formatValue={formatValue} formatDelta={formatDelta} />
          )}
        </div>
      )}
    </div>
  )
}

function DefaultTooltip<T>({
  leaf,
  formatValue,
  formatDelta,
}: {
  leaf: PlacedLeaf<T>
  formatValue: (value: number) => string
  formatDelta: (delta: number) => string
}) {
  return (
    <div className="space-y-1 font-mono text-[11px]">
      <div className="flex items-center justify-between gap-2 text-[10px] uppercase tracking-wider text-primary">
        <span>{leaf.groupLabel}</span>
        <span>{(leaf.shareOfTotal * 100).toFixed(1)}% share</span>
      </div>
      <div className="font-sans text-xs font-semibold text-foreground">{leaf.item.label}</div>
      {leaf.item.sublabel && <div className="text-[10px] text-muted-foreground">{leaf.item.sublabel}</div>}
      <div className="flex items-center justify-between border-t border-border pt-1 tabular-nums">
        <span className="text-foreground">{formatValue(leaf.item.value)}</span>
        {leaf.item.delta != null && (
          <span className={leaf.item.delta > 0 ? "text-emerald-400" : leaf.item.delta < 0 ? "text-rose-400" : "text-muted-foreground"}>
            {formatDelta(leaf.item.delta)}
          </span>
        )}
      </div>
    </div>
  )
}

export type { PlacedGroup, PlacedLeaf, TreemapGroup, TreemapItem }
