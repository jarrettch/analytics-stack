/**
 * Streams a session's recording from this machine with `Range` support
 * (206 Partial Content), so the browser's <video> can seek anywhere without
 * loading the whole multi-GB file. 404 unless the review is turned on (see ../../data.ts).
 */
import { createReadStream } from "node:fs";
import path from "node:path";
import { Readable } from "node:stream";

import { findVideo, isSessionId, reviewDir } from "../../data";

const TYPES: Record<string, string> = {
  ".mp4": "video/mp4",
  // QuickTime files from OBS hold H.264 in the same ISO container; browsers
  // play them when they're labeled MP4 and often refuse video/quicktime.
  ".mov": "video/mp4",
  ".mkv": "video/x-matroska",
};

/** Largest range served per request when the browser asks for "the rest". */
const CHUNK = 8 * 1024 * 1024;

export async function GET(request: Request, { params }: { params: Promise<{ session: string }> }) {
  const { session } = await params;
  const id = decodeURIComponent(session);
  if (!reviewDir() || !isSessionId(id)) return new Response(null, { status: 404 });
  const video = await findVideo(id);
  if (!video) return new Response("recording not found", { status: 404 });
  const type = TYPES[path.extname(video.file).toLowerCase()] ?? "application/octet-stream";
  const headers = { "Content-Type": type, "Accept-Ranges": "bytes", "Cache-Control": "no-store" };

  const range = request.headers.get("range");
  if (!range) {
    const body = Readable.toWeb(createReadStream(video.file)) as ReadableStream;
    return new Response(body, { headers: { ...headers, "Content-Length": String(video.size) } });
  }
  const match = /^bytes=(\d*)-(\d*)$/.exec(range.trim());
  let start = match?.[1] ? Number(match[1]) : NaN;
  let end = match?.[2] ? Number(match[2]) : NaN;
  if (Number.isNaN(start) && !Number.isNaN(end)) {
    start = Math.max(0, video.size - end); // "bytes=-N": the last N bytes
    end = video.size - 1;
  } else if (Number.isNaN(end)) {
    end = Math.min(start + CHUNK - 1, video.size - 1);
  }
  if (!match || Number.isNaN(start) || start > end || start >= video.size) {
    return new Response(null, { status: 416, headers: { ...headers, "Content-Range": `bytes */${video.size}` } });
  }
  end = Math.min(end, video.size - 1);
  const body = Readable.toWeb(createReadStream(video.file, { start, end })) as ReadableStream;
  return new Response(body, {
    status: 206,
    headers: { ...headers, "Content-Length": String(end - start + 1), "Content-Range": `bytes ${start}-${end}/${video.size}` },
  });
}
