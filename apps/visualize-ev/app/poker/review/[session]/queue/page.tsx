import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { isSessionId, loadHands, loadQueue, reviewDir } from "../../data";
import { handKey } from "../../types";
import { QueueList } from "./QueueList";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "PLO5 review queue", robots: { index: false, follow: false } };

export default async function QueuePage({ params }: { params: Promise<{ session: string }> }) {
  const { session } = await params;
  const id = decodeURIComponent(session);
  if (!reviewDir() || !isSessionId(id)) notFound();
  const [items, hands] = await Promise.all([loadQueue(id), loadHands(id)]);
  if (!hands) notFound();
  // Each hand's problems as the hands stand now, after the answers so far.
  const now = Object.fromEntries(hands.map((h) => [handKey(h), h.flags.problems]));
  return (
    <main className="mx-auto max-w-5xl px-4 py-8">
      <Link href={`/poker/review/${encodeURIComponent(id)}`} className="font-mono text-[11px] text-muted-foreground hover:text-foreground">
        ← {id}
      </Link>
      <h1 className="mt-2 font-mono text-lg font-semibold tracking-tight">Review queue</h1>
      <p className="mt-1 max-w-3xl text-sm text-muted-foreground">
        Reads the hands had to drop (nothing read, or the votes disagreed) inside hands that don&apos;t reconcile. Each crop shows the region
        when its change started (left) and when the read finished (right); answer what the right one shows. Answers go in the
        session&apos;s answers file and rebuild the hands.
      </p>
      {items === null ? (
        <p className="mt-6 rounded-md border border-border px-3 py-2 font-mono text-[12px] text-muted-foreground">
          No queue yet: run <code>uv run plo-review queue &quot;{id}&quot;</code> in packages/plo-review.
        </p>
      ) : (
        <div className="mt-6">
          <QueueList session={id} items={items} problemsNow={now} />
        </div>
      )}
    </main>
  );
}
