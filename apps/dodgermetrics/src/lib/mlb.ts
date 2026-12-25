import { cache } from "react";
import { fetchXwobaPercentiles } from "./savant";

const API = "https://statsapi.mlb.com/api/v1";
const DODGERS_ID = 119;

export type StatLine = Record<string, string | number>;

export interface SeasonStats {
  line: StatLine;
  /** Teams the line covers; more than one after a midseason trade. */
  teams: string[];
}

export interface Player {
  id: number;
  name: string;
  number: string | null;
  position: string;
  positionType: string;
  age: number | null;
  height: string | null;
  weight: number | null;
  bats: string | null;
  throws: string | null;
  /** Null when MLB is serving a placeholder instead of a photo. */
  headshot: string | null;
  hitting: SeasonStats | null;
  pitching: SeasonStats | null;
  hittingPercentile: number | null;
  pitchingPercentile: number | null;
}

export interface Roster {
  season: number;
  /** Trails `season` early in the year; see percentileSeason(). */
  percentileSeason: number;
  players: Player[];
}

export interface ApiSplit {
  stat: StatLine;
  team?: { name: string };
}

interface ApiRosterEntry {
  jerseyNumber?: string;
  position: { abbreviation: string; type: string };
  person: {
    id: number;
    fullName: string;
    currentAge?: number;
    height?: string;
    weight?: number;
    batSide?: { description: string };
    pitchHand?: { description: string };
    stats?: { group: { displayName: string }; splits: ApiSplit[] }[];
  };
}

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    next: { revalidate: 21600 },
    signal: AbortSignal.timeout(20_000),
  });
  if (!response.ok) {
    throw new Error(`MLB Stats API returned ${response.status} for ${path}`);
  }
  return response.json() as Promise<T>;
}

/** The latest season with regular-season games. Dates are YYYY-MM-DD. */
export function statsSeason(today: string, regularSeasonStart: string): number {
  const year = Number(today.slice(0, 4));
  return today >= regularSeasonStart ? year : year - 1;
}

/**
 * Percentiles from the first weeks of a season are missing or mostly noise, so
 * last year's stay up for 30 days.
 */
export function percentileSeason(
  today: string,
  regularSeasonStart: string,
): number {
  const settled = new Date(`${regularSeasonStart}T00:00:00Z`);
  settled.setUTCDate(settled.getUTCDate() + 30);
  return statsSeason(today, settled.toISOString().slice(0, 10));
}

/**
 * A traded player has one split per team plus a combined split with no team.
 */
export function combineSplits(splits: ApiSplit[]): SeasonStats | null {
  const total = splits.find((split) => !split.team) ?? splits[0];
  if (!total) return null;
  return {
    line: total.stat,
    teams: splits.flatMap((split) => (split.team ? [split.team.name] : [])),
  };
}

const headshotUrl = (id: number) =>
  `https://img.mlbstatic.com/mlb-photos/image/upload/d_people:generic:headshot:67:current/w_213,q_auto:best/v1/people/${id}/headshot/67/current`;

/** Nobody has id 0, so it returns MLB's generic silhouette. */
const NOBODY = 0;

/**
 * Real photos are unique, so an image shared by two ids is a placeholder.
 * MLB swapped every photo for one when the labor deal expired in Dec 2026.
 */
export function realHeadshots(etags: Map<number, string>): Map<number, string> {
  // Without the silhouette to compare against, a lone player who has it would
  // pass as a real photo.
  if (!etags.has(NOBODY)) return new Map();
  const counts = new Map<string, number>();
  for (const etag of etags.values()) {
    counts.set(etag, (counts.get(etag) ?? 0) + 1);
  }
  return new Map(
    [...etags]
      .filter(([id, etag]) => id !== NOBODY && counts.get(etag) === 1)
      .map(([id]) => [id, headshotUrl(id)]),
  );
}

async function fetchHeadshots(ids: number[]): Promise<Map<number, string>> {
  const etags = new Map<number, string>();
  await Promise.all(
    [NOBODY, ...ids].map(async (id) => {
      try {
        const response = await fetch(headshotUrl(id), {
          method: "HEAD",
          signal: AbortSignal.timeout(5_000),
          next: { revalidate: 21600 },
        });
        const etag = response.headers.get("etag");
        if (response.ok && etag) etags.set(id, etag);
      } catch {
        // A missing photo shouldn't hold up fresh stats.
      }
    }),
  );
  return realHeadshots(etags);
}

export function toPlayer(
  entry: ApiRosterEntry,
  batters: Map<number, number>,
  pitchers: Map<number, number>,
  headshots: Map<number, string>,
): Player {
  const { person, position } = entry;
  const stats = (group: string) =>
    combineSplits(
      person.stats?.find((s) => s.group.displayName === group)?.splits ?? [],
    );
  const pitches =
    position.type === "Pitcher" || position.abbreviation === "TWP";
  const hits = position.type !== "Pitcher";

  return {
    id: person.id,
    name: person.fullName,
    number: entry.jerseyNumber || null,
    position: position.abbreviation,
    positionType: position.type,
    age: person.currentAge ?? null,
    height: person.height ?? null,
    weight: person.weight ?? null,
    bats: person.batSide?.description ?? null,
    throws: person.pitchHand?.description ?? null,
    headshot: headshots.get(person.id) ?? null,
    hitting: hits ? stats("hitting") : null,
    pitching: pitches ? stats("pitching") : null,
    hittingPercentile: hits ? (batters.get(person.id) ?? null) : null,
    pitchingPercentile: pitches ? (pitchers.get(person.id) ?? null) : null,
  };
}

const GROUPS = [
  { title: "Two-way", match: (p: Player) => p.position === "TWP" },
  { title: "Pitchers", match: (p: Player) => p.positionType === "Pitcher" },
  { title: "Catchers", match: (p: Player) => p.positionType === "Catcher" },
  { title: "Infielders", match: (p: Player) => p.positionType === "Infielder" },
  {
    title: "Outfielders",
    match: (p: Player) => p.positionType === "Outfielder",
  },
  // Last, so nobody drops off the page over an unexpected position.
  { title: "Designated hitters and utility", match: () => true },
];

export function groupPlayers(players: Player[]) {
  const groups = GROUPS.map(({ title }) => ({
    title,
    players: [] as Player[],
  }));
  for (const player of players) {
    groups[GROUPS.findIndex((g) => g.match(player))]?.players.push(player);
  }
  return groups.filter((group) => group.players.length > 0);
}

// cache() because a timeout signal turns off Next's per-render fetch deduping.
export const getRoster = cache(async (): Promise<Roster> => {
  const today = new Date().toLocaleDateString("en-CA", {
    timeZone: "America/Los_Angeles",
  });
  const { seasons } = await getJson<{
    seasons: { regularSeasonStartDate: string }[];
  }>(`/seasons?sportId=1&season=${today.slice(0, 4)}`);
  if (!seasons[0]) throw new Error("MLB Stats API returned no season dates");
  const start = seasons[0].regularSeasonStartDate;
  const season = statsSeason(today, start);
  const rankedSeason = percentileSeason(today, start);

  const hydrate = `person(stats(type=season,season=${season},group=[hitting,pitching],sportId=1,gameType=R))`;
  const [{ roster }, batters, pitchers] = await Promise.all([
    getJson<{ roster: ApiRosterEntry[] }>(
      `/teams/${DODGERS_ID}/roster?rosterType=40Man&hydrate=${encodeURIComponent(hydrate)}`,
    ),
    fetchXwobaPercentiles("batter", rankedSeason),
    fetchXwobaPercentiles("pitcher", rankedSeason),
  ]);
  if (!roster?.length)
    throw new Error("MLB Stats API returned an empty roster");

  const headshots = await fetchHeadshots(roster.map((e) => e.person.id));

  const players = roster
    .map((entry) => toPlayer(entry, batters, pitchers, headshots))
    .sort(
      (a, b) =>
        Number(a.number ?? 999) - Number(b.number ?? 999) ||
        a.name.localeCompare(b.name),
    );
  return { season, percentileSeason: rankedSeason, players };
});
