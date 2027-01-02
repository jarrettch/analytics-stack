/**
 * Saves one hand's corrections and note to the session's overlay file
 * (`<PLO_REVIEW_DIR>/corrections/<session>.json`), then rebuilds the
 * session's hands with `plo-review hands`, which applies the overlay and
 * reruns the equity pass. Body: `{ key, entry }`; `entry: null` removes it.
 * 404 unless the review is turned on (see ../../data.ts).
 */
import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";

import { correctionsFile, reviewDir, sessionFrom } from "../../data";
import { fromReviewPage, oneAtATime, rebuildHands, writeJson } from "../../rebuild";
import type { CorrectionEntry } from "../../types";

const KEY = /^[\w.-]+@\d+\.\d{2}$/;

export async function POST(request: Request, { params }: { params: Promise<{ session: string }> }) {
  const id = sessionFrom((await params).session);
  const dir = reviewDir();
  if (!dir || !id) return new Response(null, { status: 404 });
  if (!fromReviewPage(request)) return Response.json({ error: "only the review page on this machine can save" }, { status: 403 });
  const body = (await request.json().catch(() => null)) as { key?: unknown; entry?: unknown } | null;
  const key = body?.key;
  if (typeof key !== "string" || !KEY.test(key)) {
    return Response.json({ error: "key: TABLE@START" }, { status: 400 });
  }
  const entry = body?.entry;
  if (typeof entry !== "object" || Array.isArray(entry)) {
    return Response.json({ error: "entry: an object, or null to remove it" }, { status: 400 });
  }

  const result = await oneAtATime(id, async () => {
    const file = correctionsFile(id)!;
    const overlay = existsSync(file) ? (JSON.parse(await readFile(file, "utf8")) as { hands?: Record<string, CorrectionEntry> }) : {};
    const hands = overlay.hands ?? {};
    if (entry === null) delete hands[key];
    else hands[key] = entry as CorrectionEntry;
    await writeJson(file, { hands });
    return rebuildHands(dir, id, (l) => l.startsWith("corrections") || l.includes("correction "));
  });
  return Response.json(result, { status: result.ok ? 200 : 500 });
}
