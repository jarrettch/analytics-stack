"use client";

import { useMemo, useRef, useState } from "react";

import { clock, money, signedClass } from "../format";
import { handKey, type Clip, type CorrectionEntry, type Hand } from "../types";
import { Cards, HandView } from "./HandView";
import { SessionChart } from "./SessionChart";

type Filter = "all" | "flagged" | "all-ins" | "folds" | "low" | "won" | "lost" | "reviewed";

const FILTERS: { key: Filter; label: string; title: string }[] = [
  { key: "all", label: "All", title: "Every hand, in order" },
  { key: "flagged", label: "Flagged", title: "Hands that don't add up" },
  { key: "all-ins", label: "All-ins", title: "Someone went all-in" },
  { key: "folds", label: "Folds to pot bets", title: "Hero folded facing a bet of at least 90% of the pot" },
  { key: "low", label: "Low confidence", title: "Flagged, partly off screen, under the HANDS panel, or a card fixed" },
  { key: "won", label: "Biggest won", title: "Largest hero wins first" },
  { key: "lost", label: "Biggest lost", title: "Largest hero losses first" },
  { key: "reviewed", label: "Noted or corrected", title: "Hands with an entry in the corrections file" },
];

/**
 * Hero folded facing a bet or raise of at least 90% of the pot. A raise is
 * sized as the table sizes it: what it adds over calling, against the pot
 * after that call. Preflop, the blinds are the bet to call.
 */
export function foldsToPotBet(hand: Hand): boolean {
  let pot = 0;
  let street = "";
  let high = 0;
  let facing = 0;
  let totals: Record<number, number> = {}; // each seat's total on the street
  for (const a of hand.actions) {
    if (a.street !== street) {
      street = a.street;
      high = 0;
      facing = 0;
      totals = {};
    }
    if (a.seat === hand.hero.seat && a.type === "FOLD") return facing >= 0.9;
    const to = Math.round(a.to_amount * 100);
    if (a.type === "BET" || a.type === "RAISE") {
      const call = high - (totals[a.seat] ?? 0);
      facing = pot > 0 ? (to - high) / (pot + call) : 0;
    }
    totals[a.seat] = to;
    high = Math.max(high, to);
    pot += Math.round(a.amount * 100);
  }
  return false;
}

function matches(hand: Hand, filter: Filter): boolean {
  switch (filter) {
    case "flagged":
      return hand.flags.problems.length > 0;
    case "all-ins":
      return hand.actions.some((a) => a.all_in);
    case "folds":
      return foldsToPotBet(hand);
    case "low":
      return hand.flags.low_confidence || hand.flags.incomplete || hand.flags.covered || hand.flags.cards_resolved.length > 0;
    case "won":
      return (hand.result.hero_net ?? 0) > 0;
    case "lost":
      return (hand.result.hero_net ?? 0) < 0;
    case "reviewed":
      return hand.review !== undefined;
    default:
      return true;
  }
}

export function ReviewSession({
  id,
  hands,
  hasVideo,
  clips,
  corrections,
  initialHand,
}: {
  id: string;
  hands: Hand[];
  hasVideo: boolean;
  /** Used when the recording itself is gone. */
  clips: Clip[] | null;
  corrections: Record<string, CorrectionEntry>;
  /** A hand key (`TABLE@START`) to open first, as the review queue links. */
  initialHand?: string;
}) {
  const [filter, setFilter] = useState<Filter>("all");
  const [table, setTable] = useState<string>("");
  // Kept by table and start, so the same hand stays open when a save reloads the hands.
  const [pickedKey, setPickedKey] = useState<string | null>(
    initialHand && hands.some((h) => handKey(h) === initialHand) ? initialHand : hands[0] ? handKey(hands[0]) : null,
  );
  const picked = hands.find((h) => handKey(h) === pickedKey) ?? null;
  const setPicked = (h: Hand) => setPickedKey(handKey(h));
  const video = useRef<HTMLVideoElement>(null);
  const tables = useMemo(() => [...new Set(hands.map((h) => h.table_name))].sort(), [hands]);

  const shown = useMemo(() => {
    const list = hands.filter((h) => (!table || h.table_name === table) && matches(h, filter));
    if (filter === "won") list.sort((a, b) => (b.result.hero_net ?? 0) - (a.result.hero_net ?? 0));
    if (filter === "lost") list.sort((a, b) => (a.result.hero_net ?? 0) - (b.result.hero_net ?? 0));
    return list;
  }, [hands, filter, table]);

  // Without the recording, play the clip holding the time, if there is one.
  const useClips = !hasVideo && clips !== null && clips.length > 0;
  const clipAt = (t: number) => clips?.find((c) => t >= c.first_frame_ts && t < c.end_ts) ?? null;
  const [clip, setClip] = useState<Clip | null>(() => (useClips && picked ? clipAt(picked.start_ts) : null));
  /** Where to start once a clip has loaded; only the last one asked for counts. */
  const startAt = useRef<{ file: string; t: number } | null>(null);
  const play = (at: number) => {
    const v = video.current;
    if (!v) return;
    v.currentTime = Math.max(0, at - 1);
    void v.play().catch(() => {});
  };
  const seek = (t: number) => {
    if (!useClips) return play(t);
    const next = clipAt(t);
    startAt.current = null;
    if (next && next.file === clip?.file && (video.current?.readyState ?? 0) > 0) return play(t - next.first_frame_ts);
    if (next) startAt.current = { file: next.file, t: t - next.first_frame_ts };
    else video.current?.pause();
    setClip(next);
  };
  const loaded = () => {
    const start = startAt.current;
    if (!start || !video.current?.currentSrc.endsWith(`/${start.file}`)) return;
    startAt.current = null;
    play(start.t);
  };
  const open = (hand: Hand) => {
    setPicked(hand);
    seek(hand.start_ts);
  };

  return (
    <div className="space-y-6">
      {hasVideo || useClips ? (
        <div className="space-y-1">
          <video
            ref={video}
            className="max-h-[60vh] w-full rounded-md bg-black"
            src={
              hasVideo
                ? `/poker/review/video/${encodeURIComponent(id)}`
                : clip
                  ? `/poker/review/clip/${encodeURIComponent(id)}/${clip.file}`
                  : undefined
            }
            controls
            preload="metadata"
            onLoadedMetadata={loaded}
          />
          {useClips && (
            <p className="font-mono text-[11px] text-muted-foreground">
              {clip
                ? `${clip.file}: recording ${clock(clip.first_frame_ts)}–${clock(clip.end_ts)}`
                : `Playing from ${clips.length} clips; the recording isn't here. Hands outside the clips have no video.`}
            </p>
          )}
        </div>
      ) : (
        <p className="rounded-md border border-border px-3 py-2 text-sm text-muted-foreground">
          The recording isn&apos;t in the video folders (PLO_REVIEW_VIDEO_DIRS), so jumping to the video is off.
        </p>
      )}

      <SessionChart hands={hands} onPick={open} />

      <div className="flex flex-wrap items-center gap-1.5">
        {FILTERS.map((f) => (
          <button
            key={f.key}
            title={f.title}
            onClick={() => setFilter(f.key)}
            className={`h-7 rounded-md px-2 font-mono text-[11px] ${filter === f.key ? "bg-foreground text-background" : "bg-secondary hover:bg-secondary/70"}`}
          >
            {f.label}
          </button>
        ))}
        <select
          value={table}
          onChange={(e) => setTable(e.target.value)}
          className="ml-auto h-7 rounded-md bg-secondary px-2 font-mono text-[11px]"
          aria-label="Table"
        >
          <option value="">All tables</option>
          {tables.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
        <ol className="max-h-[70vh] space-y-px overflow-y-auto pr-1">
          {shown.length === 0 && <li className="text-sm text-muted-foreground">No hands match.</li>}
          {shown.map((h) => (
            <li key={`${h.table_name}-${h.start_ts}`}>
              <button
                onClick={() => open(h)}
                className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left hover:bg-secondary/60 ${picked && handKey(picked) === handKey(h) ? "bg-secondary" : ""}`}
              >
                <span className="w-12 font-mono text-[10px] text-muted-foreground tabular-nums">{clock(h.start_ts)}</span>
                <Cards cards={h.hero.cards} />
                <span className="ml-auto flex items-center gap-1.5">
                  {h.review?.note && <span className="text-muted-foreground" title={h.review.note}>✎</span>}
                  {h.review?.checked && <span className="text-emerald-400" title="checked by eye">✓</span>}
                  {h.flags.problems.length > 0 && <span className="text-amber-400" title={h.flags.problems.join("; ")}>!</span>}
                  {h.flags.incomplete && <span className="text-muted-foreground" title="partly off screen">◐</span>}
                  {(h.equity?.all_in.length ?? 0) > 0 && <span className="font-mono text-[9px] text-muted-foreground">AI</span>}
                  <span className={`w-14 text-right font-mono text-[12px] tabular-nums ${signedClass(h.result.hero_net)}`}>{money(h.result.hero_net, true)}</span>
                </span>
              </button>
            </li>
          ))}
        </ol>
        <div className="min-w-0">
          {picked ? (
            <HandView key={pickedKey} session={id} hand={picked} entry={corrections[picked.review?.key ?? handKey(picked)]} onSeek={seek} />
          ) : null}
        </div>
      </div>
    </div>
  );
}
