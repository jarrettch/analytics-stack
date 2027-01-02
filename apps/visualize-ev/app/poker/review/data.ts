/**
 * Local data for the PLO5 hand review: the hands files `plo-review hands`
 * writes, and the session recordings they came from.
 *
 * Everything here is read from this machine and never deployed: the review
 * pages exist only when `PLO_REVIEW_DIR` is set (in `.env.local`, which git
 * ignores). On Vercel it isn't, and every review route is a 404. Hands hold
 * other players' screen names, so none of this may be committed or uploaded.
 *
 * `PLO_REVIEW_DIR`: the folder holding `hands/`, `cache/` and `corrections/`
 * (e.g. `~/Poker/plo-review`). `PLO_REVIEW_VIDEO_DIRS`: folders to look for
 * recordings in, separated by `:` (default `~/Poker/Sessions:~/Movies`).
 */
import "server-only";

import { existsSync } from "node:fs";
import { readFile, readdir, stat } from "node:fs/promises";
import { homedir } from "node:os";
import path from "node:path";

import type { Clip, CorrectionEntry, Hand, QueueItem, SessionSummary } from "./types";

const expand = (p: string) => (p.startsWith("~/") ? path.join(homedir(), p.slice(2)) : p);

/** The review folder, or null when the review pages are turned off. */
export function reviewDir(): string | null {
  const dir = process.env.PLO_REVIEW_DIR;
  return dir ? expand(dir) : null;
}

function videoDirs(): string[] {
  return (process.env.PLO_REVIEW_VIDEO_DIRS ?? "~/Poker/Sessions:~/Movies").split(":").filter(Boolean).map(expand);
}

/**
 * Session ids are recording names like `2026-12-25 14-11-22`: nothing that can
 * leave the folder, or be taken for an option by `plo-review`.
 */
export function isSessionId(id: string): boolean {
  return /^\w[\w .-]*$/.test(id) && !id.includes("..");
}

/** The session a URL names, or null when it isn't one or the review is turned off. */
export function sessionFrom(segment: string): string | null {
  if (!reviewDir()) return null;
  try {
    const id = decodeURIComponent(segment);
    return isSessionId(id) ? id : null;
  } catch {
    return null; // a stray %
  }
}

async function readLines<T>(file: string): Promise<T[]> {
  const text = await readFile(file, "utf8");
  return text
    .split("\n")
    .filter((line) => line.trim())
    .map((line) => JSON.parse(line) as T);
}

export async function loadHands(id: string): Promise<Hand[] | null> {
  const dir = reviewDir();
  if (!dir || !isSessionId(id)) return null;
  const file = path.join(dir, "hands", `${id}.jsonl`);
  return existsSync(file) ? readLines<Hand>(file) : null;
}

const cents = (x: number | null | undefined) => Math.round((x ?? 0) * 100);

export function summarize(id: string, hands: Hand[]): SessionSummary {
  const known = hands.filter((h) => h.result.hero_net !== null);
  // A hand with no all-in EV counts at its result, as on the session chart.
  const hasEv = known.some((h) => h.equity && h.equity.hero_ev_net !== null);
  return {
    id,
    hands: hands.length,
    flagged: hands.filter((h) => h.flags.problems.length > 0).length,
    incomplete: hands.filter((h) => h.flags.incomplete).length,
    tables: [...new Set(hands.map((h) => h.table_name))].length,
    stakes: [...new Set(hands.map((h) => h.stakes.join("/")))],
    heroNet: known.reduce((s, h) => s + cents(h.result.hero_net), 0) / 100,
    heroEvNet: hasEv ? known.reduce((s, h) => s + cents(h.equity?.hero_ev_net ?? h.result.hero_net), 0) / 100 : null,
    allInPots: hands.reduce((s, h) => s + (h.equity?.all_in.length ?? 0), 0),
    video: hands[0]?.video_file ?? null,
  };
}

export async function listSessions(): Promise<SessionSummary[]> {
  const dir = reviewDir();
  if (!dir) return [];
  const handsDir = path.join(dir, "hands");
  if (!existsSync(handsDir)) return [];
  const names = (await readdir(handsDir)).filter((n) => n.endsWith(".jsonl")).sort().reverse();
  const out: SessionSummary[] = [];
  for (const name of names) {
    const id = name.slice(0, -".jsonl".length);
    const hands = await loadHands(id);
    if (hands) out.push(summarize(id, hands));
  }
  return out;
}

export function correctionsFile(id: string): string | null {
  const dir = reviewDir();
  return dir && isSessionId(id) ? path.join(dir, "corrections", `${id}.json`) : null;
}

/** The session's corrections and notes, by hand key (`TABLE@START`). */
export async function loadCorrections(id: string): Promise<Record<string, CorrectionEntry>> {
  const file = correctionsFile(id);
  if (!file || !existsSync(file)) return {};
  return ((JSON.parse(await readFile(file, "utf8")) as { hands?: Record<string, CorrectionEntry> }).hands ?? {});
}

export function clipsDir(id: string): string | null {
  const dir = reviewDir();
  return dir && isSessionId(id) ? path.join(dir, "clips", id) : null;
}

/** The session's clips (`plo-review clips`), or null if it has none. */
export async function loadClips(id: string): Promise<Clip[] | null> {
  const dir = clipsDir(id);
  const index = dir && path.join(dir, "index.json");
  if (!index || !existsSync(index)) return null;
  return (JSON.parse(await readFile(index, "utf8")) as { clips: Clip[] }).clips;
}

export function queueDir(id: string): string | null {
  const dir = reviewDir();
  return dir && isSessionId(id) ? path.join(dir, "queue", id) : null;
}

export function readsFile(id: string): string | null {
  const dir = reviewDir();
  return dir && isSessionId(id) ? path.join(dir, "corrections", `${id}.reads.json`) : null;
}

export async function loadAnswers(id: string): Promise<Record<string, { value: string | null }>> {
  const file = readsFile(id);
  if (!file || !existsSync(file)) return {};
  return (JSON.parse(await readFile(file, "utf8")) as { reads?: Record<string, { value: string | null }> }).reads ?? {};
}

/** The session's review queue (`plo-review queue`) with current answers, or null if it has none. */
export async function loadQueue(id: string): Promise<QueueItem[] | null> {
  const dir = queueDir(id);
  const file = dir && path.join(dir, "queue.json");
  if (!file || !existsSync(file)) return null;
  const items = (JSON.parse(await readFile(file, "utf8")) as { items: QueueItem[] }).items;
  const answers = await loadAnswers(id);
  return items.map((i) => ({ ...i, answer: answers[i.key] ?? null }));
}

/** The recording a session was read from, by the file name its hands name. */
export async function findVideo(id: string): Promise<{ file: string; size: number } | null> {
  const hands = await loadHands(id);
  const name = hands?.[0]?.video_file;
  if (!name || path.basename(name) !== name) return null;
  for (const dir of videoDirs()) {
    const file = path.join(dir, name);
    if (existsSync(file)) return { file, size: (await stat(file)).size };
  }
  return null;
}
