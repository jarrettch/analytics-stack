"use client";

import { useState } from "react";

import { SUIT_CLASS, clock, money, pct, signedClass } from "../format";
import { BOARD_AT, STREETS, type CorrectionEntry, type Hand, type Street } from "../types";
import { CorrectionForm } from "./CorrectionForm";

const SUITS: Record<string, string> = { c: "♣", d: "♦", h: "♥", s: "♠" };

export function Cards({ cards, dim = false }: { cards: (string | null)[]; dim?: boolean }) {
  return (
    <span className={`inline-flex gap-0.5 font-mono text-sm font-semibold ${dim ? "opacity-50" : ""}`}>
      {cards.map((c, i) =>
        c ? (
          <span key={i} className={`rounded-sm bg-secondary px-1 ${SUIT_CLASS[c[1]!] ?? ""}`}>
            {c[0] === "T" ? "10" : c[0]}
            {SUITS[c[1]!]}
          </span>
        ) : (
          <span key={i} className="rounded-sm bg-secondary px-1 text-muted-foreground" title="not read">
            ??
          </span>
        ),
      )}
    </span>
  );
}

function who(hand: Hand, seat: number): string {
  if (seat === hand.hero.seat) return "Hero";
  return hand.seats.find((s) => s.seat === seat)?.name ?? `Seat ${seat}`;
}

function describe(a: Hand["actions"][number]): string {
  const kind = a.type.replace("POST_", "posts ").replace("_", " ").toLowerCase();
  const amount = a.amount ? ` ${money(a.to_amount)}` : "";
  return `${kind}${amount}${a.all_in && a.amount ? " all-in" : ""}${a.inferred ? "?" : ""}`;
}

function EquityRow({ hand, street }: { hand: Hand; street: Street }) {
  // A pot valued for all-in EV froze on this street: its exact split, pot by pot.
  const frozen = hand.equity?.all_in.filter((p) => p.street === street) ?? [];
  if (frozen.length > 0) {
    return (
      <div className="space-y-0.5 font-mono text-[11px] text-muted-foreground">
        {frozen.map((p, i) => (
          <div key={i} className="flex flex-wrap gap-x-3">
            <span className="uppercase tracking-wider">all-in · pot {money(p.pot)}</span>
            {Object.entries(p.equity).map(([seat, v]) => (
              <span key={seat}>
                {who(hand, Number(seat))} <span className="text-foreground tabular-nums">{pct(v)}</span>
              </span>
            ))}
          </div>
        ))}
      </div>
    );
  }
  const exact = hand.equity?.by_street[street];
  if (exact) {
    return (
      <div className="flex flex-wrap gap-x-3 font-mono text-[11px] text-muted-foreground">
        <span className="uppercase tracking-wider">equity</span>
        {Object.entries(exact).map(([seat, v]) => (
          <span key={seat}>
            {who(hand, Number(seat))} <span className="text-foreground tabular-nums">{pct(v)}</span>
          </span>
        ))}
      </div>
    );
  }
  const vs = hand.equity?.vs_range;
  const r = vs?.by_street[street];
  if (!vs || !r) return null;
  const others = r.unseen ?? r.ranged;
  return (
    <div className="font-mono text-[11px] text-muted-foreground" title={`${vs.label}: not what they held after the betting. Never used in all-in EV.`}>
      <span className="uppercase tracking-wider">vs {vs.range}</span> Hero{" "}
      <span className="text-foreground tabular-nums">{pct(r.hero)}</span> ±{pct(r.std_error, 1)} against {others} unseen
      {r.unseen ? ` (${r.ranged} simulated)` : ""} · {vs.label}
    </div>
  );
}

export function HandView({
  session,
  hand,
  entry,
  onSeek,
}: {
  session: string;
  hand: Hand;
  entry: CorrectionEntry | undefined;
  onSeek: (t: number) => void;
}) {
  const [editing, setEditing] = useState(false);
  // Every street the board reached, plus any with actions (a hand can end before its board is read).
  const streets = STREETS.filter((s) => hand.board.length >= BOARD_AT[s] || hand.actions.some((a) => a.street === s));
  // Uncalled bets come back on the street they were made: the seat's last street with chips in.
  const returned: Partial<Record<Street, number>> = {};
  for (const [seat, v] of Object.entries(hand.uncalled)) {
    const last = [...hand.actions].reverse().find((a) => a.seat === Number(seat) && a.amount > 0);
    if (last) returned[last.street] = (returned[last.street] ?? 0) + Math.round(v * 100);
  }
  let pot = 0;
  return (
    <article className="space-y-4">
      <header className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <h2 className="font-mono text-base font-semibold">
            {hand.table_name} · {clock(hand.start_ts)}
          </h2>
          <p className="font-mono text-[11px] text-muted-foreground">
            {hand.game_type} {hand.table_size} · {hand.stakes.join("/")}
            {hand.ante ? ` (${hand.ante})` : ""} · button seat {hand.button_seat ?? "?"}
          </p>
        </div>
        <div className="flex items-center gap-3">
          <span className={`font-mono text-sm tabular-nums ${signedClass(hand.result.hero_net)}`}>{money(hand.result.hero_net, true)}</span>
          <button className="rounded-md bg-secondary px-2 py-1 font-mono text-[11px] hover:bg-secondary/70" onClick={() => onSeek(hand.start_ts)}>
            ▶ {clock(hand.start_ts)}
          </button>
          <button className="rounded-md bg-secondary px-2 py-1 font-mono text-[11px] hover:bg-secondary/70" onClick={() => setEditing(!editing)}>
            {editing ? "Close" : "Edit"}
          </button>
        </div>
      </header>

      {editing && <CorrectionForm session={session} hand={hand} entry={entry} onDone={() => setEditing(false)} />}

      {hand.review && (hand.review.note || hand.review.corrected.length > 0 || hand.review.skipped || hand.review.checked) && (
        <section className="space-y-0.5 rounded-md border border-border px-3 py-2 font-mono text-[11px]">
          {hand.review.note && <p className="whitespace-pre-wrap text-foreground">{hand.review.note}</p>}
          {hand.review.corrected.map((c) => (
            <p key={c} className="text-muted-foreground">
              corrected: {c}
            </p>
          ))}
          {hand.review.skipped?.map((c) => (
            <p key={c} className="text-amber-400">
              not applied: {c}
            </p>
          ))}
          {hand.review.checked && (
            <p className="text-emerald-400">
              Checked by eye{hand.review.cleared?.length ? `; cleared: ${hand.review.cleared.join("; ")}` : ""}
            </p>
          )}
        </section>
      )}

      {(hand.flags.problems.length > 0 || hand.flags.incomplete || hand.flags.covered || hand.flags.cards_resolved.length > 0) && (
        <ul className="space-y-0.5 rounded-md border border-amber-500/30 bg-amber-500/5 px-3 py-2 font-mono text-[11px] text-amber-200">
          {hand.flags.incomplete && <li>Part of this hand wasn&apos;t on screen.</li>}
          {hand.flags.covered && <li>Some seats were under the HANDS panel; their actions come from the pot.</li>}
          {hand.flags.problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
          {hand.flags.cards_resolved.map((p) => (
            <li key={p}>card fixed: {p}</li>
          ))}
        </ul>
      )}

      <table className="w-full font-mono text-[12px]">
        <tbody>
          {hand.seats.map((s) => {
            const cards = s.seat === hand.hero.seat ? hand.hero.cards : hand.showdown[String(s.seat)];
            return (
              <tr key={s.seat} className="border-b border-border/40">
                <td className="py-1 pr-2 text-muted-foreground">{s.seat}</td>
                <td className="py-1 pr-2">
                  {s.seat === hand.hero.seat ? "Hero" : (s.name ?? "?")}
                  {s.seat === hand.button_seat && <span className="ml-1 rounded-full bg-secondary px-1 text-[9px]">D</span>}
                </td>
                <td className="py-1 pr-2 text-right tabular-nums text-muted-foreground">{money(s.stack_start)}</td>
                <td className="py-1">{cards && <Cards cards={cards} />}</td>
                <td className={`py-1 text-right tabular-nums ${signedClass((s.stack_end ?? 0) - (s.stack_start ?? 0))}`}>
                  {s.stack_end !== null && s.stack_start !== null ? money(s.stack_end - s.stack_start, true) : ""}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      {streets.map((street) => {
        const acts = hand.actions.filter((a) => a.street === street);
        pot += acts.reduce((sum, a) => sum + Math.round(a.amount * 100), 0) - (returned[street] ?? 0);
        const board = hand.board.slice(0, BOARD_AT[street]);
        return (
          <section key={street} className="space-y-1.5">
            <div className="flex items-center gap-3">
              <h3 className="w-14 font-mono text-[10px] uppercase tracking-widest text-muted-foreground">{street}</h3>
              {board.length > 0 && <Cards cards={board} />}
              <span className="ml-auto font-mono text-[11px] text-muted-foreground tabular-nums">pot {money(pot / 100)}</span>
            </div>
            <ol className="space-y-0.5 pl-[4.25rem]">
              {acts
                .filter((a) => a.type !== "POST_ANTE")
                .map((a, i) => (
                  <li key={i} className="flex items-baseline gap-2 font-mono text-[12px]">
                    <button className="w-10 shrink-0 text-left text-[10px] text-muted-foreground tabular-nums hover:text-foreground" onClick={() => onSeek(a.ts)} title="Jump the video here">
                      {clock(a.ts)}
                    </button>
                    <span className={a.seat === hand.hero.seat ? "font-semibold" : ""}>{who(hand, a.seat)}</span>
                    <span className={a.inferred ? "text-muted-foreground italic" : ""}>{describe(a)}</span>
                  </li>
                ))}
            </ol>
            <div className="pl-[4.25rem]">
              <EquityRow hand={hand} street={street} />
            </div>
          </section>
        );
      })}

      {hand.rabbit_hunt.length > 0 && (
        <p className="flex items-center gap-2 font-mono text-[11px] text-muted-foreground">
          rabbit hunt <Cards cards={hand.rabbit_hunt} dim />
        </p>
      )}

      <section className="space-y-1 font-mono text-[12px]">
        {hand.pots.map((p, i) => (
          <div key={i} className="flex gap-2">
            <span className="text-muted-foreground">{i === 0 ? "Main pot" : `Side pot ${i}`}</span>
            <span className="tabular-nums">{money(p.amount)}</span>
            <span className="text-muted-foreground">to</span>
            <span>{p.winners.map((w) => who(hand, w)).join(", ") || "?"}</span>
          </div>
        ))}
        <div className="text-muted-foreground">
          rake {money(hand.rake)}
          {Object.keys(hand.uncalled).length > 0 &&
            ` · uncalled ${Object.entries(hand.uncalled)
              .map(([s, v]) => `${money(v)} back to ${who(hand, Number(s))}`)
              .join(", ")}`}
        </div>
      </section>

      {hand.equity && (hand.equity.all_in.length > 0 || hand.equity.all_in_skipped) && (
        <section className="space-y-1 rounded-md border border-border px-3 py-2 font-mono text-[12px]">
          <h3 className="text-[10px] uppercase tracking-widest text-muted-foreground">All-in EV</h3>
          {hand.equity.all_in.map((p, i) => (
            <div key={i} className="flex flex-wrap gap-x-3">
              <span className="text-muted-foreground">
                {p.street} · pot {money(p.pot)}
              </span>
              <span>
                Hero {pct(p.equity[String(hand.hero.seat)] ?? 0)} → EV {money(p.hero_ev)}, won {money(p.hero_won)}
              </span>
            </div>
          ))}
          {hand.equity.all_in_skipped && <div className="text-muted-foreground">Not valued: {hand.equity.all_in_skipped}.</div>}
          {hand.equity.hero_ev_net !== null && hand.equity.all_in.length > 0 && (
            <div>
              Result {money(hand.result.hero_net, true)} · all-in EV{" "}
              <span className={signedClass(hand.equity.hero_ev_net)}>{money(hand.equity.hero_ev_net, true)}</span>
            </div>
          )}
        </section>
      )}
    </article>
  );
}
