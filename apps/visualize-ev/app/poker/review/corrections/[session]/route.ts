/**
 * Saves one hand's corrections and note to the session's overlay file
 * (`<PLO_REVIEW_DIR>/corrections/<session>.json`), then rebuilds the
 * session's hands with `plo-review hands`, which applies the overlay and
 * reruns the equity pass. Body: `{ key, entry }`; `entry: null` removes it.
 * 404 unless the review is turned on (see ../../data.ts).
 */
import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";

import { correctionsFile, isSessionId, reviewDir } from "../../data";
import { rebuildHands, writeJson } from "../../rebuild";
import type { CorrectionEntry } from "../../types";

const KEY = /^[\w.-]+@\d+\.\d{2}$/;

export async function POST(request: Request, { params }: { params: Promise<{ session: string }> }) {
  const { session } = await params;
  const id = decodeURIComponent(session);
  const dir = reviewDir();
  if (!dir || !isSessionId(id)) return new Response(null, { status: 404 });
  const body = (await request.json().catch(() => null)) as { key?: unknown; entry?: unknown } | null;
  if (!body || typeof body.key !== "string" || !KEY.test(body.key)) {
    return Response.json({ error: "key: TABLE@START" }, { status: 400 });
  }
  if (body.entry !== null && (typeof body.entry !== "object" || Array.isArray(body.entry))) {
    return Response.json({ error: "entry: an object, or null to remove it" }, { status: 400 });
  }

  const file = correctionsFile(id)!;
  const overlay = existsSync(file) ? (JSON.parse(await readFile(file, "utf8")) as { hands?: Record<string, CorrectionEntry> }) : {};
  const hands = overlay.hands ?? {};
  if (body.entry === null) delete hands[body.key];
  else hands[body.key] = body.entry as CorrectionEntry;
  await writeJson(file, { hands });

  const result = await rebuildHands(dir, id, (l) => l.startsWith("corrections") || l.includes("correction "));
  return Response.json(result, { status: result.ok ? 200 : 500 });
}
