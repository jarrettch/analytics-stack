/**
 * Streams a session's recording from this machine, seekable (see ../../serve.ts).
 * 404 unless the review is turned on (see ../../data.ts).
 */
import { findVideo, sessionFrom } from "../../data";
import { serveFile } from "../../serve";

export async function GET(request: Request, { params }: { params: Promise<{ session: string }> }) {
  const id = sessionFrom((await params).session);
  if (!id) return new Response(null, { status: 404 });
  const video = await findVideo(id);
  if (!video) return new Response("recording not found", { status: 404 });
  return serveFile(request, video.file);
}
