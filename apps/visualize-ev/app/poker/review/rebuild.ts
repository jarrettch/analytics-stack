/**
 * Shared by the routes that write review files: an atomic JSON write, and a
 * rebuild of one session's hands with `plo-review hands` (which applies the
 * corrections overlay and the answered reads, then reruns the equity pass).
 */
import "server-only";

import { execFile } from "node:child_process";
import { mkdir, rename, writeFile } from "node:fs/promises";
import path from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);

/** `plo-review`'s folder: `PLO_REVIEW_PACKAGE`, or this repo's copy. */
function packageDir(): string {
  return process.env.PLO_REVIEW_PACKAGE ?? path.resolve(process.cwd(), "../../packages/plo-review");
}

export async function writeJson(file: string, data: unknown): Promise<void> {
  await mkdir(path.dirname(file), { recursive: true });
  const part = `${file}.part`;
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
