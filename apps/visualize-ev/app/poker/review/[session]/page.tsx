import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { findVideo, isSessionId, loadClips, loadCorrections, loadHands, loadQueue, reviewDir, summarize } from "../data";
import { money, signedClass } from "../format";
import { ReviewSession } from "./ReviewSession";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { title: "PLO5 hand review", robots: { index: false, follow: false } };

export default async function SessionPage({
  params,
  searchParams,
}: {
  params: Promise<{ session: string }>;
  searchParams: Promise<{ hand?: string }>;
}) {
  const { session } = await params;
  const { hand } = await searchParams;
  const id = decodeURIComponent(session);
  if (!reviewDir() || !isSessionId(id)) notFound();
  const hands = await loadHands(id);
  if (!hands) notFound();
  const s = summarize(id, hands);
  const video = await findVideo(id);
  const corrections = await loadCorrections(id);
  const clips = video ? null : await loadClips(id);
  const queue = await loadQueue(id);
  return (
    <main className="mx-auto max-w-6xl px-4 py-8">
      <Link href="/poker/review" className="font-mono text-[11px] text-muted-foreground hover:text-foreground">
        ← sessions
      </Link>
      <header className="mt-2 flex flex-wrap items-baseline gap-x-6 gap-y-1">
        <h1 className="font-mono text-lg font-semibold tracking-tight">{id}</h1>
        <span className="font-mono text-[12px] text-muted-foreground">
          {s.hands} hands · {s.tables} tables · {s.stakes.join(", ")}
        </span>
        <span className="font-mono text-[12px]">
          result <span className={signedClass(s.heroNet)}>{money(s.heroNet, true)}</span> · all-in EV{" "}
          <span className={signedClass(s.heroEvNet)}>{s.heroEvNet === null ? "–" : money(s.heroEvNet, true)}</span>
        </span>
        {queue && (
          <Link href={`/poker/review/${encodeURIComponent(id)}/queue`} className="font-mono text-[12px] text-muted-foreground hover:text-foreground">
            review queue: {queue.filter((i) => !i.answer).length} of {queue.length} unanswered →
          </Link>
        )}
      </header>
      <div className="mt-6">
        <ReviewSession id={id} hands={hands} hasVideo={video !== null} clips={clips} corrections={corrections} initialHand={hand} />
      </div>
    </main>
  );
}
