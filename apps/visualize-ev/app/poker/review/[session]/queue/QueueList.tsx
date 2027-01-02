"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { clock } from "../../format";
import type { QueueItem } from "../../types";

const describe = (roi: string) =>
  roi.replace(/^seat(\d)\./, "seat $1 ").replace(/^(board|hero)(\d)$/, (_, where: string, i: string) => `${where} card ${Number(i) + 1}`);

/** The cache's value for a region with nothing in it. */
const nothing = (roi: string) => (/\.(backs|button)$/.test(roi) ? "no" : "none");

function Item({ session, item }: { session: string; item: QueueItem }) {
  const router = useRouter();
  const [text, setText] = useState(item.answer?.value ?? item.read ?? "");
  const [state, setState] = useState<{ kind: "idle" | "saving" } | { kind: "error"; message: string }>({ kind: "idle" });

  const send = async (value: string | null | undefined) => {
    setState({ kind: "saving" });
    setText(value ?? item.read ?? "");
    const res = await fetch(`/poker/review/reads/${encodeURIComponent(session)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(value === undefined ? { key: item.key } : { key: item.key, value }),
    }).catch(() => null);
    if (!res) return setState({ kind: "error", message: "No answer from the dev server; is it running?" });
    const reply = (await res.json().catch(() => ({}))) as { ok?: boolean; error?: string };
    if (!res.ok || !reply.ok) return setState({ kind: "error", message: reply.error ?? `HTTP ${res.status}` });
    setState({ kind: "idle" });
    router.refresh();
  };

  const answered = item.answer !== null;
  const button = "h-7 rounded-md bg-secondary px-2 hover:bg-secondary/70 disabled:opacity-50";
  return (
    <li className={`space-y-2 rounded-md border px-3 py-2 ${answered ? "border-border/50 opacity-80" : "border-border"}`}>
      <div className="flex flex-wrap items-baseline gap-x-3 font-mono text-[12px]">
        <span className="font-semibold">{describe(item.roi)}</span>
        <span className="text-muted-foreground">{clock(item.t)}</span>
        <span className="text-muted-foreground">
          {item.read === null ? "nothing read" : `read ${item.read} (${Math.round(item.agreement * 100)}% of votes)`}
        </span>
        {answered && (
          <span className="text-emerald-400">answered: {item.answer!.value === null ? "can't tell" : item.answer!.value}</span>
        )}
      </div>
      {item.crop ? (
        // eslint-disable-next-line @next/next/no-img-element -- a local crop, served as is
        <img
          src={`/poker/review/queue/${encodeURIComponent(session)}/${item.crop}`}
          alt={`${describe(item.roi)} at ${clock(item.since)} and ${clock(item.t)}`}
          className="max-h-40 max-w-full rounded"
        />
      ) : (
        <p className="font-mono text-[11px] text-muted-foreground">No crop: the recording wasn&apos;t found when the queue was built.</p>
      )}
      <form
        className="flex flex-wrap items-center gap-2 font-mono text-[12px]"
        onSubmit={(e) => {
          e.preventDefault();
          void send(text);
        }}
      >
        <input className="h-7 w-44 rounded-md border border-border bg-background px-2" value={text} onChange={(e) => setText(e.target.value)} aria-label="What the region shows" />
        <button type="submit" className="h-7 rounded-md bg-foreground px-3 text-background disabled:opacity-50" disabled={state.kind === "saving"}>
          Save
        </button>
        <button type="button" className={button} disabled={state.kind === "saving"} onClick={() => void send(nothing(item.roi))}>
          Nothing shown
        </button>
        <button type="button" className={button} disabled={state.kind === "saving"} onClick={() => void send(null)}>
          Can&apos;t tell
        </button>
        {answered && (
          <button type="button" className={`${button} text-muted-foreground`} disabled={state.kind === "saving"} onClick={() => void send(undefined)}>
            Clear answer
          </button>
        )}
        {state.kind === "saving" && <span className="text-muted-foreground">rebuilding…</span>}
        {state.kind === "error" && <span className="text-red-400">{state.message}</span>}
      </form>
    </li>
  );
}

const NO_HAND = "outside any hand";

/** The queue, grouped by the flagged hand each read falls in. */
export function QueueList({ session, items, problemsNow }: { session: string; items: QueueItem[]; problemsNow: Record<string, string[]> }) {
  const [openOnly, setOpenOnly] = useState(false);
  const groups = new Map<string, QueueItem[]>();
  for (const item of items) {
    if (openOnly && item.answer) continue;
    const k = item.hand ?? NO_HAND;
    groups.set(k, [...(groups.get(k) ?? []), item]);
  }
  const unanswered = items.filter((i) => !i.answer).length;
  return (
    <div className="space-y-6">
      <div className="flex items-center gap-4 font-mono text-[12px]">
        <span>
          {items.length} reads · {unanswered} unanswered · {new Set(items.map((i) => i.hand)).size} hands
        </span>
        <label className="flex items-center gap-1 text-muted-foreground">
          <input type="checkbox" checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)} /> unanswered only
        </label>
      </div>
      {[...groups].map(([hand, list]) => {
        const now = problemsNow[hand];
        return (
          <section key={hand} className="space-y-2">
            <header className="flex flex-wrap items-baseline gap-x-3 font-mono text-[12px]">
              {hand === NO_HAND ? (
                <span className="font-semibold">{hand}</span>
              ) : (
                <Link href={`/poker/review/${encodeURIComponent(session)}?hand=${encodeURIComponent(hand)}`} className="font-semibold hover:underline">
                  {hand}
                </Link>
              )}
              {hand === NO_HAND ? null : now === undefined ? (
                <span className="text-muted-foreground">no longer found in the hands</span>
              ) : now.length === 0 ? (
                <span className="text-emerald-400">reconciles now</span>
              ) : (
                <span className="text-amber-400">{now.join("; ")}</span>
              )}
            </header>
            <ul className="space-y-2">
              {list.map((item) => (
                <Item key={item.key} session={session} item={item} />
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}
