/**
 * One crop from a session's review queue (`plo-review queue`). 404 unless the
 * review is turned on (see ../../../data.ts).
 */
import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";
import path from "node:path";

import { isSessionId, queueDir, reviewDir } from "../../../data";

export async function GET(_request: Request, { params }: { params: Promise<{ session: string; file: string }> }) {
  const { session, file } = await params;
  const id = decodeURIComponent(session);
  if (!reviewDir() || !isSessionId(id) || !/^\d+_[\w.]+_\d+\.\d{3}\.png$/.test(file)) return new Response(null, { status: 404 });
  const full = path.join(queueDir(id)!, file);
  if (!existsSync(full)) return new Response(null, { status: 404 });
  return new Response(new Uint8Array(await readFile(full)), { headers: { "Content-Type": "image/png", "Cache-Control": "no-store" } });
}
