import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { listSessions, reviewDir } from "./data";
import { money, signedClass } from "./format";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "PLO5 hand review", robots: { index: false, follow: false } };

export default async function ReviewIndex() {
  if (!reviewDir()) notFound();
  const sessions = await listSessions();
  return (
    <main className="mx-auto max-w-5xl px-4 py-8">
      <h1 className="font-mono text-lg font-semibold tracking-tight">PLO5 hand review</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        Local only: read from this machine. Never open while the poker client is running.
      </p>
      {sessions.length === 0 ? (
        <p className="mt-6 text-sm text-muted-foreground">
          No hands files yet. Run <code className="font-mono">plo-review hands RECORDING</code>.
        </p>
      ) : (
        <table className="mt-6 w-full text-sm">
          <thead className="font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
            <tr className="border-b border-border">
              <th className="px-2 py-2 text-left">Session</th>
              <th className="px-2 py-2 text-left">Stakes</th>
              <th className="px-2 py-2 text-right">Tables</th>
              <th className="px-2 py-2 text-right">Hands</th>
              <th className="px-2 py-2 text-right">Flagged</th>
              <th className="px-2 py-2 text-right">Result</th>
              <th className="px-2 py-2 text-right" title="Each all-in before the river valued at hero's equity, when every other player in the pot showed">
                All-in EV
              </th>
            </tr>
          </thead>
          <tbody className="font-mono tabular-nums">
            {sessions.map((s) => (
              <tr key={s.id} className="border-b border-border/50 hover:bg-secondary/40">
                <td className="px-2 py-2">
                  <Link className="underline-offset-2 hover:underline" href={`/poker/review/${encodeURIComponent(s.id)}`}>
                    {s.id}
                  </Link>
                </td>
                <td className="px-2 py-2 text-muted-foreground">{s.stakes.join(", ")}</td>
                <td className="px-2 py-2 text-right">{s.tables}</td>
                <td className="px-2 py-2 text-right">
                  {s.hands}
                  {s.incomplete > 0 && <span className="text-muted-foreground"> ({s.incomplete} partial)</span>}
                </td>
                <td className="px-2 py-2 text-right">{s.flagged || "–"}</td>
                <td className={`px-2 py-2 text-right ${signedClass(s.heroNet)}`}>{money(s.heroNet, true)}</td>
                <td className={`px-2 py-2 text-right ${signedClass(s.heroEvNet)}`}>
                  {s.heroEvNet === null ? "–" : money(s.heroEvNet, true)}
                  {s.allInPots > 0 && <span className="text-muted-foreground"> ({s.allInPots})</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </main>
  );
}
