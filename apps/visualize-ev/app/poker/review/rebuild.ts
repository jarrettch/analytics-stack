/**
 * Shared by the routes that write review files: who may write, one write at a
 * time per session, an atomic JSON write, and a rebuild of one session's hands
 * with `plo-review hands` (which applies the corrections overlay and the
 * answered reads, then reruns the equity pass).
 */
import "server-only";

import { execFile } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdir, rename, writeFile } from "node:fs/promises";
import path from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);

/** `plo-review`'s folder: `PLO_REVIEW_PACKAGE`, or this repo's copy. */
function packageDir(): string {
  return process.env.PLO_REVIEW_PACKAGE ?? path.resolve(process.cwd(), "../../packages/plo-review");
}

const LOCAL = new Set(["localhost", "127.0.0.1", "[::1]"]);

/**
 * Whether a write comes from the review page on this machine. Another site
 * open in the browser can also post to localhost, so its `Origin` must match,
 * and the body must be JSON, which other sites can't send without asking.
 */
export function fromReviewPage(request: Request): boolean {
  const host = request.headers.get("host") ?? "";
  const origin = request.headers.get("origin");
  return (
    LOCAL.has(host.replace(/:\d+$/, "")) &&
    (origin === null || origin === `http://${host}`) &&
    (request.headers.get("content-type") ?? "").startsWith("application/json")
  );
}

// On globalThis, as each route can get its own copy of this module.
const shared = globalThis as typeof globalThis & { ploReviewWrites?: Map<string, Promise<unknown>> };
const writes = (shared.ploReviewWrites ??= new Map());

/**
 * Runs `work` after any earlier write to the same session has finished, so two
 * quick saves can't drop each other's change or leave the older rebuild.
 */
export function oneAtATime<T>(id: string, work: () => Promise<T>): Promise<T> {
  const next = (writes.get(id) ?? Promise.resolve()).then(work, work);
  writes.set(
    id,
    next.catch(() => {}),
  );
  return next;
}

export async function writeJson(file: string, data: unknown): Promise<void> {
  await mkdir(path.dirname(file), { recursive: true });
  const part = `${file}.${randomUUID()}.part`;
  await writeFile(part, JSON.stringify(data, null, 1) + "\n");
  await rename(part, file);
}

/** Rebuilds the session's hands; the lines of its output that `keep` picks, or the error. */
export async function rebuildHands(
  reviewDir: string,
  id: string,
  keep: (line: string) => boolean,
): Promise<{ ok: true; output: string[] } | { ok: false; error: string }> {
  try {
    const { stdout } = await run("uv", ["run", "plo-review", "hands", id], {
      cwd: packageDir(),
      timeout: 300_000,
      // plo-review finds its cache, hands and corrections beside its assets folder.
      env: { ...process.env, PLO_REVIEW_ASSETS: path.join(reviewDir, "assets") },
    });
    return { ok: true, output: stdout.split("\n").filter(keep) };
  } catch (e) {
    const err = e as { stderr?: string; message: string };
    return { ok: false, error: `saved, but rebuilding hands failed: ${(err.stderr || err.message).slice(-600)}` };
  }
}
