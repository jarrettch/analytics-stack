/**
 * Streams one of a session's clips (`plo-review clips`), seekable. 404 unless
 * the review is turned on (see ../../../data.ts).
 */
import { existsSync } from "node:fs";
import path from "node:path";

import { clipsDir, isSessionId, reviewDir } from "../../../data";
import { serveFile } from "../../../serve";

export async function GET(request: Request, { params }: { params: Promise<{ session: string; file: string }> }) {
  const { session, file } = await params;
  const id = decodeURIComponent(session);
  if (!reviewDir() || !isSessionId(id) || !/^clip-\d{3}\.mp4$/.test(file)) return new Response(null, { status: 404 });
  const full = path.join(clipsDir(id)!, file);
  if (!existsSync(full)) return new Response(null, { status: 404 });
  return serveFile(request, full);
}
