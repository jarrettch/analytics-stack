/**
 * Streams a local file with `Range` support (206 Partial Content), so the
 * browser's <video> can seek without loading a multi-GB file.
 */
import { createReadStream } from "node:fs";
import { stat } from "node:fs/promises";
import path from "node:path";

const TYPES: Record<string, string> = {
  ".mp4": "video/mp4",
  // QuickTime files from OBS hold H.264 in the same ISO container; browsers
  // play them when they're labeled MP4 and often refuse video/quicktime.
  ".mov": "video/mp4",
  ".mkv": "video/x-matroska",
};

/** Largest range served per request when the browser asks for "the rest". */
const CHUNK = 8 * 1024 * 1024;

/**
 * Part of a file as a response body. The browser drops requests all the time
 * while seeking; `Readable.toWeb` then throws by writing to the closed body, so
 * the file is read only as the body asks for more, and closed when it's dropped.
 */
function body(file: string, signal: AbortSignal, range?: { start: number; end: number }): ReadableStream<Uint8Array> {
  const stream = createReadStream(file, range);
  const chunks = stream[Symbol.asyncIterator]() as AsyncIterator<Buffer>;
  signal.addEventListener("abort", () => stream.destroy(), { once: true });
  return new ReadableStream<Uint8Array>({
    async pull(controller) {
      const next = await chunks.next();
      if (next.done) controller.close();
      else controller.enqueue(new Uint8Array(next.value));
    },
    cancel() {
      stream.destroy();
    },
  });
}

export async function serveFile(request: Request, file: string): Promise<Response> {
  const size = (await stat(file)).size;
  const type = TYPES[path.extname(file).toLowerCase()] ?? "application/octet-stream";
  const headers = { "Content-Type": type, "Accept-Ranges": "bytes", "Cache-Control": "no-store" };
  const range = request.headers.get("range");
  if (!range || request.method === "HEAD") {
    return new Response(request.method === "HEAD" ? null : body(file, request.signal), { headers: { ...headers, "Content-Length": String(size) } });
  }
  const match = /^bytes=(\d*)-(\d*)$/.exec(range.trim());
  let start = match?.[1] ? Number(match[1]) : NaN;
  let end = match?.[2] ? Number(match[2]) : NaN;
  if (Number.isNaN(start) && !Number.isNaN(end)) {
    start = Math.max(0, size - end); // "bytes=-N": the last N bytes
    end = size - 1;
  } else if (Number.isNaN(end)) {
    end = Math.min(start + CHUNK - 1, size - 1);
  }
  if (!match || Number.isNaN(start) || start > end || start >= size) {
    return new Response(null, { status: 416, headers: { ...headers, "Content-Range": `bytes */${size}` } });
  }
  end = Math.min(end, size - 1);
  return new Response(body(file, request.signal, { start, end }), {
    status: 206,
    headers: { ...headers, "Content-Length": String(end - start + 1), "Content-Range": `bytes ${start}-${end}/${size}` },
  });
}
