export type Venue = "kalshi" | "polymarket";
export type Metric = "volume24h" | "volume" | "openInterest";
export type StatusFilter = "active" | "live" | "upcoming" | "all";
export type GameStatus = "live" | "upcoming" | "ended";
export type AmountUnit = "contracts" | "usd";

export interface MarketOutcome {
  name: string;
  ticker?: string | null;
  price: number | null;
  priceChange24h: number | null;
  volume?: number | null;
  volume24h?: number | null;
  openInterest?: number | null;
}

export interface MarketGame {
  id: string;
  eventKey: string;
  league: string;
  title: string;
  shortLabel: string;
  status: GameStatus;
  startTime: string | null;
  score: string | null;
  period: string | null;
  volume: number;
  volume24h: number;
  openInterest: number;
  liquidity: number | null;
  /** The side favored 24 hours ago, which may be the underdog now. */
  favorite: MarketOutcome | null;
  outcomes: MarketOutcome[];
  url: string | null;
}

export interface MarketLeague {
  id: string;
  label: string;
  games: MarketGame[];
}

export interface TreemapPayload {
  venue: Venue;
  availableVenues?: Venue[];
  unit: AmountUnit;
  updatedAt: string;
  leagues: MarketLeague[];
  errors: string[];
}

export interface DrilldownMarket {
  id: string;
  label: string;
  /** The side `price` belongs to, with its price, e.g. "Georgia 10¢". Kalshi names the side in `label`. */
  sublabel: string | null;
  marketType: string;
  price: number | null;
  priceChange24h: number | null;
  volume: number;
  volume24h: number;
  openInterest: number | null;
}

export interface DrilldownCategory {
  id: string;
  label: string;
  markets: DrilldownMarket[];
}

export interface GameDetailPayload {
  venue: Venue;
  unit: AmountUnit;
  league: string;
  gameId: string;
  title: string;
  status: GameStatus;
  startTime: string | null;
  score: string | null;
  period: string | null;
  updatedAt: string;
  totalVolume: number;
  totalVolume24h: number;
  totalOpenInterest: number;
  url: string | null;
  categories: DrilldownCategory[];
}

export function formatAmount(value: number, unit: AmountUnit): string {
  const prefix = unit === "usd" ? "$" : "";
  if (value >= 1_000_000) return `${prefix}${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 1_000) return `${prefix}${(value / 1_000).toFixed(1)}K`;
  return `${prefix}${Math.round(value).toLocaleString("en-US")}`;
}

export function formatCents(price: number | null | undefined): string {
  if (price == null || !Number.isFinite(price)) return "--";
  return `${Math.round(price * 100)}¢`;
}

export function formatDeltaPp(delta: number | null | undefined): string {
  if (delta == null || !Number.isFinite(delta)) return "--";
  const pts = delta * 100;
  const sign = pts > 0 ? "+" : "";
  return `${sign}${pts.toFixed(1)}pp`;
}

export function formatUpdatedET(iso: string | null | undefined): string {
  if (!iso) return "--";
  return new Date(iso).toLocaleTimeString("en-US", {
    timeZone: "America/New_York",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function formatStartET(iso: string | null | undefined): string {
  if (!iso) return "";
  return new Date(iso).toLocaleString("en-US", {
    timeZone: "America/New_York",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function metricLabel(metric: Metric): string {
  if (metric === "volume24h") return "24h Vol";
  if (metric === "openInterest") return "Open Int";
  return "Total Vol";
}

export function gameMetricValue(game: MarketGame, metric: Metric): number {
  if (metric === "volume24h") return game.volume24h;
  if (metric === "openInterest") return game.openInterest;
  return game.volume;
}

export function marketMetricValue(mkt: DrilldownMarket, metric: Metric): number {
  if (metric === "volume24h") return mkt.volume24h;
  if (metric === "openInterest") return mkt.openInterest ?? 0;
  return mkt.volume;
}

export function matchesStatus(status: GameStatus, filter: StatusFilter): boolean {
  if (filter === "all") return true;
  if (filter === "active") return status !== "ended";
  return status === filter;
}

export function deltaToneClass(delta: number | null | undefined): string {
  if (delta == null || Math.abs(delta) < 0.005) return "text-muted-foreground";
  return delta > 0 ? "text-emerald-400" : "text-rose-400";
}

export function statusToneClass(status: GameStatus): string {
  if (status === "live") return "text-emerald-400";
  if (status === "ended") return "text-muted-foreground";
  return "text-foreground/75";
}
