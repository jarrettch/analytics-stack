"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";

import { money, parseCards } from "../format";
import { handKey, type ActionFix, type CorrectionEntry, type Hand } from "../types";

const show = (cards: (string | null)[] | undefined) => (cards ?? []).map((c) => c ?? "??").join(" ");

/** Whether a saved fix is the one this action shows; the hand's actions can change under it. */
const applied = (fix: ActionFix | undefined, a: Hand["actions"][number] | undefined): fix is ActionFix =>
  fix !== undefined && a !== undefined && fix.street === a.street && fix.seat === a.seat && fix.type === a.type && fix.to_amount === a.to_amount;

/**
 * Fixes for one hand, saved to the session's corrections overlay. Fields start
 * at the hand's current values; only fields changed here, or already fixed in
 * the overlay, are saved, so a rebuild with better reads still shows through
 * everywhere else.
 */
export function CorrectionForm({ session, hand, entry, onDone }: { session: string; hand: Hand; entry: CorrectionEntry | undefined; onDone: () => void }) {
  const router = useRouter();
  const key = hand.review?.key ?? handKey(hand);
  const [hero, setHero] = useState(show(hand.hero.cards));
  const [board, setBoard] = useState(show(hand.board));
  const [shown, setShown] = useState<Record<string, string>>(Object.fromEntries(Object.entries(hand.showdown).map(([s, c]) => [s, show(c)])));
  const [amounts, setAmounts] = useState<Record<string, string>>({});
  const [won, setWon] = useState<Record<string, string>>({});
  const [checked, setChecked] = useState(entry?.checked ?? false);
  const [note, setNote] = useState(entry?.note ?? "");
  const [state, setState] = useState<{ kind: "idle" } | { kind: "saving" } | { kind: "error"; message: string }>({ kind: "idle" });

  const build = (): CorrectionEntry | string => {
    const out: CorrectionEntry = {};
    if (hero !== show(hand.hero.cards) || entry?.hero) {
      const c = parseCards(hero);
      if (!c || c.length !== 5) return "Hero's cards: five cards like As Kd 7c 6d 2s";
      out.hero = c;
    }
    if (board !== show(hand.board) || entry?.board) {
      const c = parseCards(board);
      if (!c || c.length > 5 || [1, 2].includes(c.length)) return "Board: 0, 3, 4 or 5 cards";
      out.board = c;
    }
    const showdown: Record<string, (string | null)[] | null> = { ...(entry?.showdown ?? {}) };
    for (const [seat, text] of Object.entries(shown)) {
      if (text === show(hand.showdown[seat]) && !(seat in showdown)) continue;
      if (!text.trim()) {
        showdown[seat] = null;
        continue;
      }
      const c = parseCards(text);
      if (!c || c.length !== 5) return `Seat ${seat}'s cards: five cards, or empty for none shown`;
      showdown[seat] = c;
    }
    if (Object.keys(showdown).length) out.showdown = showdown;
    if (out.hero || out.board || out.showdown) {
      const shownNow = Object.values({ ...hand.showdown, ...showdown }).flatMap((c) => c ?? []);
      const cards = [...(out.hero ?? hand.hero.cards), ...(out.board ?? hand.board), ...hand.rabbit_hunt, ...shownNow].filter((c) => c !== null);
      const twice = cards.find((c, i) => cards.indexOf(c) !== i);
      if (twice) return `${twice} is in two places`;
    }
    // Fixes the hand no longer shows were skipped (HandView lists them), so saving drops them.
    const actions = Object.fromEntries(Object.entries(entry?.actions ?? {}).filter(([i, fix]) => applied(fix, hand.actions[Number(i)])));
    for (const [i, text] of Object.entries(amounts)) {
      const v = Number(text);
      if (!text.trim() || Number.isNaN(v) || v < 0) return `Action ${Number(i) + 1}: an amount in dollars`;
      const a = hand.actions[Number(i)]!;
      const before = entry?.actions?.[i];
      actions[i] = { to_amount: v, street: a.street, seat: a.seat, type: a.type, was: applied(before, a) ? before.was : a.to_amount };
    }
    if (Object.keys(actions).length) out.actions = actions;
    const paid: Record<string, number> = { ...(entry?.won ?? {}) };
    for (const [seat, text] of Object.entries(won)) {
      const v = Number(text);
      if (!text.trim() || Number.isNaN(v) || v < 0) return `Seat ${seat}'s payout: an amount in dollars`;
      paid[seat] = v;
    }
    if (Object.keys(paid).length) out.won = paid;
    if (checked) out.checked = true;
    if (note.trim()) out.note = note.trim();
    return out;
  };

  const save = async (remove = false) => {
    const built = remove ? null : build();
    if (typeof built === "string") return setState({ kind: "error", message: built });
    const empty = built !== null && Object.keys(built).length === 0;
    setState({ kind: "saving" });
    const res = await fetch(`/poker/review/corrections/${encodeURIComponent(session)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key, entry: empty ? null : built }),
    }).catch(() => null);
    if (!res) return setState({ kind: "error", message: "No answer from the dev server; is it running?" });
    const reply = (await res.json().catch(() => ({}))) as { ok?: boolean; error?: string };
    if (!res.ok || !reply.ok) return setState({ kind: "error", message: reply.error ?? `HTTP ${res.status}` });
    setState({ kind: "idle" });
    router.refresh();
    onDone();
  };

  const field = "h-7 rounded-md border border-border bg-background px-2 font-mono text-[12px]";
  const seatName = (s: number) => (s === hand.hero.seat ? "Hero" : (hand.seats.find((x) => x.seat === s)?.name ?? `Seat ${s}`));
  return (
    <form
      className="space-y-3 rounded-md border border-border p-3 font-mono text-[12px]"
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      <h3 className="text-[10px] uppercase tracking-widest text-muted-foreground">Corrections and note · {key}</h3>
      <label className="flex items-center gap-2">
        <span className="w-24 text-muted-foreground">Hero</span>
        <input className={`${field} w-56`} value={hero} onChange={(e) => setHero(e.target.value)} />
      </label>
      <label className="flex items-center gap-2">
        <span className="w-24 text-muted-foreground">Board</span>
        <input className={`${field} w-56`} value={board} onChange={(e) => setBoard(e.target.value)} />
      </label>
      {hand.seats
        .filter((s) => s.seat !== hand.hero.seat)
        .map((s) => (
          <label key={s.seat} className="flex items-center gap-2">
            <span className="w-24 truncate text-muted-foreground">{seatName(s.seat)}</span>
            <input
              className={`${field} w-56`}
              placeholder="not shown"
              value={shown[String(s.seat)] ?? ""}
              onChange={(e) => setShown({ ...shown, [String(s.seat)]: e.target.value })}
            />
          </label>
        ))}

      <details>
        <summary className="cursor-pointer text-muted-foreground">Amounts and payouts</summary>
        <ol className="mt-2 space-y-1">
          {hand.actions.map((a, i) =>
            a.type === "POST_ANTE" || a.type === "FOLD" || a.type === "CHECK" ? null : (
              <li key={i} className="flex items-center gap-2">
                <span className="w-44 truncate text-muted-foreground">
                  {a.street} · {seatName(a.seat)} {a.type.toLowerCase()}
                </span>
                <input
                  className={`${field} w-24 text-right`}
                  inputMode="decimal"
                  value={amounts[String(i)] ?? money(a.to_amount)}
                  onChange={(e) => setAmounts({ ...amounts, [String(i)]: e.target.value })}
                  aria-label={`Total on the ${a.street} after action ${i + 1}`}
                />
                {a.inferred && <span className="text-muted-foreground">inferred</span>}
              </li>
            ),
          )}
        </ol>
        <div className="mt-2 space-y-1">
          {hand.seats.map((s) => (
            <label key={s.seat} className="flex items-center gap-2">
              <span className="w-44 truncate text-muted-foreground">{seatName(s.seat)} was paid</span>
              <input
                className={`${field} w-24 text-right`}
                inputMode="decimal"
                value={won[String(s.seat)] ?? money(hand.won[String(s.seat)] ?? 0)}
                onChange={(e) => setWon({ ...won, [String(s.seat)]: e.target.value })}
              />
            </label>
          ))}
        </div>
      </details>

      <label className="flex items-center gap-2">
        <input type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} />
        <span>Checked by eye: clear this hand&apos;s flags</span>
      </label>
      <textarea className={`${field} h-16 w-full py-1`} placeholder="Note" value={note} onChange={(e) => setNote(e.target.value)} />

      <div className="flex items-center gap-2">
        <button type="submit" disabled={state.kind === "saving"} className="h-7 rounded-md bg-foreground px-3 text-background disabled:opacity-50">
          {state.kind === "saving" ? "Saving and rebuilding…" : "Save"}
        </button>
        <button type="button" onClick={onDone} className="h-7 rounded-md bg-secondary px-3">
          Cancel
        </button>
        {entry && (
          <button
            type="button"
            disabled={state.kind === "saving"}
            onClick={() => void save(true)}
            className="ml-auto h-7 rounded-md bg-secondary px-3 text-muted-foreground disabled:opacity-50"
          >
            Remove all corrections
          </button>
        )}
      </div>
      {state.kind === "error" && <p className="text-red-400">{state.message}</p>}
    </form>
  );
}
